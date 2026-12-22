#include "pages/device_page.h"

#include "api_client.h"
#include "ui/theme.h"
#include "ui/widgets.h"

#include <QFormLayout>
#include <QHBoxLayout>
#include <QHeaderView>
#include <QJsonArray>
#include <QJsonDocument>
#include <QLabel>
#include <QPushButton>
#include <QUrl>
#include <QVBoxLayout>

namespace {

QWidget *statusCell(const QString &text, StatusTag::Kind kind,
                    QWidget *parent) {
  auto *host = new QWidget(parent);
  auto *layout = new QHBoxLayout(host);
  layout->setContentsMargins(0, 0, 0, 0);
  layout->setAlignment(Qt::AlignCenter);
  layout->addWidget(new StatusTag(kind, text, host));
  return host;
}

QString textOrDash(const QString &text) {
  return text.isEmpty() ? QStringLiteral("-") : text;
}

}  // namespace

DevicePage::DevicePage(ApiClient *api, QWidget *parent)
    : PageWidget(api, parent) {
  auto *root = new QVBoxLayout(this);
  root->setContentsMargins(Theme::ContentPadding, Theme::ContentPadding,
                           Theme::ContentPadding, Theme::ContentPadding);
  root->setSpacing(16);

  auto *header = new PageHeader(QStringLiteral("设备管理"), this);
  auto *createModel = new QPushButton(QStringLiteral("新建产品型号"), this);
  createModel->setObjectName(QStringLiteral("primary"));
  header->addAction(createModel);
  root->addWidget(header);

  // ---------------- 串口 / 网络 ----------------
  auto *topRow = new QHBoxLayout();
  topRow->setSpacing(16);

  auto *serialCard = new Card(QStringLiteral("串口设备"), this);
  auto *serialBar = new QHBoxLayout();
  m_serialRefresh = new QPushButton(QStringLiteral("刷新"), serialCard);
  serialBar->addWidget(mutedLabel(QStringLiteral("扫描本机串口"), serialCard));
  serialBar->addStretch(1);
  serialBar->addWidget(m_serialRefresh);
  auto *serialBarHost = new QWidget(serialCard);
  serialBarHost->setLayout(serialBar);
  serialCard->addWidget(serialBarHost);

  m_serialTable = new DataTable(serialCard);
  m_serialTable->setHeaders({QStringLiteral("端口"),
                             QStringLiteral("描述"),
                             QStringLiteral("状态")});
  m_serialTable->horizontalHeader()->setStretchLastSection(true);
  m_serialTable->setMinimumHeight(240);
  serialCard->addWidget(m_serialTable);
  m_serialEmpty = new EmptyState(QStringLiteral("未发现串口设备"), serialCard);
  m_serialEmpty->hide();
  serialCard->addWidget(m_serialEmpty);
  topRow->addWidget(serialCard, 1);

  auto *networkCard = new Card(QStringLiteral("网络设备"), this);
  auto *networkBar = new QHBoxLayout();
  m_networkScan = new QPushButton(QStringLiteral("扫描"), networkCard);
  m_networkScan->setObjectName(QStringLiteral("primary"));
  networkBar->addWidget(
      mutedLabel(QStringLiteral("扫描配置网段内的在线设备"), networkCard));
  networkBar->addStretch(1);
  networkBar->addWidget(m_networkScan);
  auto *networkBarHost = new QWidget(networkCard);
  networkBarHost->setLayout(networkBar);
  networkCard->addWidget(networkBarHost);

  m_networkTable = new DataTable(networkCard);
  m_networkTable->setHeaders({QStringLiteral("IP 地址"),
                              QStringLiteral("主机名"),
                              QStringLiteral("状态")});
  m_networkTable->horizontalHeader()->setStretchLastSection(true);
  m_networkTable->setMinimumHeight(240);
  networkCard->addWidget(m_networkTable);
  m_networkEmpty =
      new EmptyState(QStringLiteral("点击“扫描”发现网络设备"), networkCard);
  networkCard->addWidget(m_networkEmpty);
  topRow->addWidget(networkCard, 1);
  root->addLayout(topRow, 1);

  // ---------------- 资源状态 / 设备详情 ----------------
  auto *bottomRow = new QHBoxLayout();
  bottomRow->setSpacing(16);

  auto *resourceCard = new Card(QStringLiteral("资源池状态"), this);
  auto *resourceForm = new QFormLayout();
  resourceForm->setHorizontalSpacing(18);
  resourceForm->setVerticalSpacing(8);
  m_totalPorts = new QLabel(QStringLiteral("0"), resourceCard);
  m_portsInUse = new QLabel(QStringLiteral("0"), resourceCard);
  m_portsAvailable = new QLabel(QStringLiteral("0"), resourceCard);
  resourceForm->addRow(mutedLabel(QStringLiteral("管理串口数")), m_totalPorts);
  resourceForm->addRow(mutedLabel(QStringLiteral("使用中")), m_portsInUse);
  resourceForm->addRow(mutedLabel(QStringLiteral("可用")), m_portsAvailable);
  auto *resourceHost = new QWidget(resourceCard);
  resourceHost->setLayout(resourceForm);
  resourceCard->addWidget(resourceHost);
  resourceCard->addWidget(mutedLabel(
      QStringLiteral("资源池当前仅上报串口资源（TPU/内存/磁盘由系统监控提供）"),
      resourceCard));
  bottomRow->addWidget(resourceCard, 1);

  m_infoCard = new Card(QStringLiteral("设备详情"), this);
  auto *infoForm = new QFormLayout();
  infoForm->setHorizontalSpacing(18);
  infoForm->setVerticalSpacing(8);
  m_infoIp = new QLabel(QStringLiteral("-"), m_infoCard);
  m_infoHostname = new QLabel(QStringLiteral("-"), m_infoCard);
  m_infoType = new QLabel(QStringLiteral("-"), m_infoCard);
  infoForm->addRow(mutedLabel(QStringLiteral("IP 地址")), m_infoIp);
  infoForm->addRow(mutedLabel(QStringLiteral("主机名")), m_infoHostname);
  infoForm->addRow(mutedLabel(QStringLiteral("设备类型")), m_infoType);
  auto *infoHost = new QWidget(m_infoCard);
  infoHost->setLayout(infoForm);
  m_infoCard->addWidget(infoHost);
  m_infoHint =
      new QLabel(QStringLiteral("点击上方网络设备查看详情"), m_infoCard);
  m_infoHint->setObjectName(QStringLiteral("muted"));
  m_infoCard->addWidget(m_infoHint);
  bottomRow->addWidget(m_infoCard, 1);

  root->addLayout(bottomRow);

  connect(createModel, &QPushButton::clicked, this, [this]() {
    emit navigate(Route::ProductModel, QJsonObject());
  });
  connect(m_serialRefresh, &QPushButton::clicked, this,
          [this]() { loadSerials(); });
  connect(m_networkScan, &QPushButton::clicked, this,
          [this]() { loadNetwork(); });
  connect(m_networkTable, &QTableWidget::cellClicked, this,
          [this](int row, int) {
            auto *item = m_networkTable->item(row, 0);
            if (!item) return;
            loadDeviceInfo(item->text());
          });
}

void DevicePage::activate() { refresh(); }

void DevicePage::deactivate() {}

void DevicePage::refresh() {
  loadSerials();
  loadResourceStatus();
  // 网段扫描耗时较长，等用户点击“扫描”再执行（与 main 一致）。
}

void DevicePage::loadSerials() {
  m_serialRefresh->setEnabled(false);
  m_serialEmpty->setText(QStringLiteral("正在扫描串口…"));
  m_serialEmpty->show();
  api()->get(QStringLiteral("devices/serials"),
             [this](const QJsonDocument &doc, bool ok, const QString &error) {
               m_serialRefresh->setEnabled(true);
               if (!ok || !doc.isObject()) {
                 applySerials(QJsonArray());
                 m_serialEmpty->setText(
                     QStringLiteral("串口扫描失败：%1").arg(error));
                 m_serialEmpty->show();
                 return;
               }
               applySerials(
                   doc.object().value(QStringLiteral("devices")).toArray());
             });
}

void DevicePage::applySerials(const QJsonArray &devices) {
  m_serialTable->setRowCountSafe(devices.size());
  for (int row = 0; row < devices.size(); ++row) {
    const QJsonObject device = devices.at(row).toObject();
    m_serialTable->setItem(
        row, 0,
        new QTableWidgetItem(
            device.value(QStringLiteral("port")).toString()));
    m_serialTable->setItem(
        row, 1,
        new QTableWidgetItem(
            textOrDash(device.value(QStringLiteral("description")).toString())));
    const bool inUse = device.value(QStringLiteral("in_use")).toBool();
    m_serialTable->setCellWidget(
        row, 2,
        statusCell(inUse ? QStringLiteral("使用中") : QStringLiteral("空闲"),
                   inUse ? StatusTag::Warning : StatusTag::Success,
                   m_serialTable));
  }
  if (devices.isEmpty()) {
    m_serialEmpty->setText(QStringLiteral("未发现串口设备"));
    m_serialEmpty->show();
  } else {
    m_serialEmpty->hide();
  }
}

void DevicePage::loadNetwork() {
  m_networkScan->setEnabled(false);
  m_networkEmpty->setText(
      QStringLiteral("正在扫描网段，可能需要 10~20 秒…"));
  m_networkEmpty->show();
  api()->get(QStringLiteral("devices/network"),
             [this](const QJsonDocument &doc, bool ok, const QString &error) {
               m_networkScan->setEnabled(true);
               if (!ok || !doc.isObject()) {
                 applyNetwork(QJsonArray());
                 m_networkEmpty->setText(
                     QStringLiteral("网络扫描失败：%1").arg(error));
                 m_networkEmpty->show();
                 return;
               }
               applyNetwork(
                   doc.object().value(QStringLiteral("devices")).toArray());
             });
}

void DevicePage::applyNetwork(const QJsonArray &devices) {
  m_networkTable->setRowCountSafe(devices.size());
  for (int row = 0; row < devices.size(); ++row) {
    const QJsonObject device = devices.at(row).toObject();
    m_networkTable->setItem(
        row, 0,
        new QTableWidgetItem(device.value(QStringLiteral("ip")).toString()));
    m_networkTable->setItem(
        row, 1,
        new QTableWidgetItem(
            textOrDash(device.value(QStringLiteral("hostname")).toString())));
    const bool online =
        device.value(QStringLiteral("status")).toString() ==
        QStringLiteral("online");
    m_networkTable->setCellWidget(
        row, 2,
        statusCell(online ? QStringLiteral("在线") : QStringLiteral("离线"),
                   online ? StatusTag::Success : StatusTag::Danger,
                   m_networkTable));
  }
  if (devices.isEmpty()) {
    m_networkEmpty->setText(QStringLiteral("未发现网络设备"));
    m_networkEmpty->show();
  } else {
    m_networkEmpty->hide();
  }
}

void DevicePage::loadResourceStatus() {
  api()->get(QStringLiteral("resource-pool/status"),
             [this](const QJsonDocument &doc, bool ok, const QString &) {
               if (!ok || !doc.isObject()) return;
               const QJsonObject status = doc.object();
               m_totalPorts->setText(QString::number(
                   status.value(QStringLiteral("total_managed_ports")).toInt()));
               m_portsInUse->setText(QString::number(
                   status.value(QStringLiteral("ports_in_use")).toInt()));
               m_portsAvailable->setText(QString::number(
                   status.value(QStringLiteral("ports_available")).toInt()));
             });
}

void DevicePage::loadDeviceInfo(const QString &ip) {
  if (ip.isEmpty()) return;
  m_selectedIp = ip;
  m_infoHint->setText(QStringLiteral("正在获取 %1 的设备信息…").arg(ip));
  const QString encoded = QString::fromUtf8(QUrl::toPercentEncoding(ip));
  api()->get(QStringLiteral("devices/network/") + encoded +
                 QStringLiteral("/info"),
             [this, ip](const QJsonDocument &doc, bool ok,
                        const QString &error) {
               if (!ok || !doc.isObject()) {
                 m_infoHint->setText(
                     QStringLiteral("获取设备信息失败：%1").arg(error));
                 return;
               }
               const QJsonObject device =
                   doc.object().value(QStringLiteral("device")).toObject();
               m_infoIp->setText(textOrDash(
                   device.value(QStringLiteral("ip")).toString().isEmpty()
                       ? ip
                       : device.value(QStringLiteral("ip")).toString()));
               m_infoHostname->setText(textOrDash(
                   device.value(QStringLiteral("hostname")).toString()));
               m_infoType->setText(textOrDash(
                   device.value(QStringLiteral("device_type")).toString()));
               m_infoHint->setText(
                   QStringLiteral("已加载 %1 的设备信息").arg(ip));
             });
}
