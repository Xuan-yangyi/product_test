#include "pages/sn_capture_page.h"

#include "api_client.h"
#include "ui/theme.h"
#include "ui/image_decode.h"
#include "ui/widgets.h"

#include <QDate>
#include <QDateEdit>
#include <QDialog>
#include <QGridLayout>
#include <QHBoxLayout>
#include <QJsonArray>
#include <QJsonObject>
#include <QLabel>
#include <QLineEdit>
#include <QMouseEvent>
#include <QNetworkAccessManager>
#include <QNetworkReply>
#include <QNetworkRequest>
#include <QPushButton>
#include <QScrollArea>
#include <QStackedWidget>
#include <QUrl>
#include <QVBoxLayout>
#include <QWheelEvent>

#include <functional>

namespace {

QString enc(const QString &value) {
  return QString::fromUtf8(QUrl::toPercentEncoding(value));
}

QString detailText(const QJsonDocument &doc, const QString &fallback) {
  const QJsonValue detail = doc.object().value(QStringLiteral("detail"));
  if (detail.isString() && !detail.toString().isEmpty())
    return detail.toString();
  QString message = fallback;
  const int brace = message.indexOf(QLatin1Char('{'));
  if (brace >= 0) {
    const QJsonDocument embedded =
        QJsonDocument::fromJson(message.mid(brace).toUtf8());
    const QJsonValue embeddedDetail =
        embedded.object().value(QStringLiteral("detail"));
    if (embeddedDetail.isString()) return embeddedDetail.toString();
  }
  return message.isEmpty() ? QStringLiteral("未知错误") : message;
}

QDateEdit *makeDateEdit(QWidget *parent) {
  auto *edit = new QDateEdit(parent);
  edit->setCalendarPopup(true);
  edit->setDisplayFormat(QStringLiteral("yyyy-MM-dd"));
  edit->setMinimumDate(QDate(2000, 1, 1));
  edit->setSpecialValueText(QStringLiteral("不限"));
  edit->setDate(edit->minimumDate());
  return edit;
}

QString dateValue(const QDateEdit *edit) {
  return edit->date() == edit->minimumDate()
             ? QString()
             : edit->date().toString(QStringLiteral("yyyy-MM-dd"));
}

// ISO "2026-09-11T14:26:01.059158" → "2026-09-11 14:26:01"
QString fmtTime(QString time) {
  if (time.isEmpty()) return QStringLiteral("-");
  time.replace(QLatin1Char('T'), QLatin1Char(' '));
  return time.left(19);
}

// CaptureItem.image_url 通常是 "/api/v1/captures/{id}/image"，而 ApiClient
// 的 base 已经带 /api/v1/，这里统一转换成后端相对路径再 resolve。
QString imagePath(const QString &url, int id) {
  if (url.isEmpty()) return QStringLiteral("captures/%1/image").arg(id);
  if (url.startsWith(QStringLiteral("http://")) ||
      url.startsWith(QStringLiteral("https://")))
    return url;
  QString path = url;
  if (path.startsWith(QStringLiteral("/api/v1/")))
    path = path.mid(8);
  while (path.startsWith(QLatin1Char('/'))) path.remove(0, 1);
  return path;
}

class ImageLabel : public QLabel {
 public:
  explicit ImageLabel(QWidget *parent = nullptr) : QLabel(parent) {
    setCursor(Qt::PointingHandCursor);
  }
  std::function<void()> onClick;

 protected:
  void mousePressEvent(QMouseEvent *event) override {
    if (onClick && event->button() == Qt::LeftButton) onClick();
    QLabel::mousePressEvent(event);
  }
};

class ZoomLabel : public QLabel {
 public:
  explicit ZoomLabel(QWidget *parent = nullptr) : QLabel(parent) {}

  void setSource(const QPixmap &pixmap) {
    m_source = pixmap;
    setAlignment(Qt::AlignCenter);
    resetZoom();
  }
  void resetZoom() {
    m_scale = 1.0;
    apply();
  }
  void zoomBy(double factor) {
    m_scale = qBound(0.05, m_scale * factor, 8.0);
    apply();
  }
  void fitInto(const QSize &size) {
    if (m_source.isNull() || size.isEmpty()) return;
    const double fx = double(size.width() - 8) / m_source.width();
    const double fy = double(size.height() - 8) / m_source.height();
    m_scale = qBound(0.05, qMin(fx, fy), 8.0);
    apply();
  }

 protected:
  void wheelEvent(QWheelEvent *event) override {
    zoomBy(event->angleDelta().y() > 0 ? 1.15 : 1.0 / 1.15);
    event->accept();
  }

 private:
  void apply() {
    if (m_source.isNull()) return;
    const QSize target(qMax(1, int(m_source.width() * m_scale)),
                       qMax(1, int(m_source.height() * m_scale)));
    setPixmap(m_source.scaled(target, Qt::KeepAspectRatio,
                              Qt::SmoothTransformation));
    setFixedSize(target);
  }

  QPixmap m_source;
  double m_scale = 1.0;
};

}  // namespace

SnCapturePage::SnCapturePage(ApiClient *api, QWidget *parent)
    : PageWidget(api, parent) {
  auto *layout = new QVBoxLayout(this);
  layout->setContentsMargins(20, 20, 20, 20);
  layout->setSpacing(12);
  layout->addWidget(new PageHeader(QStringLiteral("外观检测"), this));

  auto *toolbar = new QHBoxLayout();
  m_sn = new QLineEdit(this);
  m_sn->setPlaceholderText(QStringLiteral("输入 SN 搜索（留空看全部）"));
  m_sn->setClearButtonEnabled(true);
  m_sn->setFixedWidth(300);
  toolbar->addWidget(m_sn);
  m_start = makeDateEdit(this);
  m_end = makeDateEdit(this);
  toolbar->addWidget(m_start);
  toolbar->addWidget(mutedLabel(QStringLiteral("至"), this));
  toolbar->addWidget(m_end);
  auto *query = new QPushButton(QStringLiteral("查询"), this);
  query->setObjectName(QStringLiteral("primary"));
  toolbar->addWidget(query);
  toolbar->addStretch(1);
  m_summary = new QLabel(this);
  m_summary->setObjectName(QStringLiteral("muted"));
  toolbar->addWidget(m_summary);
  layout->addLayout(toolbar);

  m_stack = new QStackedWidget(this);
  m_empty = new EmptyState(QStringLiteral("暂无抓拍记录"), this);
  m_stack->addWidget(m_empty);

  m_gridHost = new QWidget(this);
  m_grid = new QGridLayout(m_gridHost);
  m_grid->setContentsMargins(0, 0, 0, 0);
  m_grid->setHorizontalSpacing(16);
  m_grid->setVerticalSpacing(16);
  m_grid->setAlignment(Qt::AlignTop | Qt::AlignLeft);
  for (int column = 0; column < 3; ++column)
    m_grid->setColumnStretch(column, 1);

  m_scroll = new QScrollArea(this);
  m_scroll->setWidgetResizable(true);
  m_scroll->setFrameShape(QFrame::NoFrame);
  m_scroll->setWidget(m_gridHost);
  m_stack->addWidget(m_scroll);
  layout->addWidget(m_stack, 1);

  m_images = new QNetworkAccessManager(this);

  connect(query, &QPushButton::clicked, this, &SnCapturePage::load);
  connect(m_sn, &QLineEdit::returnPressed, this, &SnCapturePage::load);
  // 日期改变后直接查询，和 Vue 的 @change 一致。
  connect(m_start, &QDateEdit::dateChanged, this, &SnCapturePage::load);
  connect(m_end, &QDateEdit::dateChanged, this, &SnCapturePage::load);
}

void SnCapturePage::activate() { load(); }

void SnCapturePage::deactivate() {}

void SnCapturePage::setPlaceholder(const QString &text) {
  m_empty->setText(text);
  m_stack->setCurrentWidget(m_empty);
}

void SnCapturePage::load() {
  QStringList params;
  const QString sn = m_sn->text().trimmed();
  if (!sn.isEmpty()) params << QStringLiteral("sn=") + enc(sn);
  const QString start = dateValue(m_start);
  const QString end = dateValue(m_end);
  if (!start.isEmpty()) params << QStringLiteral("start=") + enc(start);
  if (!end.isEmpty()) params << QStringLiteral("end=") + enc(end);
  // 后端 captures 接口的分页参数是 limit/offset（见 backend/api/captures.py）。
  params << QStringLiteral("limit=100") << QStringLiteral("offset=0");

  setPlaceholder(QStringLiteral("加载中…"));
  m_summary->setText(QStringLiteral("查询中…"));

  const int generation = ++m_generation;
  api()->get(QStringLiteral("captures?") + params.join(QLatin1Char('&')),
             [this, generation](const QJsonDocument &doc, bool ok,
                                const QString &error) {
               // 连续查询时只接受最后一次请求的结果。
               if (generation != m_generation) return;
               if (!ok) {
                 setPlaceholder(
                     QStringLiteral("加载失败：%1").arg(detailText(doc, error)));
                 m_summary->setText(QStringLiteral("加载失败"));
                 emit statusMessage(
                     QStringLiteral("抓拍查询失败：%1")
                         .arg(detailText(doc, error)),
                     true);
                 return;
               }
               const QJsonObject root = doc.object();
               const QJsonArray items =
                   root.value(QStringLiteral("items")).toArray();
               if (items.isEmpty()) {
                 setPlaceholder(QStringLiteral("暂无抓拍记录"));
                 m_summary->setText(QStringLiteral("共 0 条"));
                 return;
               }

               QVector<CapturePair> pairs;
               QHash<QString, int> index;
               for (const QJsonValue &value : items) {
                 const QJsonObject object = value.toObject();
                 CaptureItem item;
                 item.id = object.value(QStringLiteral("id")).toInt();
                 item.sn = object.value(QStringLiteral("sn")).toString();
                 item.score = object.value(QStringLiteral("score")).toDouble();
                 item.side = object.value(QStringLiteral("side")).toString();
                 item.capturedAt =
                     object.value(QStringLiteral("captured_at")).toString();
                 item.uploadedAt =
                     object.value(QStringLiteral("uploaded_at")).toString();
                 item.imageUrl =
                     object.value(QStringLiteral("image_url")).toString();
                 item.thumbUrl =
                     object.value(QStringLiteral("thumb_url")).toString();

                 const QString key =
                     item.sn + QLatin1Char('|') + item.capturedAt;
                 int pairIndex = index.value(key, -1);
                 if (pairIndex < 0) {
                   CapturePair pair;
                   pair.key = key;
                   pair.sn = item.sn;
                   pair.capturedAt = item.capturedAt;
                   pair.uploadedAt = item.uploadedAt;
                   pairs.append(pair);
                   pairIndex = pairs.size() - 1;
                   index.insert(key, pairIndex);
                 }
                 CapturePair &pair = pairs[pairIndex];
                 if (item.side == QStringLiteral("back")) {
                   pair.back = item;
                   pair.hasBack = true;
                 } else {
                   // 无 side 的旧数据当正面。
                   pair.front = item;
                   pair.hasFront = true;
                 }
               }
               for (CapturePair &pair : pairs) {
                 const CaptureItem &primary =
                     pair.hasFront ? pair.front : pair.back;
                 pair.score = primary.score;
                 pair.capturedAt = primary.capturedAt;
                 pair.uploadedAt = primary.uploadedAt;
               }

               rebuildGrid(pairs);
               m_summary->setText(
                   QStringLiteral("共 %1 条 · %2 组")
                       .arg(root.value(QStringLiteral("total"))
                                .toInt(items.size()))
                       .arg(pairs.size()));
               m_stack->setCurrentWidget(m_scroll);
             });
}

void SnCapturePage::rebuildGrid(const QVector<CapturePair> &pairs) {
  while (QLayoutItem *item = m_grid->takeAt(0)) {
    if (QWidget *widget = item->widget()) {
      widget->hide();
      widget->deleteLater();
    }
    delete item;
  }

  const int columns = 3;
  for (int i = 0; i < pairs.size(); ++i) {
    const CapturePair &pair = pairs.at(i);
    auto *card = new Card(QString(), m_gridHost);
    card->setMinimumWidth(360);

    auto *title = new QLabel(pair.sn, card);
    title->setStyleSheet(
        QStringLiteral("font-weight:700; font-size:16px; color:#ffffff;"));
    card->addWidget(title);
    auto *meta = new QLabel(
        QStringLiteral("score %1    %2")
            .arg(pair.score, 0, 'f', 3)
            .arg(fmtTime(pair.capturedAt.isEmpty() ? pair.uploadedAt
                                                   : pair.capturedAt)),
        card);
    meta->setObjectName(QStringLiteral("muted"));
    card->addWidget(meta);

    auto *sides = new QHBoxLayout();
    sides->setSpacing(8);
    auto addSide = [&](const QString &label, const CaptureItem &item,
                       bool present) {
      auto *column = new QVBoxLayout();
      column->setSpacing(4);
      auto *caption = new QLabel(label, card);
      caption->setAlignment(Qt::AlignCenter);
      caption->setObjectName(QStringLiteral("muted"));
      column->addWidget(caption);

      auto *image = new ImageLabel(card);
      image->setFixedSize(160, 90);
      image->setAlignment(Qt::AlignCenter);
      image->setStyleSheet(
          QStringLiteral("background-color:%1; border:1px solid %2; "
                         "border-radius:4px; color:%3;")
              .arg(QString::fromLatin1(Theme::BgSecondary),
                   QString::fromLatin1(Theme::Border),
                   QString::fromLatin1(Theme::Info)));
      if (!present) {
        image->setText(QStringLiteral("（暂无%1）").arg(label));
      } else {
        image->setText(QStringLiteral("加载中…"));
        requestImage(item, image, pair.sn);
      }
      column->addWidget(image, 0, Qt::AlignHCenter);
      return column;
    };
    sides->addLayout(addSide(QStringLiteral("正面"), pair.front, pair.hasFront));
    sides->addLayout(addSide(QStringLiteral("背面"), pair.back, pair.hasBack));
    card->body()->addLayout(sides);

    m_grid->addWidget(card, i / columns, i % columns);
  }
}

void SnCapturePage::requestImage(const CaptureItem &item, QLabel *label,
                                 const QString &sn) {
  auto *image = static_cast<ImageLabel *>(label);
  const int id = item.id;
  const auto cached = m_cache.constFind(id);
  if (cached != m_cache.constEnd()) {
    const QPixmap pixmap = cached.value();
    image->setPixmap(pixmap.scaled(image->size(), Qt::KeepAspectRatio,
                                   Qt::SmoothTransformation));
    image->onClick = [this, id, sn]() { requestFullImage(id, sn); };
    return;
  }

  m_waiters[id].append(QPointer<QLabel>(image));
  if (m_pending.contains(id)) return;
  m_pending.insert(id);

  // 网格只取缩略图：原图解成 QPixmap 是 ~14.7MB/张，100 条 x2 = 200 张 ≈ 2.5GB，
  // 2GB 的盒子直接 OOM —— 这就是点"外观检测"整页崩掉的原因。
  // 缩略图 360px 宽 ≈ 285KB/张，200 张 ≈ 57MB。
  const QString url = item.thumbUrl.isEmpty() ? item.imageUrl : item.thumbUrl;
  const QNetworkRequest request(api()->resolve(imagePath(url, id)));
  QNetworkReply *reply = m_images->get(request);
  connect(reply, &QNetworkReply::finished, this, [this, reply, id, sn]() {
    m_pending.remove(id);
    QPixmap pixmap;
    const bool transportOk = reply->error() == QNetworkReply::NoError;
    pixmap = QPixmap::fromImage(
        decodeImageBytes(transportOk ? reply->readAll() : QByteArray()));
    const bool ok = transportOk && !pixmap.isNull();
    if (ok) m_cache.insert(id, pixmap);
    const QVector<QPointer<QLabel>> waiters = m_waiters.take(id);
    for (const QPointer<QLabel> &waiter : waiters) {
      if (!waiter) continue;
      auto *image = static_cast<ImageLabel *>(waiter.data());
      if (!ok) {
        image->setText(QStringLiteral("图片加载失败"));
        continue;
      }
      image->setPixmap(pixmap.scaled(image->size(), Qt::KeepAspectRatio,
                                     Qt::SmoothTransformation));
      image->onClick = [this, id, sn]() { requestFullImage(id, sn); };
    }
    reply->deleteLater();
  });
}

void SnCapturePage::requestFullImage(int id, const QString &sn) {
  // 点开才拉原图：网格里只有缩略图，看清 SN 小字需要原分辨率。
  // 只保留最近一张（~14.7MB），避免翻几张就把内存攒起来。
  const auto cached = m_fullCache.constFind(id);
  if (cached != m_fullCache.constEnd()) {
    showImageDialog(cached.value(), sn);
    return;
  }
  if (m_fullPending.contains(id)) return;
  m_fullPending.insert(id);
  const QNetworkRequest request(
      api()->resolve(QStringLiteral("captures/%1/image").arg(id)));
  QNetworkReply *reply = m_images->get(request);
  connect(reply, &QNetworkReply::finished, this, [this, reply, id, sn]() {
    m_fullPending.remove(id);
    const bool ok = reply->error() == QNetworkReply::NoError;
    QPixmap pixmap = QPixmap::fromImage(
        decodeImageBytes(ok ? reply->readAll() : QByteArray()));
    reply->deleteLater();
    if (pixmap.isNull()) return;
    m_fullCache.clear();
    m_fullCache.insert(id, pixmap);
    showImageDialog(pixmap, sn);
  });
}

void SnCapturePage::showImageDialog(const QPixmap &pixmap, const QString &sn) {
  if (pixmap.isNull()) return;

  QDialog dialog(this);
  dialog.setWindowTitle(QStringLiteral("抓拍图片 - %1").arg(sn));
  dialog.resize(1000, 700);
  auto *layout = new QVBoxLayout(&dialog);
  layout->setContentsMargins(12, 12, 12, 12);
  layout->setSpacing(8);

  auto *bar = new QHBoxLayout();
  auto *zoomOut = new QPushButton(QStringLiteral("缩小"), &dialog);
  auto *zoomIn = new QPushButton(QStringLiteral("放大"), &dialog);
  auto *fit = new QPushButton(QStringLiteral("适应窗口"), &dialog);
  auto *actual = new QPushButton(QStringLiteral("原始大小"), &dialog);
  auto *close = new QPushButton(QStringLiteral("关闭"), &dialog);
  close->setObjectName(QStringLiteral("primary"));
  bar->addWidget(zoomOut);
  bar->addWidget(zoomIn);
  bar->addWidget(fit);
  bar->addWidget(actual);
  bar->addStretch(1);
  auto *hint = new QLabel(QStringLiteral("滚轮也可缩放"), &dialog);
  hint->setObjectName(QStringLiteral("muted"));
  bar->addWidget(hint);
  bar->addWidget(close);
  layout->addLayout(bar);

  auto *area = new QScrollArea(&dialog);
  area->setWidgetResizable(false);
  area->setAlignment(Qt::AlignCenter);
  auto *image = new ZoomLabel();
  image->setSource(pixmap);
  area->setWidget(image);
  layout->addWidget(area, 1);

  connect(zoomIn, &QPushButton::clicked, &dialog,
          [image]() { image->zoomBy(1.25); });
  connect(zoomOut, &QPushButton::clicked, &dialog,
          [image]() { image->zoomBy(1.0 / 1.25); });
  connect(fit, &QPushButton::clicked, &dialog,
          [image, area]() { image->fitInto(area->viewport()->size()); });
  connect(actual, &QPushButton::clicked, &dialog,
          [image]() { image->resetZoom(); });
  connect(close, &QPushButton::clicked, &dialog, &QDialog::accept);

  image->fitInto(QSize(960, 620));
  dialog.exec();
}
