#include "pages/aging_page.h"

#include "api_client.h"
#include "ui/charts.h"
#include "ui/dialogs.h"
#include "ui/product_line.h"
#include "ui/theme.h"
#include "ui/widgets.h"

#include <QCheckBox>
#include <QColor>
#include <QComboBox>
#include <QDialog>
#include <QFileDialog>
#include <QFont>
#include <QFrame>
#include <QGridLayout>
#include <QHBoxLayout>
#include <QHeaderView>
#include <QDateTime>
#include <QJsonArray>
#include <QJsonDocument>
#include <QLabel>
#include <QMessageBox>
#include <QLayoutItem>
#include <QLineEdit>
#include <QPlainTextEdit>
#include <QProgressBar>
#include <QPointer>
#include <QPushButton>
#include <QScrollArea>
#include <QSpinBox>
#include <QStackedWidget>
#include <QTableWidgetItem>
#include <QTextBrowser>
#include <QTimer>
#include <QUrlQuery>
#include <QVBoxLayout>

#include <algorithm>
#include <cmath>
#include <limits>
#include <memory>

namespace {

QString statusText(const QString &status) {
  if (status == QStringLiteral("running")) return QStringLiteral("运行中");
  if (status == QStringLiteral("completed")) return QStringLiteral("完成");
  if (status == QStringLiteral("failed")) return QStringLiteral("失败");
  if (status == QStringLiteral("stopped")) return QStringLiteral("已停止");
  if (status == QStringLiteral("pending")) return QStringLiteral("等待");
  if (status == QStringLiteral("interrupted")) return QStringLiteral("已中断");
  return status.isEmpty() ? QStringLiteral("未知") : status;
}

StatusTag::Kind kindFor(const QString &status) {
  if (status == QStringLiteral("running")) return StatusTag::Warning;
  if (status == QStringLiteral("completed")) return StatusTag::Success;
  if (status == QStringLiteral("failed")) return StatusTag::Danger;
  if (status == QStringLiteral("interrupted")) return StatusTag::Warning;
  return StatusTag::Info;
}

QWidget *makeRow(QWidget *parent, QHBoxLayout **layout) {
  auto *host = new QWidget(parent);
  auto *row = new QHBoxLayout(host);
  row->setContentsMargins(0, 0, 0, 0);
  row->setSpacing(8);
  if (layout) *layout = row;
  return host;
}

bool isTerminalStatus(const QString &status) {
  return status == QStringLiteral("completed") ||
         status == QStringLiteral("failed") ||
         status == QStringLiteral("stopped") ||
         status == QStringLiteral("unknown");
}

}  // namespace

AgingPage::AgingPage(ApiClient *api, QWidget *parent) : PageWidget(api, parent) {
  m_line = loadProductLine();
  buildUi();
  attachActions();
  updateParamsForLine();
  updateButtons();
  connect(m_clusterTimer, &QTimer::timeout, this,
          &AgingPage::refreshAllClusters);
  connect(m_chartTimer, &QTimer::timeout, this, &AgingPage::refreshCharts);
}

bool AgingPage::isCv84x6() const {
  return m_line == ProductLine::X2 || m_line == ProductLine::SM13;
}

QString AgingPage::productModelOf(ProductLine line) const {
  switch (line) {
    case ProductLine::Athena2:
      return QStringLiteral("SE9");
    case ProductLine::X2:
      return QStringLiteral("SE13");
    case ProductLine::SM13:
      return QStringLiteral("SM13");
  }
  return QStringLiteral("SM13");
}

bool AgingPage::parseIp(const QString &text, quint32 *value) {
  const QStringList parts = text.trimmed().split(QLatin1Char('.'));
  if (parts.size() != 4) return false;
  quint32 result = 0;
  for (const QString &part : parts) {
    bool ok = false;
    const int number = part.toInt(&ok);
    if (!ok || number < 0 || number > 255) return false;
    result = (result << 8) | static_cast<quint32>(number);
  }
  if (value) *value = result;
  return true;
}

QString AgingPage::ipToString(quint32 value) {
  return QStringLiteral("%1.%2.%3.%4")
      .arg((value >> 24) & 0xff)
      .arg((value >> 16) & 0xff)
      .arg((value >> 8) & 0xff)
      .arg(value & 0xff);
}

void AgingPage::buildUi() {
  auto *root = new QVBoxLayout(this);
  root->setContentsMargins(20, 20, 20, 20);
  root->setSpacing(16);
  root->addWidget(new PageHeader(QStringLiteral("老化测试"), this));

  auto *scroll = new QScrollArea(this);
  scroll->setWidgetResizable(true);
  scroll->setFrameShape(QFrame::NoFrame);
  auto *content = new QWidget(scroll);
  auto *layout = new QVBoxLayout(content);
  layout->setContentsMargins(0, 0, 4, 0);
  layout->setSpacing(16);
  scroll->setWidget(content);
  root->addWidget(scroll, 1);

  // ---- IP 段扫描 ----
  auto *scanCard = new Card(QStringLiteral("IP 段扫描"), content);
  QHBoxLayout *scanRow = nullptr;
  QWidget *scanHost = makeRow(scanCard, &scanRow);
  scanRow->addWidget(new QLabel(QStringLiteral("起始 IP"), scanHost));
  m_startIp = new QLineEdit(QStringLiteral("10.80.40.1"), scanHost);
  m_startIp->setPlaceholderText(QStringLiteral("10.80.40.1"));
  m_startIp->setFixedWidth(150);
  scanRow->addWidget(m_startIp);
  scanRow->addWidget(new QLabel(QStringLiteral("结束 IP"), scanHost));
  m_endIp = new QLineEdit(QStringLiteral("10.80.40.254"), scanHost);
  m_endIp->setPlaceholderText(QStringLiteral("10.80.40.254"));
  m_endIp->setFixedWidth(150);
  scanRow->addWidget(m_endIp);
  m_scanButton = new QPushButton(QStringLiteral("扫描设备"), scanHost);
  m_scanButton->setObjectName(QStringLiteral("primary"));
  scanRow->addWidget(m_scanButton);
  scanRow->addStretch(1);
  scanCard->addWidget(scanHost);
  m_scanHint =
      mutedLabel(QStringLiteral("扫描局域网内的设备（通过 ping 检测在线状态）"),
                 scanCard);
  m_scanHint->setWordWrap(true);
  scanCard->addWidget(m_scanHint);
  layout->addWidget(scanCard);

  // ---- 发现的设备 ----
  m_deviceCard = new Card(QStringLiteral("发现设备"), content);
  QHBoxLayout *deviceRow = nullptr;
  QWidget *deviceHost = makeRow(m_deviceCard, &deviceRow);
  deviceRow->addStretch(1);
  m_selectAllButton = new QPushButton(QStringLiteral("全选"), deviceHost);
  deviceRow->addWidget(m_selectAllButton);
  m_deviceCard->addWidget(deviceHost);

  m_deviceTable = new DataTable(m_deviceCard);
  m_deviceTable->setHeaders({QStringLiteral(""), QStringLiteral("IP 地址"),
                             QStringLiteral("设备类型"),
                             QStringLiteral("SDK 版本"),
                             QStringLiteral("状态")});
  m_deviceTable->setMinimumHeight(180);
  m_deviceTable->horizontalHeader()->setSectionResizeMode(
      0, QHeaderView::Fixed);
  m_deviceTable->setColumnWidth(0, 42);
  m_deviceTable->horizontalHeader()->setSectionResizeMode(
      1, QHeaderView::Fixed);
  m_deviceTable->setColumnWidth(1, 150);
  m_deviceTable->horizontalHeader()->setSectionResizeMode(
      2, QHeaderView::Stretch);
  m_deviceTable->horizontalHeader()->setSectionResizeMode(
      3, QHeaderView::Fixed);
  m_deviceTable->setColumnWidth(3, 110);
  m_deviceTable->horizontalHeader()->setSectionResizeMode(
      4, QHeaderView::Fixed);
  m_deviceTable->setColumnWidth(4, 90);
  m_deviceCard->addWidget(m_deviceTable);
  m_deviceEmpty = new EmptyState(QStringLiteral("尚未扫描设备"), m_deviceCard);
  m_deviceCard->addWidget(m_deviceEmpty);
  layout->addWidget(m_deviceCard);

  // ---- 老化参数 ----
  auto *paramsCard = new Card(QStringLiteral("老化参数"), content);
  QHBoxLayout *paramsRow = nullptr;
  QWidget *paramsHost = makeRow(paramsCard, &paramsRow);
  paramsRow->addWidget(new QLabel(QStringLiteral("老化时间"), paramsHost));
  m_agingValue = new QSpinBox(paramsHost);
  m_agingValue->setRange(1, 99999);
  m_agingValue->setValue(24);
  m_agingValue->setFixedWidth(110);
  paramsRow->addWidget(m_agingValue);
  m_agingUnit = new QComboBox(paramsHost);
  m_agingUnit->addItem(QStringLiteral("分钟"), 60);
  m_agingUnit->addItem(QStringLiteral("小时"), 3600);
  m_agingUnit->setCurrentIndex(1);
  m_agingUnit->setFixedWidth(90);
  paramsRow->addWidget(m_agingUnit);
  paramsRow->addWidget(new QLabel(QStringLiteral("循环次数"), paramsHost));
  m_loop = new QSpinBox(paramsHost);
  m_loop->setRange(0, 9999);
  m_loop->setValue(1);
  m_loop->setFixedWidth(100);
  paramsRow->addWidget(m_loop);
  paramsRow->addWidget(new QLabel(QStringLiteral("重启次数"), paramsHost));
  m_reboot = new QSpinBox(paramsHost);
  m_reboot->setRange(0, 999);
  m_reboot->setValue(0);
  m_reboot->setFixedWidth(100);
  paramsRow->addWidget(m_reboot);
  m_writeOem = new QCheckBox(QStringLiteral("写入 OEM"), paramsHost);
  paramsRow->addWidget(m_writeOem);
  m_startButton = new QPushButton(QStringLiteral("开始老化测试"), paramsHost);
  m_startButton->setObjectName(QStringLiteral("primary"));
  paramsRow->addWidget(m_startButton);
  m_historyButton = new QPushButton(QStringLiteral("老化历史"), paramsHost);
  paramsRow->addWidget(m_historyButton);
  paramsRow->addStretch(1);
  paramsCard->addWidget(paramsHost);
  m_paramsHint = mutedLabel(QString(), paramsCard);
  m_paramsHint->setWordWrap(true);
  paramsCard->addWidget(m_paramsHint);
  layout->addWidget(paramsCard);

  // ---- 集群状态 ----
  m_clusterCard = new Card(QStringLiteral("集群状态"), content);
  m_clusterEmpty =
      new EmptyState(QStringLiteral("暂无集群任务"), m_clusterCard);
  m_clusterCard->addWidget(m_clusterEmpty);
  m_clusterHost = new QWidget(m_clusterCard);
  m_clusterLayout = new QVBoxLayout(m_clusterHost);
  m_clusterLayout->setContentsMargins(0, 0, 0, 0);
  m_clusterLayout->setSpacing(12);
  m_clusterCard->addWidget(m_clusterHost);
  layout->addWidget(m_clusterCard);

  // ---- 图表弹窗（点击节点「查看曲线」时弹出，不再占用页面底部）----
  m_chartDialog = new QDialog(this);
  m_chartDialog->setWindowTitle(QStringLiteral("设备曲线"));
  m_chartDialog->resize(940, 700);
  auto *chartDialogLayout = new QVBoxLayout(m_chartDialog);
  chartDialogLayout->setContentsMargins(12, 12, 12, 12);
  chartDialogLayout->setSpacing(8);

  m_chartCard = new Card(QStringLiteral("设备曲线"), m_chartDialog);
  m_chartTitle = mutedLabel(QStringLiteral("未选择设备节点"), m_chartCard);
  m_chartCard->addWidget(m_chartTitle);
  m_tempSummary = mutedLabel(QString(), m_chartCard);
  m_chartCard->addWidget(m_tempSummary);
  m_tempStack = new QStackedWidget(m_chartCard);
  m_tempStack->setMinimumHeight(240);
  m_tempEmpty = new EmptyState(
      QStringLiteral("请选择设备节点查看多指标曲线"), m_tempStack);
  m_tempChart = new AgingMetricsChart(m_tempStack);
  m_tempStack->addWidget(m_tempEmpty);
  m_tempStack->addWidget(m_tempChart);
  m_tempStack->setCurrentWidget(m_tempEmpty);
  m_chartCard->addWidget(m_tempStack);

  m_loopSummary = mutedLabel(QString(), m_chartCard);
  m_chartCard->addWidget(m_loopSummary);
  m_loopStack = new QStackedWidget(m_chartCard);
  m_loopStack->setMinimumHeight(240);
  m_loopEmpty = new EmptyState(
      QStringLiteral("请选择设备节点查看每轮耗时"), m_loopStack);
  m_loopChart = new LoopTimingChart(m_loopStack);
  m_loopStack->addWidget(m_loopEmpty);
  m_loopStack->addWidget(m_loopChart);
  m_loopStack->setCurrentWidget(m_loopEmpty);
  m_chartCard->addWidget(m_loopStack);

  chartDialogLayout->addWidget(m_chartCard);

  auto *chartButtons = new QHBoxLayout();
  chartButtons->addStretch(1);
  auto *refreshChart = new QPushButton(QStringLiteral("刷新"), m_chartDialog);
  refreshChart->setObjectName(QStringLiteral("small"));
  connect(refreshChart, &QPushButton::clicked, this,
          [this]() { refreshCharts(); });
  chartButtons->addWidget(refreshChart);
  auto *closeChart = new QPushButton(QStringLiteral("关闭"), m_chartDialog);
  closeChart->setObjectName(QStringLiteral("primary"));
  connect(closeChart, &QPushButton::clicked, m_chartDialog, &QDialog::reject);
  chartButtons->addWidget(closeChart);
  chartDialogLayout->addLayout(chartButtons);

  m_chartDialog->hide();
  connect(m_chartDialog, &QDialog::finished, this, [this]() {
    if (m_chartTimer) m_chartTimer->stop();
  });

  layout->addStretch(1);

  m_clusterTimer = new QTimer(this);
  m_clusterTimer->setInterval(5000);
  m_chartTimer = new QTimer(this);
  m_chartTimer->setInterval(5000);

  rebuildDeviceTable();
  updateClusterEmptyState();
}

void AgingPage::attachActions() {
  connect(m_scanButton, &QPushButton::clicked, this, &AgingPage::scanIpRange);
  connect(m_selectAllButton, &QPushButton::clicked, this,
          &AgingPage::toggleSelectAll);
  connect(m_startButton, &QPushButton::clicked, this,
          &AgingPage::startCluster);
  connect(m_historyButton, &QPushButton::clicked, this,
          &AgingPage::openHistoryDialog);
}

void AgingPage::activate() {
  m_active = true;
  const ProductLine line = loadProductLine();
  if (line != m_line) {
    m_line = line;
  }
  updateParamsForLine();
  updateButtons();
  if (m_clusters.isEmpty()) {
    loadExistingClusters();
  } else {
    refreshAllClusters();
    bool hasActive = false;
    for (ClusterUi *cluster : m_clusters) {
      if (!isTerminalStatus(cluster->status)) {
        hasActive = true;
        break;
      }
    }
    if (hasActive && !m_clusterTimer->isActive()) m_clusterTimer->start(5000);
  }
  if (!m_chartTestId.isEmpty()) {
    refreshCharts();
    if (!m_chartTimer->isActive()) m_chartTimer->start(5000);
  }
}

void AgingPage::deactivate() {
  m_active = false;
  m_scanSession++;
  m_scanning = false;
  m_clusterTimer->stop();
  m_chartTimer->stop();
}

void AgingPage::onProductLineChanged(ProductLine line) {
  m_line = line;
  updateParamsForLine();
  updateButtons();
}

void AgingPage::updateParamsForLine() {
  const bool cv84x6 = isCv84x6();
  if (m_agingValue) m_agingValue->setEnabled(cv84x6);
  if (m_agingUnit) m_agingUnit->setEnabled(cv84x6);
  if (m_loop) m_loop->setEnabled(!cv84x6);
  if (m_reboot) m_reboot->setEnabled(!cv84x6);
  if (m_paramsHint) {
    m_paramsHint->setText(
        cv84x6
            ? QStringLiteral("SE13 / SM13：按老化时间运行，芯片型号随设备自动识别。")
            : QStringLiteral("Athena2（SE9/EVB）：按循环次数 / 重启次数运行。"));
  }
}

void AgingPage::scanIpRange() {
  if (m_scanning) return;
  quint32 first = 0;
  quint32 last = 0;
  if (!parseIp(m_startIp->text(), &first) ||
      !parseIp(m_endIp->text(), &last)) {
    Toast::show(this, QStringLiteral("IP 格式无效"), true);
    return;
  }
  if (last < first || (last - first) > 65535) {
    Toast::show(this, QStringLiteral("IP 范围无效或过大（最多 65535 个）"),
                true);
    return;
  }
  m_scanSession++;
  const int session = m_scanSession;
  m_scanning = true;
  m_devices.clear();
  m_deviceMessage = QStringLiteral("正在扫描…");
  rebuildDeviceTable();
  updateButtons();

  m_scanDone = [this, session](const QVector<QJsonObject> &devices,
                               const QString &error) {
    if (session != m_scanSession) return;
    m_scanning = false;
    if (!error.isEmpty()) {
      m_deviceMessage = QStringLiteral("扫描失败：%1").arg(error);
      rebuildDeviceTable();
      Toast::show(this, QStringLiteral("扫描失败：%1").arg(error), true);
      emit statusMessage(QStringLiteral("扫描失败：%1").arg(error), true);
      updateButtons();
      return;
    }
    m_devices = devices;
    m_deviceMessage = QStringLiteral("未发现设备");
    rebuildDeviceTable();
    Toast::show(this,
                QStringLiteral("扫描完成，发现 %1 台设备").arg(devices.size()));
    updateButtons();
  };
  beginScan(first, last, last == first, std::move(m_scanDone));
}

void AgingPage::beginScan(quint32 first, quint32 last, bool light,
                          ScanDone done) {
  m_scanNext = static_cast<int>(first);
  m_scanLast = static_cast<int>(last);
  m_scanLight = light;
  m_scanResults.clear();
  m_scanDone = std::move(done);
  scanNextBatch();
}

void AgingPage::scanNextBatch() {
  if (!m_scanDone) return;
  const int session = m_scanSession;
  if (m_scanNext > m_scanLast) {
    ScanDone done = std::move(m_scanDone);
    m_scanDone = nullptr;
    done(m_scanResults, QString());
    return;
  }
  const int batchEnd = std::min(m_scanNext + 49, m_scanLast);
  QJsonArray ips;
  for (int value = m_scanNext; value <= batchEnd; ++value) {
    ips.append(ipToString(static_cast<quint32>(value)));
  }
  api()->post(QStringLiteral("devices/network/scan"),
              QJsonObject{{QStringLiteral("ips"), ips},
                          {QStringLiteral("light"), m_scanLight}},
              [this, session, batchEnd](const QJsonDocument &doc, bool ok,
                                        const QString &error) {
                if (session != m_scanSession) return;
                if (!m_scanDone) return;
                if (!ok) {
                  ScanDone done = std::move(m_scanDone);
                  m_scanDone = nullptr;
                  done(m_scanResults, error);
                  return;
                }
                const QJsonArray devices = doc.object()
                                               .value(QStringLiteral("devices"))
                                               .toArray();
                for (const QJsonValue &value : devices) {
                  m_scanResults.append(value.toObject());
                }
                m_scanNext = batchEnd + 1;
                scanNextBatch();
              });
}

void AgingPage::rebuildDeviceTable() {
  if (!m_deviceTable) return;
  m_deviceTable->setRowCountSafe(m_devices.size());
  for (int row = 0; row < m_devices.size(); ++row) {
    const QJsonObject device = m_devices.at(row);
    const QString ip = device.value(QStringLiteral("ip")).toString();

    auto *check = new QTableWidgetItem();
    check->setFlags(Qt::ItemIsEnabled | Qt::ItemIsUserCheckable);
    check->setCheckState(Qt::Unchecked);
    m_deviceTable->setItem(row, 0, check);

    auto *ipItem = new QTableWidgetItem(ip);
    ipItem->setToolTip(ip);
    m_deviceTable->setItem(row, 1, ipItem);

    QStringList parts;
    const QString deviceType =
        device.value(QStringLiteral("device_type")).toString();
    const QString chipModel =
        device.value(QStringLiteral("chip_model")).toString();
    const QString moduleType =
        device.value(QStringLiteral("module_type")).toString();
    const QString ddr =
        device.value(QStringLiteral("ddr_capacity")).toString();
    if (!chipModel.isEmpty() || !deviceType.isEmpty()) {
      parts << (deviceType.isEmpty() ? QStringLiteral("其他") : deviceType);
      if (!chipModel.isEmpty()) parts << chipModel;
      if (!moduleType.isEmpty()) parts << moduleType;
      if (!ddr.isEmpty()) parts << ddr;
    }
    m_deviceTable->setItem(
        row, 2,
        new QTableWidgetItem(parts.isEmpty() ? QStringLiteral("-")
                                             : parts.join(QLatin1Char(' '))));

    const QString sdk = device.value(QStringLiteral("sdk_version")).toString();
    auto *sdkItem =
        new QTableWidgetItem(sdk.isEmpty() ? QStringLiteral("-") : sdk);
    sdkItem->setForeground(QColor(QString::fromLatin1(Theme::Accent)));
    m_deviceTable->setItem(row, 3, sdkItem);

    auto *statusItem = new QTableWidgetItem(QStringLiteral("在线"));
    statusItem->setForeground(
        QColor(QString::fromLatin1(Theme::Success)));
    m_deviceTable->setItem(row, 4, statusItem);
  }

  m_deviceTable->setVisible(!m_devices.isEmpty());
  m_deviceEmpty->setVisible(m_devices.isEmpty());
  if (m_devices.isEmpty()) m_deviceEmpty->setText(m_deviceMessage);
  m_deviceCard->setTitle(
      m_devices.isEmpty()
          ? QStringLiteral("发现设备")
          : QStringLiteral("发现设备（%1 台）").arg(m_devices.size()));
}

QStringList AgingPage::checkedIps() const {
  QStringList ips;
  if (!m_deviceTable) return ips;
  for (int row = 0; row < m_devices.size(); ++row) {
    QTableWidgetItem *item = m_deviceTable->item(row, 0);
    if (item && item->checkState() == Qt::Checked) {
      ips.append(m_devices.at(row).value(QStringLiteral("ip")).toString());
    }
  }
  return ips;
}

void AgingPage::toggleSelectAll() {
  if (!m_deviceTable) return;
  bool allChecked = !m_devices.isEmpty();
  for (int row = 0; row < m_devices.size(); ++row) {
    QTableWidgetItem *item = m_deviceTable->item(row, 0);
    if (!item || item->checkState() != Qt::Checked) {
      allChecked = false;
      break;
    }
  }
  for (int row = 0; row < m_devices.size(); ++row) {
    if (QTableWidgetItem *item = m_deviceTable->item(row, 0)) {
      item->setCheckState(allChecked ? Qt::Unchecked : Qt::Checked);
    }
  }
}

void AgingPage::startCluster() {
  if (m_starting) return;
  const QStringList ips = checkedIps();
  if (ips.isEmpty()) {
    Toast::show(this, QStringLiteral("请先勾选设备"), true);
    return;
  }
  m_starting = true;
  updateButtons();

  QHash<QString, QString> chipByIp;
  for (const QJsonObject &device : m_devices) {
    chipByIp.insert(device.value(QStringLiteral("ip")).toString(),
                    device.value(QStringLiteral("chip_model")).toString());
  }

  const bool cv84x6 = isCv84x6();
  const int agingSeconds =
      m_agingValue->value() * m_agingUnit->currentData().toInt();
  QJsonArray devices;
  for (const QString &ip : ips) {
    QJsonObject params;
    const QString chip = chipByIp.value(ip);
    if (cv84x6) {
      params.insert(QStringLiteral("aging_time"), agingSeconds);
      params.insert(QStringLiteral("chip_model"),
                    chip.isEmpty() ? QStringLiteral("cv84x6") : chip);
    } else {
      params.insert(QStringLiteral("loop"), m_loop->value());
      params.insert(QStringLiteral("reboot"), m_reboot->value());
      params.insert(QStringLiteral("chip_model"),
                    chip.isEmpty() ? QStringLiteral("bm1688") : chip);
    }
    devices.append(
        QJsonObject{{QStringLiteral("ip"), ip},
                    {QStringLiteral("params"), params}});
  }

  const QJsonObject body{
      {QStringLiteral("test_type"), agingTestType(m_line)},
      {QStringLiteral("product_model"), productModelOf(m_line)},
      {QStringLiteral("devices"), devices},
      {QStringLiteral("write_oem"),
       m_writeOem && m_writeOem->isChecked()},
  };

  api()->post(QStringLiteral("tests/cluster"), body,
              [this](const QJsonDocument &doc, bool ok,
                     const QString &error) {
                if (!ok) {
                  m_starting = false;
                  updateButtons();
                  Toast::show(
                      this,
                      QStringLiteral("创建老化任务失败：%1").arg(error), true);
                  emit statusMessage(
                      QStringLiteral("创建老化任务失败：%1").arg(error), true);
                  return;
                }
                const QString clusterId =
                    doc.object().value(QStringLiteral("cluster_id")).toString();
                if (clusterId.isEmpty()) {
                  m_starting = false;
                  updateButtons();
                  Toast::show(this, QStringLiteral("创建老化任务失败：缺少 cluster_id"),
                              true);
                  return;
                }
                api()->post(QStringLiteral("tests/cluster/%1/start")
                                .arg(clusterId),
                            QJsonObject(),
                            [this, clusterId](const QJsonDocument &, bool started,
                                              const QString &startError) {
                              m_starting = false;
                              updateButtons();
                              if (!started) {
                                Toast::show(
                                    this,
                                    QStringLiteral("启动老化任务失败：%1")
                                        .arg(startError),
                                    true);
                                api()->del(
                                    QStringLiteral("tests/cluster/%1")
                                        .arg(clusterId),
                                    nullptr);
                                return;
                              }
                              Toast::show(
                                  this,
                                  QStringLiteral("老化测试已启动：%1")
                                      .arg(clusterId));
                              if (!m_clusterTimer->isActive()) {
                                m_clusterTimer->start(5000);
                              }
                              api()->get(
                                  QStringLiteral("tests/cluster/%1")
                                      .arg(clusterId),
                                  [this, clusterId](const QJsonDocument &detail,
                                                    bool detailOk,
                                                    const QString &) {
                                    if (detailOk) {
                                      addClusterCard(clusterId,
                                                     detail.object());
                                    } else {
                                      refreshSingleCluster(clusterId);
                                    }
                                  });
                            });
              });
}

void AgingPage::loadExistingClusters() {
  m_clusterMessage = QStringLiteral("正在加载集群…");
  updateClusterEmptyState();
  api()->get(QStringLiteral("tests/cluster"),
             [this](const QJsonDocument &doc, bool ok, const QString &error) {
               if (!ok) {
                 m_clusterMessage =
                     QStringLiteral("集群列表加载失败：%1").arg(error);
                 updateClusterEmptyState();
                 return;
               }
               m_clusterMessage = QStringLiteral("暂无集群任务");
               const QJsonArray clusters =
                   doc.object().value(QStringLiteral("clusters")).toArray();
               bool hasActive = false;
               for (const QJsonValue &value : clusters) {
                 const QJsonObject cluster = value.toObject();
                 const QString status =
                     cluster.value(QStringLiteral("status")).toString();
                 if (status != QStringLiteral("running") &&
                     status != QStringLiteral("interrupted") &&
                     status != QStringLiteral("completed") &&
                     status != QStringLiteral("failed") &&
                     status != QStringLiteral("pending")) {
                   continue;
                 }
                 if (!isTerminalStatus(status)) hasActive = true;
                 const QString clusterId =
                     cluster.value(QStringLiteral("cluster_id")).toString();
                 if (clusterId.isEmpty()) continue;
                 api()->get(
                     QStringLiteral("tests/cluster/%1").arg(clusterId),
                     [this, clusterId](const QJsonDocument &detail,
                                       bool detailOk, const QString &) {
                       if (detailOk) {
                         addClusterCard(clusterId, detail.object());
                       }
                     });
               }
               if (hasActive && m_active && !m_clusterTimer->isActive()) {
                 m_clusterTimer->start(5000);
               }
               updateClusterEmptyState();
             });
}

void AgingPage::refreshAllClusters() {
  if (m_clusters.isEmpty()) {
    m_clusterTimer->stop();
    return;
  }
  const QVector<ClusterUi *> snapshot = m_clusters;
  for (ClusterUi *cluster : snapshot) {
    refreshSingleCluster(cluster->clusterId);
  }
}

void AgingPage::refreshSingleCluster(const QString &clusterId) {
  api()->get(QStringLiteral("tests/cluster/%1").arg(clusterId),
             [this, clusterId](const QJsonDocument &doc, bool ok,
                               const QString &) {
               if (!ok) return;  // keep the last known state on transient errors
               ClusterUi *cluster = m_clusterById.value(clusterId);
               if (!cluster) return;
               applyClusterDetail(cluster, doc.object());
             });
}

void AgingPage::addClusterCard(const QString &clusterId,
                               const QJsonObject &detail) {
  ClusterUi *existing = m_clusterById.value(clusterId);
  if (existing) {
    applyClusterDetail(existing, detail);
    return;
  }
  auto *cluster = new ClusterUi();
  cluster->clusterId = clusterId;
  cluster->card = new Card(
      QStringLiteral("测试状态 · %1").arg(clusterId), m_clusterHost);

  QHBoxLayout *headRow = nullptr;
  QWidget *head = makeRow(cluster->card, &headRow);
  cluster->statusTag =
      new StatusTag(StatusTag::Info, QStringLiteral("等待"), head);
  cluster->summary = mutedLabel(QStringLiteral("0/0 完成"), head);
  headRow->addWidget(cluster->statusTag);
  headRow->addWidget(cluster->summary);
  headRow->addStretch(1);
  cluster->refresh = new QPushButton(QStringLiteral("刷新"), head);
  cluster->reage = new QPushButton(QStringLiteral("重新老化"), head);
  cluster->reage->setObjectName(QStringLiteral("warning"));
  cluster->resume = new QPushButton(QStringLiteral("恢复监控"), head);
  cluster->resume->setObjectName(QStringLiteral("success"));
  cluster->stop = new QPushButton(QStringLiteral("停止"), head);
  cluster->stop->setObjectName(QStringLiteral("danger"));
  cluster->dismiss = new QPushButton(QStringLiteral("清除"), head);
  cluster->dismiss->setObjectName(QStringLiteral("danger"));
  headRow->addWidget(cluster->refresh);
  headRow->addWidget(cluster->reage);
  headRow->addWidget(cluster->resume);
  headRow->addWidget(cluster->stop);
  headRow->addWidget(cluster->dismiss);
  cluster->card->addWidget(head);

  cluster->nodeHost = new QWidget(cluster->card);
  cluster->nodeGrid = new QGridLayout(cluster->nodeHost);
  cluster->nodeGrid->setContentsMargins(0, 0, 0, 0);
  cluster->nodeGrid->setHorizontalSpacing(12);
  cluster->nodeGrid->setVerticalSpacing(12);
  cluster->nodeGrid->setColumnStretch(0, 1);
  cluster->nodeGrid->setColumnStretch(1, 1);
  cluster->card->addWidget(cluster->nodeHost);

  connect(cluster->refresh, &QPushButton::clicked, this,
          [this, clusterId]() { refreshSingleCluster(clusterId); });
  connect(cluster->stop, &QPushButton::clicked, this,
          [this, clusterId]() { stopCluster(clusterId); });
  connect(cluster->resume, &QPushButton::clicked, this,
          [this, clusterId, resumeBtn = cluster->resume]() {
            resumeCluster(clusterId, resumeBtn);
          });
  connect(cluster->reage, &QPushButton::clicked, this,
          [this, clusterId]() { reageCluster(clusterId, {}); });
  connect(cluster->dismiss, &QPushButton::clicked, this,
          [this, clusterId]() { dismissCluster(clusterId); });

  m_clusterLayout->addWidget(cluster->card);
  m_clusters.append(cluster);
  m_clusterById.insert(clusterId, cluster);
  applyClusterDetail(cluster, detail);
  updateClusterEmptyState();
}

void AgingPage::applyClusterDetail(ClusterUi *cluster,
                                   const QJsonObject &detail) {
  if (!cluster) return;
  const QString status =
      detail.value(QStringLiteral("status")).toString();
  cluster->status = status;
  const QJsonObject summary =
      detail.value(QStringLiteral("summary")).toObject();
  const int total = summary.value(QStringLiteral("total")).toInt();
  const int completed = summary.value(QStringLiteral("completed")).toInt();
  const int failed = summary.value(QStringLiteral("failed")).toInt();
  cluster->statusTag->setTextAndKind(statusText(status), kindFor(status));
  QString summaryText = QStringLiteral("%1/%2 完成").arg(completed).arg(total);
  if (failed > 0) {
    summaryText += QStringLiteral("，%1 失败").arg(failed);
  }
  cluster->summary->setText(summaryText);

  cluster->refresh->setVisible(true);
  cluster->reage->setVisible(status == QStringLiteral("completed") ||
                             status == QStringLiteral("failed") ||
                             status == QStringLiteral("stopped"));
  cluster->resume->setVisible(status == QStringLiteral("interrupted"));
  cluster->stop->setVisible(status == QStringLiteral("running") ||
                            status == QStringLiteral("pending"));
  cluster->dismiss->setVisible(status == QStringLiteral("completed") ||
                               status == QStringLiteral("failed") ||
                               status == QStringLiteral("stopped"));

  const QJsonArray nodes = detail.value(QStringLiteral("nodes")).toArray();
  bool rebuild = nodes.size() != cluster->nodes.size();
  if (!rebuild) {
    for (int i = 0; i < nodes.size(); ++i) {
      const QString testId = nodes.at(i).toObject()
                                 .value(QStringLiteral("test_id"))
                                 .toString();
      if (cluster->nodes.at(i).testId != testId) {
        rebuild = true;
        break;
      }
    }
  }

  if (rebuild) {
    while (QLayoutItem *item = cluster->nodeGrid->takeAt(0)) {
      if (QWidget *widget = item->widget()) {
        widget->hide();
        widget->deleteLater();
      }
      delete item;
    }
    cluster->nodes.clear();
    for (int i = 0; i < nodes.size(); ++i) {
      const QJsonObject node = nodes.at(i).toObject();
      const QString testId =
          node.value(QStringLiteral("test_id")).toString();
      const QString ip = node.value(QStringLiteral("device_ip")).toString();

      auto *frame = new QFrame(cluster->nodeHost);
      frame->setObjectName(QStringLiteral("card"));
      auto *nodeLayout = new QVBoxLayout(frame);
      nodeLayout->setContentsMargins(10, 8, 10, 8);
      nodeLayout->setSpacing(5);

      QHBoxLayout *headerRow = new QHBoxLayout();
      headerRow->setContentsMargins(0, 0, 0, 0);
      auto *ipLabel = new QLabel(ip, frame);
      QFont ipFont = ipLabel->font();
      ipFont.setBold(true);
      ipLabel->setFont(ipFont);
      auto *tag =
          new StatusTag(StatusTag::Info, QStringLiteral("等待"), frame);
      headerRow->addWidget(ipLabel);
      headerRow->addStretch(1);
      headerRow->addWidget(tag);
      nodeLayout->addLayout(headerRow);

      NodeUi nodeUi;
      nodeUi.testId = testId;
      nodeUi.ip = ip;
      nodeUi.status = tag;
      nodeUi.identity = mutedLabel(QString(), frame);
      nodeUi.identity->setWordWrap(true);
      nodeUi.round = mutedLabel(QString(), frame);
      nodeUi.result = mutedLabel(QString(), frame);
      nodeUi.temperature = mutedLabel(QString(), frame);
      nodeUi.step = mutedLabel(QString(), frame);
      nodeUi.upload = new QProgressBar(frame);
      nodeUi.upload->setRange(0, 100);
      nodeUi.upload->setValue(0);
      nodeUi.upload->setTextVisible(false);
      nodeUi.upload->setFixedHeight(10);
      nodeUi.upload->hide();
      nodeUi.uploadText = mutedLabel(QString(), frame);
      nodeUi.uploadText->setWordWrap(true);
      nodeUi.uploadText->hide();
      nodeUi.error = mutedLabel(QString(), frame);
      nodeUi.error->setWordWrap(true);
      nodeUi.identity->setWordWrap(true);
      nodeLayout->addWidget(nodeUi.identity);
      nodeUi.round->setWordWrap(true);
      nodeUi.result->setWordWrap(true);
      nodeUi.step->setWordWrap(true);
      nodeLayout->addWidget(nodeUi.round);
      nodeLayout->addWidget(nodeUi.result);
      nodeLayout->addWidget(nodeUi.temperature);
      nodeLayout->addWidget(nodeUi.step);
      nodeLayout->addWidget(nodeUi.upload);
      nodeLayout->addWidget(nodeUi.uploadText);
      nodeLayout->addWidget(nodeUi.error);

      QHBoxLayout *buttons = new QHBoxLayout();
      buttons->setContentsMargins(0, 4, 0, 0);
      nodeUi.start = new QPushButton(QStringLiteral("启动"), frame);
      nodeUi.stop = new QPushButton(QStringLiteral("停止"), frame);
      nodeUi.resume = new QPushButton(QStringLiteral("恢复"), frame);
      nodeUi.chart = new QPushButton(QStringLiteral("查看曲线"), frame);
      nodeUi.ai = new QPushButton(QStringLiteral("AI分析"), frame);
      nodeUi.shell = new QPushButton(QStringLiteral("Shell"), frame);
      nodeUi.ssh = new QPushButton(QStringLiteral("命令"), frame);
      nodeUi.reage = new QPushButton(QStringLiteral("重新老化"), frame);
      nodeUi.reage->setObjectName(QStringLiteral("warning"));
      buttons->addWidget(nodeUi.start);
      buttons->addWidget(nodeUi.stop);
      buttons->addWidget(nodeUi.resume);
      buttons->addWidget(nodeUi.chart);
      buttons->addWidget(nodeUi.ai);
      buttons->addWidget(nodeUi.shell);
      buttons->addWidget(nodeUi.ssh);
      buttons->addWidget(nodeUi.reage);
      buttons->addStretch(1);
      nodeLayout->addLayout(buttons);

      const QString testIdCopy = testId;
      const QString ipCopy = ip;
      const QString clusterIdCopy = cluster->clusterId;
      const QJsonObject nodeParams =
          node.value(QStringLiteral("params")).toObject();
      const QString nodeModel =
          node.value(QStringLiteral("product_model")).toString().isEmpty()
              ? nodeParams.value(QStringLiteral("chip_model")).toString()
              : node.value(QStringLiteral("product_model")).toString();
      const QString nodeDeviceSn =
          nodeParams.value(QStringLiteral("device_sn")).toString();
      connect(nodeUi.start, &QPushButton::clicked, this,
              [this, testIdCopy, startBtn = nodeUi.start]() {
                nodeStart(testIdCopy, startBtn);
              });
      connect(nodeUi.stop, &QPushButton::clicked, this,
              [this, testIdCopy, stopBtn = nodeUi.stop]() {
                nodeStop(testIdCopy, stopBtn);
              });
      connect(nodeUi.resume, &QPushButton::clicked, this,
              [this, clusterIdCopy, resumeBtn = nodeUi.resume]() {
                resumeCluster(clusterIdCopy, resumeBtn);
              });
      connect(nodeUi.chart, &QPushButton::clicked, this,
              [this, testIdCopy, ipCopy]() {
                selectChartNode(testIdCopy, ipCopy);
              });
      connect(nodeUi.ai, &QPushButton::clicked, this,
              [this, testIdCopy, ipCopy]() {
                openAgingAiDialog(testIdCopy, ipCopy);
              });
      connect(nodeUi.ssh, &QPushButton::clicked, this,
              [this, ipCopy, nodeModel, nodeDeviceSn]() {
                openSshDialog(ipCopy, nodeModel, nodeDeviceSn);
              });
      connect(nodeUi.shell, &QPushButton::clicked, this,
              [this, ipCopy, nodeModel, nodeDeviceSn]() {
                openShellDialog(ipCopy, nodeModel, nodeDeviceSn);
              });
      connect(nodeUi.reage, &QPushButton::clicked, this,
              [this, clusterIdCopy, ipCopy]() {
                reageCluster(clusterIdCopy, {ipCopy});
              });

      cluster->nodeGrid->addWidget(frame, i / 2, i % 2);
      cluster->nodes.append(nodeUi);
    }
  }

  for (int i = 0; i < nodes.size() && i < cluster->nodes.size(); ++i) {
    const QJsonObject node = nodes.at(i).toObject();
    NodeUi &widgets = cluster->nodes[i];
    widgets.testId = node.value(QStringLiteral("test_id")).toString();
    widgets.ip = node.value(QStringLiteral("device_ip")).toString();
    const QString nodeStatus =
        node.value(QStringLiteral("status")).toString();
    widgets.status->setTextAndKind(statusText(nodeStatus),
                                   kindFor(nodeStatus));

    const QJsonObject params =
        node.value(QStringLiteral("params")).toObject();
    const QString snText = node.value(QStringLiteral("serial_number")).toString();
    const QString deviceSnText = node.value(QStringLiteral("device_sn")).toString();
    widgets.identity->setText(
        QStringLiteral("SN：%1    DEVICE_SN：%2")
            .arg(snText.isEmpty() ? QStringLiteral("-") : snText,
                 deviceSnText.isEmpty() ? QStringLiteral("-") : deviceSnText));
    const int totalLoop = params.value(QStringLiteral("loop")).toInt();
    const int completedLoop =
        node.value(QStringLiteral("loop_completed")).toInt();
    if (totalLoop > 0) {
      widgets.round->setText(QStringLiteral("当前轮次：%1/%2")
                                 .arg(completedLoop)
                                 .arg(totalLoop));
    } else {
      const double agingSeconds =
          params.value(QStringLiteral("aging_time")).toDouble();
      widgets.round->setText(
          agingSeconds > 0
              ? QStringLiteral("老化时长：%1 分钟")
                    .arg(agingSeconds / 60.0, 0, 'f', 0)
              : QStringLiteral("当前轮次：-"));
    }

    int passCount = 0;
    int failCount = 0;
    const QJsonArray steps = node.value(QStringLiteral("steps")).toArray();
    for (const QJsonValue &value : steps) {
      const QString result = value.toObject()
                                 .value(QStringLiteral("result"))
                                 .toString();
      if (result == QStringLiteral("pass")) {
        ++passCount;
      } else if (!result.isEmpty() &&
                 result != QStringLiteral("pending") &&
                 result != QStringLiteral("skip") &&
                 result != QStringLiteral("running")) {
        ++failCount;
      }
    }
    widgets.result->setText(
        QStringLiteral("PASS：%1    FAIL：%2").arg(passCount).arg(failCount));

    const QJsonValue temperature =
        node.value(QStringLiteral("current_temp"));
    const QJsonValue fan = node.value(QStringLiteral("current_fan_rpm"));
    const QJsonValue tpuUtil = node.value(QStringLiteral("current_tpu_util"));
    const QJsonObject latest = m_latestMetricSample.value(widgets.testId);
    const double tempValue =
        temperature.isDouble()
            ? temperature.toDouble()
            : (latest.contains(QStringLiteral("thermal_c")) &&
                       latest.value(QStringLiteral("thermal_c")).toArray().size() > 0
                   ? latest.value(QStringLiteral("thermal_c"))
                         .toArray()
                         .at(0)
                         .toDouble(std::numeric_limits<double>::quiet_NaN())
                   : std::numeric_limits<double>::quiet_NaN());
    const double fanValue =
        fan.isDouble()
            ? fan.toDouble()
            : latest.value(QStringLiteral("fan_rpm"))
                  .toDouble(std::numeric_limits<double>::quiet_NaN());
    double tpuUtilValue =
        tpuUtil.isDouble()
            ? tpuUtil.toDouble()
            : latest.value(QStringLiteral("tpu_util"))
                  .toDouble(std::numeric_limits<double>::quiet_NaN());
    auto dashDouble = [](double v, int decimals, const QString &unit) {
      if (!std::isfinite(v)) return QStringLiteral("-");
      return QString::number(v, 'f', decimals) + unit;
    };
    widgets.temperature->setText(
        QStringLiteral("温度：%1 · 风扇：%2 · TPU 利用率：%3")
            .arg(dashDouble(tempValue, 1, QStringLiteral(" °C")),
                 dashDouble(fanValue, 0, QStringLiteral(" RPM")),
                 dashDouble(tpuUtilValue, 1, QStringLiteral("%"))));

    const int currentStep =
        node.value(QStringLiteral("current_step")).toInt();
    const int totalSteps = node.value(QStringLiteral("total_steps")).toInt();
    widgets.step->setText(
        totalSteps > 0
            ? QStringLiteral("步骤 %1/%2").arg(currentStep).arg(totalSteps)
            : QString());
    widgets.step->setVisible(totalSteps > 0);

    // 老化包上传进度：后端 progress.upload（phase=done 后隐藏）
    const QJsonObject upload =
        node.value(QStringLiteral("progress"))
            .toObject()
            .value(QStringLiteral("upload"))
            .toObject();
    const QString uploadPhase =
        upload.value(QStringLiteral("phase")).toString();
    const bool showUpload = !upload.isEmpty() &&
                            !uploadPhase.isEmpty() &&
                            uploadPhase != QStringLiteral("done");
    if (showUpload) {
      const int percent =
          qBound(0, upload.value(QStringLiteral("percent")).toInt(), 100);
      const double sentMb =
          upload.value(QStringLiteral("sent")).toDouble() / (1024.0 * 1024.0);
      const double totalMb =
          upload.value(QStringLiteral("total")).toDouble() / (1024.0 * 1024.0);
      const int attempt =
          qMax(1, upload.value(QStringLiteral("attempt")).toInt());
      QString label = QStringLiteral("上传进度");
      if (uploadPhase == QStringLiteral("verify")) {
        label = QStringLiteral("校验 MD5");
      } else if (uploadPhase == QStringLiteral("extract")) {
        label = QStringLiteral("解压老化包");
      }
      QString text =
          totalMb > 0
              ? QStringLiteral("%1 %2%（%3/%4 MB）")
                    .arg(label)
                    .arg(percent)
                    .arg(QString::number(sentMb, 'f', 0))
                    .arg(QString::number(totalMb, 'f', 0))
              : QStringLiteral("%1 %2%").arg(label).arg(percent);
      if (attempt > 1) {
        text += QStringLiteral(" · 第 %1 次重传").arg(attempt);
      }
      widgets.upload->setValue(percent);
      widgets.uploadText->setText(text);
    }
    widgets.upload->setVisible(showUpload);
    widgets.uploadText->setVisible(showUpload);

    const QString errorMessage =
        node.value(QStringLiteral("error_message")).toString();
    widgets.error->setText(
        errorMessage.isEmpty()
            ? QString()
            : QStringLiteral("启动失败：%1").arg(errorMessage));
    widgets.error->setToolTip(errorMessage);
    widgets.error->setVisible(!errorMessage.isEmpty());

    widgets.shell->setVisible(!widgets.ip.isEmpty());
    widgets.ssh->setVisible(!widgets.ip.isEmpty());
    widgets.reage->setVisible(nodeStatus == QStringLiteral("completed") ||
                              nodeStatus == QStringLiteral("failed") ||
                              nodeStatus == QStringLiteral("stopped"));
    widgets.start->setVisible(nodeStatus == QStringLiteral("pending") ||
                              nodeStatus == QStringLiteral("stopped") ||
                              nodeStatus == QStringLiteral("unknown") ||
                              nodeStatus == QStringLiteral("interrupted"));
    widgets.stop->setVisible(nodeStatus == QStringLiteral("running") ||
                             nodeStatus == QStringLiteral("pending"));
    widgets.resume->setVisible(nodeStatus == QStringLiteral("interrupted"));
  }

  bool hasActive = false;
  for (ClusterUi *other : m_clusters) {
    if (!isTerminalStatus(other->status)) {
      hasActive = true;
      break;
    }
  }
  if (!hasActive) m_clusterTimer->stop();
}

void AgingPage::removeClusterCard(const QString &clusterId) {
  ClusterUi *cluster = m_clusterById.take(clusterId);
  if (!cluster) return;
  m_clusters.removeAll(cluster);
  if (cluster->card) {
    m_clusterLayout->removeWidget(cluster->card);
    cluster->card->hide();
    cluster->card->deleteLater();
  }
  delete cluster;
  updateClusterEmptyState();
  if (m_clusters.isEmpty()) m_clusterTimer->stop();
}

void AgingPage::openSshDialog(const QString &ip, const QString &model,
                              const QString &deviceSn) {
  if (ip.isEmpty()) return;
  SshExecDialog dialog(api(), ip, model, deviceSn, this);
  dialog.exec();
}

void AgingPage::openShellDialog(const QString &ip, const QString &model,
                                const QString &deviceSn) {
  if (ip.isEmpty()) return;
  SshShellDialog dialog(ip, model, deviceSn, this);
  dialog.exec();
}

void AgingPage::openAgingAiDialog(const QString &testId, const QString &ip) {
  if (testId.isEmpty()) return;
  auto *dialog = new QDialog(this);
  dialog->setAttribute(Qt::WA_DeleteOnClose);
  dialog->setWindowTitle(QStringLiteral("AI 老化分析: %1").arg(ip));
  dialog->resize(920, 640);

  auto *layout = new QVBoxLayout(dialog);
  layout->setContentsMargins(14, 12, 14, 12);
  layout->setSpacing(8);

  auto *head = new QHBoxLayout();
  auto *status = mutedLabel(QStringLiteral("正在分析…"), dialog);
  head->addWidget(status);
  head->addStretch(1);
  layout->addLayout(head);

  auto *text = new QTextBrowser(dialog);
  text->setReadOnly(true);
  text->setOpenExternalLinks(false);
  text->setStyleSheet(QStringLiteral(
      "background:#1b1b1b;color:#e0e0e0;font-size:13px;"));
  text->setPlainText(QStringLiteral("正在分析老化日志、温度和模块结果…"));
  layout->addWidget(text, 1);

  auto *buttons = new QHBoxLayout();
  buttons->addStretch(1);
  auto *close = new QPushButton(QStringLiteral("关闭"), dialog);
  buttons->addWidget(close);
  layout->addLayout(buttons);
  connect(close, &QPushButton::clicked, dialog, &QDialog::close);

  QPointer<QDialog> dlgGuard(dialog);
  QPointer<QTextBrowser> textGuard(text);
  QPointer<QLabel> statusGuard(status);
  api()->post(
      QStringLiteral("ai/analyze/aging/") + testId, QJsonObject(),
      [dlgGuard, textGuard, statusGuard](const QJsonDocument &doc, bool ok,
                                         const QString &error) {
        if (!dlgGuard || !textGuard || !statusGuard) return;
        if (!ok) {
          statusGuard->setText(QStringLiteral("分析失败"));
          textGuard->setPlainText(error.left(800));
          return;
        }
        const QJsonObject data = doc.object();
        const QString level = data.value(QStringLiteral("level")).toString();
        const QString aiError =
            data.value(QStringLiteral("ai_error")).toString();
        statusGuard->setText(
            aiError.isEmpty()
                ? QStringLiteral("结论：%1").arg(level)
                : QStringLiteral("结论：%1 · %2").arg(level, aiError));
        QString out = data.value(QStringLiteral("report")).toString();
        const QString aiReport =
            data.value(QStringLiteral("ai_report")).toString();
        if (!aiReport.isEmpty())
          out += QStringLiteral("\n\n---\n\n## AI 解读\n\n") + aiReport;
        textGuard->setMarkdown(out);
      });
  dialog->show();
}

void AgingPage::openHistoryDialog() {
  auto *dialog = new QDialog(this);
  dialog->setAttribute(Qt::WA_DeleteOnClose);
  dialog->setWindowTitle(QStringLiteral("老化历史"));
  dialog->resize(1220, 720);

  auto *layout = new QVBoxLayout(dialog);
  layout->setContentsMargins(14, 12, 14, 12);
  layout->setSpacing(8);

  auto *filters = new QHBoxLayout();
  auto *codeEdit = new QLineEdit(dialog);
  codeEdit->setPlaceholderText(QStringLiteral("产测码"));
  codeEdit->setFixedWidth(140);
  filters->addWidget(codeEdit);
  auto *woEdit = new QLineEdit(dialog);
  woEdit->setPlaceholderText(QStringLiteral("工单号"));
  woEdit->setFixedWidth(200);
  filters->addWidget(woEdit);
  auto *snEdit = new QLineEdit(dialog);
  snEdit->setPlaceholderText(QStringLiteral("Device SN"));
  snEdit->setFixedWidth(220);
  filters->addWidget(snEdit);
  auto *queryButton = new QPushButton(QStringLiteral("查询"), dialog);
  queryButton->setObjectName(QStringLiteral("primary"));
  filters->addWidget(queryButton);
  filters->addStretch(1);
  auto *closeButton = new QPushButton(QStringLiteral("关闭"), dialog);
  filters->addWidget(closeButton);
  layout->addLayout(filters);

  auto *hint = mutedLabel(
      QStringLiteral("按产测码 / 工单号 / Device SN 查询；双击行查看 AI 分析。"),
      dialog);
  layout->addWidget(hint);

  auto *table = new DataTable(dialog);
  table->setHeaders({QStringLiteral("时间"), QStringLiteral("产测码"),
                     QStringLiteral("工单号"), QStringLiteral("Device SN"),
                     QStringLiteral("状态"), QStringLiteral("最高温度"),
                     QStringLiteral("AI 等级"), QStringLiteral("归档")});
  table->horizontalHeader()->setSectionResizeMode(0, QHeaderView::Fixed);
  table->setColumnWidth(0, 150);
  table->horizontalHeader()->setSectionResizeMode(1, QHeaderView::Fixed);
  table->setColumnWidth(1, 100);
  table->horizontalHeader()->setSectionResizeMode(2, QHeaderView::Stretch);
  table->horizontalHeader()->setSectionResizeMode(3, QHeaderView::Fixed);
  table->setColumnWidth(3, 180);
  table->horizontalHeader()->setSectionResizeMode(4, QHeaderView::Fixed);
  table->setColumnWidth(4, 90);
  table->horizontalHeader()->setSectionResizeMode(5, QHeaderView::Fixed);
  table->setColumnWidth(5, 100);
  table->horizontalHeader()->setSectionResizeMode(6, QHeaderView::Fixed);
  table->setColumnWidth(6, 110);
  table->horizontalHeader()->setSectionResizeMode(7, QHeaderView::Fixed);
  table->setColumnWidth(7, 110);
  layout->addWidget(table, 1);

  auto *pager = new QHBoxLayout();
  auto *prev = new QPushButton(QStringLiteral("上一页"), dialog);
  auto *next = new QPushButton(QStringLiteral("下一页"), dialog);
  prev->setEnabled(false);
  next->setEnabled(false);
  auto *pageLabel = mutedLabel(QString(), dialog);
  pager->addWidget(prev);
  pager->addWidget(next);
  pager->addWidget(pageLabel);
  pager->addStretch(1);
  layout->addLayout(pager);

  connect(closeButton, &QPushButton::clicked, dialog, &QDialog::close);

  QPointer<QDialog> guard(dialog);
  auto pageState = std::make_shared<int>(1);
  auto loader = std::make_shared<std::function<void(int)>>();

  *loader = [this, guard, codeEdit, woEdit, snEdit, table, hint, pageLabel,
             prev, next, pageState](int page) {
    if (!guard) return;
    const int pageSize = 50;
    QUrlQuery query;
    query.addQueryItem(QStringLiteral("page"), QString::number(page));
    query.addQueryItem(QStringLiteral("page_size"), QString::number(pageSize));
    const QString code = codeEdit->text().trimmed();
    const QString wo = woEdit->text().trimmed();
    const QString sn = snEdit->text().trimmed();
    if (!code.isEmpty())
      query.addQueryItem(QStringLiteral("test_code"), code);
    if (!wo.isEmpty()) query.addQueryItem(QStringLiteral("wo_no"), wo);
    if (!sn.isEmpty())
      query.addQueryItem(QStringLiteral("device_sn"), sn);
    const QString path = QStringLiteral("aging/history?") +
                         query.toString(QUrl::FullyEncoded);
    hint->setText(QStringLiteral("加载中…"));
    api()->get(path, [=](const QJsonDocument &doc, bool ok,
                         const QString &error) {
      if (!guard) return;
      if (!ok) {
        hint->setText(QStringLiteral("查询失败：%1").arg(error.left(300)));
        return;
      }
      const QJsonObject obj = doc.object();
      const QJsonArray items = obj.value(QStringLiteral("items")).toArray();
      const int total = obj.value(QStringLiteral("total")).toInt();
      *pageState = page;
      table->setRowCount(items.size());
      for (int row = 0; row < items.size(); ++row) {
        const QJsonObject item = items.at(row).toObject();
        const QString testId = item.value(QStringLiteral("test_id")).toString();
        const QString deviceSn =
            item.value(QStringLiteral("device_sn")).toString();
        const QString snValue =
            item.value(QStringLiteral("serial_number")).toString();
        QString time = item.value(QStringLiteral("created_at")).toString();
        time.replace(QLatin1Char('T'), QLatin1Char(' '));
        if (time.size() > 19) time = time.left(19);

        auto *first = new QTableWidgetItem(time);
        first->setData(Qt::UserRole, testId);
        first->setData(Qt::UserRole + 1,
                       deviceSn.isEmpty() ? snValue : deviceSn);
        table->setItem(row, 0, first);
        table->setItem(row, 1,
                       new QTableWidgetItem(
                           item.value(QStringLiteral("test_code")).toString()));
        table->setItem(row, 2,
                       new QTableWidgetItem(
                           item.value(QStringLiteral("wo_no")).toString()));
        table->setItem(row, 3,
                       new QTableWidgetItem(deviceSn.isEmpty() ? snValue
                                                               : deviceSn));

        const QString status =
            item.value(QStringLiteral("status")).toString();
        table->setCellWidget(
            row, 4, new StatusTag(kindFor(status), statusText(status), table));

        const QJsonValue maxTemp = item.value(QStringLiteral("max_temp"));
        table->setItem(
            row, 5,
            new QTableWidgetItem(
                maxTemp.isDouble()
                    ? QStringLiteral("%1°C").arg(QString::number(
                          maxTemp.toDouble(), 'f', 1))
                    : QStringLiteral("—")));
        const QString aiLevel =
            item.value(QStringLiteral("ai_level")).toString();
        table->setItem(row, 6,
                       new QTableWidgetItem(
                           aiLevel.isEmpty() ? QStringLiteral("—") : aiLevel));

        const QString state =
            item.value(QStringLiteral("archive_state")).toString();
        if (state.isEmpty()) {
          table->setItem(row, 7, new QTableWidgetItem(QStringLiteral("—")));
        } else if (state == QStringLiteral("disabled")) {
          table->setItem(row, 7,
                         new QTableWidgetItem(QStringLiteral("未启用")));
        } else {
          auto *download = new QPushButton(
              state == QStringLiteral("complete")
                  ? QStringLiteral("下载")
                  : QStringLiteral("下载(部分)"),
              table);
          download->setToolTip(QStringLiteral("归档状态：%1").arg(state));
          const QString saveName =
              (deviceSn.isEmpty() ? testId : deviceSn) +
              QStringLiteral("_aging.zip");
          connect(download, &QPushButton::clicked, guard.data(),
                  [this, guard, testId, saveName]() {
                    if (!guard || testId.isEmpty()) return;
                    const QString path = QFileDialog::getSaveFileName(
                        guard, QStringLiteral("保存老化归档"), saveName,
                        QStringLiteral("ZIP 文件 (*.zip)"));
                    if (path.isEmpty()) return;
                    Toast::show(guard, QStringLiteral("正在下载归档…"));
                    api()->download(
                        QStringLiteral("aging/history/%1/archive.zip")
                            .arg(testId),
                        path, [guard, path](bool ok, const QString &error) {
                          if (!guard) return;
                          if (ok)
                            Toast::show(
                                guard,
                                QStringLiteral("已保存：%1").arg(path), false,
                                3000);
                          else
                            Toast::show(
                                guard,
                                QStringLiteral("下载失败：%1").arg(error), true,
                                4000);
                        });
                  });
          table->setCellWidget(row, 7, download);
        }
      }
      prev->setEnabled(page > 1);
      next->setEnabled(qint64(page) * pageSize < total);
      pageLabel->setText(
          QStringLiteral("第 %1 页 / 共 %2 条").arg(page).arg(total));
      hint->setText(total == 0
                        ? QStringLiteral("没有匹配的老化历史")
                        : QStringLiteral("双击行查看 AI 分析。"));
    });
  };

  connect(queryButton, &QPushButton::clicked, dialog,
          [loader]() { (*loader)(1); });
  connect(prev, &QPushButton::clicked, dialog, [loader, pageState]() {
    (*loader)(std::max(1, *pageState - 1));
  });
  connect(next, &QPushButton::clicked, dialog,
          [loader, pageState]() { (*loader)(*pageState + 1); });
  connect(table, &QTableWidget::cellDoubleClicked, dialog,
          [this, table](int row, int) {
            auto *item = table->item(row, 0);
            if (!item) return;
            const QString testId = item->data(Qt::UserRole).toString();
            const QString sn = item->data(Qt::UserRole + 1).toString();
            if (!testId.isEmpty())
              openAgingAiDialog(testId, sn.isEmpty() ? testId : sn);
          });

  (*loader)(1);
  dialog->show();
}

void AgingPage::reageCluster(const QString &clusterId,
                             const QStringList &ips) {
  const QString what =
      ips.isEmpty() ? QStringLiteral("整个集群 %1").arg(clusterId)
                    : ips.join(QStringLiteral("、"));
  if (!ConfirmDialog::ask(
          this, QStringLiteral("重新老化"),
          QStringLiteral("按原参数重新开始 %1 的老化测试？").arg(what))) {
    return;
  }
  QJsonObject body;
  if (!ips.isEmpty()) {
    QJsonArray arr;
    for (const QString &ip : ips) arr.append(ip);
    body.insert(QStringLiteral("device_ips"), arr);
  }
  api()->post(QStringLiteral("tests/cluster/%1/reage").arg(clusterId), body,
              [this, clusterId](const QJsonDocument &doc, bool ok,
                                const QString &error) {
                if (!ok) {
                  Toast::show(
                      this,
                      QStringLiteral("重新老化失败：%1").arg(error), true);
                  return;
                }
                const QString newId =
                    doc.object().value(QStringLiteral("cluster_id")).toString();
                if (newId.isEmpty()) {
                  Toast::show(this, QStringLiteral("重新老化失败：缺少 cluster_id"),
                              true);
                  return;
                }
                api()->post(
                    QStringLiteral("tests/cluster/%1/start").arg(newId),
                    QJsonObject(),
                    [this, newId](const QJsonDocument &, bool started,
                                  const QString &startError) {
                      if (!started) {
                        Toast::show(
                            this,
                            QStringLiteral("启动老化任务失败：%1")
                                .arg(startError),
                            true);
                        api()->del(
                            QStringLiteral("tests/cluster/%1").arg(newId),
                            nullptr);
                        return;
                      }
                      Toast::show(
                          this, QStringLiteral("已重新开始老化：%1").arg(newId));
                      if (!m_clusterTimer->isActive()) {
                        m_clusterTimer->start(5000);
                      }
                      api()->get(
                          QStringLiteral("tests/cluster/%1").arg(newId),
                          [this, newId](const QJsonDocument &detail,
                                        bool detailOk, const QString &) {
                            if (detailOk) {
                              addClusterCard(newId, detail.object());
                            } else {
                              refreshSingleCluster(newId);
                            }
                          });
                    });
              });
}

void AgingPage::stopCluster(const QString &clusterId) {
  if (!ConfirmDialog::ask(this, QStringLiteral("停止老化测试"),
                          QStringLiteral("确定停止集群 %1 的所有设备吗？")
                              .arg(clusterId))) {
    return;
  }
  api()->post(QStringLiteral("tests/cluster/%1/stop").arg(clusterId),
              QJsonObject(),
              [this, clusterId](const QJsonDocument &, bool ok,
                                const QString &error) {
                Toast::show(this,
                            ok ? QStringLiteral("已停止集群 %1").arg(clusterId)
                               : QStringLiteral("停止失败：%1").arg(error),
                            !ok);
                QTimer::singleShot(500, this,
                                   [this]() { refreshAllClusters(); });
              });
}

void AgingPage::resumeCluster(const QString &clusterId, QPushButton *button) {
  runAction(button, QStringLiteral("恢复中…"), QStringLiteral("监控已恢复"), this,
            [this, clusterId](ActionDone done) {
              api()->post(QStringLiteral("tests/cluster/%1/resume").arg(clusterId),
                          QJsonObject(),
                          [this, clusterId, done](const QJsonDocument &, bool ok,
                                                  const QString &error) {
                            if (!ok) {
                              done(false, error.isEmpty()
                                             ? QStringLiteral("恢复失败")
                                             : error);
                              return;
                            }
                            if (!m_clusterTimer->isActive())
                              m_clusterTimer->start(5000);
                            QTimer::singleShot(500, this, [this, clusterId]() {
                              refreshSingleCluster(clusterId);
                            });
                            done(true, QString());
                          });
            }, QStringLiteral("恢复失败"));
}

void AgingPage::dismissCluster(const QString &clusterId) {
  if (!ConfirmDialog::ask(this, QStringLiteral("清除集群"),
                          QStringLiteral("确定删除集群记录 %1 吗？")
                              .arg(clusterId))) {
    return;
  }
  api()->del(QStringLiteral("tests/cluster/%1").arg(clusterId),
             [this, clusterId](const QJsonDocument &, bool ok,
                               const QString &error) {
               if (!ok) {
                 Toast::show(
                     this, QStringLiteral("清除失败：%1").arg(error), true);
                 return;
               }
               removeClusterCard(clusterId);
               Toast::show(this, QStringLiteral("已清除"));
             });
}

void AgingPage::nodeStart(const QString &testId, QPushButton *button) {
  if (testId.isEmpty()) return;
  runAction(button, QStringLiteral("启动中…"), QStringLiteral("已启动"), this,
            [this, testId](ActionDone done) {
              api()->post(QStringLiteral("tests/%1/start").arg(testId),
                          QJsonObject(),
                          [this, done](const QJsonDocument &, bool ok,
                                       const QString &error) {
                            if (!ok) {
                              done(false, error.isEmpty()
                                             ? QStringLiteral("启动失败")
                                             : error);
                              return;
                            }
                            QTimer::singleShot(800, this,
                                               [this]() { refreshAllClusters(); });
                            done(true, QString());
                          });
            }, QStringLiteral("启动失败"));
}

void AgingPage::nodeStop(const QString &testId, QPushButton *button) {
  if (testId.isEmpty()) return;
  if (QMessageBox::question(
          this, QStringLiteral("确认停止节点老化"),
          QStringLiteral("停止该节点的老化测试？\n"
                         "温度/时长记录会中断，已产生的数据保留。"),
          QMessageBox::Yes | QMessageBox::No, QMessageBox::No) !=
      QMessageBox::Yes)
    return;
  runAction(button, QStringLiteral("停止中…"), QStringLiteral("已停止"), this,
            [this, testId](ActionDone done) {
              api()->post(QStringLiteral("tests/%1/stop").arg(testId),
                          QJsonObject(),
                          [this, done](const QJsonDocument &, bool ok,
                                       const QString &error) {
                            if (!ok) {
                              done(false, error.isEmpty()
                                             ? QStringLiteral("停止失败")
                                             : error);
                              return;
                            }
                            QTimer::singleShot(800, this,
                                               [this]() { refreshAllClusters(); });
                            done(true, QString());
                          });
            }, QStringLiteral("停止失败"));
}

void AgingPage::updateClusterEmptyState() {
  if (!m_clusterCard) return;
  const bool empty = m_clusters.isEmpty();
  m_clusterEmpty->setVisible(empty);
  m_clusterHost->setVisible(!empty);
  if (empty) m_clusterEmpty->setText(m_clusterMessage);
  m_clusterCard->setTitle(
      empty ? QStringLiteral("集群状态")
            : QStringLiteral("集群状态（%1 个任务）").arg(m_clusters.size()));
}

void AgingPage::updateButtons() {
  if (m_startButton) m_startButton->setEnabled(!m_starting);
  if (m_scanButton) m_scanButton->setEnabled(!m_scanning);
}

void AgingPage::selectChartNode(const QString &testId, const QString &ip) {
  if (testId.isEmpty()) return;
  m_chartTestId = testId;
  m_chartIp = ip;
  if (m_chartTitle) {
    m_chartTitle->setText(
        QStringLiteral("设备 %1 · 任务 %2").arg(ip, testId));
  }
  refreshCharts();
  if (m_active && !m_chartTimer->isActive()) m_chartTimer->start(5000);
  if (m_chartDialog) {
    m_chartDialog->setWindowTitle(QStringLiteral("设备曲线 · %1").arg(ip));
    m_chartDialog->show();
    m_chartDialog->raise();
    m_chartDialog->activateWindow();
  }
}

void AgingPage::refreshCharts() {
  if (m_chartTestId.isEmpty()) return;
  const QString testId = m_chartTestId;
  // 优先拉多指标 metrics；404/空/失败时回退旧 /temperature（兼容旧后端）。
  api()->getWithStatus(
      QStringLiteral("tests/%1/metrics").arg(testId),
      [this, testId](const QJsonDocument &doc, bool ok, const QString &,
                     int httpStatus) {
        if (testId != m_chartTestId) return;
        const QJsonArray data =
            doc.object().value(QStringLiteral("data")).toArray();
        if (ok && !data.isEmpty()) {
          applyMetrics(doc);
          return;
        }
        if (httpStatus == 404 || (ok && data.isEmpty())) {
          fallbackToTemperature(testId);
          return;
        }
        if (!ok && (httpStatus == 404 || httpStatus == 405)) {
          fallbackToTemperature(testId);
          return;
        }
        // 其它错误（网络/5xx）：尝试旧接口，仍不行再显示错误。
        fallbackToTemperature(testId);
      });
  api()->get(QStringLiteral("tests/%1/loop-timing").arg(testId),
             [this, testId](const QJsonDocument &doc, bool ok,
                            const QString &error) {
               if (testId != m_chartTestId) return;
               if (!ok) {
                 m_loopEmpty->setText(
                     QStringLiteral("每轮时间加载失败：%1").arg(error));
                 m_loopStack->setCurrentWidget(m_loopEmpty);
                 m_loopSummary->clear();
                 return;
               }
               applyLoopTiming(doc);
             });
}

void AgingPage::fallbackToTemperature(const QString &testId) {
  api()->get(QStringLiteral("tests/%1/temperature").arg(testId),
             [this, testId](const QJsonDocument &doc, bool ok,
                            const QString &error) {
               if (testId != m_chartTestId) return;
               if (!ok) {
                 m_tempEmpty->setText(
                     QStringLiteral("多指标数据加载失败：%1").arg(error));
                 m_tempStack->setCurrentWidget(m_tempEmpty);
                 m_tempSummary->clear();
                 return;
               }
               applyTemperature(doc, true);
             });
}

void AgingPage::applyMetrics(const QJsonDocument &doc) {
  const QJsonObject object = doc.object();
  const QJsonArray data = object.value(QStringLiteral("data")).toArray();
  QVector<AgingMetricPoint> points;
  points.reserve(data.size());
  double previousTick = 0.0;
  double firstEpoch = std::numeric_limits<double>::quiet_NaN();
  for (int i = 0; i < data.size(); ++i) {
    const QJsonObject item = data.at(i).toObject();
    AgingMetricPoint p;
    // 时间轴：优先 elapsed_s，其次 time 相对首点的秒数，再次按 index。
    double tick = item.value(QStringLiteral("elapsed_s"))
                      .toDouble(std::numeric_limits<double>::quiet_NaN());
    if (!std::isfinite(tick)) {
      const QString timeText = item.value(QStringLiteral("time")).toString();
      if (!timeText.isEmpty()) {
        const double epoch =
            QDateTime::fromString(timeText, Qt::ISODate).toSecsSinceEpoch();
        if (std::isfinite(epoch) && epoch > 0) {
          if (!std::isfinite(firstEpoch)) firstEpoch = epoch;
          tick = epoch - firstEpoch;
        }
      }
    }
    if (!std::isfinite(tick)) tick = i;
    if (tick < previousTick) tick = previousTick;
    previousTick = tick;
    p.timeSec = tick;

    const QJsonArray thermal = item.value(QStringLiteral("thermal_c")).toArray();
    if (!thermal.isEmpty() && thermal.at(0).isDouble())
      p.set(AgingMetric::Temp, thermal.at(0).toDouble());
    auto setIf = [&](AgingMetric metric, const char *key) {
      const QJsonValue v = item.value(QLatin1String(key));
      if (v.isDouble()) p.set(metric, v.toDouble());
    };
    setIf(AgingMetric::Fan, "fan_rpm");
    setIf(AgingMetric::CpuMhz, "cpu_mhz");
    setIf(AgingMetric::TpuMhz, "tpu_mhz");
    setIf(AgingMetric::CpuUtil, "cpu_util");
    setIf(AgingMetric::TpuUtil, "tpu_util");
    setIf(AgingMetric::VencFps, "venc_fps");
    setIf(AgingMetric::VdecFps, "vdec_fps");
    setIf(AgingMetric::JpuFps, "jpu_fps");
    points.append(p);
  }

  const QString chartTestId = m_chartTestId;
  if (!points.isEmpty()) {
    m_latestMetricSample.insert(chartTestId, data.last().toObject());
    refreshNodeMetricLabels(chartTestId);
  }

  if (points.isEmpty()) {
    m_tempEmpty->setText(QStringLiteral("暂无多指标数据"));
    m_tempStack->setCurrentWidget(m_tempEmpty);
    m_tempSummary->setText(QStringLiteral("最高 - · 平均 - · 最后 -"));
    return;
  }
  m_tempChart->setPoints(points);  // 内部会降采样到 <=1000 点
  m_tempStack->setCurrentWidget(m_tempChart);

  const QJsonObject summary = object.value(QStringLiteral("summary")).toObject();
  auto pick = [&](const char *key, const char *field) {
    return summary.value(QLatin1String(key))
        .toObject()
        .value(QLatin1String(field))
        .toDouble(std::numeric_limits<double>::quiet_NaN());
  };
  auto avgOrCompute = [&](AgingMetric metric, const char *summaryKey) {
    double avg = pick(summaryKey, "avg");
    if (!std::isfinite(avg)) {
      double sum = 0.0;
      int n = 0;
      for (const AgingMetricPoint &p : points) {
        const double v = p.value(metric);
        if (std::isfinite(v)) {
          sum += v;
          ++n;
        }
      }
      if (n > 0) avg = sum / n;
    }
    return avg;
  };
  const double tempMax =
      std::isfinite(pick("temp", "max")) ? pick("temp", "max")
      : std::isfinite(pick("temp", "last")) ? pick("temp", "last")
      : std::numeric_limits<double>::quiet_NaN();
  const double tempAvg = avgOrCompute(AgingMetric::Temp, "temp");
  // 最后值：优先 summary.temp.last，否则取最后一个有效温度。
  double tempLast = pick("temp", "last");
  if (!std::isfinite(tempLast)) {
    for (int i = points.size() - 1; i >= 0; --i) {
      if (std::isfinite(points.at(i).value(AgingMetric::Temp))) {
        tempLast = points.at(i).value(AgingMetric::Temp);
        break;
      }
    }
  }
  auto dash = [](double v, int decimals, const QString &unit) {
    if (!std::isfinite(v)) return QStringLiteral("-");
    return QString::number(v, 'f', decimals) + unit;
  };
  QStringList parts;
  parts << QStringLiteral("最高 %1").arg(dash(tempMax, 1, QStringLiteral(" °C")));
  parts << QStringLiteral("平均 %1").arg(dash(tempAvg, 1, QStringLiteral(" °C")));
  parts << QStringLiteral("最后 %1").arg(dash(tempLast, 1, QStringLiteral(" °C")));
  parts << QStringLiteral("风扇 %1").arg(dash(pick("fan", "last"), 0, QStringLiteral(" RPM")));
  parts << QStringLiteral("CPU %1").arg(dash(pick("cpu_util", "last"), 1, QStringLiteral("%")));
  parts << QStringLiteral("TPU %1").arg(dash(pick("tpu_util", "last"), 1, QStringLiteral("%")));
  parts << QStringLiteral("%1 个采样点").arg(points.size());
  m_tempSummary->setText(parts.join(QStringLiteral(" · ")));
}

void AgingPage::applyTemperature(const QJsonDocument &doc, bool fallback) {
  Q_UNUSED(fallback);
  QVector<AgingMetricPoint> points;
  const QJsonArray data = doc.object().value(QStringLiteral("data")).toArray();
  for (int i = 0; i < data.size(); ++i) {
    const QJsonObject item = data.at(i).toObject();
    const double temp = item.value(QStringLiteral("temp_c"))
                            .toDouble(item.value(QStringLiteral("temp"))
                                          .toDouble(std::numeric_limits<double>::quiet_NaN()));
    const double seconds = item.value(QStringLiteral("aging_sec"))
                               .toDouble(i);
    if (!std::isfinite(temp)) continue;
    AgingMetricPoint p;
    p.timeSec = seconds;
    p.set(AgingMetric::Temp, temp);
    points.append(p);
  }
  double maxTemp = doc.object().value(QStringLiteral("max_temp")).toDouble();
  double avgTemp = doc.object().value(QStringLiteral("avg_temp")).toDouble();
  if (points.isEmpty()) {
    m_tempEmpty->setText(QStringLiteral("暂无温度数据"));
    m_tempStack->setCurrentWidget(m_tempEmpty);
    m_tempSummary->setText(QStringLiteral("最高 - °C · 平均 - °C · 最后 - °C"));
    return;
  }
  if (maxTemp == 0.0 && avgTemp == 0.0) {
    double sum = 0.0;
    maxTemp = points.first().value(AgingMetric::Temp);
    for (const AgingMetricPoint &point : points) {
      maxTemp = std::max(maxTemp, point.value(AgingMetric::Temp));
      sum += point.value(AgingMetric::Temp);
    }
    avgTemp = sum / points.size();
  }
  m_tempChart->setPoints(points);
  m_tempStack->setCurrentWidget(m_tempChart);
  m_tempSummary->setText(
      QStringLiteral("最高 %1 °C · 平均 %2 °C · 最后 %3 °C · %4 个采样点（旧温度接口）")
          .arg(maxTemp, 0, 'f', 1)
          .arg(avgTemp, 0, 'f', 1)
          .arg(points.last().value(AgingMetric::Temp), 0, 'f', 1)
          .arg(points.size()));
}

void AgingPage::refreshNodeMetricLabels(const QString &testId) {
  for (ClusterUi *cluster : m_clusters) {
    for (NodeUi &node : cluster->nodes) {
      if (node.testId != testId) continue;
      const QJsonObject latest = m_latestMetricSample.value(testId);
      if (latest.isEmpty()) continue;
      const QJsonArray thermal = latest.value(QStringLiteral("thermal_c")).toArray();
      const double temp = !thermal.isEmpty() && thermal.at(0).isDouble()
                              ? thermal.at(0).toDouble()
                              : std::numeric_limits<double>::quiet_NaN();
      const double fan = latest.value(QStringLiteral("fan_rpm"))
                             .toDouble(std::numeric_limits<double>::quiet_NaN());
      const double tpuUtil = latest.value(QStringLiteral("tpu_util"))
                                 .toDouble(std::numeric_limits<double>::quiet_NaN());
      auto dash = [](double v, int decimals, const QString &unit) {
        if (!std::isfinite(v)) return QStringLiteral("-");
        return QString::number(v, 'f', decimals) + unit;
      };
      node.temperature->setText(
          QStringLiteral("温度：%1 · 风扇：%2 · TPU 利用率：%3")
              .arg(dash(temp, 1, QStringLiteral(" °C")),
                   dash(fan, 0, QStringLiteral(" RPM")),
                   dash(tpuUtil, 1, QStringLiteral("%"))));
    }
  }
}

void AgingPage::applyLoopTiming(const QJsonDocument &doc) {
  QJsonArray loops =
      doc.object().value(QStringLiteral("aging_loops")).toArray();
  if (loops.isEmpty()) {
    loops = doc.object().value(QStringLiteral("data")).toArray();
  }
  QVector<QPointF> points;
  for (const QJsonValue &value : loops) {
    const QJsonObject item = value.toObject();
    const double loop = item.value(QStringLiteral("loop")).toDouble();
    const double duration = item.value(QStringLiteral("duration_sec"))
                                .toDouble(item.value(QStringLiteral("duration"))
                                              .toDouble());
    points.append(QPointF(loop, duration));
  }
  const QJsonObject object = doc.object();
  const int totalLoops =
      object.value(QStringLiteral("total_loops")).toInt(points.size());
  const int reboots =
      object.value(QStringLiteral("reboot_cycles")).toInt();
  const bool running = object.value(QStringLiteral("is_running")).toBool();
  m_loopSummary->setText(
      QStringLiteral("总轮次：%1 · 重启次数：%2 · 状态：%3")
          .arg(totalLoops)
          .arg(reboots)
          .arg(running ? QStringLiteral("运行中") : QStringLiteral("已完成")));
  if (points.isEmpty()) {
    m_loopEmpty->setText(QStringLiteral("暂无每轮时间数据"));
    m_loopStack->setCurrentWidget(m_loopEmpty);
    return;
  }
  m_loopChart->setPoints(points);
  m_loopStack->setCurrentWidget(m_loopChart);
}
