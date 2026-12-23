#include "ui/status_bar.h"

#include "api_client.h"
#include "ui/network_info.h"
#include "ui/theme.h"
#include "ui/widgets.h"

#include <QDateTime>
#include <QDialog>
#include <QDialogButtonBox>
#include <QHeaderView>
#include <QHostInfo>
#include <QHBoxLayout>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QPushButton>
#include <QTableWidgetItem>
#include <QLabel>
#include <QPointer>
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
  layout->addWidget(divider(this));
  m_network = new QPushButton(this);
  m_network->setObjectName(QStringLiteral("statusLink"));
  m_network->setFlat(true);
  m_network->setCursor(Qt::PointingHandCursor);
  m_network->setToolTip(QStringLiteral("点击查看本机网口详情"));
  layout->addWidget(m_network);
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

  m_networkTimer = new QTimer(this);
  m_networkTimer->setInterval(10000);
  connect(m_networkTimer, &QTimer::timeout, this, &StatusBar::refreshNetwork);
  m_networkTimer->start();
  refreshNetwork();
  connect(m_network, &QPushButton::clicked, this,
          &StatusBar::showNetworkDialog);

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

void StatusBar::refreshNetwork() {
  QVector<LocalInterfaceInfo> interfaces = localInterfaces();
  QVector<LocalInterfaceInfo> eth;
  for (const LocalInterfaceInfo &info : interfaces) {
    if (info.name.startsWith(QStringLiteral("eth"))) eth.append(info);
  }
  if (!eth.isEmpty()) interfaces = eth;

  QStringList parts;
  QStringList tips;
  bool allOk = true;
  for (const LocalInterfaceInfo &info : interfaces) {
    const QString address =
        info.ipv4.isEmpty() ? QStringLiteral("无 IP") : info.ipv4;
    parts << QStringLiteral("%1 %2 %3")
                 .arg(info.name, address,
                      info.running ? QStringLiteral("↑")
                                   : QStringLiteral("↓"));
    allOk = allOk && info.running;
    tips << QStringLiteral("%1  %2/%3  链路:%4  MAC:%5  RX:%6  TX:%7")
                .arg(info.name, address,
                     info.netmask.isEmpty() ? QStringLiteral("-")
                                            : info.netmask,
                     info.running ? QStringLiteral("up") : QStringLiteral("down"),
                     info.mac.isEmpty() ? QStringLiteral("-") : info.mac,
                     formatByteCount(info.rxBytes),
                     formatByteCount(info.txBytes));
  }
  if (parts.isEmpty()) {
    parts << QStringLiteral("无网络接口");
    allOk = false;
  }
  const QString summary =
      QStringLiteral("网络  %1").arg(parts.join(QStringLiteral(" · ")));
  if (summary != m_lastNetworkSummary) {
    m_lastNetworkSummary = summary;
    m_network->setText(summary);
  }
  if (allOk != m_networkOk) {
    m_networkOk = allOk;
    m_network->setStyleSheet(
        QStringLiteral("color:%1;")
            .arg(QString::fromLatin1(allOk ? Theme::TextSecondary
                                           : Theme::Warning)));
  }
  m_network->setToolTip(tips.join(QStringLiteral("\n")) +
                        QStringLiteral("\n\n点击查看本机网口详情"));
  if (!m_networkLogged) {
    m_networkLogged = true;
    qInfo() << "StatusBar network:" << summary;
  }
}

void StatusBar::showNetworkDialog() {
  QDialog dialog(this);
  dialog.setWindowTitle(QStringLiteral("本机网络状态"));
  dialog.resize(760, 360);
  auto *layout = new QVBoxLayout(&dialog);
  layout->setContentsMargins(18, 16, 18, 14);
  layout->setSpacing(10);

  auto *host = new QLabel(
      QStringLiteral("主机：%1 ｜ 后端：%2")
          .arg(QHostInfo::localHostName(),
               m_online ? QStringLiteral("在线") : QStringLiteral("离线")),
      &dialog);
  host->setObjectName(QStringLiteral("muted"));
  layout->addWidget(host);

  auto *table = new DataTable(&dialog);
  table->setHeaders({QStringLiteral("网口"), QStringLiteral("IP 地址"),
                     QStringLiteral("掩码"), QStringLiteral("MAC"),
                     QStringLiteral("链路"), QStringLiteral("接收"),
                     QStringLiteral("发送")});
  table->horizontalHeader()->setSectionResizeMode(1, QHeaderView::Stretch);
  table->horizontalHeader()->setSectionResizeMode(3, QHeaderView::Stretch);
  table->setColumnWidth(0, 80);
  table->setColumnWidth(2, 130);
  table->setColumnWidth(4, 70);
  table->setColumnWidth(5, 90);
  table->setColumnWidth(6, 90);
  layout->addWidget(table, 1);

  QPointer<QDialog> guard(&dialog);
  auto fill = [table]() {
    const QVector<LocalInterfaceInfo> interfaces = localInterfaces();
    table->setUpdatesEnabled(false);
    table->setRowCountSafe(interfaces.size());
    for (int row = 0; row < interfaces.size(); ++row) {
      const LocalInterfaceInfo &info = interfaces.at(row);
      table->setItem(row, 0, new QTableWidgetItem(info.name));
      table->setItem(row, 1,
                     new QTableWidgetItem(
                         info.ipv4.isEmpty() ? QStringLiteral("-") : info.ipv4));
      table->setItem(row, 2,
                     new QTableWidgetItem(
                         info.netmask.isEmpty() ? QStringLiteral("-")
                                                : info.netmask));
      table->setItem(row, 3,
                     new QTableWidgetItem(
                         info.mac.isEmpty() ? QStringLiteral("-") : info.mac));
      auto *link = new QTableWidgetItem(
          info.running ? QStringLiteral("up") : QStringLiteral("down"));
      link->setForeground(QColor(QString::fromLatin1(
          info.running ? Theme::Success : Theme::Danger)));
      table->setItem(row, 4, link);
      table->setItem(row, 5,
                     new QTableWidgetItem(formatByteCount(info.rxBytes)));
      table->setItem(row, 6,
                     new QTableWidgetItem(formatByteCount(info.txBytes)));
    }
    table->setUpdatesEnabled(true);
  };
  fill();

  auto *buttons = new QDialogButtonBox(&dialog);
  auto *refresh = buttons->addButton(QStringLiteral("刷新"),
                                     QDialogButtonBox::ActionRole);
  buttons->addButton(QStringLiteral("关闭"), QDialogButtonBox::RejectRole);
  connect(buttons, &QDialogButtonBox::rejected, &dialog, &QDialog::reject);
  connect(refresh, &QPushButton::clicked, &dialog, [fill]() { fill(); });
  layout->addWidget(buttons);
  dialog.exec();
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
