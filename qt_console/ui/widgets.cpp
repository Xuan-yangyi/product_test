#include "ui/widgets.h"

#include "ui/crash_guard.h"
#include "ui/theme.h"

#include <QAbstractItemView>
#include <QHeaderView>
#include <QPushButton>
#include <QStyle>
#include <QHBoxLayout>
#include <QPointer>
#include <QResizeEvent>
#include <QTimer>
#include <QVBoxLayout>

#include <memory>
#include <atomic>

PageHeader::PageHeader(const QString &title, QWidget *parent)
    : QWidget(parent) {
  auto *layout = new QHBoxLayout(this);
  layout->setContentsMargins(0, 0, 0, 0);
  layout->setSpacing(12);

  auto *texts = new QVBoxLayout();
  texts->setContentsMargins(0, 0, 0, 0);
  texts->setSpacing(2);
  m_title = new QLabel(title, this);
  m_title->setObjectName(QStringLiteral("pageTitle"));
  m_subtitle = new QLabel(this);
  m_subtitle->setObjectName(QStringLiteral("muted"));
  m_subtitle->hide();
  texts->addWidget(m_title);
  texts->addWidget(m_subtitle);

  m_actions = new QHBoxLayout();
  m_actions->setContentsMargins(0, 0, 0, 0);
  m_actions->setSpacing(12);

  layout->addLayout(texts);
  layout->addStretch(1);
  layout->addLayout(m_actions);
}

void PageHeader::setTitle(const QString &title) { m_title->setText(title); }

void PageHeader::setTitlePixelSize(int pixels) {
  if (pixels > 0)
    m_title->setStyleSheet(QStringLiteral("font-size:%1px;").arg(pixels));
}

void PageHeader::setSubtitle(const QString &subtitle) {
  m_subtitle->setText(subtitle);
  m_subtitle->setVisible(!subtitle.isEmpty());
}

void PageHeader::addAction(QWidget *action) {
  if (action) m_actions->addWidget(action);
}

Card::Card(const QString &title, QWidget *parent) : QFrame(parent) {
  setObjectName(QStringLiteral("card"));
  auto *layout = new QVBoxLayout(this);
  // Main uses el-card body padding 20px; keep the same breathing room.
  layout->setContentsMargins(20, 16, 20, 16);
  layout->setSpacing(12);

  m_header = new QWidget(this);
  auto *headerLayout = new QVBoxLayout(m_header);
  headerLayout->setContentsMargins(0, 0, 0, 0);
  headerLayout->setSpacing(8);
  m_title = new QLabel(title, m_header);
  m_title->setObjectName(QStringLiteral("cardTitle"));
  auto *divider = new QFrame(m_header);
  divider->setObjectName(QStringLiteral("cardDivider"));
  divider->setFrameShape(QFrame::HLine);
  divider->setFixedHeight(1);
  headerLayout->addWidget(m_title);
  headerLayout->addWidget(divider);
  m_header->setVisible(!title.isEmpty());
  layout->addWidget(m_header);

  auto *body = new QWidget(this);
  m_body = new QVBoxLayout(body);
  m_body->setContentsMargins(0, 0, 0, 0);
  m_body->setSpacing(10);
  layout->addWidget(body, 1);
}

void Card::setTitle(const QString &title) {
  m_title->setText(title);
  m_header->setVisible(!title.isEmpty());
}

void Card::addWidget(QWidget *widget) {
  if (widget) m_body->addWidget(widget);
}

StatusTag::StatusTag(Kind kind, const QString &text, QWidget *parent)
    : QLabel(text, parent) {
  setObjectName(QStringLiteral("statusTag"));
  setAlignment(Qt::AlignCenter);
  setSizePolicy(QSizePolicy::Maximum, QSizePolicy::Fixed);
  applyKind(kind);
}

void StatusTag::applyKind(Kind kind) {
  // 3 秒轮询会反复 setTextAndKind；样式不变时不再 unpolish/polish（swrast 下
  // 每次 polish 都会触发一次完整样式重算与重绘）。
  if (m_kindApplied && m_kind == kind) return;
  static const char *kinds[] = {"info", "success", "warning", "danger",
                                "primary"};
  const int index = static_cast<int>(kind);
  m_kind = kind;
  m_kindApplied = true;
  setProperty("tagKind", QString::fromLatin1(
                             kinds[(index >= 0 && index < 5) ? index : 0]));
  // Re-evaluate the QSS rule that depends on the dynamic property.
  style()->unpolish(this);
  style()->polish(this);
}

void StatusTag::setKind(Kind kind) { applyKind(kind); }

void StatusTag::setTextAndKind(const QString &text, Kind kind) {
  if (this->text() != text) setText(text);
  applyKind(kind);
}

EmptyState::EmptyState(const QString &text, QWidget *parent)
    : QWidget(parent) {
  auto *layout = new QVBoxLayout(this);
  layout->setContentsMargins(0, 24, 0, 24);
  layout->setSpacing(8);
  layout->setAlignment(Qt::AlignCenter);

  auto *mark = new QLabel(QStringLiteral("—"), this);
  mark->setAlignment(Qt::AlignCenter);
  mark->setStyleSheet(QStringLiteral("color:#909399; font-size:26px;"));
  m_text = new QLabel(text, this);
  m_text->setObjectName(QStringLiteral("emptyText"));
  m_text->setAlignment(Qt::AlignCenter);
  m_text->setWordWrap(true);

  layout->addStretch(1);
  layout->addWidget(mark);
  layout->addWidget(m_text);
  layout->addStretch(1);
}

void EmptyState::setText(const QString &text) { m_text->setText(text); }

SectionTitle::SectionTitle(const QString &text, QWidget *parent)
    : QLabel(text, parent) {
  setObjectName(QStringLiteral("sectionTitle"));
}

ElidedLabel::ElidedLabel(QWidget *parent) : QLabel(parent) {
  setWordWrap(false);
  setSizePolicy(QSizePolicy::Ignored, QSizePolicy::Preferred);
  setMinimumWidth(0);
}

ElidedLabel::ElidedLabel(const QString &text, QWidget *parent)
    : QLabel(parent) {
  setWordWrap(false);
  setSizePolicy(QSizePolicy::Ignored, QSizePolicy::Preferred);
  setMinimumWidth(0);
  setFullText(text);
}

void ElidedLabel::setFullText(const QString &text) {
  if (m_full == text) return;
  m_full = text;
  setToolTip(text);
  updateElide();
}

void ElidedLabel::resizeEvent(QResizeEvent *event) {
  QLabel::resizeEvent(event);
  updateElide();
}

void ElidedLabel::updateElide() {
  const int w = width();
  if (w <= 0 || m_full.isEmpty()) {
    QLabel::setText(m_full);
    return;
  }
  QLabel::setText(fontMetrics().elidedText(m_full, Qt::ElideRight, w - 2));
}

DataTable::DataTable(QWidget *parent) : QTableWidget(parent) {
  setAlternatingRowColors(true);
  setSelectionBehavior(QAbstractItemView::SelectRows);
  setSelectionMode(QAbstractItemView::SingleSelection);
  setEditTriggers(QAbstractItemView::NoEditTriggers);
  setWordWrap(false);
  setShowGrid(true);
  verticalHeader()->setVisible(false);
  verticalHeader()->setDefaultSectionSize(30);
  horizontalHeader()->setStretchLastSection(true);
  horizontalHeader()->setHighlightSections(false);
  setFocusPolicy(Qt::StrongFocus);
}

void DataTable::setHeaders(const QStringList &headers) {
  setColumnCount(headers.size());
  setHorizontalHeaderLabels(headers);
}

void DataTable::setRowCountSafe(int rows) {
  setRowCount(rows < 0 ? 0 : rows);
}

void DataTable::resizeToContents() {
  horizontalHeader()->setSectionResizeMode(QHeaderView::ResizeToContents);
}

void Toast::show(QWidget *anchor, const QString &text, bool error,
                 int milliseconds) {
  if (!anchor) return;
  QWidget *host = anchor->window();
  if (!host) host = anchor;

  auto *toast = new QLabel(text, host);
  toast->setAttribute(Qt::WA_TransparentForMouseEvents);
  toast->setAlignment(Qt::AlignCenter);
  toast->setWordWrap(true);
  toast->setStyleSheet(
      QStringLiteral("background-color:%1; color:#ffffff; border-radius:4px;"
                     "padding:8px 18px; font-size:13px;")
          .arg(error ? QString::fromLatin1(Theme::Danger)
                     : QString::fromLatin1(Theme::BgSecondary)));
  toast->adjustSize();
  const int margin = 28;
  toast->move((host->width() - toast->width()) / 2,
              host->height() - toast->height() - margin);
  toast->show();
  toast->raise();

  QPointer<QLabel> guard(toast);
  QTimer::singleShot(milliseconds, host, [guard]() {
    if (guard) guard->deleteLater();
  });
}

QLabel *mutedLabel(const QString &text, QWidget *parent) {
  auto *label = new QLabel(text, parent);
  label->setObjectName(QStringLiteral("muted"));
  return label;
}

void runAction(QPushButton *button, const QString &busyText,
               const QString &successText, QWidget *anchor,
               const std::function<void(ActionDone)> &request,
               const QString &failureLabel, int timeoutMs) {
  if (!request || (button && button->property("pt_action_busy").toBool()))
    return;
  CrashGuard::recordAction(
      QStringLiteral("按钮[%1] -> %2")
          .arg(button ? button->text() : QString(), busyText));
  QPointer<QPushButton> btn(button);
  QPointer<QWidget> host(anchor ? anchor : (button ? button->window() : nullptr));
  const QString oldText = button ? button->text() : QString();
  const bool oldEnabled = button ? button->isEnabled() : true;
  if (button) {
    button->setProperty("pt_action_busy", true);
    button->setText(busyText);
    button->setEnabled(false);
  }
  auto finished = std::make_shared<std::atomic_bool>(false);
  auto restore = [btn, busyText, oldText, oldEnabled]() {
    if (!btn) return;
    btn->setProperty("pt_action_busy", false);
    // 调用方若在请求期间主动改了文案，不要覆盖。
    if (btn->text() == busyText) btn->setText(oldText);
    btn->setEnabled(oldEnabled);
  };
  auto done = [host, successText, failureLabel, finished,
               restore](bool ok, const QString &error) {
    if (finished->exchange(true)) return;
    restore();
    QWidget *anchorWidget = host ? host.data() : nullptr;
    if (ok) {
      if (anchorWidget && !successText.isEmpty())
        Toast::show(anchorWidget, successText, false, 2500);
      return;
    }
    if (!anchorWidget) return;
    QString text = error.trimmed();
    if (text.isEmpty()) text = QStringLiteral("未知错误");
    QString kind;
    if (text.startsWith(QStringLiteral("HTTP "))) {
      kind = QStringLiteral("业务错误");
    } else if (text.startsWith(QStringLiteral("JSON:"))) {
      kind = QStringLiteral("响应错误");
    } else {
      kind = QStringLiteral("网络错误");
    }
    const QString prefix =
        failureLabel.isEmpty()
            ? kind
            : QStringLiteral("%1（%2）").arg(failureLabel, kind);
    Toast::show(anchorWidget,
                QStringLiteral("%1：%2").arg(prefix, text.left(300)), true,
                4000);
  };
  // 30 秒看门狗：request 任何分支漏调 done() 都不能让按钮永久卡在“处理中”。
  // timeoutMs=0 表示长任务显式关闭看门狗，由任务终态回调 done() 恢复。
  if (timeoutMs > 0) {
    QTimer::singleShot(timeoutMs,
                       [finished, restore, host, timeoutMs]() {
                         if (finished->exchange(true)) return;
                         restore();
                         if (!host) return;
                         Toast::show(
                             host.data(),
                             QStringLiteral("请求超时：%1 ms 无响应")
                                 .arg(timeoutMs),
                             true, 4000);
                       });
  }
  request(done);
}
