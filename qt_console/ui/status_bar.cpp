#include "ui/status_bar.h"

#include "api_client.h"
#include "ui/theme.h"

#include <QDateTime>
#include <QHBoxLayout>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLabel>
#include <QTimer>

namespace {
QLabel *divider(QWidget *parent) {
  auto *label = new QLabel(QStringLiteral("|"), parent);
  label->setObjectName(QStringLiteral("subtle"));
  label->setStyleSheet(QStringLiteral("color:#2a2a4a;"));
  return label;
}
}  // namespace

StatusBar::StatusBar(ApiClient *api, QWidget *parent)
    : QWidget(parent), m_api(api) {
  setObjectName(QStringLiteral("statusBar"));
  setFixedHeight(Theme::StatusBarHeight);

  auto *layout = new QHBoxLayout(this);
  layout->setContentsMargins(16, 0, 16, 0);
  layout->setSpacing(8);

  m_dot = new QLabel(this);
  m_dot->setFixedSize(8, 8);
  m_dot->setStyleSheet(
      QStringLiteral("background-color:#909399; border-radius:4px;"));
  m_system = new QLabel(QStringLiteral("系统连接中..."), this);
  m_system->setObjectName(QStringLiteral("muted"));
  m_serials = new QLabel(QStringLiteral("串口: 0 可用"), this);
  m_serials->setObjectName(QStringLiteral("muted"));
  m_running = new QLabel(QStringLiteral("运行中: 0"), this);
  m_running->setObjectName(QStringLiteral("muted"));

  layout->addWidget(m_dot);
  layout->addWidget(m_system);
  layout->addWidget(divider(this));
  layout->addWidget(m_serials);
  layout->addWidget(divider(this));
  layout->addWidget(m_running);
  layout->addSpacing(12);
  m_message = new QLabel(this);
  m_message->setObjectName(QStringLiteral("subtle"));
  m_message->hide();
  layout->addWidget(m_message);
  layout->addStretch(1);

  m_time = new QLabel(this);
  m_time->setObjectName(QStringLiteral("muted"));
  layout->addWidget(m_time);

  m_clockTimer = new QTimer(this);
  // Every clock tick damages the status bar and, on EGLFS/LLVMpipe, forces a
  // full-screen composite (~0.5 s at 2560x1440).  Allow a slower cadence for
  // panels where the 1 s repaint makes the UI feel sluggish.
  bool clockOk = false;
  int clockMs = qEnvironmentVariableIntValue("PT_CLOCK_INTERVAL_MS", &clockOk);
  if (!clockOk || clockMs < 1000) clockMs = 1000;
  m_clockTimer->setInterval(clockMs);
  // A seconds display only makes sense while ticking every second; with a
  // slower cadence show minutes to avoid visibly jumping seconds.
  if (clockMs >= 5000)
    m_clockFormat = QStringLiteral("yyyy-MM-dd HH:mm");
  connect(m_clockTimer, &QTimer::timeout, this, &StatusBar::tick);
  m_clockTimer->start();
  tick();

  m_healthTimer = new QTimer(this);
  m_healthTimer->setInterval(10000);
  connect(m_healthTimer, &QTimer::timeout, this, &StatusBar::refreshHealth);
  m_healthTimer->start();

  m_serialTimer = new QTimer(this);
  m_serialTimer->setInterval(30000);
  connect(m_serialTimer, &QTimer::timeout, this, &StatusBar::refreshSerials);
  m_serialTimer->start();

  m_runningTimer = new QTimer(this);
  m_runningTimer->setInterval(10000);
  connect(m_runningTimer, &QTimer::timeout, this, &StatusBar::refreshRunning);
  m_runningTimer->start();

  m_messageTimer = new QTimer(this);
  m_messageTimer->setSingleShot(true);
  m_messageTimer->setInterval(4000);
  connect(m_messageTimer, &QTimer::timeout, m_message, &QLabel::hide);

  refreshHealth();
  refreshSerials();
  refreshRunning();
}

void StatusBar::tick() {
  m_time->setText(QDateTime::currentDateTime().toString(m_clockFormat));
}

void StatusBar::setOnline(bool online) {
  m_online = online;
  m_dot->setStyleSheet(
      QStringLiteral("background-color:%1; border-radius:4px;")
          .arg(online ? QString::fromLatin1(Theme::Success)
                      : QString::fromLatin1(Theme::Danger)));
  m_system->setText(online ? QStringLiteral("系统正常")
                           : QStringLiteral("后端离线"));
}

void StatusBar::refreshHealth() {
  m_api->getWithStatus(
      QStringLiteral("../health"),
      [this](const QJsonDocument &doc, bool ok, const QString &, int) {
        const QJsonObject obj = doc.object();
        const bool online =
            ok && (obj.value(QStringLiteral("status")).toString() ==
                       QStringLiteral("ok") ||
                   obj.contains(QStringLiteral("version")));
        setOnline(online);
        emit healthChanged(online,
                           obj.value(QStringLiteral("version")).toString());
      });
}

void StatusBar::refreshSerials() {
  m_api->get(QStringLiteral("devices/serials"),
             [this](const QJsonDocument &doc, bool ok, const QString &) {
               if (!ok) return;
               const int count =
                   doc.object().value(QStringLiteral("devices")).toArray().size();
               m_serials->setText(
                   QStringLiteral("串口: %1 可用").arg(count));
             });
}

void StatusBar::refreshRunning() {
  m_api->get(QStringLiteral("production/loop/tasks"),
             [this](const QJsonDocument &doc, bool ok, const QString &) {
               if (!ok) return;
               int running = 0;
               for (const QJsonValue &value :
                    doc.object().value(QStringLiteral("items")).toArray()) {
                 const QJsonObject task = value.toObject();
                 if (task.value(QStringLiteral("status")).toString() ==
                     QStringLiteral("running"))
                   ++running;
               }
               m_running->setText(QStringLiteral("运行中: %1").arg(running));
             });
}

void StatusBar::setMessage(const QString &text, bool error) {
  if (text.isEmpty()) {
    m_message->hide();
    return;
  }
  m_message->setText(text);
  m_message->setStyleSheet(
      QStringLiteral("color:%1; font-size:12px;")
          .arg(error ? QString::fromLatin1(Theme::Danger)
                     : QString::fromLatin1(Theme::Success)));
  m_message->show();
  m_messageTimer->start();
}
