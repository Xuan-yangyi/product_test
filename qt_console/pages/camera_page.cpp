#include "pages/camera_page.h"

#include "api_client.h"
#include "ui/theme.h"
#include "ui/image_decode.h"
#include "ui/widgets.h"
#include "video/bmcv_video_source.h"

#include <QApplication>
#include <QComboBox>
#include <QDateTime>
#include <QDebug>
#include <QDialog>
#include <QDialogButtonBox>
#include <QElapsedTimer>
#include <QFile>
#include <QGuiApplication>
#include <QHBoxLayout>
#include <QImage>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QJsonParseError>
#include <QJsonValue>
#include <QHash>
#include <QLabel>
#include <QLineEdit>
#include <QRegularExpression>
#include <QMouseEvent>
#include <QNetworkAccessManager>
#include <QNetworkReply>
#include <QNetworkRequest>
#include <QPainter>
#include <QPointer>
#include <QPushButton>
#include <QResizeEvent>
#include <QScreen>
#include <QScrollArea>
#include <QShortcut>
#include <QSlider>
#include <QTimer>
#include <QUrl>
#include <QVBoxLayout>

#include <algorithm>
#include <cmath>
#include <functional>

namespace {

// Brightness/contrast are display-only (the backend camera API has no such
// endpoint).  Apply them through a 256-entry LUT on a private ARGB32 copy so
// the original frame can be re-toned cheaply when a slider moves.
QImage applyTone(const QImage &source, qreal brightness, qreal contrast) {
  if (qFuzzyCompare(brightness, 1.0) && qFuzzyCompare(contrast, 1.0))
    return source;
  QImage image = source.convertToFormat(QImage::Format_RGB32);
  if (image.isNull()) return source;
  image.detach();

  uchar lut[256];
  for (int i = 0; i < 256; ++i) {
    // CSS filter order: brightness() then contrast().
    qreal value = i * brightness;
    value = (value - 128.0) * contrast + 128.0;
    lut[i] = static_cast<uchar>(qBound(0, qRound(value), 255));
  }

  for (int y = 0; y < image.height(); ++y) {
    QRgb *line = reinterpret_cast<QRgb *>(image.scanLine(y));
    for (int x = 0; x < image.width(); ++x) {
      const QRgb pixel = line[x];
      line[x] = qRgb(lut[qRed(pixel)], lut[qGreen(pixel)], lut[qBlue(pixel)]);
    }
  }
  return image;
}

bool startsWithJpeg(const QByteArray &data) {
  return data.size() >= 2 && static_cast<uchar>(data.at(0)) == 0xff &&
         static_cast<uchar>(data.at(1)) == 0xd8;
}

int findJpegStart(const QByteArray &data) {
  for (int i = 0; i + 2 < data.size(); ++i) {
    if (static_cast<uchar>(data.at(i)) == 0xff &&
        static_cast<uchar>(data.at(i + 1)) == 0xd8 &&
        static_cast<uchar>(data.at(i + 2)) == 0xff) {
      return i;
    }
  }
  return -1;
}

QByteArray extractJpeg(const QByteArray &body) {
  if (startsWithJpeg(body)) return body;
  const int start = findJpegStart(body);
  if (start >= 0) return body.mid(start);
  return QByteArray();
}

// The relay normally forwards image/jpeg, but some board releases or proxies
// wrap a base64 JPEG in JSON.  Accept both forms.
QImage decodeImagePayload(const QByteArray &body) {
  const QByteArray jpeg = extractJpeg(body);
  if (!jpeg.isEmpty()) {
    const QImage image = decodeImageBytes(jpeg);
    if (!image.isNull()) return image;
  }

  QJsonParseError parseError{};
  const QJsonDocument doc = QJsonDocument::fromJson(body, &parseError);
  if (parseError.error == QJsonParseError::NoError) {
    QJsonObject object;
    if (doc.isObject()) {
      object = doc.object();
    } else if (doc.isArray() && !doc.array().isEmpty()) {
      object = doc.array().first().toObject();
    }
    const char *keys[] = {"image", "data", "jpeg", "base64", "snapshot"};
    for (const char *key : keys) {
      const QJsonValue value = object.value(QLatin1String(key));
      if (!value.isString()) continue;
      QString text = value.toString();
      if (text.startsWith(QStringLiteral("data:"), Qt::CaseInsensitive)) {
        const int comma = text.indexOf(QLatin1Char(','));
        if (comma >= 0) text = text.mid(comma + 1);
      }
      const QByteArray decoded = QByteArray::fromBase64(text.toLatin1());
      const QByteArray nested = extractJpeg(decoded);
      if (!nested.isEmpty()) {
        const QImage image = decodeImageBytes(nested);
        if (!image.isNull()) return image;
      }
    }
  }

  // A few servers return the raw base64 text without a JSON envelope.
  const QByteArray decoded = QByteArray::fromBase64(body.trimmed());
  const QByteArray nested = extractJpeg(decoded);
  if (!nested.isEmpty()) {
    const QImage image = decodeImageBytes(nested);
    if (!image.isNull()) return image;
  }
  return QImage();
}

int findPartHeaderEnd(const QByteArray &buffer, int from, int *separator) {
  const int crlf = buffer.indexOf("\r\n\r\n", from);
  const int lf = buffer.indexOf("\n\n", from);
  if (crlf < 0 && lf < 0) return -1;
  if (crlf >= 0 && (lf < 0 || crlf <= lf)) {
    *separator = 4;
    return crlf;
  }
  *separator = 2;
  return lf;
}

QString resolutionText(const QString &value) {
  if (value.compare(QStringLiteral("4k"), Qt::CaseInsensitive) == 0)
    return QStringLiteral("4K");
  return value;
}

}  // namespace

// ---------------------------------------------------------------------------
// VideoWidget: QPainter double-buffered frame view.
//
// A QLabel::setPixmap() forces a full label relayout on every frame and can
// visibly flash on EGLFS.  This widget keeps a QPixmap and draws it in
// paintEvent(); Qt double-buffers the backing store, and WA_OpaquePaintEvent
// stops the background from being erased before each repaint.
// ---------------------------------------------------------------------------
class QResizeEvent;

// 渲染负载统计：每秒真实重绘次数与像素量。排查 llvmpipe 软渲染瓶颈时，
// setFrame 次数（previewFps）不等于重绘次数 —— Qt 会合并同一轮事件里的 update()。
static int g_paintEvents = 0;
static qint64 g_paintPixels = 0;

// 卡片重绘上限，单位 ms；0 = 不限。用环境变量便于现场 A/B，不用重编。
static qint64 cardPaintIntervalMs() {
  static qint64 cached = -1;
  if (cached < 0) {
    const QByteArray raw = qgetenv("PT_CARD_PAINT_MS").trimmed();
    bool ok = false;
    const int value = raw.isEmpty() ? 100 : raw.toInt(&ok);
    cached = (raw.isEmpty() || !ok || value < 0) ? 100 : value;
  }
  return cached;
}

class VideoWidget : public QWidget {
 public:
  explicit VideoWidget(QWidget *parent = nullptr);
  ~VideoWidget() override = default;

  void setSource(const QImage &image);
  void clearSource();
  void setPlaceholder(const QString &text, bool error = false);
  void setAdjustments(qreal brightness, qreal contrast);
  // 正面才画：框出中心 25% 区域，操作员把二维码对进框内即可。
  // 实测同一块 85px 的码在画面中心锐度 4772（可解），画面边缘只有 2613~3509（解不出）。
  void setQrGuide(bool on) { m_qrGuide = on; update(); }
  bool hasFrame() const { return !m_source.isNull(); }

  std::function<void()> onClicked;

  QSize sizeHint() const override { return QSize(640, 360); }
  int heightForWidth(int width) const override {
    return qMax(1, width * 9 / 16);
  }
  bool hasHeightForWidth() const override { return true; }

 protected:
  void paintEvent(QPaintEvent *event) override;
  void mouseReleaseEvent(QMouseEvent *event) override;
  void resizeEvent(QResizeEvent *event) override;

 private:
  void rebuild();

  bool m_qrGuide = false;
  QImage m_source;
  QImage m_display;
  QString m_placeholder = QStringLiteral("等待画面…");
  bool m_error = false;
  qreal m_brightness = 1.0;
  qreal m_contrast = 1.0;
};

VideoWidget::VideoWidget(QWidget *parent) : QWidget(parent) {
  setAttribute(Qt::WA_OpaquePaintEvent);
  setAttribute(Qt::WA_NoSystemBackground);
  setAutoFillBackground(false);
  setCursor(Qt::PointingHandCursor);
  setMinimumSize(240, 135);
  QSizePolicy policy(QSizePolicy::Expanding, QSizePolicy::Preferred);
  policy.setHeightForWidth(true);
  setSizePolicy(policy);
}

void VideoWidget::setSource(const QImage &image) {
  if (image.isNull()) return;
  m_source = image;
  m_placeholder.clear();
  m_error = false;
  rebuild();
}

void VideoWidget::clearSource() {
  m_source = QImage();
  m_display = QImage();
  update();
}

void VideoWidget::setPlaceholder(const QString &text, bool error) {
  m_placeholder = text;
  m_error = error;
  if (m_display.isNull()) update();
}

void VideoWidget::setAdjustments(qreal brightness, qreal contrast) {
  if (qFuzzyCompare(m_brightness, brightness) &&
      qFuzzyCompare(m_contrast, contrast)) {
    return;
  }
  m_brightness = brightness;
  m_contrast = contrast;
  rebuild();
}

void VideoWidget::rebuild() {
  if (m_source.isNull()) {
    m_display = QImage();
    update();
    return;
  }

  // Scale once to the widget's on-screen size, then apply the tone LUT.  At
  // 25 fps a smooth scale plus a QPixmap conversion per frame saturates the
  // SE9 software rasterizer, so use the fast scaler and keep the result as a
  // QImage; paintEvent can then blit it without another scale.
  QImage display = m_source;
  const QSize available = size();
  if (available.width() > 0 && available.height() > 0) {
    const QSize target =
        m_source.size().scaled(available, Qt::KeepAspectRatio);
    if (target.isValid() && target != m_source.size()) {
      display = m_source.scaled(target, Qt::KeepAspectRatio,
                                Qt::FastTransformation);
    }
  }
  m_display = applyTone(display, m_brightness, m_contrast);
  update();
}

void VideoWidget::paintEvent(QPaintEvent *) {
  ++g_paintEvents;
  g_paintPixels += qint64(width()) * height();
  QPainter painter(this);
  painter.fillRect(rect(), Qt::black);
  painter.setRenderHint(QPainter::SmoothPixmapTransform, false);

  if (!m_display.isNull()) {
    const QSize target =
        m_display.size().scaled(size(), Qt::KeepAspectRatio);
    const QRect destination(QPoint((width() - target.width()) / 2,
                                   (height() - target.height()) / 2),
                            target);
    // The toned frame is opaque; Source avoids a per-pixel alpha blend in the
    // software rasterizer.
    painter.setCompositionMode(QPainter::CompositionMode_Source);
    painter.drawImage(destination, m_display);

    if (m_qrGuide) {
      // 中心 25%：与识别流程优先扫描的区域一致
      const int gw = destination.width() / 4;
      const int gh = destination.height() / 4;
      const QRect guide(destination.x() + (destination.width() - gw) / 2,
                        destination.y() + (destination.height() - gh) / 2,
                        gw, gh);
      painter.setCompositionMode(QPainter::CompositionMode_SourceOver);
      // 先描一圈暗线，浅色背景上红框才看得清
      painter.setPen(QPen(QColor(0, 0, 0, 150), 4));
      painter.drawRect(guide);
      painter.setPen(QPen(QColor(255, 77, 79), 2));
      painter.drawRect(guide);
    }
    return;
  }

  painter.setPen(QColor(QString::fromLatin1(
      m_error ? Theme::Danger : Theme::TextSecondary)));
  painter.drawText(
      rect().adjusted(12, 12, -12, -12),
      Qt::AlignCenter | Qt::TextWordWrap,
      m_placeholder.isEmpty() ? QStringLiteral("等待画面…") : m_placeholder);
}

void VideoWidget::mouseReleaseEvent(QMouseEvent *event) {
  if (event->button() == Qt::LeftButton && onClicked) onClicked();
  QWidget::mouseReleaseEvent(event);
}

void VideoWidget::resizeEvent(QResizeEvent *event) {
  QWidget::resizeEvent(event);
  // Re-tones and pre-scales the cached frame for the new widget size.  The
  // next incoming frame would do this anyway; this avoids showing a blurry
  // upscaled pixmap while no new frame arrives (e.g. paused/offline).
  if (!m_source.isNull()) rebuild();
}

// ---------------------------------------------------------------------------
// CameraPage::Impl
// ---------------------------------------------------------------------------
struct CameraPage::Impl {
  enum CamIndex { Front = 0, Back = 1, Screen = 2, CamCount = 3 };

  struct CamRuntime {
    QString name;  // "front" / "back"
    VideoWidget *view = nullptr;
    StatusTag *tag = nullptr;
    QLabel *mode = nullptr;
    QNetworkReply *stream = nullptr;
    QByteArray buffer;
    QByteArray boundary;
    QTimer *snapshotTimer = nullptr;
    QNetworkReply *snapshotReply = nullptr;
    bool useSnapshot = false;
    bool liveRtsp = false;      // true = Qt 直连 RTSP（正面），不轮询快照
    bool streamOk = false;
    bool sourceOk = false;
    int snapshotFailures = 0;
    int decodeFailures = 0;
    qint64 lastDecodeMs = -1000;
  };

  Impl(CameraPage *owner, ApiClient *api);
  ~Impl() = default;

  void buildUi();
  void buildTimers();

  void activate();
  void deactivate();
  void beginSession();
  void startActivityTimers();
  void stopActivityTimers();
  void handleStatusUnavailable(const QString &error);
  void reconnect();

  VideoWidget *viewFor(int index) const;
  void applyAdjustments();
  void setFrame(int index, const QImage &image);
  void deliverJpeg(int index, const QByteArray &jpeg);
  void updateCamTag(int index);
  void updateCamMode(int index);
  // 右上角状态：汇总正面/背面/屏幕三路相机的在线情况（不再是"板子在线"）。
  void updateBoardTag();

  void startStream(int index);
  void stopStream(int index);
  void onStreamReady(int index, QNetworkReply *reply);
  void ensureBoundary(int index, QNetworkReply *reply);
  void parseMultipart(int index);
  void fallbackToSnapshot(int index, const QString &reason);
  void requestSnapshot(int index);
  void onSnapshotFinished(int index, QNetworkReply *reply);

  void pollStatus();
  void onStatus(const QJsonDocument &doc, bool ok, const QString &error);
  void pollCapture();
  void onLatestCapture(const QJsonDocument &doc, bool ok,
                       const QString &error);
  void showSnToast(const QString &sn);
  void fetchCaptureImage();
  void onCaptureImage(QNetworkReply *reply);

  void fetchScreenConfig();
  void startScreenLive();
  bool startCardLive(int index);
  void stopCardLive(int index);
  void stopScreenLive();
  void requestScreenSnapshot();
  void onScreenSnapshot(QNetworkReply *reply);
  void requestScreenCheck();
  void applyScreenResult(const QJsonObject &object);

  void onResolutionChanged(const QString &resolution);
  void updateStats();
  int systemCpuPercent();

  void openFullscreen(int index, const QString &title);
  void closeFullscreens();
  void showHelp();
  void openDeviceIpDialog();

  void requestDrmPreview();
  void startDrmPreview(const QString &rtspUrl);
  void stopDrmPreview();

  void abortReply(QNetworkReply *&reply);
  void releaseReply(QNetworkReply *reply, bool abortIfRunning);

  CameraPage *owner = nullptr;
  ApiClient *api = nullptr;
  QNetworkAccessManager *nam = nullptr;
  QElapsedTimer clock;
  int session = 0;
  bool active = false;
  bool offline = false;
  // True when /camera/status keeps failing.  Only the two board cameras are
  // affected: the screen camera is a direct RTSP stream and must keep running.
  bool statusUnavailable = false;
  int pollFails = 0;
  // 屏幕相机是否在出图（快照或 RTSP 实时流），用于右上角三路状态汇总。
  bool screenOk = false;

  QString resolution = QStringLiteral("720p");
  QString screenRtsp;

  CamRuntime cams[2];

  QSlider *brightnessSlider = nullptr;
  QSlider *contrastSlider = nullptr;
  QLabel *brightnessValue = nullptr;
  QLabel *contrastValue = nullptr;
  QComboBox *resolutionCombo = nullptr;
  QLabel *statsLabel = nullptr;

  StatusTag *boardTag = nullptr;
  QPushButton *reconnectButton = nullptr;
  QPushButton *helpButton = nullptr;
  QPushButton *deviceIpButton = nullptr;

  VideoWidget *screenView = nullptr;
  StatusTag *screenTag = nullptr;
  QLabel *screenMeta = nullptr;
  QPushButton *drmButton = nullptr;

  QLabel *captureThumb = nullptr;
  QLabel *captureSn = nullptr;
  QLabel *captureMeta = nullptr;
  QLabel *captureNote = nullptr;
  QString captureKey;
  bool captureInit = false;          // 首次轮询只回显不弹窗
  QPointer<QDialog> snToast;         // 识别成功浮层提示（无交互）

  QTimer *statusTimer = nullptr;
  QTimer *captureTimer = nullptr;
  QTimer *screenSnapshotTimer = nullptr;
  QTimer *screenCheckTimer = nullptr;
  QTimer *uiTimer = nullptr;

  bool statusInFlight = false;
  bool captureInFlight = false;
  bool screenCheckInFlight = false;
  QNetworkReply *captureImageReply = nullptr;
  QNetworkReply *screenSnapshotReply = nullptr;

  QImage lastFrames[CamCount];
  QPointer<VideoWidget> fullViews[CamCount];
  QPointer<QDialog> fullDialogs[CamCount];

  qreal brightness = 0.90;
  qreal contrast = 1.05;

  int frameCounter = 0;
  int fpsCap = 0;
  double previewFps = 0.0;
  int cpuPercent = -1;
  qint64 previousCpuTotal = 0;
  qint64 previousCpuIdle = 0;

  std::unique_ptr<BmcvVideoSource> drmSource;
  QShortcut *drmEscape = nullptr;
  QTimer *drmStopTimer = nullptr;

  // Embedded live preview for the screen camera (hardware H.264 decode).
  std::unique_ptr<BmcvVideoSource> screenLive;
  // 正面相机直连：原来要经过 supervisor 编码 -> mediamtx -> relay 解码+MJPEG
  // -> HTTP -> 后端代理 共 4 跳，延迟 0.5~1s。这里直连 mediamtx 的 RTSP，
  // 与屏幕相机同一套 BmcvVideoSource，只省到 2 跳。
  // Front/Back 的自建 RTSP 源（下标同 CamIndex）。屏幕另有 screenLive。
  // 预览卡片刷新上限：源是 25fps，但三路同时用 llvmpipe 软渲染很吃 CPU。
  // 实测（`.68`，8 核）不限速时 70 帧/秒灌进去，Qt 会把同一轮事件里的 update()
  // 合并，真正只画 6~9 次/秒 -> 每张卡片实际约 3fps，看着卡；按 100ms 节流后
  // 每张卡片约 8fps，体感明显更顺。间隔可用 PT_CARD_PAINT_MS 调整（0=不限）。
  qint64 cardLastPaint[3] = {0, 0, 0};

  std::unique_ptr<BmcvVideoSource> cardLive[3];
  QString cardRtsp[3];
  bool cardRtspLoaded[3] = {false, false, false};
  QTimer *screenLiveWatch = nullptr;
  QTimer *screenLiveRetry = nullptr;
  int liveStatTicks = 0;
};

CameraPage::Impl::Impl(CameraPage *page, ApiClient *client)
    : owner(page), api(client), nam(new QNetworkAccessManager(page)) {
  clock.start();
  cams[Front].name = QStringLiteral("front");
  cams[Back].name = QStringLiteral("back");
  buildUi();
  buildTimers();
}

void CameraPage::Impl::buildUi() {
  auto *root = new QVBoxLayout(owner);
  root->setContentsMargins(Theme::ContentPadding, Theme::ContentPadding,
                           Theme::ContentPadding, Theme::ContentPadding);
  root->setSpacing(16);

  auto *header = new PageHeader(QStringLiteral("调机预览"), owner);
  boardTag = new StatusTag(StatusTag::Info, QStringLiteral("相机连接中…"), header);
  reconnectButton = new QPushButton(QStringLiteral("重连相机"), header);
  reconnectButton->setObjectName(QStringLiteral("warning"));
  helpButton = new QPushButton(QStringLiteral("调节帮助"), header);
  helpButton->setObjectName(QStringLiteral("success"));
  deviceIpButton = new QPushButton(QStringLiteral("相机 IP"), header);
  deviceIpButton->setToolTip(
      QStringLiteral("设置正面/背面/屏幕三台相机的 IP（三路必须不同）"));
  header->addAction(boardTag);
  header->addAction(reconnectButton);
  header->addAction(deviceIpButton);
  header->addAction(helpButton);
  root->addWidget(header);

  auto *scroll = new QScrollArea(owner);
  scroll->setWidgetResizable(true);
  scroll->setFrameShape(QFrame::NoFrame);
  scroll->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
  root->addWidget(scroll, 1);

  auto *content = new QWidget(scroll);
  auto *contentLayout = new QVBoxLayout(content);
  contentLayout->setContentsMargins(0, 0, 0, 0);
  contentLayout->setSpacing(14);
  scroll->setWidget(content);

  // --- toolbar: display tone + resolution + live stats -------------------
  auto *toolbar = new QWidget(content);
  auto *toolbarLayout = new QHBoxLayout(toolbar);
  toolbarLayout->setContentsMargins(0, 0, 0, 0);
  toolbarLayout->setSpacing(8);

  toolbarLayout->addWidget(mutedLabel(QStringLiteral("亮度"), toolbar));
  brightnessSlider = new QSlider(Qt::Horizontal, toolbar);
  brightnessSlider->setRange(50, 150);
  brightnessSlider->setValue(90);
  brightnessSlider->setFixedWidth(110);
  brightnessSlider->setToolTip(QStringLiteral("仅调节本页显示，不改相机参数"));
  toolbarLayout->addWidget(brightnessSlider);
  brightnessValue = new QLabel(QStringLiteral("0.90"), toolbar);
  brightnessValue->setObjectName(QStringLiteral("subtle"));
  brightnessValue->setMinimumWidth(34);
  toolbarLayout->addWidget(brightnessValue);

  toolbarLayout->addWidget(mutedLabel(QStringLiteral("对比度"), toolbar));
  contrastSlider = new QSlider(Qt::Horizontal, toolbar);
  contrastSlider->setRange(50, 150);
  contrastSlider->setValue(105);
  contrastSlider->setFixedWidth(110);
  contrastSlider->setToolTip(QStringLiteral("仅调节本页显示，不改相机参数"));
  toolbarLayout->addWidget(contrastSlider);
  contrastValue = new QLabel(QStringLiteral("1.05"), toolbar);
  contrastValue->setObjectName(QStringLiteral("subtle"));
  contrastValue->setMinimumWidth(34);
  toolbarLayout->addWidget(contrastValue);

  toolbarLayout->addSpacing(10);
  toolbarLayout->addWidget(mutedLabel(QStringLiteral("档位"), toolbar));
  resolutionCombo = new QComboBox(toolbar);
  resolutionCombo->addItem(QStringLiteral("4K 全幅"), QStringLiteral("4k"));
  resolutionCombo->addItem(QStringLiteral("1080p"), QStringLiteral("1080p"));
  resolutionCombo->addItem(QStringLiteral("720p"), QStringLiteral("720p"));
  resolutionCombo->addItem(QStringLiteral("360p"), QStringLiteral("360p"));
  resolutionCombo->setCurrentIndex(2);  // 720p: lower CPU than 4K/1080p
  resolutionCombo->setFixedWidth(120);
  toolbarLayout->addWidget(resolutionCombo);
  toolbarLayout->addStretch(1);

  statsLabel = new QLabel(QStringLiteral("预览 -- fps"), toolbar);
  statsLabel->setObjectName(QStringLiteral("subtle"));
  statsLabel->setToolTip(
      QStringLiteral("CPU 为整机占用（/proc/stat）。若持续偏高，可切到 "
                     "360p/720p，或离开本页停止取流。"));
  toolbarLayout->addWidget(statsLabel);

  contentLayout->addWidget(toolbar);

  // --- front/back boards ------------------------------------------------
  auto *boards = new QWidget(content);
  auto *boardsLayout = new QHBoxLayout(boards);
  boardsLayout->setContentsMargins(0, 0, 0, 0);
  boardsLayout->setSpacing(14);

  for (int index = Front; index <= Back; ++index) {
    CamRuntime &cam = cams[index];
    auto *card = new Card(QString(), boards);
    auto *titleRow = new QWidget(card);
    auto *titleLayout = new QHBoxLayout(titleRow);
    titleLayout->setContentsMargins(0, 0, 0, 0);
    titleLayout->setSpacing(8);

    auto *title = new QLabel(index == Front ? QStringLiteral("正面")
                                            : QStringLiteral("背面"),
                             titleRow);
    title->setObjectName(QStringLiteral("cardTitle"));
    cam.tag = new StatusTag(StatusTag::Info, QStringLiteral("未就绪"),
                            titleRow);
    auto *hint = new QLabel(QStringLiteral("点击画面全屏"), titleRow);
    hint->setObjectName(QStringLiteral("subtle"));
    titleLayout->addWidget(title);
    titleLayout->addWidget(cam.tag);
    if (index == Front) {
      // 与画面里的红框配套：告诉操作员该把二维码放哪儿
      auto *qrTip = new QLabel(QStringLiteral("请将二维码放在红色框中的区域"), card);
      qrTip->setStyleSheet(QStringLiteral("color:#ff4d4f;"));
      titleLayout->addWidget(qrTip);
    }
    titleLayout->addStretch(1);
    titleLayout->addWidget(hint);
    card->addWidget(titleRow);

    cam.view = new VideoWidget(card);
    cam.view->setQrGuide(index == Front);   // 只有正面识别二维码，背面不画
    cam.view->onClicked = [this, index]() {
      openFullscreen(index, index == Front ? QStringLiteral("正面")
                                           : QStringLiteral("背面"));
    };
    card->body()->addWidget(cam.view, 1);

    cam.mode = new QLabel(QStringLiteral("720p · 连接中…"), card);
    cam.mode->setObjectName(QStringLiteral("subtle"));
    card->addWidget(cam.mode);

    boardsLayout->addWidget(card, 1);
  }
  contentLayout->addWidget(boards);

  // --- screen (HDMI) board: same half-width grid cell as the Vue page ----
  auto *screenRow = new QWidget(content);
  auto *screenLayout = new QHBoxLayout(screenRow);
  screenLayout->setContentsMargins(0, 0, 0, 0);
  screenLayout->setSpacing(14);

  auto *screenCard = new Card(QString(), screenRow);
  auto *screenTitleRow = new QWidget(screenCard);
  auto *screenTitleLayout = new QHBoxLayout(screenTitleRow);
  screenTitleLayout->setContentsMargins(0, 0, 0, 0);
  screenTitleLayout->setSpacing(8);
  auto *screenTitle = new QLabel(QStringLiteral("屏幕（HDMI）"), screenTitleRow);
  screenTitle->setObjectName(QStringLiteral("cardTitle"));
  screenTag = new StatusTag(StatusTag::Info, QStringLiteral("等待画面"),
                            screenTitleRow);
  drmButton = new QPushButton(QStringLiteral("DRM 全屏"), screenTitleRow);
  drmButton->setObjectName(QStringLiteral("linkButton"));
  if (!BmcvVideoSource::available()) {
    drmButton->setEnabled(false);
    drmButton->setToolTip(QStringLiteral("当前构建未启用 BMCV"));
  } else {
    drmButton->setToolTip(
        QStringLiteral("用 BMCV/DRM overlay 播放屏幕相机 RTSP；按 Esc 停止"));
  }
  auto *screenHint = new QLabel(QStringLiteral("点击画面全屏"), screenTitleRow);
  screenHint->setObjectName(QStringLiteral("subtle"));
  screenTitleLayout->addWidget(screenTitle);
  screenTitleLayout->addWidget(screenTag);
  screenTitleLayout->addStretch(1);
  screenTitleLayout->addWidget(drmButton);
  screenTitleLayout->addWidget(screenHint);
  screenCard->addWidget(screenTitleRow);

  screenView = new VideoWidget(screenCard);
  screenView->setPlaceholder(QStringLiteral("等待屏幕画面…"));
  screenView->onClicked = [this]() {
    openFullscreen(Screen, QStringLiteral("屏幕（HDMI）"));
  };
  screenCard->body()->addWidget(screenView, 1);

  screenMeta = new QLabel(QStringLiteral("等待画面 · 每 4s 抓帧"), screenCard);
  screenMeta->setObjectName(QStringLiteral("subtle"));
  screenMeta->setWordWrap(true);
  screenCard->addWidget(screenMeta);

  screenLayout->addWidget(screenCard, 1);
  screenLayout->addStretch(1);
  contentLayout->addWidget(screenRow);

  // --- latest capture ---------------------------------------------------
  auto *captureCard = new Card(QString(), content);
  auto *captureRow = new QWidget(captureCard);
  auto *captureLayout = new QHBoxLayout(captureRow);
  captureLayout->setContentsMargins(0, 0, 0, 0);
  captureLayout->setSpacing(14);

  auto *captureLabel = new QLabel(QStringLiteral("最近抓拍"), captureRow);
  captureLabel->setObjectName(QStringLiteral("cardTitle"));
  captureLayout->addWidget(captureLabel);

  captureThumb = new QLabel(QStringLiteral("暂无"), captureRow);
  captureThumb->setFixedSize(142, 80);
  captureThumb->setAlignment(Qt::AlignCenter);
  captureThumb->setStyleSheet(
      QStringLiteral("background:#000000; border:1px solid %1; "
                     "border-radius:4px; color:%2; font-size:12px;")
          .arg(QString::fromLatin1(Theme::Border),
               QString::fromLatin1(Theme::Info)));
  captureLayout->addWidget(captureThumb);

  auto *captureText = new QWidget(captureRow);
  auto *captureTextLayout = new QVBoxLayout(captureText);
  captureTextLayout->setContentsMargins(0, 0, 0, 0);
  captureTextLayout->setSpacing(2);
  captureSn = new QLabel(QStringLiteral("暂无抓拍"), captureText);
  captureSn->setTextInteractionFlags(Qt::TextSelectableByMouse);
  captureSn->setStyleSheet(
      QStringLiteral("color:#ffffff; font-size:15px; font-weight:bold; "
                     "font-family: monospace; letter-spacing:0.3px;"));
  captureMeta = new QLabel(QString(), captureText);
  captureMeta->setObjectName(QStringLiteral("subtle"));
  captureNote = new QLabel(
      QStringLiteral("镜头调好后识别到 SN 会自动出现在这里"), captureText);
  captureNote->setObjectName(QStringLiteral("subtle"));
  captureNote->setWordWrap(true);
  captureTextLayout->addWidget(captureSn);
  captureTextLayout->addWidget(captureMeta);
  captureTextLayout->addWidget(captureNote);
  captureLayout->addWidget(captureText);

  captureLayout->addStretch(1);
  auto *captureHint = new QLabel(QStringLiteral("每 2s 自动刷新 · 只读"),
                                 captureRow);
  captureHint->setObjectName(QStringLiteral("subtle"));
  captureLayout->addWidget(captureHint);
  captureCard->addWidget(captureRow);
  contentLayout->addWidget(captureCard);

  contentLayout->addStretch(1);

  connect(brightnessSlider, &QSlider::valueChanged, owner, [this](int value) {
    brightnessValue->setText(QString::number(value / 100.0, 'f', 2));
    applyAdjustments();
  });
  connect(contrastSlider, &QSlider::valueChanged, owner, [this](int value) {
    contrastValue->setText(QString::number(value / 100.0, 'f', 2));
    applyAdjustments();
  });
  connect(resolutionCombo, QOverload<int>::of(&QComboBox::currentIndexChanged),
          owner,
          [this](int index) {
            const QString value = resolutionCombo->itemData(index).toString();
            onResolutionChanged(value);
          });
  connect(reconnectButton, &QPushButton::clicked, owner,
          [this]() { reconnect(); });
  connect(helpButton, &QPushButton::clicked, owner, [this]() { showHelp(); });
  connect(deviceIpButton, &QPushButton::clicked, owner,
          [this]() { openDeviceIpDialog(); });
  connect(drmButton, &QPushButton::clicked, owner,
          [this]() { requestDrmPreview(); });

  // The sliders start at 0.90/1.05 (same as CameraPreviewView.vue); apply
  // those values to the widgets now instead of waiting for the first move.
  applyAdjustments();
}

void CameraPage::Impl::buildTimers() {
  statusTimer = new QTimer(owner);
  statusTimer->setInterval(2000);
  connect(statusTimer, &QTimer::timeout, owner, [this]() { pollStatus(); });

  captureTimer = new QTimer(owner);
  captureTimer->setInterval(2000);
  connect(captureTimer, &QTimer::timeout, owner, [this]() { pollCapture(); });

  screenSnapshotTimer = new QTimer(owner);
  screenSnapshotTimer->setInterval(4000);
  connect(screenSnapshotTimer, &QTimer::timeout, owner,
          [this]() { requestScreenSnapshot(); });

  screenCheckTimer = new QTimer(owner);
  screenCheckTimer->setInterval(12000);
  connect(screenCheckTimer, &QTimer::timeout, owner,
          [this]() { requestScreenCheck(); });

  uiTimer = new QTimer(owner);
  uiTimer->setInterval(1000);
  connect(uiTimer, &QTimer::timeout, owner, [this]() { updateStats(); });


  for (int index = Front; index <= Back; ++index) {
    CamRuntime &cam = cams[index];
    cam.snapshotTimer = new QTimer(owner);
    cam.snapshotTimer->setInterval(125);
    connect(cam.snapshotTimer, &QTimer::timeout, owner,
            [this, index]() { requestSnapshot(index); });
  }

  drmStopTimer = new QTimer(owner);
  drmStopTimer->setSingleShot(true);
  drmStopTimer->setInterval(60000);
  connect(drmStopTimer, &QTimer::timeout, owner,
          [this]() { stopDrmPreview(); });

  screenLiveWatch = new QTimer(owner);
  screenLiveWatch->setInterval(2000);
  connect(screenLiveWatch, &QTimer::timeout, owner, [this]() {
    if (!active || !screenLive || screenLive->isRunning()) return;
    const QString error = screenLive->lastError();
    qWarning() << "CameraPage: screen RTSP live ended:" << error;
    stopScreenLive();
    screenTag->setTextAndKind(QStringLiteral("快照预览"), StatusTag::Info);
    screenMeta->setText(
        QStringLiteral("实时流中断，回退快照%1")
            .arg(error.isEmpty() ? QString()
                                 : QStringLiteral("：%1").arg(error.left(120))));
    screenSnapshotTimer->start();
    requestScreenSnapshot();
    if (active && !offline) screenLiveRetry->start();
  });

  screenLiveRetry = new QTimer(owner);
  screenLiveRetry->setInterval(30000);
  connect(screenLiveRetry, &QTimer::timeout, owner, [this]() {
    if (!active || offline) return;
    if (screenLive && screenLive->isRunning()) {
      screenLiveRetry->stop();
      return;
    }
    startScreenLive();
  });

  drmEscape = new QShortcut(QKeySequence(Qt::Key_Escape), owner);
  drmEscape->setContext(Qt::ApplicationShortcut);
  drmEscape->setEnabled(false);
  connect(drmEscape, &QShortcut::activated, owner,
          [this]() { stopDrmPreview(); });
}

void CameraPage::Impl::activate() {
  if (active) return;
  active = true;
  ++session;
  beginSession();

  // Diagnostic hook (off by default): PT_DRM_SOAK_MS starts the DRM overlay
  // preview with the screen-camera RTSP after the page settles and keeps it
  // running for the requested number of milliseconds.  Used for the 5-minute
  // flicker/soak check on SE9 without a keyboard.
  bool hasSoak = false;
  const int soakMs = qEnvironmentVariableIntValue("PT_DRM_SOAK_MS", &hasSoak);
  if (hasSoak && soakMs > 0) {
    const QString soakRtsp =
        qEnvironmentVariable("PT_DRM_SOAK_RTSP").trimmed();
    QTimer::singleShot(3000, owner, [this, soakMs, soakRtsp]() {
      if (!active) return;
      if (drmStopTimer) drmStopTimer->setInterval(soakMs);
      if (soakRtsp.isEmpty())
        requestDrmPreview();
      else
        startDrmPreview(soakRtsp);
    });
  }
}

void CameraPage::Impl::deactivate() {
  if (!active) return;
  active = false;
  ++session;
  stopActivityTimers();

  for (int index = Front; index <= Back; ++index) {
    CamRuntime &cam = cams[index];
    stopStream(index);
    cam.snapshotTimer->stop();
    abortReply(cam.snapshotReply);
    cam.useSnapshot = false;
    cam.streamOk = false;
    cam.sourceOk = false;
  }
  abortReply(captureImageReply);
  abortReply(screenSnapshotReply);
  statusInFlight = false;
  captureInFlight = false;
  screenCheckInFlight = false;

  closeFullscreens();
  if (snToast) snToast->close();
  stopDrmPreview();
  stopScreenLive();
  if (screenLiveRetry) screenLiveRetry->stop();
  if (statsLabel) statsLabel->setText(QStringLiteral("预览已暂停"));
}

void CameraPage::Impl::beginSession() {
  offline = false;
  statusUnavailable = false;
  pollFails = 0;
  statusInFlight = false;
  captureInFlight = false;
  screenCheckInFlight = false;
  boardTag->setTextAndKind(QStringLiteral("相机连接中…"), StatusTag::Info);
  statsLabel->setText(QStringLiteral("正在连接相机…"));

  for (int index = Front; index <= Back; ++index) {
    CamRuntime &cam = cams[index];
    cam.sourceOk = false;
    cam.useSnapshot = false;
    cam.streamOk = false;
    updateCamTag(index);
    updateCamMode(index);
    startStream(index);
  }

  screenTag->setTextAndKind(QStringLiteral("等待画面"), StatusTag::Info);
  screenMeta->setText(QStringLiteral("正在连接屏幕相机…"));
  if (lastFrames[Screen].isNull())
    screenView->setPlaceholder(QStringLiteral("正在连接屏幕相机…"));
  captureThumb->setPixmap(QPixmap());
  captureThumb->setText(QStringLiteral("加载中…"));
  captureSn->setText(QStringLiteral("读取中…"));
  captureMeta->clear();
  captureNote->setText(QStringLiteral("正在读取板子上的最近抓拍…"));

  startActivityTimers();
  pollStatus();
  pollCapture();
  fetchScreenConfig();
  if (screenRtsp.isEmpty()) {
    screenRtsp = QString::fromLocal8Bit(qgetenv("PT_CAMERA_SCREEN_RTSP")).trimmed();
  }
  if (screenRtsp.isEmpty()) {
    screenRtsp = QStringLiteral("rtsp://192.168.150.10:554/stream1");
  }
  startScreenLive();
  requestScreenSnapshot();

  const int generation = session;
  QTimer::singleShot(5000, owner, [this, generation]() {
    if (generation != session) return;
    if (!active || offline) return;
    requestScreenCheck();
  });
}

void CameraPage::Impl::startActivityTimers() {
  statusTimer->start();
  captureTimer->start();
  screenSnapshotTimer->start();
  screenCheckTimer->start();
  uiTimer->start();
}

void CameraPage::Impl::stopActivityTimers() {
  statusTimer->stop();
  captureTimer->stop();
  screenSnapshotTimer->stop();
  screenCheckTimer->stop();
  uiTimer->stop();
}

void CameraPage::Impl::handleStatusUnavailable(const QString &error) {
  if (offline || statusUnavailable) return;
  statusUnavailable = true;

  // /camera/status only describes the two board cameras.  The screen camera
  // is a direct RTSP stream that does not depend on the preview service, so a
  // status outage must never stop it: keep the RTSP source, its watch/retry
  // timers and the stats timer running.  Older backends return 503 here when
  // the local preview service (8091) is missing; this keeps the operator's
  // main preview alive until the API recovers.
  for (int index = Front; index <= Back; ++index) {
    CamRuntime &cam = cams[index];
    stopStream(index);
    cam.snapshotTimer->stop();
    abortReply(cam.snapshotReply);
    cam.useSnapshot = false;
    cam.streamOk = false;
    cam.sourceOk = false;
    cam.tag->setTextAndKind(QStringLiteral("离线"), StatusTag::Danger);
    cam.mode->setText(QStringLiteral("预览服务不可达"));
    cam.view->clearSource();
    cam.view->setPlaceholder(
        QStringLiteral("预览服务不可达\n屏幕相机仍可预览"), true);
    lastFrames[index] = QImage();
  }

  abortReply(captureImageReply);
  captureInFlight = false;
  updateBoardTag();
  qWarning() << "CameraPage: status API unavailable, keeping screen RTSP live:"
             << error;
}

void CameraPage::Impl::reconnect() {
  if (!active) return;
  ++session;
  stopActivityTimers();
  for (int index = Front; index <= Back; ++index) {
    stopStream(index);
    cams[index].snapshotTimer->stop();
    abortReply(cams[index].snapshotReply);
  }
  abortReply(captureImageReply);
  abortReply(screenSnapshotReply);
  offline = false;
  pollFails = 0;
  beginSession();
}

VideoWidget *CameraPage::Impl::viewFor(int index) const {
  return index == Screen ? screenView : cams[index].view;
}

void CameraPage::Impl::applyAdjustments() {
  brightness = brightnessSlider->value() / 100.0;
  contrast = contrastSlider->value() / 100.0;
  for (int index = 0; index < CamCount; ++index) {
    if (VideoWidget *view = viewFor(index))
      view->setAdjustments(brightness, contrast);
    if (fullViews[index]) fullViews[index]->setAdjustments(brightness, contrast);
  }
}

void CameraPage::Impl::setFrame(int index, const QImage &image) {
  if (image.isNull()) return;
  lastFrames[index] = image;
  ++frameCounter;
  if (VideoWidget *view = viewFor(index)) view->setSource(image);
  if (fullViews[index]) fullViews[index]->setSource(image);
}

void CameraPage::Impl::deliverJpeg(int index, const QByteArray &jpeg) {
  CamRuntime &cam = cams[index];
  const qint64 now = clock.elapsed();
  // Network chunks can arrive faster than the operator preview needs; cap the
  // expensive JPEG decode at ~12 fps to keep CPU away from 100%.
  if (now - cam.lastDecodeMs < 80) return;
  cam.lastDecodeMs = now;

  const QImage image = decodeImageBytes(jpeg);
  if (image.isNull()) {
    if (++cam.decodeFailures == 10 && lastFrames[index].isNull()) {
      cam.view->setPlaceholder(
          QStringLiteral("无法解码 JPEG\n（检查 Qt 的 imageformats 插件）"),
          true);
    }
    return;
  }
  cam.decodeFailures = 0;
  setFrame(index, image);
  updateCamMode(index);
  updateCamTag(index);
}

void CameraPage::Impl::updateCamTag(int index) {
  CamRuntime &cam = cams[index];
  if (offline) {
    cam.tag->setTextAndKind(QStringLiteral("离线"), StatusTag::Danger);
    return;
  }
  if (statusUnavailable) {
    cam.tag->setTextAndKind(QStringLiteral("离线"), StatusTag::Danger);
    return;
  }
  if (cam.sourceOk) {
    cam.tag->setTextAndKind(index == Front ? QStringLiteral("识别中")
                                           : QStringLiteral("预览中"),
                            StatusTag::Success);
  } else if (cam.useSnapshot) {
    cam.tag->setTextAndKind(QStringLiteral("快照预览"), StatusTag::Info);
  } else if (cam.streamOk) {
    cam.tag->setTextAndKind(QStringLiteral("预览中"), StatusTag::Info);
  } else {
    cam.tag->setTextAndKind(QStringLiteral("未就绪"), StatusTag::Info);
  }
}

// 右上角状态标签：汇总三路相机的在线情况。原来显示"板子在线"，但合并部署后
// 后端与相机预览同机，单个预览服务短暂重启不代表整机离线，按相机粒度更准确。
void CameraPage::Impl::updateBoardTag() {
  QString text;
  StatusTag::Kind kind = StatusTag::Info;
  if (offline) {
    text = QStringLiteral("接口离线：正面 ? · 背面 ? · 屏幕 ?");
    kind = StatusTag::Danger;
  } else {
    const bool front = cams[Front].sourceOk;
    const bool back = cams[Back].sourceOk;
    const bool screen = screenOk;
    const int online = int(front) + int(back) + int(screen);
    text = QStringLiteral("正面%1 · 背面%2 · 屏幕%3")
               .arg(front ? QStringLiteral("在线") : QStringLiteral("离线"),
                    back ? QStringLiteral("在线") : QStringLiteral("离线"),
                    screen ? QStringLiteral("在线") : QStringLiteral("离线"));
    kind = online == 3 ? StatusTag::Success
                       : (online == 0 ? StatusTag::Danger : StatusTag::Info);
  }
  if (boardTag->text() == text) return;   // 避免每次轮询都触发重绘
  boardTag->setTextAndKind(text, kind);
}

void CameraPage::Impl::updateCamMode(int index) {
  CamRuntime &cam = cams[index];
  QString text;
  if (offline) {
    text = QStringLiteral("离线");
  } else if (statusUnavailable) {
    text = QStringLiteral("预览服务不可达");
  } else if (cam.liveRtsp) {
    text = QStringLiteral("直连 H.264 · 低延迟");
  } else if (cam.useSnapshot) {
    text = QStringLiteral("%1 · 快照回退").arg(resolutionText(resolution));
  } else if (cam.streamOk) {
    text = QStringLiteral("%1 · MJPEG").arg(resolutionText(resolution));
  } else {
    text = QStringLiteral("%1 · 连接中…").arg(resolutionText(resolution));
  }
  cam.mode->setText(text);
}

void CameraPage::Impl::startStream(int index) {
  if (!active || offline) return;
  CamRuntime &cam = cams[index];
  if (index <= Back && startCardLive(index)) return;   // 直连成功就不走 MJPEG/快照
  stopStream(index);
  cam.snapshotTimer->stop();
  cam.useSnapshot = false;
  cam.streamOk = false;
  updateCamMode(index);
  updateCamTag(index);
  if (lastFrames[index].isNull())
    cam.view->setPlaceholder(QStringLiteral("正在连接摄像头…"));

  const QString path =
      QStringLiteral("/camera/stream?cam=%1&res=%2&_t=%3")
          .arg(cam.name, resolution)
          .arg(QDateTime::currentMSecsSinceEpoch());
  QNetworkRequest request(api->resolve(path));
  request.setAttribute(QNetworkRequest::CacheLoadControlAttribute,
                       QNetworkRequest::AlwaysNetwork);
  request.setRawHeader("Cache-Control", "no-cache");
  request.setRawHeader("Pragma", "no-cache");
  request.setRawHeader("Accept", "multipart/x-mixed-replace");

  QNetworkReply *reply = nam->get(request);
  cam.stream = reply;

  const int generation = session;
  QTimer::singleShot(4000, owner, [this, generation, index, reply]() {
    if (generation != session) return;
    if (!active || offline) return;
    CamRuntime &current = cams[index];
    if (current.stream != reply) return;
    if (!current.streamOk)
      fallbackToSnapshot(index, QStringLiteral("MJPEG 首帧超时"));
  });

  connect(reply, &QNetworkReply::readyRead, owner,
          [this, index, reply]() { onStreamReady(index, reply); });
  connect(reply, &QNetworkReply::finished, owner, [this, index, reply]() {
    CamRuntime &current = cams[index];
    if (current.stream != reply) return;  // stopStream() already scheduled it
    current.stream = nullptr;
    reply->deleteLater();
    if (!active || offline) return;
    fallbackToSnapshot(index, current.streamOk
                                  ? QStringLiteral("MJPEG 流结束")
                                  : QStringLiteral("MJPEG 连接失败"));
  });
}

void CameraPage::Impl::releaseReply(QNetworkReply *reply, bool abortIfRunning) {
  if (!reply) return;
  if (reply->isFinished()) {
    reply->deleteLater();
    return;
  }
  // Only a clean, still-running MJPEG reply is aborted (it is a long-lived
  // connection that must be torn down).  Short snapshot/capture requests and
  // replies that already carry an error are allowed to finish: aborting them
  // after the network stack reported an error makes Qt log
  // "QNetworkReplyImplPrivate::error ... only be called once".
  if (abortIfRunning && reply->error() == QNetworkReply::NoError) {
    reply->abort();
    reply->deleteLater();
    return;
  }
  QObject::connect(reply, &QNetworkReply::finished, reply,
                   &QObject::deleteLater);
}

void CameraPage::Impl::stopStream(int index) {
  CamRuntime &cam = cams[index];
  stopCardLive(index);
  if (cam.stream) {
    QNetworkReply *reply = cam.stream;
    cam.stream = nullptr;
    releaseReply(reply, true);
  }
  cam.buffer.clear();
  cam.boundary.clear();
  cam.streamOk = false;
}

void CameraPage::Impl::ensureBoundary(int index, QNetworkReply *reply) {
  CamRuntime &cam = cams[index];
  if (!cam.boundary.isEmpty()) return;
  const QString contentType =
      reply->header(QNetworkRequest::ContentTypeHeader).toString();
  const int position =
      contentType.indexOf(QStringLiteral("boundary="), 0, Qt::CaseInsensitive);
  if (position < 0) return;
  QString boundary = contentType.mid(position + 9).trimmed();
  const int semicolon = boundary.indexOf(QLatin1Char(';'));
  if (semicolon >= 0) boundary = boundary.left(semicolon);
  if (boundary.startsWith(QLatin1Char('"'))) {
    boundary.remove(0, 1);
    if (boundary.endsWith(QLatin1Char('"')))
      boundary.chop(1);
  }
  if (boundary.startsWith(QStringLiteral("--"))) boundary.remove(0, 2);
  cam.boundary = boundary.toLatin1();
}

void CameraPage::Impl::onStreamReady(int index, QNetworkReply *reply) {
  CamRuntime &cam = cams[index];
  if (cam.stream != reply) {
    reply->readAll();
    return;
  }
  QByteArray chunk = reply->readAll();
  if (chunk.isEmpty()) return;
  cam.buffer.append(chunk);
  if (!active || offline) return;

  ensureBoundary(index, reply);
  if (cam.boundary.isEmpty()) {
    // Some middleboxes strip the boundary parameter; sniff it from the body.
    const int start = cam.buffer.startsWith("--")
                          ? 0
                          : (cam.buffer.startsWith("\r\n--") ? 2 : -1);
    if (start >= 0) {
      const int end = cam.buffer.indexOf("\r\n", start);
      if (end > start + 2)
        cam.boundary = cam.buffer.mid(start + 2, end - start - 2);
    }
  }

  if (cam.boundary.isEmpty()) {
    const QString contentType = reply->header(QNetworkRequest::ContentTypeHeader)
                                    .toString()
                                    .toLower();
    if (contentType.startsWith(QStringLiteral("image/"))) {
      const int end = cam.buffer.indexOf("\xff\xd9");
      if (end > 0) {
        const QByteArray jpeg = cam.buffer.left(end + 2);
        cam.buffer.clear();
        cam.streamOk = true;
        deliverJpeg(index, jpeg);
        fallbackToSnapshot(index, QStringLiteral("响应是单帧图片"));
      }
    } else if (contentType.contains(QStringLiteral("json"))) {
      const QImage image = decodeImagePayload(cam.buffer);
      if (!image.isNull()) {
        cam.streamOk = true;
        setFrame(index, image);
      }
      fallbackToSnapshot(index, QStringLiteral("响应是 JSON 图片"));
    } else if (cam.buffer.size() > 8 * 1024 * 1024) {
      cam.buffer.clear();
    }
    return;
  }

  parseMultipart(index);
}

void CameraPage::Impl::parseMultipart(int index) {
  CamRuntime &cam = cams[index];
  if (cam.boundary.isEmpty()) return;
  const QByteArray delimiter = "--" + cam.boundary;

  for (;;) {
    const int position = cam.buffer.indexOf(delimiter);
    if (position < 0) return;
    if (position > 0) cam.buffer.remove(0, position);

    const int after = delimiter.size();
    if (cam.buffer.size() >= after + 2 &&
        cam.buffer.mid(after, 2) == "--") {
      cam.buffer.remove(0, after + 2);
      return;
    }

    int separator = 0;
    const int headerEnd = findPartHeaderEnd(cam.buffer, after, &separator);
    if (headerEnd < 0) {
      if (cam.buffer.size() > 8 * 1024 * 1024)
        cam.buffer = cam.buffer.right(1024 * 1024);
      return;
    }
    const int dataStart = headerEnd + separator;
    const int next = cam.buffer.indexOf(delimiter, dataStart);
    if (next < 0) {
      if (cam.buffer.size() > 8 * 1024 * 1024)
        cam.buffer = cam.buffer.right(1024 * 1024);
      return;
    }

    int dataEnd = next;
    while (dataEnd > dataStart &&
           (cam.buffer.at(dataEnd - 1) == '\r' ||
            cam.buffer.at(dataEnd - 1) == '\n')) {
      --dataEnd;
    }
    QByteArray part = cam.buffer.mid(dataStart, dataEnd - dataStart);
    const int jpegStart = findJpegStart(part);
    if (jpegStart > 0) part.remove(0, jpegStart);
    if (startsWithJpeg(part)) {
      cam.streamOk = true;
      deliverJpeg(index, part);
    }
    cam.buffer.remove(0, next);
  }
}

void CameraPage::Impl::fallbackToSnapshot(int index, const QString &reason) {
  if (!active || offline) return;
  CamRuntime &cam = cams[index];
  if (cam.useSnapshot && cam.snapshotTimer->isActive()) return;
  qWarning() << "CameraPage:" << cam.name << "MJPEG fallback:" << reason;
  cam.useSnapshot = true;
  stopStream(index);
  cam.snapshotTimer->setInterval(125);
  cam.snapshotTimer->start();
  updateCamMode(index);
  updateCamTag(index);
  if (lastFrames[index].isNull())
    cam.view->setPlaceholder(
        QStringLiteral("实时流不可用，正在使用快照…"));
  requestSnapshot(index);
}

void CameraPage::Impl::requestSnapshot(int index) {
  if (!active || offline) return;
  CamRuntime &cam = cams[index];
  if (cam.snapshotReply) return;

  const QString path =
      QStringLiteral("/camera/snapshot?cam=%1&res=%2&_t=%3")
          .arg(cam.name, resolution)
          .arg(QDateTime::currentMSecsSinceEpoch());
  QNetworkRequest request(api->resolve(path));
  request.setAttribute(QNetworkRequest::CacheLoadControlAttribute,
                       QNetworkRequest::AlwaysNetwork);
  request.setRawHeader("Cache-Control", "no-cache");
  request.setRawHeader("Pragma", "no-cache");

  QNetworkReply *reply = nam->get(request);
  cam.snapshotReply = reply;
  connect(reply, &QNetworkReply::finished, owner,
          [this, index, reply]() { onSnapshotFinished(index, reply); });
  if (reply->isFinished()) onSnapshotFinished(index, reply);
}

void CameraPage::Impl::onSnapshotFinished(int index, QNetworkReply *reply) {
  CamRuntime &cam = cams[index];
  if (cam.snapshotReply != reply) return;
  cam.snapshotReply = nullptr;

  const bool transportOk = reply->error() == QNetworkReply::NoError;
  const int http =
      reply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
  const QByteArray body = reply->readAll();
  QString errorText;
  if (!transportOk) {
    errorText = reply->errorString();
  } else if (http >= 400) {
    errorText = QStringLiteral("HTTP %1").arg(http);
  } else {
    errorText = QStringLiteral("返回内容不是图片");
  }
  reply->deleteLater();
  if (!active || offline) return;

  const QImage image = transportOk && (http == 0 || http < 400)
                           ? decodeImagePayload(body)
                           : QImage();
  if (!image.isNull()) {
    cam.decodeFailures = 0;
    cam.snapshotFailures = 0;
    if (cam.snapshotTimer->interval() != 200)
      cam.snapshotTimer->setInterval(125);
    setFrame(index, image);
    updateCamMode(index);
    updateCamTag(index);
    return;
  }

  ++cam.snapshotFailures;
  if (cam.snapshotTimer->interval() < 1000)
    cam.snapshotTimer->setInterval(1000);
  if (lastFrames[index].isNull()) {
    cam.view->setPlaceholder(
        QStringLiteral("快照不可用\n%1").arg(errorText.left(160)), true);
  }
}

void CameraPage::Impl::pollStatus() {
  if (!active || offline || statusInFlight) return;
  statusInFlight = true;
  const int generation = session;
  QPointer<CameraPage> guard(owner);
  api->get(QStringLiteral("camera/status"),
           [this, guard, generation](const QJsonDocument &doc, bool ok,
                                     const QString &error) {
             if (!guard || generation != session) return;
             statusInFlight = false;
             if (!active || offline) return;
             onStatus(doc, ok, error);
           });
}

void CameraPage::Impl::onStatus(const QJsonDocument &doc, bool ok,
                                const QString &error) {
  if (!ok) {
    if (++pollFails >= 3) handleStatusUnavailable(error);
    return;
  }
  pollFails = 0;
  if (statusUnavailable) {
    statusUnavailable = false;
    qInfo() << "CameraPage: status API recovered; resuming board cameras";
    // 状态 API 恢复也补一次屏幕 live；不能只等 30s retry（页面可能刚激活）
    if (!screenLive || !screenLive->isRunning()) startScreenLive();
  }

  const QJsonObject root = doc.object();
  fpsCap = qRound(root.value(QStringLiteral("fps_cap")).toDouble(0.0));

  const QJsonArray cameras = root.value(QStringLiteral("cameras")).toArray();
  for (const QJsonValue &value : cameras) {
    const QJsonObject camera = value.toObject();
    const QString name = camera.value(QStringLiteral("name")).toString();
    const int index = name == QStringLiteral("front")
                          ? Front
                          : (name == QStringLiteral("back") ? Back : -1);
    if (index < 0) continue;
    CamRuntime &cam = cams[index];
    const bool wasOk = cam.sourceOk;
    // 走 Qt 自建 RTSP 的相机（正面/背面）：后端上报的是 relay 的拉流状态，与本地
    // 直连无关。曾出现 relay 卡住 -> 后端 source_ok=false -> 这里把本地明明
    // 正常的画面清掉并显示"拉流停滞"。此路径下只认自己的解码源。
    if (cam.liveRtsp) {
      const bool liveOk = (index <= Back && cardLive[index] && cardLive[index]->isRunning());
      cam.sourceOk = liveOk;
      if (liveOk) {
        updateCamTag(index);
        updateCamMode(index);
        continue;
      }
    }
    cam.sourceOk =
        camera.value(QStringLiteral("source_ok")).toBool(false);
    const QString cameraError = camera.value(QStringLiteral("err")).toString();
    if (!cam.sourceOk) {
      // No frames exist upstream: stop the MJPEG reconnect and the 5 fps
      // snapshot fallback so an offline camera does not burn CPU/log lines.
      stopStream(index);
      cam.snapshotTimer->stop();
      abortReply(cam.snapshotReply);
      cam.useSnapshot = false;
      cam.streamOk = false;
      // Never leave a frozen last frame on screen: it looks like a live feed
      // that stopped.  Show the explicit offline reason instead.
      lastFrames[index] = QImage();
      cam.view->clearSource();
      cam.view->setPlaceholder(
          QStringLiteral("相机离线\n%1")
              .arg(cameraError.isEmpty() ? QStringLiteral("RTSP 源不在线")
                                         : cameraError.left(200)),
          true);
    } else if (!wasOk && !cam.stream && !cam.useSnapshot) {
      startStream(index);
    }
    updateCamTag(index);
    updateCamMode(index);
  }
  updateBoardTag();
}

void CameraPage::Impl::pollCapture() {
  if (!active || offline || captureInFlight) return;
  captureInFlight = true;
  const int generation = session;
  QPointer<CameraPage> guard(owner);
  api->get(QStringLiteral("camera/latest-capture"),
           [this, guard, generation](const QJsonDocument &doc, bool ok,
                                     const QString &error) {
             if (!guard || generation != session) return;
             captureInFlight = false;
             if (!active || offline) return;
             onLatestCapture(doc, ok, error);
           });
}

void CameraPage::Impl::onLatestCapture(const QJsonDocument &doc, bool ok,
                                       const QString &error) {
  Q_UNUSED(error);
  if (!ok) {
    captureNote->setText(QStringLiteral("抓拍信息读取失败，2s 后重试"));
    return;
  }
  const QJsonObject object = doc.object();
  const bool has = object.value(QStringLiteral("has")).toBool(false);
  const bool firstPoll = !captureInit;
  captureInit = true;
  if (!has) {
    captureKey.clear();
    captureThumb->setPixmap(QPixmap());
    captureThumb->setText(QStringLiteral("暂无"));
    captureSn->setText(QStringLiteral("暂无抓拍"));
    captureMeta->clear();
    captureNote->setText(
        QStringLiteral("等待识别设备… · "
                       "镜头调好后识别到 SN 会弹窗提示"));
    return;
  }

  const QString sn = object.value(QStringLiteral("sn")).toString();
  const QString ts = object.value(QStringLiteral("ts")).toString();
  const QJsonValue score = object.value(QStringLiteral("score"));
  QString meta = ts.isEmpty() ? QStringLiteral("时间未知") : ts;
  if (!score.isNull() && !score.isUndefined()) {
    meta += QStringLiteral(" · 分 %1").arg(score.toDouble(), 0, 'f', 3);
  }
  captureSn->setText(sn.isEmpty() ? QStringLiteral("SN 未知")
                                   : QStringLiteral("SN: %1").arg(sn));
  captureMeta->setText(meta);
  captureNote->setText(QStringLiteral("已识别设备 · 可以切换下一个设备"));

  const QString key =
      sn + QLatin1Char('|') + ts + QLatin1Char('|') +
      QString::number(object.value(QStringLiteral("mtime")).toDouble(), 'f', 0);
  if (key != captureKey) {
    captureKey = key;
    fetchCaptureImage();
    if (!firstPoll) showSnToast(sn);
  }
}

void CameraPage::Impl::showSnToast(const QString &sn) {
  if (snToast) {
    snToast->close();
    snToast->deleteLater();
  }
  auto *toast = new QDialog(owner, Qt::Tool | Qt::FramelessWindowHint |
                                       Qt::WindowStaysOnTopHint |
                                       Qt::WindowDoesNotAcceptFocus);
  toast->setAttribute(Qt::WA_ShowWithoutActivating);
  toast->setAttribute(Qt::WA_TransparentForMouseEvents);
  toast->setAttribute(Qt::WA_DeleteOnClose);
  toast->setStyleSheet(QStringLiteral(
      "QDialog{background:rgba(30,120,60,0.95); border-radius:8px;}"));
  auto *layout = new QVBoxLayout(toast);
  layout->setContentsMargins(24, 14, 24, 14);
  layout->setSpacing(4);

  auto *line = new QLabel(QStringLiteral("现在这个设备识别到了"), toast);
  line->setStyleSheet(QStringLiteral("color:#ffffff; font-size:14px;"));
  line->setAlignment(Qt::AlignCenter);
  layout->addWidget(line);

  auto *snLabel = new QLabel(
      QStringLiteral("SN号是：<span style='font-family:monospace; font-size:22px; "
                     "font-weight:bold;'>%1</span>")
          .arg(sn.toHtmlEscaped()),
      toast);
  snLabel->setStyleSheet(QStringLiteral("color:#ffffff; font-size:16px;"));
  snLabel->setTextFormat(Qt::RichText);
  snLabel->setAlignment(Qt::AlignCenter);
  layout->addWidget(snLabel);

  auto *hint = new QLabel(QStringLiteral("可以切换下一个设备"), toast);
  hint->setStyleSheet(QStringLiteral("color:#ffffff; font-size:14px;"));
  hint->setAlignment(Qt::AlignCenter);
  layout->addWidget(hint);

  toast->adjustSize();
  const QPoint center = owner->mapToGlobal(QPoint(owner->width() / 2, 18));
  toast->move(center.x() - toast->width() / 2, center.y());
  snToast = toast;
  toast->show();
  QTimer::singleShot(8000, toast, &QDialog::close);
}

void CameraPage::Impl::fetchCaptureImage() {
  if (!active || offline) return;
  abortReply(captureImageReply);
  captureThumb->setPixmap(QPixmap());
  captureThumb->setText(QStringLiteral("加载中…"));

  const QString path =
      QStringLiteral("/camera/latest-capture/image?_t=%1")
          .arg(QDateTime::currentMSecsSinceEpoch());
  QNetworkRequest request(api->resolve(path));
  request.setAttribute(QNetworkRequest::CacheLoadControlAttribute,
                       QNetworkRequest::AlwaysNetwork);
  request.setRawHeader("Cache-Control", "no-cache");
  QNetworkReply *reply = nam->get(request);
  captureImageReply = reply;
  connect(reply, &QNetworkReply::finished, owner,
          [this, reply]() { onCaptureImage(reply); });
  if (reply->isFinished()) onCaptureImage(reply);
}

void CameraPage::Impl::onCaptureImage(QNetworkReply *reply) {
  if (captureImageReply != reply) return;
  captureImageReply = nullptr;

  const bool transportOk = reply->error() == QNetworkReply::NoError;
  const int http =
      reply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
  const QByteArray body = reply->readAll();
  reply->deleteLater();
  if (!active || offline) return;

  const QImage image = transportOk && (http == 0 || http < 400)
                           ? decodeImagePayload(body)
                           : QImage();
  if (image.isNull()) {
    captureThumb->setPixmap(QPixmap());
    captureThumb->setText(QStringLiteral("取图失败"));
    // If the image endpoint failed transiently, forget the de-duplication key
    // so the next 2 s metadata poll retries the image once.
    captureKey.clear();
    return;
  }
  const QPixmap pixmap = QPixmap::fromImage(image);
  captureThumb->setPixmap(pixmap.scaled(
      captureThumb->size(), Qt::KeepAspectRatio, Qt::SmoothTransformation));
  captureThumb->setText(QString());
}

void CameraPage::Impl::fetchScreenConfig() {
  if (!active || offline) return;
  const int generation = session;
  QPointer<CameraPage> guard(owner);
  api->get(QStringLiteral("camera/screen"),
           [this, guard, generation](const QJsonDocument &doc, bool ok,
                                     const QString &error) {
             Q_UNUSED(error);
             if (!guard || generation != session) return;
             if (!active || offline || !ok) return;
             const QJsonObject root = doc.object();
             const QString rtsp = root.value(QStringLiteral("config"))
                                      .toObject()
                                      .value(QStringLiteral("rtsp"))
                                      .toString();
             // PT_CAMERA_SCREEN_RTSP is an explicit operator override (also
             // used to exercise alternate cameras); do not replace it with
             // the backend config.
             const bool overridden =
                 !qEnvironmentVariable("PT_CAMERA_SCREEN_RTSP").trimmed().isEmpty();
             if (!overridden && !rtsp.isEmpty()) {
               screenRtsp = rtsp;
               // 不只在「配置变化」时启动：初始默认值与后端一致，或上次
               // live 失败时，这里也要补一次启动（屏幕窗口要实时流）。
               if (!screenLive || !screenLive->isRunning())
                 startScreenLive();
             }
             const QJsonObject last =
                 root.value(QStringLiteral("last")).toObject();
             if (!last.isEmpty()) applyScreenResult(last);
           });
}

void CameraPage::Impl::startScreenLive() {
  if (screenLiveRetry) screenLiveRetry->stop();
  if (!active || offline || !BmcvVideoSource::available()) return;
  stopScreenLive();
  if (screenRtsp.trimmed().isEmpty()) return;

  auto source = std::make_unique<BmcvVideoSource>();
  QString error;
  // Match the card's physical size so the hardware scaler does the resize
  // once; this follows 1080p/1440p/4K panels instead of a fixed size.  At
  // startup the page may not be laid out yet (width < 400), so derive the
  // half-width card from the screen and the shell metrics instead.
  const qreal dpr = owner->devicePixelRatioF();
  int logicalWidth = screenView->width();
  if (logicalWidth < 400) {
    if (QScreen *screen = QGuiApplication::primaryScreen()) {
      logicalWidth =
          qMax(320, (screen->availableGeometry().width() - Theme::NavWidth -
                     2 * Theme::ContentPadding - 14) /
                        2);
    }
  }
  int liveWidth = qRound(logicalWidth * dpr);
  int liveHeight = qRound(liveWidth * 9.0 / 16.0);
  liveWidth = qBound(640, liveWidth & ~7, 1280);
  liveHeight = qBound(360, liveHeight & ~1, 720);
  if (!source->startFrames(
          screenRtsp, liveWidth, liveHeight,
          [this](const QImage &image) {
            QMetaObject::invokeMethod(
                owner,
                [this, image]() {
                  if (!active) return;
                  const qint64 interval = cardPaintIntervalMs();
                  const qint64 now = QDateTime::currentMSecsSinceEpoch();
                  if (interval > 0 && now - cardLastPaint[Screen] < interval)
                    return;
                  cardLastPaint[Screen] = now;
                  setFrame(Screen, image);
                  if (!screenOk) {
                    screenOk = true;
                    updateBoardTag();
                  }
                  screenTag->setTextAndKind(QStringLiteral("实时 H264"),
                                            StatusTag::Success);
                },
                Qt::QueuedConnection);
          },
          &error)) {
    qWarning() << "CameraPage: screen RTSP live start failed:" << error;
    if (screenOk) {
      screenOk = false;
      updateBoardTag();
    }
    screenMeta->setText(QStringLiteral("实时流不可用，使用快照：%1")
                            .arg(error.left(160)));
    screenSnapshotTimer->start();
    requestScreenSnapshot();
    if (active && !offline) screenLiveRetry->start();
    return;
  }

  screenLive = std::move(source);
  screenSnapshotTimer->stop();
  screenLiveWatch->start();
  screenTag->setTextAndKind(QStringLiteral("连接中"), StatusTag::Info);
  screenMeta->setText(QStringLiteral("实时流 · %1x%2 · H.264 硬解")
                          .arg(liveWidth)
                          .arg(liveHeight));
  qInfo() << "CameraPage: screen RTSP live started" << screenRtsp << liveWidth
          << "x" << liveHeight;
}

bool CameraPage::Impl::startCardLive(int index) {
  if (index < Front || index > Back) return false;
  CamRuntime &cam = cams[index];
  if (cardLive[index] && cardLive[index]->isRunning()) return true;
  if (!BmcvVideoSource::available()) return false;
  if (!cardRtspLoaded[index]) {
    const char *env = (index == Front) ? "PT_CAMERA_FRONT_RTSP"
                                       : "PT_CAMERA_BACK_RTSP";
    cardRtsp[index] = QString::fromLocal8Bit(qgetenv(env)).trimmed();
    if (cardRtsp[index].isEmpty())
      cardRtsp[index] = (index == Front)
                            ? QStringLiteral("rtsp://127.0.0.1:8554/cam_front")
                            : QStringLiteral("rtsp://127.0.0.1:8554/cam_back");
    cardRtspLoaded[index] = true;
  }
  auto source = std::make_unique<BmcvVideoSource>();
  QString error;
  if (!source->startFrames(
          cardRtsp[index], 640, 480,
          [this, index](const QImage &image) {
            QMetaObject::invokeMethod(
                owner,
                [this, index, image]() {
                  if (!active) return;
                  const qint64 interval = cardPaintIntervalMs();
                  const qint64 now = QDateTime::currentMSecsSinceEpoch();
                  if (interval > 0 && now - cardLastPaint[index] < interval)
                    return;
                  cardLastPaint[index] = now;
                  setFrame(index, image);
                },
                Qt::QueuedConnection);
          },
          &error)) {
    qInfo() << "CameraPage:" << cam.name
            << "RTSP live unavailable, 回退 MJPEG:" << error;
    return false;                       // 回退原来的 MJPEG/快照路径
  }
  cardLive[index] = std::move(source);
  cam.snapshotTimer->stop();
  cam.useSnapshot = false;
  cam.liveRtsp = true;
  cam.streamOk = true;
  updateCamMode(index);
  updateCamTag(index);
  qInfo() << "CameraPage:" << cam.name << "RTSP live started"
          << cardRtsp[index];
  return true;
}

void CameraPage::Impl::stopCardLive(int index) {
  if (index < Front || index > Back) return;
  if (cardLive[index]) {
    cardLive[index]->stop();
    cardLive[index].reset();
  }
  CamRuntime &cam = cams[index];
  if (cam.liveRtsp) {
    cam.liveRtsp = false;
    updateCamMode(index);
  }
}

void CameraPage::Impl::stopScreenLive() {
  if (screenLiveWatch) screenLiveWatch->stop();
  if (screenLive) {
    screenLive->stop();
    screenLive.reset();
  }
  if (screenOk) {
    screenOk = false;
    updateBoardTag();
  }
}

void CameraPage::Impl::requestScreenSnapshot() {
  if (screenLive && screenLive->isRunning()) return;
  if (!active || offline || screenSnapshotReply || screenCheckInFlight)
    return;

  const QString path =
      QStringLiteral("/camera/screen/snapshot?_t=%1")
          .arg(QDateTime::currentMSecsSinceEpoch());
  QNetworkRequest request(api->resolve(path));
  request.setAttribute(QNetworkRequest::CacheLoadControlAttribute,
                       QNetworkRequest::AlwaysNetwork);
  request.setRawHeader("Cache-Control", "no-cache");
  QNetworkReply *reply = nam->get(request);
  screenSnapshotReply = reply;
  connect(reply, &QNetworkReply::finished, owner,
          [this, reply]() { onScreenSnapshot(reply); });
  if (reply->isFinished()) onScreenSnapshot(reply);
}

void CameraPage::Impl::onScreenSnapshot(QNetworkReply *reply) {
  if (screenSnapshotReply != reply) return;
  screenSnapshotReply = nullptr;

  const bool transportOk = reply->error() == QNetworkReply::NoError;
  const int http =
      reply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
  const QByteArray body = reply->readAll();
  QString errorText;
  if (!transportOk)
    errorText = reply->errorString();
  else if (http >= 400)
    errorText = QStringLiteral("HTTP %1").arg(http);
  else
    errorText = QStringLiteral("返回内容不是图片");
  reply->deleteLater();
  if (!active || offline) return;

  const QImage image = transportOk && (http == 0 || http < 400)
                           ? decodeImagePayload(body)
                           : QImage();
  if (image.isNull()) {
    if (screenOk) {
      screenOk = false;
      updateBoardTag();
    }
    if (lastFrames[Screen].isNull()) {
      screenView->setPlaceholder(
          QStringLiteral("屏幕画面不可用\n%1").arg(errorText.left(160)), true);
    }
    return;
  }
  if (!screenOk) {
    screenOk = true;
    updateBoardTag();
  }
  setFrame(Screen, image);
}

void CameraPage::Impl::requestScreenCheck() {
  if (!active || offline || screenCheckInFlight || screenSnapshotReply) return;
  screenCheckInFlight = true;
  const int generation = session;
  QPointer<CameraPage> guard(owner);
  api->post(QStringLiteral("camera/screen/check"), QJsonObject(),
            [this, guard, generation](const QJsonDocument &doc, bool ok,
                                      const QString &error) {
              if (!guard || generation != session) return;
              screenCheckInFlight = false;
              if (!active || offline) return;
              if (!ok) {
                screenTag->setTextAndKind(QStringLiteral("检测失败"),
                                          StatusTag::Warning);
                screenMeta->setText(
                    QStringLiteral("屏幕检测失败：%1").arg(error.left(160)));
                return;
              }
              applyScreenResult(doc.object());
            });
}

void CameraPage::Impl::applyScreenResult(const QJsonObject &object) {
  const QString objectError =
      object.value(QStringLiteral("error")).toString();
  if (!objectError.isEmpty()) {
    screenTag->setTextAndKind(QStringLiteral("检测失败"),
                              StatusTag::Warning);
    screenMeta->setText(
        QStringLiteral("屏幕检测失败：%1").arg(objectError.left(160)));
    return;
  }

  const int maximum = object.value(QStringLiteral("max")).toInt(-1);
  double ratio = object.value(QStringLiteral("bright_ratio")).toDouble(-1.0);
  if (ratio < 0.0)
    ratio = object.value(QStringLiteral("ratio")).toDouble(-1.0);
  const double mean = object.value(QStringLiteral("mean")).toDouble(-1.0);
  if (maximum < 0 && ratio < 0.0 && mean < 0.0) return;

  const bool pass =
      object.contains(QStringLiteral("pass"))
          ? object.value(QStringLiteral("pass")).toBool(false)
          : (maximum >= 200 && ratio >= 0.005);
  screenTag->setTextAndKind(pass ? QStringLiteral("有画面")
                                 : QStringLiteral("黑屏"),
                            pass ? StatusTag::Success : StatusTag::Danger);

  QString text;
  text += maximum >= 0 ? QStringLiteral("max=%1").arg(maximum)
                       : QStringLiteral("max=--");
  text += ratio >= 0.0
              ? QStringLiteral(" · 亮像素占比 %1%").arg(ratio * 100.0, 0, 'f', 2)
              : QStringLiteral(" · 亮像素占比 --");
  text += mean >= 0.0 ? QStringLiteral(" · 均值 %1").arg(mean, 0, 'f', 1)
                      : QStringLiteral(" · 均值 --");
  const QString source = object.value(QStringLiteral("source")).toString();
  if (!source.isEmpty()) text += QStringLiteral(" · %1").arg(source);
  screenMeta->setText(text);

  const QString rtsp = object.value(QStringLiteral("rtsp")).toString();
  if (!rtsp.isEmpty()) screenRtsp = rtsp;
}

void CameraPage::Impl::onResolutionChanged(const QString &newResolution) {
  if (!active) return;
  if (!resolutionCombo->isEnabled()) return;
  if (newResolution == resolution) return;
  resolutionCombo->setEnabled(false);

  const int generation = session;
  QPointer<CameraPage> guard(owner);
  const QString previous = resolution;
  api->get(QStringLiteral("camera/resolution?res=%1").arg(newResolution),
           [this, guard, generation, newResolution,
            previous](const QJsonDocument &, bool ok, const QString &error) {
             if (!guard) return;
             resolutionCombo->setEnabled(true);
             if (generation != session) return;
             if (!active) return;
             if (!ok) {
               Toast::show(
                   owner,
                   QStringLiteral("档位切换失败：%1").arg(error.left(160)),
                   true);
               resolutionCombo->blockSignals(true);
               const int index = resolutionCombo->findData(previous);
               if (index >= 0) resolutionCombo->setCurrentIndex(index);
               resolutionCombo->blockSignals(false);
               return;
             }
             resolution = newResolution;
             Toast::show(owner,
                         QStringLiteral("档位已切换，画面重连中"));
             for (int index = Front; index <= Back; ++index) {
               cams[index].useSnapshot = false;
               startStream(index);
             }
           });
}

void CameraPage::Impl::updateStats() {
  previewFps = frameCounter;
  frameCounter = 0;
  const int paints = g_paintEvents;
  const qint64 pixels = g_paintPixels;
  g_paintEvents = 0;
  g_paintPixels = 0;
  cpuPercent = systemCpuPercent();

  if (screenLive && screenLive->isRunning()) {
    if (++liveStatTicks >= 5) {
      liveStatTicks = 0;
      qInfo() << "CameraPage: live fps" << previewFps << "paint" << paints
              << "mpx" << (pixels / 1000000) << "cpu" << cpuPercent << "rtsp"
              << screenRtsp;
    }
  } else {
    liveStatTicks = 0;
  }

  QString text = QStringLiteral("预览 %1 fps").arg(previewFps, 0, 'f', 1);
  if (fpsCap > 0)
    text += QStringLiteral(" · 编码上限 %1 fps").arg(fpsCap);
  if (cpuPercent >= 0)
    text += QStringLiteral(" · CPU %1%").arg(cpuPercent);
  statsLabel->setText(text);
}

int CameraPage::Impl::systemCpuPercent() {
  QFile file(QStringLiteral("/proc/stat"));
  if (!file.open(QIODevice::ReadOnly | QIODevice::Text)) return -1;
  const QByteArray line = file.readLine();
  const QList<QByteArray> parts = line.simplified().split(' ');
  if (parts.size() < 5 || parts.at(0) != "cpu") return -1;

  qint64 total = 0;
  for (int i = 1; i < parts.size(); ++i) total += parts.at(i).toLongLong();
  qint64 idle = parts.at(4).toLongLong();
  if (parts.size() > 5) idle += parts.at(5).toLongLong();  // iowait

  if (previousCpuTotal == 0) {
    // First sample only establishes the baseline; otherwise the first label
    // would show the average CPU since boot, which is misleading.
    previousCpuTotal = total;
    previousCpuIdle = idle;
    return -1;
  }
  const qint64 deltaTotal = total - previousCpuTotal;
  const qint64 deltaIdle = idle - previousCpuIdle;
  previousCpuTotal = total;
  previousCpuIdle = idle;
  if (deltaTotal <= 0) return -1;
  const int percent =
      qRound(100.0 * (1.0 - static_cast<double>(deltaIdle) / deltaTotal));
  return qBound(0, percent, 100);
}

void CameraPage::Impl::openFullscreen(int index, const QString &title) {
  if (index < 0 || index >= CamCount) return;
  if (fullDialogs[index]) {
    fullDialogs[index]->raise();
    fullDialogs[index]->activateWindow();
    return;
  }

  auto *dialog = new QDialog(owner);
  dialog->setAttribute(Qt::WA_DeleteOnClose);
  dialog->setWindowTitle(title);
  dialog->setStyleSheet(QStringLiteral("QDialog{background:#000000;}"));
  auto *layout = new QVBoxLayout(dialog);
  layout->setContentsMargins(0, 0, 0, 0);
  layout->setSpacing(0);

  auto *view = new VideoWidget(dialog);
  view->setQrGuide(index == Front);   // 全屏看正面时同样显示对位框
  view->setAdjustments(brightness, contrast);
  if (!lastFrames[index].isNull())
    view->setSource(lastFrames[index]);
  else
    view->setPlaceholder(QStringLiteral("等待画面…"));
  view->onClicked = [dialog]() { dialog->close(); };
  layout->addWidget(view, 1);

  auto *hint = new QLabel(QStringLiteral("点击画面或按 Esc 退出全屏"), dialog);
  hint->setAlignment(Qt::AlignCenter);
  hint->setStyleSheet(
      QStringLiteral("color:#b9c6de; font-size:12px; padding:6px; "
                     "background:#000000;"));
  layout->addWidget(hint, 0);

  fullDialogs[index] = dialog;
  fullViews[index] = view;
  QPointer<CameraPage> guard(owner);
  connect(dialog, &QDialog::finished, owner, [this, guard, index, dialog]() {
    if (!guard) return;
    if (fullDialogs[index] == dialog) {
      fullDialogs[index] = nullptr;
      fullViews[index] = nullptr;
    }
  });
  dialog->showFullScreen();
  dialog->raise();
  dialog->activateWindow();
}

void CameraPage::Impl::closeFullscreens() {
  for (int index = 0; index < CamCount; ++index) {
    if (fullDialogs[index]) {
      QDialog *dialog = fullDialogs[index];
      fullDialogs[index] = nullptr;
      fullViews[index] = nullptr;
      dialog->close();
    }
  }
}

// 三路相机 IP：正面拍 SN 码、背面留证、屏幕拍 HDMI。
// 多工位并排时同一网段会有多组相机，三路 IP 撞车会让预览和识别串台，
// 所以本地先校验一遍（即时反馈），后端保存时再校验一遍（防绕过页面直接调接口）。
void CameraPage::Impl::openDeviceIpDialog() {
  api->get(QStringLiteral("camera/devices"),
           [this](const QJsonDocument &doc, bool ok, const QString &error) {
             if (!ok) {
               Toast::show(owner,
                           QStringLiteral("读取相机地址失败：%1").arg(error), true);
               return;
             }
             const QJsonArray list =
                 doc.object().value(QStringLiteral("devices")).toArray();
             if (list.isEmpty()) {
               Toast::show(owner, QStringLiteral("后端没有返回相机配置"), true);
               return;
             }

             QDialog dialog(owner);
             dialog.setWindowTitle(QStringLiteral("相机 IP 设置"));
             auto *layout = new QVBoxLayout(&dialog);
             auto *tip = new QLabel(
                 QStringLiteral("正面拍 SN 码 · 背面留证 · 屏幕拍 HDMI\n"
                                "多工位并排时三路 IP 必须互不相同，否则预览和识别会串台。"),
                 &dialog);
             tip->setWordWrap(true);
             layout->addWidget(tip);

             struct Row {
               QString role;
               QString label;
               QString ip;
               QLineEdit *edit = nullptr;
             };
             QVector<Row> rows;
             for (const QJsonValue &value : list) {
               const QJsonObject item = value.toObject();
               Row row;
               row.role = item.value(QStringLiteral("role")).toString();
               row.label = item.value(QStringLiteral("label")).toString();
               row.ip = item.value(QStringLiteral("ip")).toString();
               auto *line = new QHBoxLayout;
               auto *name = new QLabel(row.label, &dialog);
               name->setFixedWidth(48);
               row.edit = new QLineEdit(row.ip, &dialog);
               row.edit->setMinimumWidth(160);
               row.edit->setPlaceholderText(QStringLiteral("192.168.150.9"));
               line->addWidget(name);
               line->addWidget(row.edit);
               line->addWidget(
                   mutedLabel(item.value(QStringLiteral("rtsp")).toString(),
                              &dialog),
                   1);
               layout->addLayout(line);
               rows.append(row);
             }

             auto *errorLabel = new QLabel(&dialog);
             errorLabel->setWordWrap(true);
             errorLabel->setStyleSheet(QStringLiteral("color:#ff6b6b"));
             layout->addWidget(errorLabel);

             auto *buttons = new QDialogButtonBox(
                 QDialogButtonBox::Ok | QDialogButtonBox::Cancel, &dialog);
             buttons->button(QDialogButtonBox::Ok)
                 ->setText(QStringLiteral("保存"));
             buttons->button(QDialogButtonBox::Cancel)
                 ->setText(QStringLiteral("取消"));
             layout->addWidget(buttons);
             QObject::connect(buttons, &QDialogButtonBox::accepted, &dialog,
                              &QDialog::accept);
             QObject::connect(buttons, &QDialogButtonBox::rejected, &dialog,
                              &QDialog::reject);

             const auto validate = [&rows, errorLabel, buttons]() {
               QStringList errors;
               QHash<QString, QString> seen;
               static const QRegularExpression ipv4(QStringLiteral(
                   "^(25[0-5]|2[0-4]\\d|1\\d\\d|[1-9]?\\d)"
                   "(\\.(25[0-5]|2[0-4]\\d|1\\d\\d|[1-9]?\\d)){3}$"));
               for (const Row &row : rows) {
                 const QString ip = row.edit->text().trimmed();
                 if (ip.isEmpty()) {
                   errors << QStringLiteral("%1相机 IP 不能为空").arg(row.label);
                   continue;
                 }
                 if (!ipv4.match(ip).hasMatch()) {
                   errors << QStringLiteral("%1相机 IP 格式不对：%2")
                                 .arg(row.label, ip);
                   continue;
                 }
                 if (seen.contains(ip)) {
                   errors << QStringLiteral("%1与%2相机 IP 相同（%3），三路必须不同")
                                 .arg(seen.value(ip), row.label, ip);
                 } else {
                   seen.insert(ip, row.label);
                 }
               }
               errorLabel->setText(errors.join(QLatin1Char('\n')));
               buttons->button(QDialogButtonBox::Ok)
                   ->setEnabled(errors.isEmpty());
             };
             for (const Row &row : rows)
               QObject::connect(row.edit, &QLineEdit::textChanged, &dialog,
                                validate);
             validate();

             if (dialog.exec() != QDialog::Accepted) return;

             QJsonObject payload;
             QStringList changedRoles;
             for (const Row &row : rows) {
               const QString ip = row.edit->text().trimmed();
               if (ip != row.ip) {
                 payload.insert(row.role, ip);
                 changedRoles << row.role;
               }
             }
             if (payload.isEmpty()) {
               Toast::show(owner, QStringLiteral("IP 没有变化"));
               return;
             }

             // client=qt：告诉后端这次修改来自控制台自己，它会就地切源，
             // 不需要重启控制台（重启会让整屏黑一下，看起来像崩溃）。
             Toast::show(owner, QStringLiteral("正在切换相机地址（画面会短暂中断）"));
             api->put(
                 QStringLiteral("camera/devices?client=qt"), payload,
                 [this, changedRoles](const QJsonDocument &result, bool saved,
                                      const QString &err) {
                   if (!saved) {
                     Toast::show(owner,
                                 QStringLiteral("保存失败：%1").arg(err), true);
                     return;
                   }
                   // 控制台自己持有的源也跟着换 —— 但只换主机名，且只换「本来就是
                   // 直连这台相机」的源：
                   //   * 背面面板用 env 的 stream2，配置里是 stream1，整条替换会把码流换掉；
                   //   * 正面面板走本机 mediamtx(127.0.0.1)，由 supervisor/relay 负责换源，
                   //     这里再直连相机会多占一路相机连接、和 supervisor 抢带宽。
                   const auto replaceHostOnly = [](const QString &url,
                                                   const QString &ip) {
                     QUrl parsed(url);
                     if (!parsed.isValid() || parsed.host().isEmpty()) return url;
                     parsed.setHost(ip);
                     return parsed.toString();
                   };
                   const auto isLocalRelay = [](const QString &url) {
                     const QString host = QUrl(url).host();
                     return host == QStringLiteral("127.0.0.1") ||
                            host == QStringLiteral("localhost");
                   };
                   bool screenChanged = false;
                   const QJsonArray devices = result.object()
                                                  .value(QStringLiteral("devices"))
                                                  .toArray();
                   for (const QJsonValue &value : devices) {
                     const QJsonObject item = value.toObject();
                     const QString role =
                         item.value(QStringLiteral("role")).toString();
                     if (!changedRoles.contains(role)) continue;
                     const QString ip = item.value(QStringLiteral("ip")).toString();
                     if (ip.isEmpty()) continue;
                     if (role == QStringLiteral("screen")) {
                       if (isLocalRelay(screenRtsp)) continue;
                       screenRtsp = replaceHostOnly(screenRtsp, ip);
                       screenChanged = true;
                     } else {
                       const int index =
                           (role == QStringLiteral("back")) ? Back : Front;
                       if (isLocalRelay(cardRtsp[index])) continue;
                       cardRtsp[index] = replaceHostOnly(cardRtsp[index], ip);
                       cardRtspLoaded[index] = true;
                       stopCardLive(index);
                       startCardLive(index);
                     }
                   }
                   if (screenChanged && screenLive) {
                     screenLive->stop();
                     screenLive.reset();
                     startScreenLive();
                   }
                   Toast::show(owner, QStringLiteral("相机 IP 已保存，预览已切换"));
                 });
           });
}

void CameraPage::Impl::showHelp() {
  QDialog dialog(owner);
  dialog.setWindowTitle(QStringLiteral("调节帮助"));
  dialog.setMinimumWidth(580);
  auto *layout = new QVBoxLayout(&dialog);
  layout->setSpacing(12);

  auto *title = new QLabel(QStringLiteral("预览与识别互不影响"), &dialog);
  title->setObjectName(QStringLiteral("cardTitle"));
  layout->addWidget(title);

  auto *body = new QLabel(
      QStringLiteral(
          "<p>Web 产测、Qt 控制台和 SN 检测已合并部署在同一台设备上："
          "预览与识别在同一个 SN 检测进程里，共享同一路相机解码，"
          "调镜头时识别照常在跑。本页只是通过 REST/MJPEG 读取画面，"
          "不会占用第二条相机连接。</p>"
          "<p><b>① 亮度 / 对比度</b><br>只影响本机页面显示，"
          "不修改相机或后端参数；重进页面会恢复默认值。</p>"
          "<p><b>② 分辨率档位</b><br>切换会调用盒子的 "
          "<code>/camera/resolution</code> 并重连前/后两路画面。"
          "4K 细节最好但延迟和 CPU 最高，调位置建议 720p。</p>"
          "<p><b>③ 点击画面</b><br>任意前/后/屏幕画面都能点开全屏，"
          "再点一次或按 Esc 退出。</p>"
          "<p><b>④ 屏幕（HDMI）</b><br>每 4s 抓一帧判黑屏；"
          "tag 显示「有画面 / 黑屏」，下方给出 max、亮像素占比、均值。</p>"
          "<p><b>⑤ 相机离线</b><br>右上角按「正面 / 背面 / 屏幕」三路显示"
          "在线状态：某一路画面挂了只标该路离线，不影响另外两路；"
          "板内预览服务（SN 检测进程）短暂重启也会自动恢复。"
          "点右上角「重连相机」可立即重开三路取流。</p>"
          "<p><b>⑥ 接口离线</b><br>仅在 Web 后端本身不可用时出现"
          "（连续 3 次状态请求失败），此时三路一起停；"
          "后端恢复后点「重连相机」重新连接。</p>"),
      &dialog);
  body->setTextFormat(Qt::RichText);
  body->setWordWrap(true);
  layout->addWidget(body);

  auto *note = new QLabel(
      QStringLiteral("提示：预览优先使用 MJPEG；若 MJPEG 不可用会自动回退到"
                     "每 200ms 一张快照。顶部会显示页面帧率与整机 CPU。"),
      &dialog);
  note->setObjectName(QStringLiteral("subtle"));
  note->setWordWrap(true);
  layout->addWidget(note);

  auto *buttons = new QWidget(&dialog);
  auto *buttonLayout = new QHBoxLayout(buttons);
  buttonLayout->setContentsMargins(0, 0, 0, 0);
  buttonLayout->addStretch(1);
  auto *back = new QPushButton(QStringLiteral("返回继续调机"), buttons);
  auto *goSn = new QPushButton(QStringLiteral("去「外观检测」"), buttons);
  goSn->setObjectName(QStringLiteral("primary"));
  buttonLayout->addWidget(back);
  buttonLayout->addWidget(goSn);
  layout->addWidget(buttons);

  connect(back, &QPushButton::clicked, &dialog, [&dialog]() { dialog.accept(); });
  connect(goSn, &QPushButton::clicked, &dialog, [this, &dialog]() {
    dialog.accept();
    emit owner->navigate(Route::SnCapture, QJsonObject());
  });
  dialog.exec();
}

void CameraPage::Impl::requestDrmPreview() {
  if (drmSource && drmSource->isRunning()) {
    stopDrmPreview();
    return;
  }
  if (!BmcvVideoSource::available()) {
    Toast::show(owner,
                QStringLiteral("当前构建未启用 BMCV（PT_WITH_BMCV=OFF）"),
                true);
    return;
  }
  if (!screenRtsp.isEmpty()) {
    startDrmPreview(screenRtsp);
    return;
  }

  Toast::show(owner, QStringLiteral("正在读取屏幕相机 RTSP 地址…"));
  const int generation = session;
  QPointer<CameraPage> guard(owner);
  api->get(QStringLiteral("camera/screen"),
           [this, guard, generation](const QJsonDocument &doc, bool ok,
                                     const QString &error) {
             if (!guard || generation != session) return;
             if (!active) return;
             if (!ok) {
               Toast::show(
                   owner,
                   QStringLiteral("读取屏幕相机配置失败：%1").arg(error.left(160)),
                   true);
               return;
             }
             const QString rtsp = doc.object()
                                      .value(QStringLiteral("config"))
                                      .toObject()
                                      .value(QStringLiteral("rtsp"))
                                      .toString();
             if (rtsp.isEmpty()) {
               Toast::show(owner,
                           QStringLiteral("未配置屏幕相机 RTSP，无法全屏预览"),
                           true);
               return;
             }
             screenRtsp = rtsp;
             startDrmPreview(rtsp);
           });
}

void CameraPage::Impl::startDrmPreview(const QString &rtspUrl) {
  if (!BmcvVideoSource::available()) {
    Toast::show(owner, QStringLiteral("当前构建未启用 BMCV"), true);
    return;
  }
  if (rtspUrl.trimmed().isEmpty()) {
    Toast::show(owner, QStringLiteral("RTSP 地址为空"), true);
    return;
  }
  // The screen snapshot/check endpoints each spawn an ffmpeg session on the
  // same camera.  Do not open a second session concurrently; the check is a
  // short APIClient request with no abort handle, so ask the operator to
  // retry instead of racing it.
  if (screenCheckInFlight) {
    Toast::show(owner,
                QStringLiteral("屏幕检测进行中，请稍后再试"), true);
    return;
  }

  QScreen *screen = QGuiApplication::primaryScreen();
  const QSize screenSize =
      screen ? screen->geometry().size() : QSize(1920, 1080);
  // geometry() is in logical pixels; the DRM overlay works in physical
  // pixels, so a 1.3333 scale factor needs the multiplication.
  const qreal dpr = screen ? screen->devicePixelRatio() : 1.0;
  int width = qRound(screenSize.width() * dpr) & ~7;
  int height = qRound(screenSize.height() * dpr) & ~1;
  if (width < 8 || height < 2) {
    Toast::show(owner, QStringLiteral("屏幕尺寸无效，无法启动 DRM 预览"),
                true);
    return;
  }

  if (!drmSource) drmSource.reset(new BmcvVideoSource());
  QString error;
  if (!drmSource->start(rtspUrl, 0, 0, width, height, &error)) {
    if (error.isEmpty()) error = drmSource->lastError();
    Toast::show(owner,
                QStringLiteral("DRM 全屏预览启动失败：%1").arg(error.left(200)),
                true, 4000);
    return;
  }
  // The DRM overlay covers the page, and its RTSP session uses the same
  // screen camera as the snapshot/check endpoints.  Pause those two timers
  // while it runs to save CPU and avoid competing sessions.
  screenSnapshotTimer->stop();
  screenCheckTimer->stop();
  abortReply(screenSnapshotReply);

  drmEscape->setEnabled(true);
  drmStopTimer->start();
  Toast::show(owner,
              QStringLiteral("DRM 全屏预览已启动（60s，按 Esc 停止）"), false,
              4000);
}

void CameraPage::Impl::stopDrmPreview() {
  const bool wasRunning = drmSource && drmSource->isRunning();
  if (drmSource) drmSource->stop();
  if (drmStopTimer) drmStopTimer->stop();
  if (drmEscape) drmEscape->setEnabled(false);
  if (active && !offline) {
    // Resume the screen sampling that startDrmPreview() paused.
    screenSnapshotTimer->start();
    screenCheckTimer->start();
    const int generation = session;
    QTimer::singleShot(1000, owner, [this, generation]() {
      if (generation != session) return;
      if (!active || offline) return;
      if (drmSource && drmSource->isRunning()) return;
      requestScreenSnapshot();
    });
  }
  if (wasRunning && active)
    Toast::show(owner, QStringLiteral("DRM 预览已停止"));
}

void CameraPage::Impl::abortReply(QNetworkReply *&reply) {
  if (!reply) return;
  QNetworkReply *target = reply;
  reply = nullptr;
  releaseReply(target, false);
}

// ---------------------------------------------------------------------------
// CameraPage
// ---------------------------------------------------------------------------
CameraPage::CameraPage(ApiClient *api, QWidget *parent)
    : PageWidget(api, parent), m_impl(new Impl(this, api)) {}

CameraPage::~CameraPage() { deactivate(); }

void CameraPage::activate() { m_impl->activate(); }

void CameraPage::deactivate() { m_impl->deactivate(); }
