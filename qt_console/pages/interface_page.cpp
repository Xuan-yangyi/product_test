#include "pages/interface_page.h"

#include "api_client.h"
#include "ui/dialogs.h"
#include "ui/product_line.h"
#include "ui/rework_relabel.h"
#include "ui/theme.h"
#include "ui/widgets.h"

#include <QCheckBox>
#include <QAbstractItemView>
#include <QColor>
#include <QComboBox>
#include <QDialog>
#include <QFormLayout>
#include <QGridLayout>
#include <QHash>
#include <QHBoxLayout>
#include <QHeaderView>
#include <QJsonArray>
#include <QJsonDocument>
#include <QLabel>
#include <QLayoutItem>
#include <QLineEdit>
#include <QInputDialog>
#include <QApplication>
#include <QMessageBox>
#include <QPlainTextEdit>
#include <QPointer>
#include <QProgressBar>
#include <QPushButton>
#include <QRegularExpression>
#include <QScrollArea>
#include <QScrollBar>
#include <QSettings>
#include <QSharedPointer>
#include <QSignalBlocker>
#include <QTabBar>
#include <QTabWidget>
#include <QTableWidgetItem>
#include <QTextCursor>
#include <QTextDocument>
#include <QTime>
#include <QTimer>
#include <QUrl>
#include <QVBoxLayout>
#include <QtMath>

#include <algorithm>

namespace {

QString statusText(const QString &status) {
  if (status == QStringLiteral("running")) return QStringLiteral("运行中");
  if (status == QStringLiteral("completed")) return QStringLiteral("完成");
  if (status == QStringLiteral("failed")) return QStringLiteral("失败");
  if (status == QStringLiteral("stopped")) return QStringLiteral("已停止");
  if (status == QStringLiteral("pending")) return QStringLiteral("等待");
  if (status == QStringLiteral("interrupted")) return QStringLiteral("已中断");
  return status;
}

QString caseLabelFor(const QString &name, const QString &fallback) {
  static const QHash<QString, QString> labels = {
      {QStringLiteral("burn_emmc"), QStringLiteral("烧录eMMC")},
      {QStringLiteral("chip_type_check"), QStringLiteral("芯片型号检查")},
      {QStringLiteral("ddr_size_check"), QStringLiteral("DDR容量检查")},
      {QStringLiteral("firmware_version_check"), QStringLiteral("固件版本检查")},
      {QStringLiteral("upload_test_files"), QStringLiteral("上传测试文件")},
      {QStringLiteral("burn_oem"), QStringLiteral("烧录OEM")},
      {QStringLiteral("led_check"), QStringLiteral("LED检查")},
      {QStringLiteral("hdmi_check"), QStringLiteral("HDMI检查")},
      {QStringLiteral("hdmi_camera_check"), QStringLiteral("HDMI自动识别")},
      {QStringLiteral("i2c_pmbus_check"), QStringLiteral("I2C回环（PMBus）")},
      {QStringLiteral("i2c_rtc_check"), QStringLiteral("I2C回环（RTC）")},
      {QStringLiteral("uart_loopback_check"), QStringLiteral("UART1自回环")},
      {QStringLiteral("can_loopback_check"), QStringLiteral("CAN回环")},
      {QStringLiteral("fan_tach_check"), QStringLiteral("风扇转速")},
      {QStringLiteral("pcie_loopback_check"), QStringLiteral("PCIE回环")},
      {QStringLiteral("usb1_uart0_loopback_check"),
       QStringLiteral("USB1+UART0回环")},
      {QStringLiteral("usb0_rtc_uart_loopback_check"),
       QStringLiteral("USB0+RTC UART回环")},
      {QStringLiteral("phoenix_check"), QStringLiteral("凤凰端子检查")},
      {QStringLiteral("power_key_check"), QStringLiteral("电源键检查")},
      {QStringLiteral("reset_key_check"), QStringLiteral("复位键检查")},
      {QStringLiteral("rtc_cell_check"), QStringLiteral("RTC电池检查")},
      {QStringLiteral("audio_check"), QStringLiteral("音频检查")},
      {QStringLiteral("sdcard_check"), QStringLiteral("SD卡检测")},
      {QStringLiteral("audio_digital_loopback_check"),
       QStringLiteral("音频数字回环")},
      {QStringLiteral("usb_check"), QStringLiteral("USB检查")},
      {QStringLiteral("drive_check"), QStringLiteral("硬盘检查")},
      {QStringLiteral("eth_check"), QStringLiteral("以太网检查")},
      {QStringLiteral("4g_check"), QStringLiteral("4G检查")},
      {QStringLiteral("5g_check"), QStringLiteral("5G检查")},
      {QStringLiteral("wifi_check"), QStringLiteral("WiFi检查")},
      {QStringLiteral("bluetooth_check"), QStringLiteral("蓝牙检查")},
      {QStringLiteral("emmc_check"), QStringLiteral("eMMC检查")},
      {QStringLiteral("burn_board_sn"), QStringLiteral("烧录主板SN")},
      {QStringLiteral("burn_device_sn"), QStringLiteral("烧录设备SN")},
      {QStringLiteral("set_interface_flag"), QStringLiteral("设置接口标志")},
      {QStringLiteral("remove_test_files"), QStringLiteral("清理测试文件")},
      {QStringLiteral("rs232_check"), QStringLiteral("RS232检查")},
      {QStringLiteral("rs485_check"), QStringLiteral("RS485检查")},
      {QStringLiteral("io_check"), QStringLiteral("IO检查")},
      {QStringLiteral("can_check"), QStringLiteral("CAN检测")},
      {QStringLiteral("ssd_check"), QStringLiteral("SSD检测")},
  };
  const QString label = labels.value(name);
  return label.isEmpty() ? (fallback.isEmpty() ? name : fallback) : label;
}

QWidget *makeRow(QWidget *parent, QHBoxLayout **layout) {
  auto *host = new QWidget(parent);
  auto *row = new QHBoxLayout(host);
  row->setContentsMargins(0, 0, 0, 0);
  row->setSpacing(12);
  if (layout) *layout = row;
  return host;
}

QString interactionKey(const QJsonObject &request) {
  const QString created =
      request.value(QStringLiteral("created_at")).toString();
  if (!created.isEmpty()) {
    return request.value(QStringLiteral("test_id")).toString() +
           QLatin1Char('|') + created;
  }
  return request.value(QStringLiteral("test_id")).toString() +
         QLatin1Char('|') +
         request.value(QStringLiteral("step_name")).toString() +
         QLatin1Char('|') +
         request.value(QStringLiteral("message")).toString();
}

// FastAPI error bodies carry {"detail": ...}; surface the backend reason
// instead of "HTTP 409: {...}" / "Error transferring ...".
QString detailOf(const QJsonDocument &doc, const QString &fallback) {
  if (doc.isObject()) {
    const QJsonValue detail = doc.object().value(QStringLiteral("detail"));
    if (detail.isString() && !detail.toString().isEmpty())
      return detail.toString();
    if (detail.isArray()) {
      QStringList parts;
      for (const QJsonValue &value : detail.toArray()) {
        QString message =
            value.toObject().value(QStringLiteral("msg")).toString();
        if (message.isEmpty()) message = value.toString();
        if (!message.isEmpty()) parts << message;
      }
      if (!parts.isEmpty()) return parts.join(QStringLiteral("; "));
    }
  }
  if (fallback.startsWith(QStringLiteral("HTTP "))) {
    const int colon = fallback.indexOf(QStringLiteral(": "));
    if (colon > 0) {
      const QJsonDocument inner =
          QJsonDocument::fromJson(fallback.mid(colon + 2).toUtf8());
      const QJsonValue detail =
          inner.object().value(QStringLiteral("detail"));
      if (detail.isString() && !detail.toString().isEmpty())
        return detail.toString();
    }
  }
  return fallback;
}

QString actionLabel(const QString &action) {
  if (action == QStringLiteral("pause")) return QStringLiteral("暂停");
  if (action == QStringLiteral("resume")) return QStringLiteral("恢复");
  if (action == QStringLiteral("stop")) return QStringLiteral("停止");
  return action;
}

}  // namespace

InterfacePage::InterfacePage(ApiClient *api, QWidget *parent)
    : PageWidget(api, parent) {
  m_line = loadProductLine();
  m_testType = interfaceTestType(m_line);
  m_productModel = productModelOf(m_line);
  buildUi();
  attachActions();
  updateDtsUi();
  updateButtons();
  connect(m_pollTimer, &QTimer::timeout, this, &InterfacePage::pollCurrentTest);
  connect(m_autoTimer, &QTimer::timeout, this, &InterfacePage::autoTick);
}

bool InterfacePage::isCv84x6() const {
  return m_line == ProductLine::X2 || m_line == ProductLine::SM13;
}

ProductLine InterfacePage::currentLineFromDisk() const {
  return loadProductLine();
}

QString InterfacePage::productModelOf(ProductLine line) const {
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

bool InterfacePage::parseIp(const QString &text, quint32 *value) {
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

QString InterfacePage::ipToString(quint32 value) {
  return QStringLiteral("%1.%2.%3.%4")
      .arg((value >> 24) & 0xff)
      .arg((value >> 16) & 0xff)
      .arg((value >> 8) & 0xff)
      .arg(value & 0xff);
}

namespace {

// 接口循环 current_step 中文映射：SM13 写 OEM 后会清 ATFT 并等板子重启刷机，
// 必须让操作员看到「请重启板子开始刷机」，而不是英文状态码。
QString loopStepText(const QString &step) {
  const QString key = step.trimmed();
  if (key == QStringLiteral("starting")) return QStringLiteral("启动中");
  if (key == QStringLiteral("claiming_sn")) return QStringLiteral("领取 Device SN");
  if (key == QStringLiteral("waiting_sn")) return QStringLiteral("等待补号");
  if (key == QStringLiteral("writing_oem")) return QStringLiteral("生成 OEM");
  if (key == QStringLiteral("burning_device_sn"))
    return QStringLiteral("写入 Device SN");
  if (key == QStringLiteral("checking_device")) return QStringLiteral("检查设备/OEM");
  if (key == QStringLiteral("waiting_ssh")) return QStringLiteral("等待设备 SSH");
  if (key == QStringLiteral("waiting_flash")) return QStringLiteral("等待重启刷机");
  if (key == QStringLiteral("oem_fetch")) return QStringLiteral("设备拉取 OEM");
  if (key == QStringLiteral("oem_fetched")) return QStringLiteral("OEM 已拉取，烧录中");
  if (key == QStringLiteral("device_ready")) return QStringLiteral("设备就绪，开始测试");
  if (key == QStringLiteral("waiting_unplug")) return QStringLiteral("等待换板/断开");
  if (key == QStringLiteral("waiting_plug")) return QStringLiteral("等待新板 SSH");
  if (key == QStringLiteral("waiting_next")) return QStringLiteral("等待下一块板");
  if (key == QStringLiteral("idle")) return QStringLiteral("空闲");
  if (key == QStringLiteral("oem_failed")) return QStringLiteral("OEM 检查失败");
  if (key == QStringLiteral("failed")) return QStringLiteral("失败");
  if (key == QStringLiteral("paused")) return QStringLiteral("已暂停");
  if (key == QStringLiteral("stopped")) return QStringLiteral("已停止");
  if (key == QStringLiteral("waiting_retry")) return QStringLiteral("等待重试（当前 SN）");
  if (key == QStringLiteral("sn_exhausted")) return QStringLiteral("工单 SN 已用完");
  if (key == QStringLiteral("station_busy")) return QStringLiteral("工位被占用");
  if (key == QStringLiteral("waiting_pool")) return QStringLiteral("等待补号");
  if (key == QStringLiteral("preparing")) return QStringLiteral("准备（固件/OEM）");
  if (key == QStringLiteral("upgrading")) return QStringLiteral("TFTP 升级固件");
  return key;
}

// 状态列第二行：只显示启动/测试进度（串口 stage / 测试进度 / 短进度提示），
// 无串口进度时绝不回退复制 current_step/message（留给右侧「当前步骤/说明」列）。
QString loopProgressText(const QJsonObject &task,
                         const QJsonObject &progress) {
  const QString status = task.value(QStringLiteral("status")).toString();
  const QString step =
      task.value(QStringLiteral("current_step")).toString().trimmed();
  const QString session =
      task.value(QStringLiteral("serial_session")).toString();
  const QString serialPort =
      task.value(QStringLiteral("serial_port")).toString();
  const QString serialError =
      task.value(QStringLiteral("serial_error")).toString();
  const QString serialBound =
      task.value(QStringLiteral("serial_bound")).toString();
  const bool pausedOrFailed =
      status == QStringLiteral("paused") || status == QStringLiteral("pausing") ||
      status == QStringLiteral("error") || status == QStringLiteral("failed");

  // 暂停/失败：保留简短重试文案（仅此一处，不复制 message）。
  if (step == QStringLiteral("waiting_retry") &&
      (pausedOrFailed || status == QStringLiteral("stopped")))
    return QStringLiteral("等待重试（当前 SN）");

  if (!progress.isEmpty()) {
    const QString stage = progress.value(QStringLiteral("stage")).toString();
    const QString pstatus = progress.value(QStringLiteral("status")).toString();
    if (!pstatus.isEmpty() && pstatus != QStringLiteral("ok")) {
      const QString hint = progress.value(QStringLiteral("hint")).toString();
      return hint.isEmpty()
                 ? QStringLiteral("启动失败：%1").arg(pstatus)
                 : QStringLiteral("启动失败：%1").arg(hint.left(36));
    }
    // 任务已经开测/结束：旧串口进度是上一块板残留，不再覆盖任务真实进度
    static const QRegularExpression caseStepRe(
        QStringLiteral("（\\d+/\\d+）"));
    const bool testing =
        caseStepRe.match(step).hasMatch() ||
        step.startsWith(QStringLiteral("接口测试"));
    const bool ended =
        step == QStringLiteral("waiting_retry") ||
        step == QStringLiteral("done") ||
        status == QStringLiteral("stopped") ||
        status == QStringLiteral("completed");
    if (!testing && !ended) {
      const QJsonObject test =
          progress.value(QStringLiteral("test")).toObject();
      const int total = test.value(QStringLiteral("total")).toInt();
      const int done = test.value(QStringLiteral("done")).toInt();
      if (total > 0)
        return QStringLiteral("接口测试 %1/%2").arg(done).arg(total);
      if (stage == QStringLiteral("booted") || stage == QStringLiteral("test"))
        return QStringLiteral("启动完成");
      if (stage == QStringLiteral("waiting"))
        return QStringLiteral("启动中，等待上电");
      if (stage == QStringLiteral("uboot"))
        return QStringLiteral("启动中，U-Boot 25%");
      if (stage == QStringLiteral("kernel"))
        return QStringLiteral("启动中，内核 55%");
      if (stage == QStringLiteral("userspace"))
        return QStringLiteral("启动中，等待 sophon login");
      return QStringLiteral("—");
    }
  }

  // 测试进行中：current_step 形如「上传测试文件（3/18）」→ 标准化成接口测试进度。
  static const QRegularExpression caseProgressRe(
      QStringLiteral("（(\\d+)/(\\d+)）"));
  const QRegularExpressionMatch m = caseProgressRe.match(step);
  if (m.hasMatch() && status != QStringLiteral("stopped") &&
      status != QStringLiteral("completed"))
    return QStringLiteral("接口测试 %1/%2").arg(m.captured(1), m.captured(2));

  if (pausedOrFailed) return QStringLiteral("—");

  // 已建串口会话但尚未拿到 progress：除上面的测试进度（x/y）外不再复制
  // current_step/message，统一显示「—」（完整步骤留在右侧列）。
  if (!session.isEmpty()) return QStringLiteral("—");

  if (status == QStringLiteral("stopped") ||
      status == QStringLiteral("completed"))
    return QStringLiteral("—");
  // 无串口会话：绑定过串口但没开起来时明确提示；未绑定用「—」。
  if (!serialPort.isEmpty() || !serialError.isEmpty() ||
      !serialBound.isEmpty())
    return QStringLiteral("串口未开启");
  return QStringLiteral("—");
}

StatusTag::Kind loopStatusKind(const QString &status,
                               const QString &lastResult = QString()) {
  if (status == QStringLiteral("running")) return StatusTag::Warning;
  if (status == QStringLiteral("paused")) {
    return lastResult == QStringLiteral("fail") ? StatusTag::Danger
                                                : StatusTag::Info;
  }
  if (status == QStringLiteral("pausing")) return StatusTag::Info;
  if (status == QStringLiteral("error") || status == QStringLiteral("failed"))
    return StatusTag::Danger;
  if (status == QStringLiteral("stopped")) {
    return lastResult == QStringLiteral("fail") ? StatusTag::Danger
                                                : StatusTag::Info;
  }
  if (status == QStringLiteral("completed")) return StatusTag::Success;
  return StatusTag::Info;
}

QString loopStatusLabel(const QString &status,
                        const QString &lastResult = QString()) {
  if (status == QStringLiteral("running")) return QStringLiteral("运行中");
  if (status == QStringLiteral("pausing")) return QStringLiteral("暂停中");
  if (status == QStringLiteral("paused")) {
    return lastResult == QStringLiteral("fail") ? QStringLiteral("失败·暂停")
                                                : QStringLiteral("已暂停");
  }
  if (status == QStringLiteral("stopped")) return QStringLiteral("已停止");
  if (status == QStringLiteral("error")) return QStringLiteral("失败");
  if (status == QStringLiteral("completed")) return QStringLiteral("完成");
  return status;
}

const char *loopTabColor(const QString &status) {
  if (status == QStringLiteral("running")) return Theme::Success;
  if (status == QStringLiteral("paused") || status == QStringLiteral("pausing"))
    return Theme::Warning;
  if (status == QStringLiteral("error") || status == QStringLiteral("failed"))
    return Theme::Danger;
  return Theme::Info;
}

}  // namespace

void InterfacePage::resizeEvent(QResizeEvent *event) {
  PageWidget::resizeEvent(event);
  if (!m_rootLayout) return;
  const int side = qMax(20, (width() - 1400) / 2);
  m_rootLayout->setContentsMargins(side, 20, side, 20);
}

void InterfacePage::buildUi() {
  m_rootLayout = new QVBoxLayout(this);
  m_rootLayout->setContentsMargins(20, 20, 20, 20);
  m_rootLayout->setSpacing(16);
  auto *root = m_rootLayout;

  auto *header = new PageHeader(QStringLiteral("接口测试"), this);
  header->setTitlePixelSize(24);
  m_dtsLabel = mutedLabel(QString(), this);
  m_dtsButton = new QPushButton(QStringLiteral("DTS 配置"), this);
  m_oemButton = new QPushButton(QStringLiteral("烧录 OEM"), this);
  m_oemButton->setObjectName(QStringLiteral("primary"));
  m_oemButton->setVisible(m_line == ProductLine::X2 ||
                          m_line == ProductLine::SM13);
  header->addAction(m_dtsLabel);
  header->addAction(m_oemButton);
  header->addAction(m_dtsButton);
  root->addWidget(header);

  auto *scroll = new QScrollArea(this);
  scroll->setWidgetResizable(true);
  scroll->setFrameShape(QFrame::NoFrame);
  // Main InterfaceTestView caps the content at 1400px and centres it.  The
  // root margins (see resizeEvent) provide the centring; a stretch host would
  // shrink the cards to their sizeHint (~700px) instead of using 1400.
  auto *content = new QWidget(scroll);
  content->setMaximumWidth(1400);
  auto *layout = new QVBoxLayout(content);
  layout->setContentsMargins(0, 0, 4, 0);
  layout->setSpacing(16);
  scroll->setWidget(content);
  root->addWidget(scroll, 1);

  buildLoopCard(layout);

  // ---- IP 段扫描 ----
  auto *scanCard = new Card(QStringLiteral("IP 段扫描"), content);
  QHBoxLayout *scanRow = nullptr;
  QWidget *scanHost = makeRow(scanCard, &scanRow);
  m_dhcp = new QCheckBox(QStringLiteral("DHCP"), scanHost);
  QSettings settings(QStringLiteral("product-test"),
                     QStringLiteral("qt-console"));
  m_dhcp->setChecked(
      settings.value(QStringLiteral("interface/dhcp"), false).toBool());
  scanRow->addWidget(m_dhcp);
  scanRow->addWidget(new QLabel(QStringLiteral("起始 IP"), scanHost));
  m_startIp = new QLineEdit(scanHost);
  m_startIp->setPlaceholderText(QStringLiteral("10.80.40.1"));
  m_startIp->setFixedWidth(150);
  scanRow->addWidget(m_startIp);
  scanRow->addWidget(new QLabel(QStringLiteral("结束 IP"), scanHost));
  m_endIp = new QLineEdit(scanHost);
  m_endIp->setPlaceholderText(QStringLiteral("10.80.40.254"));
  m_endIp->setFixedWidth(150);
  scanRow->addWidget(m_endIp);
  m_scanButton = new QPushButton(QStringLiteral("扫描设备"), scanHost);
  m_scanButton->setObjectName(QStringLiteral("primary"));
  scanRow->addWidget(m_scanButton);
  scanRow->addStretch(1);
  scanCard->addWidget(scanHost);
  m_scanHint = mutedLabel(QString(), scanCard);
  m_scanHint->setWordWrap(true);
  scanCard->addWidget(m_scanHint);
  layout->addWidget(scanCard);

  // ---- 自动测试 ----
  auto *autoCard = new Card(QStringLiteral("自动测试"), content);
  QHBoxLayout *autoRow = nullptr;
  QWidget *autoHost = makeRow(autoCard, &autoRow);
  autoRow->addWidget(new QLabel(QStringLiteral("配置模板"), autoHost));
  m_profileCombo = new QComboBox(autoHost);
  m_profileCombo->setMinimumWidth(240);
  autoRow->addWidget(m_profileCombo);
  autoRow->addWidget(new QLabel(QStringLiteral("测试类型"), autoHost));
  m_testTypeCombo = new QComboBox(autoHost);
  m_testTypeCombo->setMinimumWidth(220);
  autoRow->addWidget(m_testTypeCombo);
  autoRow->addStretch(1);
  autoCard->addWidget(autoHost);

  QHBoxLayout *autoRow2 = nullptr;
  QWidget *autoHost2 = makeRow(autoCard, &autoRow2);
  autoRow2->addWidget(new QLabel(QStringLiteral("扫描范围"), autoHost2));
  m_autoRange = mutedLabel(QString(), autoHost2);
  autoRow2->addWidget(m_autoRange);
  m_resetButton = new QPushButton(QStringLiteral("重置已测记录"), autoHost2);
  autoRow2->addWidget(m_resetButton);
  m_autoStartButton = new QPushButton(QStringLiteral("开始自动测试"), autoHost2);
  m_autoStartButton->setObjectName(QStringLiteral("primary"));
  autoRow2->addWidget(m_autoStartButton);
  m_autoStopButton = new QPushButton(QStringLiteral("停止自动测试"), autoHost2);
  m_autoStopButton->setObjectName(QStringLiteral("danger"));
  autoRow2->addWidget(m_autoStopButton);
  autoRow2->addStretch(1);
  autoCard->addWidget(autoHost2);

  // 手工接口测试的工单上下文：用于结果关联和 IDH 回填；调试可不填。
  QHBoxLayout *orderRow = nullptr;
  QWidget *orderHost = makeRow(autoCard, &orderRow);
  orderRow->addWidget(new QLabel(QStringLiteral("工单号"), orderHost));
  m_woNoEdit = new QLineEdit(orderHost);
  m_woNoEdit->setPlaceholderText(QStringLiteral("可选，IDH 回填用"));
  m_woNoEdit->setMinimumWidth(220);
  orderRow->addWidget(m_woNoEdit);
  orderRow->addWidget(new QLabel(QStringLiteral("产测码"), orderHost));
  m_testCodeEdit = new QLineEdit(orderHost);
  m_testCodeEdit->setPlaceholderText(QStringLiteral("可选，身份/结果回填用"));
  m_testCodeEdit->setMinimumWidth(180);
  orderRow->addWidget(m_testCodeEdit);
  orderRow->addStretch(1);
  autoCard->addWidget(orderHost);

  m_autoState = mutedLabel(QStringLiteral("未启动"), autoCard);
  m_autoState->setWordWrap(true);
  autoCard->addWidget(m_autoState);
  layout->addWidget(autoCard);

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

  // ---- 测试项目 ----
  m_casesCard = new Card(QStringLiteral("测试项目"), content);
  QHBoxLayout *casesRow = nullptr;
  QWidget *casesHostRow = makeRow(m_casesCard, &casesRow);
  auto *casesAll = new QPushButton(QStringLiteral("全选"), casesHostRow);
  casesAll->setObjectName(QStringLiteral("linkButton"));
  auto *casesNone = new QPushButton(QStringLiteral("取消全选"), casesHostRow);
  casesNone->setObjectName(QStringLiteral("linkButton"));
  connect(casesAll, &QPushButton::clicked, this,
          [this]() { setAllCases(true); });
  connect(casesNone, &QPushButton::clicked, this,
          [this]() { setAllCases(false); });
  casesRow->addWidget(casesAll);
  casesRow->addWidget(casesNone);
  casesRow->addStretch(1);
  m_casesCard->addWidget(casesHostRow);

  m_casesState = mutedLabel(QStringLiteral("正在加载测试项目…"), m_casesCard);
  m_casesCard->addWidget(m_casesState);

  m_casesHost = new QWidget(m_casesCard);
  m_casesGrid = new QGridLayout(m_casesHost);
  m_casesGrid->setContentsMargins(0, 0, 0, 0);
  m_casesGrid->setHorizontalSpacing(20);
  m_casesGrid->setVerticalSpacing(8);
  m_casesCard->addWidget(m_casesHost);

  QHBoxLayout *startRow = nullptr;
  QWidget *startHost = makeRow(m_casesCard, &startRow);
  m_writeOem = new QCheckBox(QStringLiteral("写入 OEM"), startHost);
  // SE13/SM13 的 OEM 由页头“烧录 OEM”弹窗完成；后端会跳过 burn_oem，
  // 这个复选框对它们是无效控件，直接隐藏避免误以为已经写 OEM。
  m_writeOem->setVisible(m_line == ProductLine::Athena2);
  startRow->addWidget(m_writeOem);
  startRow->addStretch(1);
  m_startButton = new QPushButton(QStringLiteral("开始接口测试"), startHost);
  m_startButton->setObjectName(QStringLiteral("primary"));
  m_stopButton = new QPushButton(QStringLiteral("停止测试"), startHost);
  m_stopButton->setObjectName(QStringLiteral("danger"));
  startRow->addWidget(m_startButton);
  startRow->addWidget(m_stopButton);
  m_casesCard->addWidget(startHost);
  layout->addWidget(m_casesCard);

  // ---- 进度 / 日志 ----
  auto *progressCard = new Card(QStringLiteral("测试进度"), content);
  m_progressLabel = mutedLabel(QStringLiteral("空闲"), progressCard);
  m_progressLabel->setWordWrap(true);
  progressCard->addWidget(m_progressLabel);
  m_progress = new QProgressBar(progressCard);
  m_progress->setRange(0, 100);
  m_progress->setValue(0);
  m_progress->setTextVisible(true);
  progressCard->addWidget(m_progress);
  m_log = new QPlainTextEdit(progressCard);
  m_log->setObjectName(QStringLiteral("logView"));
  m_log->setReadOnly(true);
  m_log->setMinimumHeight(170);
  m_log->document()->setMaximumBlockCount(2000);
  progressCard->addWidget(m_log);
  layout->addWidget(progressCard);

  layout->addStretch(1);

  m_pollTimer = new QTimer(this);
  m_pollTimer->setInterval(2000);
  m_interactTimer = new QTimer(this);
  m_interactTimer->setInterval(2000);
  connect(m_interactTimer, &QTimer::timeout, this, [this]() {
    if (!m_active || !isVisible()) return;
    pollInteractions();
  });
  m_autoTimer = new QTimer(this);
  m_autoTimer->setSingleShot(true);

  updateCaseCardVisibility();
  applyDhcpRange(m_dhcp->isChecked());
  updateAutoHint();
  rebuildDeviceTable();
  rebuildCaseChecks();

  // Default test type is shown even before /test-types answers.
  m_testTypeCombo->addItem(m_testType, m_testType);
}

void InterfacePage::buildLoopCard(QVBoxLayout *layout) {
  m_loopCard = new Card(QStringLiteral("接口循环任务（按工位）"), this);
  auto *headHost = new QWidget(m_loopCard);
  auto *head = new QHBoxLayout(headHost);
  head->setContentsMargins(0, 0, 0, 0);
  head->setSpacing(8);
  m_loopHint = mutedLabel(
      QStringLiteral("输入产测码后按工位创建；行尾「操作」列可详情/暂停/恢复/"
                     "停止/不良品/删除。"),
      headHost);
  head->addWidget(m_loopHint, 1);
  m_loopRefresh = new QPushButton(QStringLiteral("刷新"), headHost);
  m_loopRefresh->setObjectName(QStringLiteral("linkButton"));
  head->addWidget(m_loopRefresh);
  m_loopCard->addWidget(headHost);

  m_loopTable = new DataTable(m_loopCard);
  // 状态列两行（第一行状态、第二行启动/测试进度），不再单独占「启动进度/用例进度」列；
  // 固定列宽收紧，保证 1920×1080 下操作列完整可见、不出现横向滚动。
  m_loopTable->setHeaders({QStringLiteral("工位"),
                           QStringLiteral("状态"),
                           QStringLiteral("当前 Device SN"),
                           QStringLiteral("上次通过"),
                           QStringLiteral("轮次"),
                           QStringLiteral("当前步骤/说明"),
                           QStringLiteral("最近结果"),
                           QStringLiteral("返工"),
                           QStringLiteral("重贴标签"),
                           QStringLiteral("任务"),
                           QStringLiteral("操作")});
  m_loopTable->setMinimumHeight(150);
  m_loopTable->setSelectionBehavior(QAbstractItemView::SelectRows);
  m_loopTable->setSelectionMode(QAbstractItemView::SingleSelection);
  // 单行显示，超长省略 + tooltip，避免多行换行把行高撑乱、字挤在一起
  m_loopTable->setWordWrap(false);
  m_loopTable->setTextElideMode(Qt::ElideRight);
  m_loopTable->verticalHeader()->setDefaultSectionSize(52);  // 两行状态 + 两行按钮
  auto *loopHeader = m_loopTable->horizontalHeader();
  loopHeader->setStretchLastSection(false);
  loopHeader->setSectionResizeMode(QHeaderView::Interactive);
  // 只有「当前步骤/说明」吸收剩余宽度，其余给固定宽度，防止互相挤压
  loopHeader->setSectionResizeMode(5, QHeaderView::Stretch);
  loopHeader->setSectionResizeMode(10, QHeaderView::Fixed);
  // 第 9 列只存任务 id，用于选中/操作，不显示
  m_loopTable->setColumnHidden(9, true);
  m_loopTable->setColumnWidth(0, 120);
  m_loopTable->setColumnWidth(1, 190);  // 状态两行：状态 + 启动/测试进度
  m_loopTable->setColumnWidth(2, 125);
  m_loopTable->setColumnWidth(3, 115);
  m_loopTable->setColumnWidth(4, 40);
  m_loopTable->setColumnWidth(6, 110);
  m_loopTable->setColumnWidth(7, 80);
  m_loopTable->setColumnWidth(8, 90);
  m_loopTable->setColumnWidth(10, 170);
  m_loopCard->addWidget(m_loopTable);

  // 下方串口 log：每个工位一个 tab（可横向滚动），同一时间只显示一个工位的 log
  m_serialTabs = new QTabWidget(m_loopCard);
  m_serialTabs->setObjectName(QStringLiteral("serialTabs"));
  m_serialTabs->setDocumentMode(false);
  m_serialTabs->setUsesScrollButtons(true);
  m_serialTabs->tabBar()->setExpanding(false);
  m_serialTabs->tabBar()->setElideMode(Qt::ElideRight);
  m_serialTabs->setMinimumHeight(140);
  m_serialTabs->setMaximumHeight(240);
  m_loopCard->addWidget(m_serialTabs);

  connect(m_loopTable, &QTableWidget::cellDoubleClicked, this,
          [this](int, int) { showLoopTest(); });
  connect(m_loopRefresh, &QPushButton::clicked, this,
          [this]() { loadLoopTasks(m_loopRefresh); });

  m_loopTimer = new QTimer(this);
  m_loopTimer->setInterval(3000);
  connect(m_loopTimer, &QTimer::timeout, this,
          [this]() { loadLoopTasks(); });

  m_serialTimer = new QTimer(this);
  m_serialTimer->setInterval(1000);
  connect(m_serialTimer, &QTimer::timeout, this,
          [this]() { pollSerial(); });
  // 串口日志合并追加：最多 200ms 刷一次，避免每个回调/工位都触发一次重排。
  m_serialFlushTimer = new QTimer(this);
  m_serialFlushTimer->setSingleShot(true);
  m_serialFlushTimer->setInterval(200);
  connect(m_serialFlushTimer, &QTimer::timeout, this,
          [this]() { flushSerialPending(); });
  connect(m_loopTable, &QTableWidget::itemSelectionChanged, this, [this]() {
    if (m_syncingSerialSelection) return;
    const QString id = selectedLoopId();
    if (!id.isEmpty()) selectSerialTabForTask(id);
  });
  connect(m_serialTabs, &QTabWidget::currentChanged, this, [this](int index) {
    if (m_syncingSerialSelection) return;
    const QString taskId = m_serialTabOrder.value(index);
    if (taskId.isEmpty()) return;
    m_syncingSerialSelection = true;
    selectLoopTask(taskId);
    m_syncingSerialSelection = false;
    flushSerialPending();
  });
  layout->addWidget(m_loopCard);
}

void InterfacePage::updateLoopRowProgress(int row) {
  if (row < 0 || row >= m_loopRows.size()) return;
  QPointer<ElidedLabel> guard = m_loopRows.at(row).progressLabel;
  if (!guard) return;
  const QJsonObject task =
      row < m_loopTasks.size() ? m_loopTasks.at(row) : QJsonObject();
  const QString session =
      task.value(QStringLiteral("serial_session")).toString();
  const QJsonObject progress = m_serialProgress.value(session);
  const QString text = loopProgressText(task, progress);
  const QString pstatus = progress.value(QStringLiteral("status")).toString();
  const bool failed = !pstatus.isEmpty() && pstatus != QStringLiteral("ok");
  const QString hint = progress.value(QStringLiteral("hint")).toString();
  ElidedLabel *label = guard.data();
  if (label->fullText() != text) label->setFullText(text);
  if (!label->property("pt_progress_failed").isValid() ||
      label->property("pt_progress_failed").toBool() != failed) {
    label->setProperty("pt_progress_failed", failed);
    label->setStyleSheet(
        failed ? QStringLiteral("color:%1;").arg(QString::fromLatin1(Theme::Danger))
               : QStringLiteral("color:%1; font-size:12px;")
                     .arg(QString::fromLatin1(Theme::TextSecondary)));
  }
  const QString tip = (failed && !hint.isEmpty()) ? hint : text;
  if (label->toolTip() != tip) label->setToolTip(tip);
}

int InterfacePage::loopRowForSession(const QString &session) const {
  if (session.isEmpty()) return -1;
  for (int i = 0; i < m_loopTasks.size(); ++i) {
    if (m_loopTasks.at(i).value(QStringLiteral("serial_session")).toString() ==
        session)
      return i;
  }
  return -1;
}

void InterfacePage::selectSerialTabForTask(const QString &taskId) {
  if (!m_serialTabs || taskId.isEmpty()) return;
  const int index = m_serialTabOrder.indexOf(taskId);
  if (index < 0) return;
  if (m_serialTabs->currentIndex() == index) return;
  m_syncingSerialSelection = true;
  m_serialTabs->setCurrentIndex(index);
  m_syncingSerialSelection = false;
}

void InterfacePage::syncSerialTabs(const QJsonArray &items) {
  if (!m_serialTabs) return;
  QStringList keep;
  QSet<QString> keepSet;
  QHash<QString, QJsonObject> tasks;
  for (const QJsonValue &value : items) {
    const QJsonObject task = value.toObject();
    const QString taskId = task.value(QStringLiteral("id")).toString();
    if (taskId.isEmpty()) continue;
    keep << taskId;
    keepSet.insert(taskId);
    tasks.insert(taskId, task);
  }

  const QString prevKey =
      m_serialTabs->currentIndex() >= 0
          ? m_serialTabs->tabBar()->tabData(m_serialTabs->currentIndex())
                .toString()
          : QString();
  m_syncingSerialSelection = true;

  // 1) 任务已删除/隐藏：移除 tab，先摘 map 再延迟释放页面（QPointer 防悬空）。
  for (int i = m_serialTabs->count() - 1; i >= 0; --i) {
    const QString key = m_serialTabs->tabBar()->tabData(i).toString();
    if (keepSet.contains(key)) continue;
    QWidget *page = m_serialTabs->widget(i);
    m_serialTabs->removeTab(i);
    SerialTabState state = m_serialTabsMap.take(key);
    if (!state.session.isEmpty()) m_serialPending.remove(state.session);
    if (page) {
      page->hide();
      page->deleteLater();
    }
  }

  // 2) 补齐缺失任务的 tab 页面（只创建一次，后续刷新复用）。
  for (const QString &taskId : keep) {
    if (m_serialTabsMap.contains(taskId)) continue;
    SerialTabState state;
    state.taskId = taskId;
    QWidget *page = new QWidget(m_serialTabs);
    state.page = page;
    auto *pageLayout = new QVBoxLayout(page);
    pageLayout->setContentsMargins(0, 0, 0, 0);
    pageLayout->setSpacing(4);
    auto *bar = new QHBoxLayout();
    bar->setContentsMargins(4, 2, 4, 0);
    auto *follow = new QCheckBox(QStringLiteral("跟随最新"), page);
    follow->setChecked(true);
    state.follow = follow;
    bar->addStretch(1);
    bar->addWidget(follow);
    pageLayout->addLayout(bar);
    auto *log = new QPlainTextEdit(page);
    log->setReadOnly(true);
    log->setMaximumBlockCount(3000);
    log->setMinimumHeight(80);
    log->setStyleSheet(
        QStringLiteral("QPlainTextEdit{background:#0f172a;color:#dbe7f5;"
                       "font-family:'DejaVu Sans Mono',monospace;"
                       "font-size:12px;}"));
    state.log = log;
    pageLayout->addWidget(log, 1);
    m_serialTabsMap.insert(taskId, state);
  }

  // 3) 只在任务集合/顺序变化时重排 tab；常规 3s 刷新不 remove/add。
  bool orderMatches = m_serialTabs->count() == keep.size();
  if (orderMatches) {
    for (int i = 0; i < keep.size(); ++i) {
      if (m_serialTabs->tabBar()->tabData(i).toString() != keep.at(i)) {
        orderMatches = false;
        break;
      }
    }
  }
  if (!orderMatches) {
    // 拆下已有 tab（不删除页面控件），再按 keep 顺序插回；缺失页面已在上面建好。
    while (m_serialTabs->count() > 0) m_serialTabs->removeTab(0);
    for (int idx = 0; idx < keep.size(); ++idx) {
      const QString taskId = keep.at(idx);
      QWidget *page = m_serialTabsMap.value(taskId).page;
      if (!page) continue;
      m_serialTabs->addTab(page, QString());
      m_serialTabs->tabBar()->setTabData(idx, taskId);
    }
  }
  m_serialTabOrder = keep;

  // 4) 原地更新每个 tab 的标题/提示/颜色/会话状态（内容不变时不触发重排重绘）。
  for (int idx = 0; idx < keep.size(); ++idx) {
    const QString taskId = keep.at(idx);
    auto mapIt = m_serialTabsMap.find(taskId);
    if (mapIt == m_serialTabsMap.end()) continue;
    SerialTabState &tab = mapIt.value();
    const QJsonObject task = tasks.value(taskId);
    const QString status = task.value(QStringLiteral("status")).toString();
    const QString name =
        task.value(QStringLiteral("name")).toString().isEmpty()
            ? QStringLiteral("工位%1")
                  .arg(task.value(QStringLiteral("station_no"))
                           .toVariant()
                           .toString())
            : task.value(QStringLiteral("name")).toString();
    const QString session =
        task.value(QStringLiteral("serial_session")).toString();
    const QString serialPort =
        task.value(QStringLiteral("serial_port")).toString();
    const QString serialError =
        task.value(QStringLiteral("serial_error")).toString();
    const QString serialBound =
        task.value(QStringLiteral("serial_bound")).toString();
    const QString serialTail =
        task.value(QStringLiteral("serial_tail")).toString();
    const QString lastResult =
        task.value(QStringLiteral("last_result")).toString();
    const bool ended = session.isEmpty() &&
                       (status == QStringLiteral("stopped") ||
                        status == QStringLiteral("completed"));
    QString title = QStringLiteral("%1 · %2")
                        .arg(name, loopStatusLabel(status, lastResult));
    if (ended) title += QStringLiteral("（已结束）");
    if (session.isEmpty() && serialTail.isEmpty()) {
      title += serialPort.isEmpty() && serialBound.isEmpty()
                   ? QStringLiteral(" · 未绑定串口")
                   : QStringLiteral(" · 串口未开启");
    }
    const QString tooltip =
        session.isEmpty()
            ? (serialPort.isEmpty() && serialBound.isEmpty()
                   ? QStringLiteral("未绑定串口")
                   : QStringLiteral("已绑定串口：%1")
                         .arg(serialPort.isEmpty() ? serialBound : serialPort))
            : QStringLiteral("串口实时 log（会话 %1）").arg(session);
    const QString colorName = QString::fromLatin1(loopTabColor(status));
    if (m_serialTabs->tabText(idx) != title)
      m_serialTabs->setTabText(idx, title);
    if (m_serialTabs->tabToolTip(idx) != tooltip)
      m_serialTabs->setTabToolTip(idx, tooltip);
    if (tab.lastColor != colorName) {
      tab.lastColor = colorName;
      m_serialTabs->tabBar()->setTabTextColor(idx, QColor(colorName));
    }
    if (m_serialTabs->tabBar()->tabData(idx).toString() != taskId)
      m_serialTabs->tabBar()->setTabData(idx, taskId);

    QPointer<QPlainTextEdit> logGuard = tab.log;
    if (!logGuard) continue;
    QPlainTextEdit *log = logGuard.data();
    if (session.isEmpty()) {
      if (!tab.session.isEmpty()) m_serialPending.remove(tab.session);
      tab.session.clear();
      // 任务停止/暂停时会话已释放，库里留了最后一段 log，供失败复盘
      if (!serialTail.isEmpty()) {
        if (tab.tailShown != serialTail) {
          tab.tailShown = serialTail;
          tab.ended = true;
          log->setPlainText(
              QStringLiteral("—— 任务结束前最后一段串口 log ——\n") + serialTail);
        }
        tab.ended = true;
        const QString ph = QStringLiteral("任务已结束（最后一段串口 log）");
        if (log->placeholderText() != ph) log->setPlaceholderText(ph);
      } else {
        // 会话已释放且没有 tail：保留已有 log 内容，不再清空
        tab.ended = true;
        tab.tailShown.clear();
        QString hint = QStringLiteral("未绑定串口（配置 → 工位/平台绑定 ttyUSB）");
        if (!serialPort.isEmpty()) {
          hint = serialError.isEmpty()
                     ? QStringLiteral("串口未开启")
                     : QStringLiteral("串口未开启：%1").arg(serialError.left(60));
        } else if (!serialBound.isEmpty()) {
          hint = QStringLiteral("已绑定串口（任务未运行）");
        }
        if (log->placeholderText() != hint) log->setPlaceholderText(hint);
      }
    } else if (tab.session != session) {
      // 新会话：清空旧 log 并从头展开当前缓冲
      if (!tab.session.isEmpty()) m_serialPending.remove(tab.session);
      tab.session = session;
      tab.ended = false;
      tab.tailShown.clear();
      log->clear();
      log->setPlaceholderText(QStringLiteral("等待串口输出…"));
      m_serialOffsets.remove(session);
      m_serialPending.remove(session);
    }
  }

  // 选中行与 tab 联动：表格选中的工位优先，否则延续上次选中的 tab，
  // 再否则选第一个有串口的工位（log 立刻有内容）
  QString want = selectedLoopId();
  if (want.isEmpty() || !m_serialTabOrder.contains(want))
    want = m_serialTabOrder.contains(prevKey) ? prevKey : QString();
  if (want.isEmpty()) {
    for (const QString &taskId : m_serialTabOrder) {
      const int row = loopRowById(taskId);
      if (row >= 0 && row < m_loopTasks.size() &&
          !m_loopTasks.at(row)
               .value(QStringLiteral("serial_session"))
               .toString()
               .isEmpty()) {
        want = taskId;
        break;
      }
    }
  }
  if (want.isEmpty()) want = m_serialTabOrder.value(0);
  const int index = m_serialTabOrder.indexOf(want);
  if (index >= 0 && m_serialTabs->currentIndex() != index)
    m_serialTabs->setCurrentIndex(index);
  m_syncingSerialSelection = false;
}

void InterfacePage::pollSerial() {
  if (!m_active || !m_loopTable) return;
  QSet<QString> seen;
  for (int row = 0; row < m_loopTasks.size(); ++row) {
    const QJsonObject task = m_loopTasks.at(row);
    const QString session =
        task.value(QStringLiteral("serial_session")).toString();
    if (session.isEmpty() || seen.contains(session)) continue;
    seen.insert(session);
    if (m_serialInFlight.contains(session)) continue;
    const qint64 offset = m_serialOffsets.value(session, 0);
    const QString path = QStringLiteral("serial/tail?session=%1&offset=%2")
                             .arg(session)
                             .arg(offset);
    m_serialInFlight.insert(session);
    api()->get(
        path,
        [this, session](const QJsonDocument &doc, bool ok, const QString &) {
          m_serialInFlight.remove(session);
          if (!ok || !m_active) return;
          const QJsonObject data =
              doc.object().value(QStringLiteral("data")).toObject();
          m_serialOffsets[session] =
              static_cast<qint64>(data.value(QStringLiteral("next")).toDouble());
          const QJsonObject progress =
              data.value(QStringLiteral("progress")).toObject();
          if (!progress.isEmpty() &&
              m_serialProgress.value(session) != progress) {
            m_serialProgress[session] = progress;
            const int row = loopRowForSession(session);
            if (row >= 0) updateLoopRowProgress(row);
          }
          const QString text = data.value(QStringLiteral("data")).toString();
          if (text.isEmpty()) return;
          bool tabActive = false;
          for (auto it = m_serialTabsMap.constBegin();
               it != m_serialTabsMap.constEnd(); ++it) {
            if (it.value().session == session && !it.value().ended) {
              tabActive = true;
              break;
            }
          }
          if (!tabActive) return;
          QString &pending = m_serialPending[session];
          if (pending.size() + text.size() > 512 * 1024)
            pending = pending.right(256 * 1024);
          pending += text;
          if (m_serialFlushTimer && !m_serialFlushTimer->isActive())
            m_serialFlushTimer->start();
        },
        this);
  }
}

void InterfacePage::flushSerialPending() {
  if (!m_serialTabs || m_serialPending.isEmpty()) return;
  QWidget *currentPage = m_serialTabs->currentWidget();
  for (auto it = m_serialTabsMap.begin(); it != m_serialTabsMap.end(); ++it) {
    SerialTabState &tab = it.value();
    if (tab.session.isEmpty() || tab.ended) continue;
    auto pit = m_serialPending.find(tab.session);
    if (pit == m_serialPending.end() || pit.value().isEmpty()) continue;
    QPointer<QPlainTextEdit> logGuard = tab.log;
    if (!logGuard) continue;
    QPlainTextEdit *log = logGuard.data();
    const QString text = m_serialPending.take(tab.session);
    const bool visible = tab.page && currentPage == tab.page.data();
    // 非当前 tab：合并追加但不移动可见光标/不强制滚动（一次 bulk 追加，
    // 避免每个串口包都触发一次布局/重绘）。
    if (!visible) log->setUpdatesEnabled(false);
    QTextCursor cursor(log->document());
    cursor.movePosition(QTextCursor::End);
    cursor.insertText(text);
    if (!visible) log->setUpdatesEnabled(true);
    if (visible && tab.follow && tab.follow->isChecked()) {
      QScrollBar *bar = log->verticalScrollBar();
      if (bar->value() != bar->maximum()) bar->setValue(bar->maximum());
    }
  }
}

// 原地刷新任务列表：按任务 id/顺序比对，顺序不变时只更新变化的单元格/widgets；
// 任务集合或顺序变化时才重建行。
void InterfacePage::applyLoopTasks(const QJsonArray &items) {
  if (!m_loopTable) return;
  QJsonArray usable;
  QVector<QJsonObject> tasks;
  QStringList ids;
  for (const QJsonValue &value : items) {
    const QJsonObject task = value.toObject();
    const QString id = task.value(QStringLiteral("id")).toString();
    if (id.isEmpty()) continue;
    usable.append(task);
    tasks.append(task);
    ids.append(id);
  }
  const QString selectedId = selectedLoopId();
  const bool sameOrder =
      m_loopTable->rowCount() == ids.size() &&
      m_loopRows.size() == ids.size() && m_loopRowIds == ids;
  m_loopTasks = tasks;
  if (!sameOrder) {
    rebuildLoopTable(usable);
  } else {
    m_loopTable->setUpdatesEnabled(false);
    for (int row = 0; row < tasks.size(); ++row)
      updateLoopRow(row, tasks.at(row));
    m_loopTable->setUpdatesEnabled(true);
  }
  syncSerialTabs(usable);
  if (!m_pendingLoopSelect.isEmpty() &&
      selectLoopTask(m_pendingLoopSelect)) {
    m_pendingLoopSelect.clear();
  } else if (!selectedId.isEmpty() && m_loopRowIds.contains(selectedId)) {
    const int selectedRow = loopRowById(selectedId);
    if (selectedRow >= 0 && m_loopTable->currentRow() != selectedRow)
      selectLoopTask(selectedId);
  } else if (selectedLoopId().isEmpty()) {
    // 没有选中时自动选第一个有串口的工位，log 面板立刻有内容
    for (int i = 0; i < m_loopTasks.size(); ++i) {
      if (!m_loopTasks.at(i)
               .value(QStringLiteral("serial_session"))
               .toString()
               .isEmpty()) {
        m_loopTable->selectRow(i);
        break;
      }
    }
  }
  const QString selectedIdNow = selectedLoopId();
  if (!selectedIdNow.isEmpty()) selectSerialTabForTask(selectedIdNow);
}

void InterfacePage::rebuildLoopTable(const QJsonArray &items) {
  if (!m_loopTable) return;
  m_loopTable->setUpdatesEnabled(false);
  m_loopTable->setRowCount(0);
  m_loopRows.clear();
  m_loopRowIds.clear();
  const int count = items.size();
  m_loopTable->setRowCount(count);
  m_loopRows.resize(count);
  for (int row = 0; row < count; ++row) {
    const QJsonObject task = items.at(row).toObject();
    m_loopRows[row].taskId =
        task.value(QStringLiteral("id")).toString();
    m_loopRowIds << m_loopRows[row].taskId;
    ensureLoopRowWidgets(row);
    updateLoopRow(row, task);
  }
  m_loopTable->setUpdatesEnabled(true);
}

void InterfacePage::ensureLoopRowWidgets(int row) {
  if (!m_loopTable || row < 0 || row >= m_loopRows.size()) return;
  LoopRowUi &ui = m_loopRows[row];
  auto ensureItem = [&](int col) {
    QTableWidgetItem *it = m_loopTable->item(row, col);
    if (!it) {
      it = new QTableWidgetItem();
      it->setFlags(it->flags() & ~Qt::ItemIsEditable);
      m_loopTable->setItem(row, col, it);
    }
  };
  for (int col : {0, 1, 2, 3, 4, 5, 6, 7, 8, 9}) ensureItem(col);
  if (!ui.statusHost) {
    auto *host = new QWidget(m_loopTable);
    auto *layout = new QVBoxLayout(host);
    layout->setContentsMargins(4, 2, 4, 2);
    layout->setSpacing(1);
    auto *tagRow = new QHBoxLayout();
    tagRow->setContentsMargins(0, 0, 0, 0);
    auto *tag = new StatusTag(StatusTag::Info, QString(), host);
    tagRow->addWidget(tag);
    tagRow->addStretch(1);
    layout->addLayout(tagRow);
    auto *progress = new ElidedLabel(host);
    progress->setObjectName(QStringLiteral("loopProgressLabel"));
    layout->addWidget(progress);
    m_loopTable->setCellWidget(row, 1, host);
    ui.statusHost = host;
    ui.statusTag = tag;
    ui.progressLabel = progress;
  }
  if (!ui.opsHost) {
    auto *ops = new QWidget(m_loopTable);
    auto *opsLayout = new QGridLayout(ops);
    opsLayout->setContentsMargins(2, 1, 2, 1);
    opsLayout->setHorizontalSpacing(3);
    opsLayout->setVerticalSpacing(1);
    m_loopTable->setCellWidget(row, 10, ops);
    ui.opsHost = ops;
  }
}

void InterfacePage::rebuildLoopRowOps(int row, const QJsonObject &task) {
  if (!m_loopTable || row < 0 || row >= m_loopRows.size()) return;
  LoopRowUi &ui = m_loopRows[row];
  const QString taskId = task.value(QStringLiteral("id")).toString();
  const QString status = task.value(QStringLiteral("status")).toString();
  const QString lastResult =
      task.value(QStringLiteral("last_result")).toString();
  const QString step =
      task.value(QStringLiteral("current_step")).toString();
  const QString currentSn =
      task.value(QStringLiteral("current_device_sn")).toString();
  const bool showPause = status == QStringLiteral("running") ||
                         status == QStringLiteral("pausing");
  const bool showResume = status == QStringLiteral("paused") ||
                          status == QStringLiteral("stopped");
  const bool showStop = status != QStringLiteral("stopped");
  const bool showDefective =
      status == QStringLiteral("stopped") &&
      lastResult == QStringLiteral("fail") &&
      step != QStringLiteral("oem_failed");
  const bool showRelease =
      (status == QStringLiteral("stopped") ||
       status == QStringLiteral("paused")) &&
      !currentSn.isEmpty();
  const bool showDelete = status == QStringLiteral("stopped") ||
                          status == QStringLiteral("paused");
  const QString opsKey =
      QStringLiteral("%1%2%3%4%5%6")
          .arg(showPause ? 1 : 0)
          .arg(showResume ? 1 : 0)
          .arg(showStop ? 1 : 0)
          .arg(showDefective ? 1 : 0)
          .arg(showRelease ? 1 : 0)
          .arg(showDelete ? 1 : 0);

  // 按钮集合没变就复用现有控件：重复重建会 delete 旧按钮，而调用栈里
  // （模态确认框内）可能还握着它的指针。
  if (ui.opsHost && ui.opsKey == opsKey) return;

  auto *ops = new QWidget(m_loopTable);
  auto *opsLayout = new QGridLayout(ops);
  opsLayout->setContentsMargins(2, 1, 2, 1);
  opsLayout->setHorizontalSpacing(3);
  opsLayout->setVerticalSpacing(1);
  int opIndex = 0;
  auto addOp = [&](const QString &text, const QString &color,
                   const std::function<void(QPushButton *)> &fn) {
    auto *button = new QPushButton(text, ops);
    button->setObjectName(QStringLiteral("linkButton"));
    button->setMinimumWidth(0);
    button->setMaximumHeight(24);
    if (!color.isEmpty())
      button->setStyleSheet(QStringLiteral("color:%1;").arg(color));
    connect(button, &QPushButton::clicked, this,
            [fn, button]() { fn(button); });
    opsLayout->addWidget(button, opIndex / 3, opIndex % 3);
    ++opIndex;
  };
  auto selectOrToast = [this, taskId]() -> bool {
    if (selectLoopTask(taskId)) return true;
    Toast::show(this, QStringLiteral("任务已不存在"), true);
    loadLoopTasks();
    return false;
  };
  addOp(QStringLiteral("详情"), QString(),
        [this, selectOrToast](QPushButton *) {
          if (selectOrToast()) showLoopTest();
        });
  if (showPause) {
    addOp(QStringLiteral("暂停"), QString::fromLatin1(Theme::Warning),
          [this, selectOrToast, taskId](QPushButton *btn) {
            if (selectOrToast())
              loopAction(QStringLiteral("pause"), btn, taskId);
          });
  }
  if (showResume) {
    addOp(QStringLiteral("恢复"), QString(),
          [this, selectOrToast, taskId](QPushButton *btn) {
            if (selectOrToast())
              loopAction(QStringLiteral("resume"), btn, taskId);
          });
  }
  if (showStop) {
    addOp(QStringLiteral("停止"), QString::fromLatin1(Theme::Danger),
          [this, selectOrToast, taskId](QPushButton *btn) {
            if (selectOrToast())
              loopAction(QStringLiteral("stop"), btn, taskId);
          });
  }
  if (showDefective) {
    addOp(QStringLiteral("不良品"), QString::fromLatin1(Theme::Danger),
          [this, selectOrToast](QPushButton *) {
            if (selectOrToast()) loopDefective();
          });
  }
  if (showRelease) {
    addOp(QStringLiteral("释放SN"), QString::fromLatin1(Theme::Warning),
          [this, selectOrToast](QPushButton *) {
            if (selectOrToast()) loopForceRelease();
          });
  }
  if (showDelete) {
    addOp(QStringLiteral("删除"), QString::fromLatin1(Theme::Danger),
          [this, selectOrToast](QPushButton *) {
            if (selectOrToast()) loopDelete();
          });
  }
  m_loopTable->setCellWidget(row, 10, ops);
  ui.opsHost = ops;
  ui.opsKey = opsKey;
}

void InterfacePage::updateLoopRow(int row, const QJsonObject &task) {
  if (!m_loopTable || row < 0 || row >= m_loopRows.size()) return;
  ensureLoopRowWidgets(row);
  LoopRowUi &ui = m_loopRows[row];
  auto setItem = [&](int col, const QString &text, const QString &tip,
                     const QColor &fg) {
    QTableWidgetItem *it = m_loopTable->item(row, col);
    if (!it) return;
    if (it->text() != text) it->setText(text);
    if (it->toolTip() != tip) it->setToolTip(tip);
    const bool hasFg = it->data(Qt::ForegroundRole).isValid();
    if (fg.isValid()) {
      if (!hasFg || it->foreground().color() != fg) it->setForeground(fg);
    } else if (hasFg) {
      it->setData(Qt::ForegroundRole, QVariant());
    }
  };
  const QString status = task.value(QStringLiteral("status")).toString();
  const QString message = task.value(QStringLiteral("message")).toString();
  const QString lastError =
      task.value(QStringLiteral("last_error")).toString();
  const QString lastResult =
      task.value(QStringLiteral("last_result")).toString();
  const QString statusText = loopStatusLabel(status, lastResult);
  // 暂停/错误时优先显示中文原因（如 Device SN 未更换），而不是上一轮 pass/fail
  const QString result =
      (status == QStringLiteral("paused") || status == QStringLiteral("error"))
          ? (message.isEmpty() ? lastError : message)
          : (!lastResult.isEmpty()
                 ? lastResult
                 : (!lastError.isEmpty() ? lastError : message));
  const QString name =
      task.value(QStringLiteral("name")).toString().isEmpty()
          ? QStringLiteral("工位%1")
                .arg(task.value(QStringLiteral("station_no"))
                         .toVariant()
                         .toString())
          : task.value(QStringLiteral("name")).toString();
  setItem(0, name, QString(), QColor());

  if (ui.statusTag)
    ui.statusTag->setTextAndKind(statusText, loopStatusKind(status, lastResult));
  if (QTableWidgetItem *si = m_loopTable->item(row, 1)) {
    if (si->data(Qt::UserRole).toString() != statusText)
      si->setData(Qt::UserRole, statusText);
  }
  updateLoopRowProgress(row);

  // 当前 SN：领到即在 IDH 标记为「使用中」（reserved），停止/取消才释放
  const QString curSn =
      task.value(QStringLiteral("current_device_sn")).toString();
  const QString snToken =
      task.value(QStringLiteral("reserve_token")).toString();
  const bool snInUse =
      !curSn.isEmpty() && !snToken.isEmpty() &&
      (status == QStringLiteral("running") ||
       status == QStringLiteral("pausing") ||
       status == QStringLiteral("paused"));
  setItem(2, snInUse ? QStringLiteral("%1 · 使用中").arg(curSn) : curSn,
          snInUse ? QStringLiteral(
                        "该 SN 已被 IDH 标记为使用中（reserved），其它工位领不到；\n"
                        "任务停止/取消后释放回未测池")
                  : QString(),
          snInUse ? QColor(QString::fromLatin1(Theme::Warning)) : QColor());

  setItem(3, task.value(QStringLiteral("last_passed_sn")).toString(),
          QString(), QColor());
  setItem(4,
          QString::number(task.value(QStringLiteral("current_cycle")).toInt()),
          QString(), QColor());

  const QString stepRaw =
      task.value(QStringLiteral("current_step")).toString();
  QString stepText = loopStepText(stepRaw);
  if (stepRaw == QStringLiteral("waiting_flash"))
    stepText = QStringLiteral("等待重启刷机（请重启板子）");
  if (!message.isEmpty()) {
    if (!stepText.isEmpty()) stepText += QStringLiteral(" · ");
    stepText += message;
  }
  const QString versionWarning =
      task.value(QStringLiteral("version_warning")).toString().trimmed();
  QString stepDisplay = stepText.left(220);
  QColor stepFg;
  if (!versionWarning.isEmpty()) {
    if (!stepDisplay.isEmpty())
      stepDisplay += QStringLiteral(" · ");
    stepDisplay += QStringLiteral("⚠ 固件版本告警（见详情）");
    stepFg = QColor(QString::fromLatin1(Theme::Warning));
  }
  setItem(5, stepDisplay,
          versionWarning.isEmpty() ? stepText : versionWarning, stepFg);

  setItem(6, result.left(200), result, QColor());

  // G5：返工任务在列表加“返工”标识与 relabel 状态列
  const QString orderType =
      task.value(QStringLiteral("order_type")).toString().trimmed().toLower();
  const bool reworkTask = orderType == QStringLiteral("rework");
  setItem(7,
          reworkTask
              ? QStringLiteral("返工·%1")
                    .arg(task.value(QStringLiteral("identity_policy"))
                             .toString())
              : QStringLiteral("-"),
          QString(),
          reworkTask ? QColor(QString::fromLatin1(Theme::Warning))
                     : QColor());
  const bool relabel = ReworkRelabel::required(task);
  setItem(8,
          reworkTask ? (relabel ? QStringLiteral("需要（重贴）")
                                : QStringLiteral("不需要"))
                     : QStringLiteral("-"),
          QString(),
          relabel ? QColor(QString::fromLatin1(Theme::Warning)) : QColor());
  const QString taskId = task.value(QStringLiteral("id")).toString();
  setItem(9, taskId, QString(), QColor());

  const bool showPause = status == QStringLiteral("running") ||
                         status == QStringLiteral("pausing");
  const bool showResume = status == QStringLiteral("paused") ||
                          status == QStringLiteral("stopped");
  const bool showStop = status != QStringLiteral("stopped");
  const bool showDefective =
      status == QStringLiteral("stopped") &&
      lastResult == QStringLiteral("fail") &&
      stepRaw != QStringLiteral("oem_failed");
  const bool showRelease =
      (status == QStringLiteral("stopped") ||
       status == QStringLiteral("paused")) &&
      !curSn.isEmpty();
  const bool showDelete = status == QStringLiteral("stopped") ||
                          status == QStringLiteral("paused");
  const QString opsKey =
      QStringLiteral("%1%2%3%4%5%6")
          .arg(showPause ? 1 : 0)
          .arg(showResume ? 1 : 0)
          .arg(showStop ? 1 : 0)
          .arg(showDefective ? 1 : 0)
          .arg(showRelease ? 1 : 0)
          .arg(showDelete ? 1 : 0);
  if (!ui.opsHost || ui.opsKey != opsKey)
    rebuildLoopRowOps(row, task);
}

void InterfacePage::applyLoopTaskUpdate(const QJsonObject &task) {
  const QString id = task.value(QStringLiteral("id")).toString();
  if (id.isEmpty()) return;
  const int row = loopRowById(id);
  if (row < 0) {
    loadLoopTasks();
    return;
  }
  m_loopTasks[row] = task;
  updateLoopRow(row, task);
  QJsonArray arr;
  for (const QJsonObject &t : m_loopTasks) arr.append(t);
  syncSerialTabs(arr);
}

QString InterfacePage::selectedLoopId() const {
  if (!m_loopTable) return QString();
  const int row = m_loopTable->currentRow();
  if (row < 0) return QString();
  QTableWidgetItem *cell = m_loopTable->item(row, 9);
  return cell ? cell->text() : QString();
}

int InterfacePage::loopRowById(const QString &id) const {
  for (int i = 0; i < m_loopTasks.size(); ++i) {
    if (m_loopTasks.at(i).value(QStringLiteral("id")).toString() == id)
      return i;
  }
  return -1;
}

bool InterfacePage::selectLoopTask(const QString &id) {
  const int row = loopRowById(id);
  if (row < 0 || !m_loopTable) return false;
  m_loopTable->selectRow(row);
  return true;
}

void InterfacePage::setParams(const QJsonObject &params) {
  const QString taskId = params.value(QStringLiteral("task_id")).toString();
  if (!taskId.isEmpty()) m_pendingLoopSelect = taskId;
}

void InterfacePage::loadLoopTasks(QPushButton *button) {
  if (!m_active || !m_loopTable) return;
  // 模态框（确认停止 / 提高计划轮次）打开期间不刷新表格：刷新可能重建表格行，
  // 把弹框调用栈里持有的按钮删掉。
  if (QApplication::activeModalWidget()) return;
  auto request = [this](ActionDone done) {
    api()->get(
        QStringLiteral("interface/loop/tasks"),
        [this, done](const QJsonDocument &doc, bool ok,
                     const QString &error) {
          if (!m_active || !m_loopTable) {
            if (done) done(false, QStringLiteral("页面已关闭"));
            return;
          }
          if (!ok) {
            m_loopHint->setText(
                QStringLiteral("循环任务读取失败：%1").arg(error.left(160)));
            if (done) done(false, error);
            return;
          }
          const QJsonArray items =
              doc.object().value(QStringLiteral("items")).toArray();
          applyLoopTasks(items);
          maybePromptRelabel(items);
          const QString hint =
              items.isEmpty()
                  ? QStringLiteral("还没有接口循环任务。在「工单任务」里选择"
                                   "「接口测试（循环）」创建。")
                  : QStringLiteral("%1 个循环任务 · 每 3 秒刷新")
                        .arg(items.size());
          if (m_loopHint->text() != hint) m_loopHint->setText(hint);
          // 刷机进度：写 OEM 后平台清 ATFT，板子重启由 U-Boot 自动 TFTP；
          // 这里显示每个工位的文件进度，并提示「请重启板子」。
          loadTftpProgress();
          if (done) done(true, QString());
        },
        this);
  };
  if (button)
    runAction(button, QStringLiteral("刷新中…"), QStringLiteral("循环任务已刷新"),
              this, request, QStringLiteral("刷新失败"), 0);
  else
    request(ActionDone());
}

void InterfacePage::loadTftpProgress() {
  if (!m_active) return;
  api()->get(
      QStringLiteral("production/tftp/status"),
      [this](const QJsonDocument &doc, bool ok, const QString &) {
        if (!m_active) return;
        QStringList rows;
        if (ok) {
          for (const QJsonValue &v :
               doc.object().value(QStringLiteral("stations")).toArray()) {
            const QJsonObject st = v.toObject();
            const int done = st.value(QStringLiteral("files_done")).toInt();
            const int total = st.value(QStringLiteral("files_total")).toInt();
            if (total <= 0 || done >= total) continue;
            rows << QStringLiteral("%1 刷机 %2/%3（%4%）")
                        .arg(st.value(QStringLiteral("station_name")).toString(),
                             QString::number(done), QString::number(total),
                             QString::number(
                                 st.value(QStringLiteral("percent")).toInt()));
          }
        }
        bool waitingFlash = false;
        for (const QJsonObject &t : m_loopTasks) {
          if (t.value(QStringLiteral("current_step")).toString() ==
              QStringLiteral("waiting_flash")) {
            waitingFlash = true;
            break;
          }
        }
        QStringList parts = rows;
        if (waitingFlash)
          parts.prepend(QStringLiteral("等待重启刷机：请重启板子开始刷机"));
        if (!parts.isEmpty())
          m_loopHint->setText(parts.join(QStringLiteral(" · ")));
      },
      this);
}

void InterfacePage::maybePromptRelabel(const QJsonArray &items) {
  for (const QJsonValue &value : items) {
    const QJsonObject task = value.toObject();
    if (!ReworkRelabel::required(task)) continue;
    const QString status =
        task.value(QStringLiteral("status")).toString().trimmed().toLower();
    const QString lastResult =
        task.value(QStringLiteral("last_result")).toString().trimmed().toLower();
    const bool finished =
        status == QStringLiteral("stopped") &&
        (lastResult == QStringLiteral("pass") ||
         lastResult == QStringLiteral("fail"));
    if (!finished) continue;
    const QString taskId = task.value(QStringLiteral("id")).toString();
    if (taskId.isEmpty() || m_relabelPrompted.contains(taskId)) continue;
    m_relabelPrompted.insert(taskId);
    const QString newSn = ReworkRelabel::newDeviceSn(task);
    // 任务完成且 relabel_required=1：显著提示，不必打开详情（非模态，
    // 不阻塞 3 秒轮询与其它操作）
    auto *box = new QMessageBox(
        QMessageBox::Warning, QStringLiteral("请重贴标签"),
        QStringLiteral("返工任务 %1 已完成，请重贴标签（新 DEVICE_SN=%2）")
            .arg(taskId, newSn.isEmpty() ? QStringLiteral("-") : newSn),
        QMessageBox::Ok, this);
    box->setObjectName(QStringLiteral("relabelPromptDialog"));
    box->setTextInteractionFlags(Qt::TextSelectableByMouse);
    box->setAttribute(Qt::WA_DeleteOnClose);
    box->setModal(false);
    box->show();
  }
}

void InterfacePage::loopAction(const QString &action, QPushButton *button,
                               const QString &taskId) {
  // 确认框/输入框是模态嵌套事件循环：期间任务列表可能刷新并重建行内按钮，
  // 手里这个「停止/恢复」按钮会被 delete；确认后再用裸指针就是 use-after-free。
  // 从这里开始只持有 QPointer，按钮被删也不会解引用野指针。
  QPointer<QPushButton> btn(button);
  const QString id = taskId.isEmpty() ? selectedLoopId() : taskId;
  if (id.isEmpty()) {
    Toast::show(this, QStringLiteral("请先选择一个循环任务"), true);
    return;
  }
  QJsonObject body;
  if (action == QStringLiteral("resume")) {
    const int row = loopRowById(id);
    if (row >= 0 && row < m_loopTasks.size()) {
      const QJsonObject task = m_loopTasks.at(row);
      const int maxCycles = task.value(QStringLiteral("max_cycles")).toInt();
      const int cycle = task.value(QStringLiteral("current_cycle")).toInt();
      if (maxCycles > 0 && cycle >= maxCycles) {
        bool ok = false;
        const int newMax = QInputDialog::getInt(
            this, QStringLiteral("提高计划轮次"),
            QStringLiteral("任务已完成计划轮次（%1/%2），恢复前需要提高计划轮次。\n"
                           "请输入新的计划轮次（必须大于 %3）：")
                .arg(cycle)
                .arg(maxCycles)
                .arg(cycle),
            cycle + 1, cycle + 1, 1000000, 1, &ok);
        if (!ok) return;
        body.insert(QStringLiteral("max_cycles"), newMax);
      }
    }
  }
  const QString label = actionLabel(action);
  if (action == QStringLiteral("stop") &&
      QMessageBox::question(
          this, QStringLiteral("确认停止循环任务"),
          QStringLiteral("停止该工位循环任务？\n"
                         "当前 SN/轮次会停在中间，已测结果保留。"),
          QMessageBox::Yes | QMessageBox::No, QMessageBox::No) !=
          QMessageBox::Yes)
    return;
  runAction(btn, QStringLiteral("%1中…").arg(label),
            QStringLiteral("循环任务已%1").arg(label), this,
            [this, action, id, body](ActionDone done) {
              api()->post(
                  QStringLiteral("interface/loop/tasks/") + id +
                      QLatin1Char('/') + action,
                  body,
                  [this, done, id](const QJsonDocument &doc, bool ok,
                                   const QString &error) {
                    if (!ok) {
                      done(false, error);
                      return;
                    }
                    // 后端返回 data=更新后的任务：立即原地刷新该行，不等 3s 轮询。
                    const QJsonObject data =
                        doc.object().value(QStringLiteral("data")).toObject();
                    if (!data.isEmpty() &&
                        !data.value(QStringLiteral("id")).toString().isEmpty()) {
                      applyLoopTaskUpdate(data);
                    } else {
                      loadLoopTasks();
                    }
                    done(true, QString());
                  },
                  this);
            }, QStringLiteral("%1失败").arg(label));
}

void InterfacePage::loopDefective() {
  const int row = m_loopTable ? m_loopTable->currentRow() : -1;
  if (row < 0 || row >= m_loopTasks.size()) {
    Toast::show(this, QStringLiteral("请先选择一个循环任务"), true);
    return;
  }
  const QJsonObject task = m_loopTasks.at(row);
  const QString id = task.value(QStringLiteral("id")).toString();
  const QString step = task.value(QStringLiteral("current_step")).toString();
  if (task.value(QStringLiteral("status")).toString() !=
          QStringLiteral("stopped") ||
      task.value(QStringLiteral("last_result")).toString() !=
          QStringLiteral("fail") ||
      step == QStringLiteral("oem_failed")) {
    Toast::show(this, QStringLiteral("当前任务不能标记不良品"), true);
    return;
  }
  const auto ret = QMessageBox::question(
      this, QStringLiteral("确认不良品"),
      QStringLiteral("将当前产品标记为不良品？\n"
                     "当前 SN 会标记为 defective 不再复用，"
                     "随后使用工单下一个 SN 创建新任务。"),
      QMessageBox::Yes | QMessageBox::No, QMessageBox::No);
  if (ret != QMessageBox::Yes) return;
  QJsonObject body;
  body.insert(QStringLiteral("action"), QStringLiteral("defective"));
  api()->post(QStringLiteral("interface/loop/tasks/") + id +
                  QStringLiteral("/failure-action"),
              body,
              [this](const QJsonDocument &, bool ok, const QString &error) {
                if (!ok) {
                  Toast::show(this,
                              QStringLiteral("标记不良品失败：%1")
                                  .arg(error.left(160)),
                              true);
                  return;
                }
                Toast::show(this, QStringLiteral("已标记不良品，已创建下一个 SN 的任务"),
                            false);
                loadLoopTasks();
              },
              this);
}

void InterfacePage::loopForceRelease() {
  const int row = m_loopTable ? m_loopTable->currentRow() : -1;
  if (row < 0 || row >= m_loopTasks.size()) {
    Toast::show(this, QStringLiteral("请先选择一个循环任务"), true);
    return;
  }
  const QJsonObject task = m_loopTasks.at(row);
  const QString id = task.value(QStringLiteral("id")).toString();
  const QString status = task.value(QStringLiteral("status")).toString();
  const QString ds =
      task.value(QStringLiteral("current_device_sn")).toString().trimmed();
  if ((status != QStringLiteral("stopped") &&
       status != QStringLiteral("paused")) || ds.isEmpty()) {
    Toast::show(this, QStringLiteral("当前任务不能强制释放 SN"), true);
    return;
  }
  bool ok = false;
  const QString reason = QInputDialog::getText(
      this, QStringLiteral("强制释放 SN"),
      QStringLiteral("工位 %1（%2）\n当前 SN：%3\n\n"
                     "只用于设备损坏/已确认空白板等无法自动证明"
                     "“未烧录”的场景。释放后该 SN 可再次烧录。\n\n"
                     "释放原因（必填）：")
          .arg(task.value(QStringLiteral("name")).toString(),
               task.value(QStringLiteral("station_ip")).toString(), ds),
      QLineEdit::Normal, QString(), &ok);
  if (!ok || reason.trimmed().isEmpty()) return;

  QJsonObject body;
  body.insert(QStringLiteral("confirm"), true);
  body.insert(QStringLiteral("reason"), reason.trimmed());
  body.insert(QStringLiteral("operator"), QStringLiteral("qt"));
  body.insert(QStringLiteral("device_sn"), ds);
  api()->post(QStringLiteral("interface/loop/tasks/") + id +
                  QStringLiteral("/release-claim"),
              body,
              [this](const QJsonDocument &, bool ok2, const QString &error) {
                if (!ok2) {
                  Toast::show(this,
                              QStringLiteral("释放 SN 失败：%1")
                                  .arg(error.left(200)),
                              true);
                  return;
                }
                Toast::show(this, QStringLiteral("已强制释放 SN，并记录审计日志"),
                            false);
                loadLoopTasks();
              },
              this);
}

void InterfacePage::loopDelete() {
  const QString id = selectedLoopId();
  if (id.isEmpty()) {
    Toast::show(this, QStringLiteral("请先选择一个循环任务"), true);
    return;
  }
  const auto ret = QMessageBox::question(
      this, QStringLiteral("确认删除"),
      QStringLiteral("删除选中循环任务？\n"
                     "任务配置和轮次记录会被清空；已测试的 SN 保持占用，"
                     "OEM 检查失败或未跑出结果的会释放。"),
      QMessageBox::Yes | QMessageBox::No, QMessageBox::No);
  if (ret != QMessageBox::Yes) return;
  api()->del(QStringLiteral("interface/loop/tasks/") + id,
             [this](const QJsonDocument &, bool ok, const QString &error) {
               if (!ok) {
                 Toast::show(this,
                             QStringLiteral("删除失败：%1").arg(error.left(160)),
                             true);
                 return;
               }
               Toast::show(this, QStringLiteral("任务已删除，数据已清空"), false);
               loadLoopTasks();
             },
             this);
}

void InterfacePage::showLoopTest() {
  const QString id = selectedLoopId();
  if (id.isEmpty()) {
    Toast::show(this, QStringLiteral("请先选择一个循环任务"), true);
    return;
  }
  auto *dialog = new QDialog(this);
  dialog->setAttribute(Qt::WA_DeleteOnClose);
  dialog->setWindowTitle(QStringLiteral("接口循环任务详情 %1").arg(id));
  dialog->resize(760, 520);
  auto *layout = new QVBoxLayout(dialog);
  layout->setContentsMargins(16, 14, 16, 14);
  layout->setSpacing(8);
  auto *summary = new QLabel(QStringLiteral("加载中…"), dialog);
  summary->setWordWrap(true);
  layout->addWidget(summary);
  // 返工任务详情（仅 order_type=rework 时显示；生产任务保持原样）
  auto *reworkLabel = new QLabel(dialog);
  reworkLabel->setWordWrap(true);
  reworkLabel->setTextFormat(Qt::RichText);
  reworkLabel->hide();
  layout->addWidget(reworkLabel);
  auto *versionWarnLabel = new QLabel(dialog);
  versionWarnLabel->setObjectName(QStringLiteral("versionWarningLabel"));
  versionWarnLabel->setWordWrap(true);
  versionWarnLabel->setTextFormat(Qt::RichText);
  versionWarnLabel->setStyleSheet(
      QStringLiteral("color:%1;").arg(QString::fromLatin1(Theme::Warning)));
  versionWarnLabel->hide();
  layout->addWidget(versionWarnLabel);
  auto *text = new QPlainTextEdit(dialog);
  text->setReadOnly(true);
  layout->addWidget(text, 1);
  auto *close = new QPushButton(QStringLiteral("关闭"), dialog);
  auto *buttons = new QHBoxLayout();
  buttons->addStretch(1);
  buttons->addWidget(close);
  layout->addLayout(buttons);
  connect(close, &QPushButton::clicked, dialog, &QDialog::close);

  QPointer<QDialog> dialogGuard(dialog);
  QPointer<QLabel> summaryGuard(summary);
  QPointer<QLabel> reworkGuard(reworkLabel);
  QPointer<QLabel> versionWarnGuard(versionWarnLabel);
  QPointer<QPlainTextEdit> textGuard(text);
  api()->get(
      QStringLiteral("interface/loop/tasks/") + id,
      [this, dialogGuard, summaryGuard, reworkGuard, versionWarnGuard, textGuard](const QJsonDocument &doc, bool ok,
                                             const QString &error) {
        if (!dialogGuard || !summaryGuard || !textGuard) return;
        if (!ok) {
          summaryGuard->setText(
              QStringLiteral("加载循环任务失败：%1").arg(error.left(200)));
          return;
        }
        const QJsonObject data = doc.object();
        summaryGuard->setText(
            QStringLiteral("工位 %1 · 状态 %2 · 当前 Device SN %3 · "
                           "上次通过 %4 · 轮次 %5 · 通过/失败 %6/%7")
                .arg(data.value(QStringLiteral("name")).toString(),
                     data.value(QStringLiteral("status")).toString(),
                     data.value(QStringLiteral("current_device_sn")).toString(),
                     data.value(QStringLiteral("last_passed_sn")).toString(),
                     QString::number(data.value(QStringLiteral("current_cycle")).toInt()),
                     QString::number(data.value(QStringLiteral("total_pass")).toInt()),
                     QString::number(data.value(QStringLiteral("total_fail")).toInt())));
        if (reworkGuard) {
          const QString orderType =
              data.value(QStringLiteral("order_type")).toString().trimmed().toLower();
          if (orderType == QStringLiteral("rework")) {
            const QString rawIdentity =
                data.value(QStringLiteral("identity_policy")).toString().trimmed().toLower();
            const QString rawFlash =
                data.value(QStringLiteral("flash_policy")).toString().trimmed().toLower();
            const QString identityLabel =
                rawIdentity == QStringLiteral("keep")
                    ? QStringLiteral("保号（keep）")
                    : rawIdentity == QStringLiteral("reburn")
                          ? QStringLiteral("换号（reburn）")
                          : (rawIdentity.isEmpty() ? QStringLiteral("-")
                                                   : rawIdentity.toHtmlEscaped());
            const QString flashLabel =
                rawFlash == QStringLiteral("flash")
                    ? QStringLiteral("刷固件（flash）")
                    : rawFlash == QStringLiteral("no_flash")
                          ? QStringLiteral("不刷固件（no_flash）")
                          : (rawFlash.isEmpty() ? QStringLiteral("-")
                                                : rawFlash.toHtmlEscaped());
            const bool relabel = ReworkRelabel::required(data);
            QStringList parts;
            parts << QStringLiteral("order_type=<b>rework</b>（返工单）");
            parts << QStringLiteral("identity_policy=<b>%1</b>（%2）")
                         .arg(rawIdentity.isEmpty() ? QStringLiteral("-")
                                                    : rawIdentity.toHtmlEscaped(),
                              identityLabel);
            parts << QStringLiteral("flash_policy=<b>%1</b>（%2）")
                         .arg(rawFlash.isEmpty() ? QStringLiteral("-")
                                                 : rawFlash.toHtmlEscaped(),
                              flashLabel);
            parts << QStringLiteral("relabel_required=<b>%1</b>（重贴标签：%2）")
                         .arg(relabel ? QStringLiteral("1") : QStringLiteral("0"))
                         .arg(relabel
                                  ? QStringLiteral(
                                        "<span style=\"color:%1\"><b>需要</b></span>")
                                        .arg(QString::fromLatin1(Theme::Warning))
                                  : QStringLiteral("不需要"));
            // relabel 新号：规范字段 items[].new_device_sn（relabel_device_sn 仅作旧数据兼容回退）
            const QString claimKey =
                data.value(QStringLiteral("claim_key")).toString().trimmed();
            const QString refSn =
                data.value(QStringLiteral("current_ref_sn")).toString().trimmed();
            if (!claimKey.isEmpty())
              parts << QStringLiteral("claim_key=<b>%1</b>").arg(claimKey.toHtmlEscaped());
            if (!refSn.isEmpty())
              parts << QStringLiteral("current_ref_sn=<b>%1</b>").arg(refSn.toHtmlEscaped());
            // relabel 新号：规范字段 items[].new_device_sn（relabel_device_sn 仅作旧数据兼容回退）
            const QString newSn = ReworkRelabel::newDeviceSn(data);
            QString htmlText = parts.join(QStringLiteral(" ｜ "));
            if (relabel) {
              htmlText += QStringLiteral(
                  "<br/><span style=\"color:%1\"><b>请重贴标签（新 DEVICE_SN=%2）</b></span>")
                  .arg(QString::fromLatin1(Theme::Warning),
                       newSn.isEmpty() ? QStringLiteral("-") : newSn.toHtmlEscaped());
            }
            reworkGuard->setText(htmlText);
            reworkGuard->show();
          } else {
            reworkGuard->clear();
            reworkGuard->hide();
          }
        }
        const QString versionWarning =
            data.value(QStringLiteral("version_warning")).toString().trimmed();
        if (versionWarnGuard) {
          if (versionWarning.isEmpty()) {
            versionWarnGuard->clear();
            versionWarnGuard->hide();
          } else {
            versionWarnGuard->setText(
                QStringLiteral("⚠ <b>固件版本告警（version_warning）</b>：%1")
                    .arg(versionWarning.toHtmlEscaped()));
            versionWarnGuard->show();
          }
        }
        QStringList lines;
        lines << QStringLiteral("说明: %1")
                     .arg(data.value(QStringLiteral("message")).toString());
        const QJsonArray runs = data.value(QStringLiteral("runs")).toArray();
        lines << QStringLiteral("\n== 最近轮次 (%1) ==").arg(runs.size());
        for (const QJsonValue &value : runs) {
          const QJsonObject run = value.toObject();
          lines << QStringLiteral("#%1 %2 %3  %4")
                       .arg(QString::number(run.value(QStringLiteral("cycle")).toInt()),
                            run.value(QStringLiteral("device_sn")).toString(),
                            run.value(QStringLiteral("passed")).toInt() != 0
                                ? QStringLiteral("PASS")
                                : QStringLiteral("FAIL"),
                            run.value(QStringLiteral("fail_items")).toString());
        }
        textGuard->setPlainText(lines.join(QLatin1Char('\n')));
        const QString testId =
            data.value(QStringLiteral("current_test_id")).toString();
        if (testId.isEmpty()) return;
        api()->get(
            QStringLiteral("tests/") + testId,
            [dialogGuard, textGuard](const QJsonDocument &tdoc, bool tok,
                                     const QString &terr) {
              if (!dialogGuard || !textGuard) return;
              QStringList lines;
              if (!tok) {
                lines << QStringLiteral("\n== 当前测试 ==\n加载失败: %1")
                             .arg(terr.left(200));
              } else {
                const QJsonObject test = tdoc.object();
                lines << QStringLiteral("\n== 当前测试 case 进度 ==");
                lines << QStringLiteral("测试 %1 · 状态 %2 · 当前步骤 %3 · IP %4")
                             .arg(test.value(QStringLiteral("test_id")).toString(),
                                  test.value(QStringLiteral("status")).toString(),
                                  test.value(QStringLiteral("current_step_name")).toString(),
                                  test.value(QStringLiteral("device_ip")).toString());
                for (const QJsonValue &value :
                     test.value(QStringLiteral("steps")).toArray()) {
                  const QJsonObject step = value.toObject();
                  const QString name =
                      step.value(QStringLiteral("step_name")).toString().isEmpty()
                          ? step.value(QStringLiteral("name")).toString()
                          : step.value(QStringLiteral("step_name")).toString();
                  lines << QStringLiteral("[%1] %2  %3")
                               .arg(step.value(QStringLiteral("result")).toString(),
                                    name,
                                    step.value(QStringLiteral("message")).toString());
                }
              }
              textGuard->appendPlainText(lines.join(QLatin1Char('\n')));
            });
      });
  dialog->show();
}

void InterfacePage::attachActions() {
  connect(m_dtsButton, &QPushButton::clicked, this,
          &InterfacePage::openDtsDialog);
  connect(m_dhcp, &QCheckBox::toggled, this, [this](bool checked) {
    QSettings settings(QStringLiteral("product-test"),
                       QStringLiteral("qt-console"));
    settings.setValue(QStringLiteral("interface/dhcp"), checked);
    if (checked && m_autoMode) stopAllTests();
    applyDhcpRange(checked);
    updateAutoHint();
  });
  connect(m_startIp, &QLineEdit::textChanged, this,
          [this]() { updateAutoHint(); });
  connect(m_endIp, &QLineEdit::textChanged, this,
          [this]() { updateAutoHint(); });
  connect(m_scanButton, &QPushButton::clicked, this,
          &InterfacePage::scanIpRange);
  connect(m_resetButton, &QPushButton::clicked, this,
          &InterfacePage::resetTestedRecords);
  connect(m_autoStartButton, &QPushButton::clicked, this,
          &InterfacePage::startAutoTests);
  connect(m_autoStopButton, &QPushButton::clicked, this,
          [this]() { stopAllTests(true); });
  connect(m_selectAllButton, &QPushButton::clicked, this,
          &InterfacePage::toggleSelectAll);
  connect(m_startButton, &QPushButton::clicked, this,
          &InterfacePage::startManualTests);
  connect(m_oemButton, &QPushButton::clicked, this,
          &InterfacePage::openOemBurnDialog);
  connect(m_stopButton, &QPushButton::clicked, this,
          [this]() { stopAllTests(true); });
  connect(m_profileCombo, &QComboBox::currentTextChanged, this,
          [this](const QString &name) {
            m_profileName = name;
            loadProfileDts(name);
          });
  connect(m_deviceTable, &QTableWidget::itemChanged, this,
          [this](QTableWidgetItem *) {
            if (m_rebuildingDevices) return;
            updateCaseCardVisibility();
            updateButtons();
          });
  connect(m_testTypeCombo, QOverload<int>::of(&QComboBox::currentIndexChanged),
          this, [this](int index) {
            if (index < 0) return;
            const QString type = m_testTypeCombo->itemData(index).toString();
            if (type.isEmpty() || type == m_testType) return;
            m_testType = type;
            loadTestCases();
          });
}

void InterfacePage::activate() {
  m_active = true;
  const ProductLine line = currentLineFromDisk();
  if (line != m_line) {
    onProductLineChanged(line);
  } else {
    updateDtsUi();
    loadTestTypes();
    loadTestCases();
    loadProfiles();
  }
  if (!m_currentTestId.isEmpty()) m_pollTimer->start(2000);
  if (m_interactTimer) m_interactTimer->start();
  if (m_loopTimer) m_loopTimer->start();
  if (m_serialTimer) m_serialTimer->start();
  if (m_serialFlushTimer && !m_serialPending.isEmpty())
    m_serialFlushTimer->start();
  loadLoopTasks();
  updateButtons();
}

void InterfacePage::deactivate() {
  m_active = false;
  m_scanSession++;
  m_scanning = false;
  m_autoBusy = false;
  m_pollTimer->stop();
  m_autoTimer->stop();
  if (m_interactTimer) m_interactTimer->stop();
  if (m_loopTimer) m_loopTimer->stop();
  if (m_serialTimer) m_serialTimer->stop();
  if (m_serialFlushTimer) m_serialFlushTimer->stop();
  if (m_autoMode) {
    m_autoMode = false;
    m_autoState->setText(QStringLiteral("页面已离开，自动测试已停止"));
  }
  updateButtons();
}

void InterfacePage::onProductLineChanged(ProductLine line) {
  if (m_autoMode) stopAllTests();
  m_line = line;
  m_productModel = productModelOf(line);
  m_testType = interfaceTestType(line);
  m_profileName.clear();
  m_currentDts.clear();
  updateDtsUi();
  if (m_testTypeCombo) {
    const QSignalBlocker blocker(m_testTypeCombo);
    int index = m_testTypeCombo->findData(m_testType);
    if (index < 0) {
      m_testTypeCombo->addItem(m_testType, m_testType);
      index = m_testTypeCombo->count() - 1;
    }
    m_testTypeCombo->setCurrentIndex(index);
  }
  updateAutoHint();
  loadTestTypes();
  loadTestCases();
  loadProfiles();
  updateButtons();
}

void InterfacePage::updateDtsUi() {
  const bool show = isCv84x6();
  if (m_dtsLabel) {
    m_dtsLabel->setVisible(show);
    m_dtsLabel->setText(QStringLiteral("当前 DTS：%1")
                            .arg(m_currentDts.isEmpty()
                                     ? QStringLiteral("未固定")
                                     : m_currentDts));
  }
  if (m_dtsButton) m_dtsButton->setVisible(show);
}

void InterfacePage::applyDhcpRange(bool dhcp) {
  if (!m_startIp || !m_endIp) return;
  if (dhcp) {
    m_startIp->setText(QStringLiteral("10.80.40.1"));
    m_endIp->setText(QStringLiteral("10.80.40.254"));
  } else {
    m_startIp->setText(QStringLiteral("192.168.150.1"));
    m_endIp->setText(QStringLiteral("192.168.150.1"));
  }
}

void InterfacePage::updateAutoHint() {
  if (!m_scanHint) return;
  const bool dhcp = m_dhcp && m_dhcp->isChecked();
  m_scanHint->setText(
      dhcp ? QStringLiteral("扫描局域网内的设备（通过 ping 检测在线状态）。"
                            "DHCP 模式：动态网段 10.80.40.1 ~ 10.80.40.254")
           : QStringLiteral("扫描局域网内的设备（通过 ping 检测在线状态）。"
                            "静态模式（默认）：只扫描 LAN 口 "
                            "192.168.150.1；多台静态地址不同时请手动修改结束 IP"));
  if (m_autoRange) {
    m_autoRange->setText(QStringLiteral("%1 ~ %2")
                             .arg(m_startIp ? m_startIp->text() : QString(),
                                  m_endIp ? m_endIp->text() : QString()));
  }
}

void InterfacePage::loadTestTypes() {
  if (!m_testTypeCombo) return;
  api()->get(QStringLiteral("test-types"), [this](const QJsonDocument &doc,
                                                   bool ok,
                                                   const QString &error) {
    if (!ok) {
      if (m_testTypeCombo) {
        m_testTypeCombo->setToolTip(
            QStringLiteral("测试类型加载失败：%1").arg(error));
      }
      return;
    }
    const QJsonArray types = doc.object().value(QStringLiteral("types")).toArray();
    QComboBox *combo = m_testTypeCombo;
    if (!combo) return;
    const QSignalBlocker blocker(combo);
    combo->clear();
    for (const QJsonValue &value : types) {
      const QJsonObject type = value.toObject();
      const QString key = type.value(QStringLiteral("type")).toString();
      if (key.isEmpty()) continue;
      const QString lower = key.toLower();
      bool allowed = false;
      switch (m_line) {
        case ProductLine::SM13:
          allowed = lower.startsWith(QStringLiteral("sm13_")) &&
                    lower.endsWith(QStringLiteral("_interface_test"));
          break;
        case ProductLine::X2:
          allowed = lower.startsWith(QStringLiteral("se13_")) &&
                    lower.endsWith(QStringLiteral("_interface_test"));
          break;
        case ProductLine::Athena2:
          // A2 覆盖 SE9/EVB；仍只允许接口测试，避免从接口页启动老化。
          allowed = lower.endsWith(QStringLiteral("_interface_test")) &&
                    !lower.startsWith(QStringLiteral("se13_")) &&
                    !lower.startsWith(QStringLiteral("sm13_"));
          break;
      }
      if (!allowed) continue;
      const QString label = type.value(QStringLiteral("label")).toString();
      combo->addItem(label.isEmpty() ? key
                                     : QStringLiteral("%1 (%2)").arg(label, key),
                     key);
    }
    int index = combo->findData(m_testType);
    if (index < 0) {
      combo->addItem(m_testType, m_testType);
      index = combo->count() - 1;
    }
    combo->setCurrentIndex(index);
  });
}

void InterfacePage::loadTestCases() {
  if (!m_casesState) return;
  m_casesState->setVisible(true);
  m_casesState->setText(QStringLiteral("正在加载测试项目…"));
  const QString type = m_testType;
  api()->get(QStringLiteral("test-types/%1/cases").arg(type),
             [this, type](const QJsonDocument &doc, bool ok,
                          const QString &error) {
               if (type != m_testType) return;
               m_cases.clear();
               if (!ok) {
                 rebuildCaseChecks();
                 m_casesState->setText(
                     QStringLiteral("测试项目加载失败：%1").arg(error));
                 m_casesState->setVisible(true);
                 return;
               }
               const QJsonArray cases =
                   doc.object().value(QStringLiteral("cases")).toArray();
               for (const QJsonValue &value : cases) {
                 QJsonObject item = value.toObject();
                 const QString name =
                     item.value(QStringLiteral("name")).toString();
                 if (name == QStringLiteral("burn_sn") ||
                     name == QStringLiteral("burn_mac")) {
                   continue;
                 }
                 // SE13/SM13 的 OEM 通过页头“烧录 OEM”弹窗完成，
                 // config_service 也会跳过 burn_oem；不要在测试项里显示无效项。
                 if (name == QStringLiteral("burn_oem") &&
                     (m_line == ProductLine::X2 ||
                      m_line == ProductLine::SM13)) {
                   continue;
                 }
                 item.insert(QStringLiteral("label"),
                             caseLabelFor(name,
                                          item.value(QStringLiteral("label"))
                                              .toString()));
                 m_cases.append(item);
               }
               rebuildCaseChecks();
               m_casesState->setText(m_cases.isEmpty()
                                         ? QStringLiteral("无测试项目")
                                         : QString());
               m_casesState->setVisible(m_cases.isEmpty());
             });
}

void InterfacePage::loadProfiles() {
  api()->get(QStringLiteral("config/profiles"), [this](const QJsonDocument &doc,
                                                       bool ok, const QString &) {
    if (!ok) return;
    QStringList names;
    const QJsonArray profiles =
        doc.object().value(QStringLiteral("profiles")).toArray();
    for (const QJsonValue &value : profiles) {
      const QString name =
          value.toObject().value(QStringLiteral("name")).toString();
      if (name.isEmpty()) continue;
      const QString upper = name.toUpper();
      bool allowed = false;
      switch (m_line) {
        case ProductLine::SM13:
          allowed = upper.contains(QStringLiteral("SM13"));
          break;
        case ProductLine::X2:
          allowed = upper.contains(QStringLiteral("SE13"));
          break;
        case ProductLine::Athena2:
          allowed = !upper.contains(QStringLiteral("SM13")) &&
                    !upper.contains(QStringLiteral("SE13"));
          break;
      }
      if (allowed) names.append(name);
    }
    QComboBox *combo = m_profileCombo;
    if (!combo) return;
    QString want = m_profileName;
    if (want.isEmpty()) {
      for (const QString &candidate : defaultProfiles(m_line)) {
        if (names.contains(candidate)) {
          want = candidate;
          break;
        }
      }
    }
    if (want.isEmpty() && !names.isEmpty()) want = names.first();
    const QSignalBlocker blocker(combo);
    combo->clear();
    combo->addItems(names);
    int index = combo->findText(want);
    if (index < 0) index = names.isEmpty() ? -1 : 0;
    combo->setCurrentIndex(index);
    m_profileName = combo->currentText();
    loadProfileDts(m_profileName);
  });
}

void InterfacePage::loadProfileDts(const QString &name) {
  if (name.isEmpty()) {
    m_currentDts.clear();
    updateDtsUi();
    return;
  }
  api()->get(QStringLiteral("config/profiles/%1").arg(name),
             [this, name](const QJsonDocument &doc, bool ok,
                          const QString &) {
               if (name != m_profileName) return;
               if (!ok) return;
               m_currentDts =
                   doc.object().value(QStringLiteral("dts_type")).toString();
               updateDtsUi();
             });
}

void InterfacePage::openDtsDialog() {
  if (!isCv84x6()) return;

  auto *dialog = new QDialog(this);
  dialog->setWindowTitle(QStringLiteral("DTS 配置"));
  dialog->setAttribute(Qt::WA_DeleteOnClose);
  dialog->resize(540, 240);
  auto *layout = new QVBoxLayout(dialog);
  layout->setContentsMargins(18, 18, 18, 18);
  layout->setSpacing(12);

  auto *hint = mutedLabel(
      QStringLiteral("先固定 DTS，后续扫描与测试使用该配置模板的 DTS_TYPE。"),
      dialog);
  hint->setWordWrap(true);
  layout->addWidget(hint);

  auto *form = new QGridLayout();
  form->setHorizontalSpacing(12);
  form->setVerticalSpacing(10);
  auto *profileCombo = new QComboBox(dialog);
  if (m_profileCombo) {
    for (int i = 0; i < m_profileCombo->count(); ++i) {
      profileCombo->addItem(m_profileCombo->itemText(i));
    }
    const int index = profileCombo->findText(m_profileName);
    if (index >= 0) profileCombo->setCurrentIndex(index);
  }
  auto *dtsEdit = new QLineEdit(m_currentDts, dialog);
  dtsEdit->setPlaceholderText(QStringLiteral("例如 sm13v1_sd_emmc"));
  auto *current = mutedLabel(QStringLiteral("—"), dialog);
  form->addWidget(new QLabel(QStringLiteral("配置模板"), dialog), 0, 0);
  form->addWidget(profileCombo, 0, 1);
  form->addWidget(new QLabel(QStringLiteral("DTS_TYPE"), dialog), 1, 0);
  form->addWidget(dtsEdit, 1, 1);
  form->addWidget(new QLabel(QStringLiteral("模板当前 DTS"), dialog), 2, 0);
  form->addWidget(current, 2, 1);
  layout->addLayout(form);

  auto *buttons = new QHBoxLayout();
  buttons->addStretch(1);
  auto *cancel = new QPushButton(QStringLiteral("取消"), dialog);
  auto *ok = new QPushButton(QStringLiteral("确定"), dialog);
  ok->setObjectName(QStringLiteral("primary"));
  buttons->addWidget(cancel);
  buttons->addWidget(ok);
  layout->addLayout(buttons);

  QPointer<QDialog> dialogGuard(dialog);
  QPointer<QLineEdit> dtsGuard(dtsEdit);
  QPointer<QLabel> currentGuard(current);
  QPointer<QPushButton> okGuard(ok);

  auto loadProfile = [this, dialogGuard, dtsGuard, currentGuard](
                         const QString &name) {
    if (name.isEmpty()) {
      if (currentGuard) currentGuard->setText(QStringLiteral("未选择模板"));
      return;
    }
    api()->get(QStringLiteral("config/profiles/%1").arg(name),
               [this, dialogGuard, dtsGuard, currentGuard, name](
                   const QJsonDocument &doc, bool ok, const QString &error) {
                 if (!dialogGuard || !dtsGuard || !currentGuard) return;
                 if (!ok) {
                   currentGuard->setText(
                       QStringLiteral("读取失败：%1").arg(error));
                   return;
                 }
                 const QString dts =
                     doc.object().value(QStringLiteral("dts_type")).toString();
                 dtsGuard->setText(dts);
                 currentGuard->setText(dts.isEmpty() ? QStringLiteral("未配置")
                                                     : dts);
               });
  };

  connect(profileCombo, &QComboBox::currentTextChanged, dialog, loadProfile);
  if (profileCombo->count() > 0) loadProfile(profileCombo->currentText());

  connect(cancel, &QPushButton::clicked, dialog, &QDialog::reject);
  connect(ok, &QPushButton::clicked, dialog,
          [this, profileCombo, dtsEdit, okGuard, dialogGuard]() {
            if (!dialogGuard || !profileCombo || !dtsEdit || !okGuard) return;
            const QString name = profileCombo->currentText().trimmed();
            const QString dts = dtsEdit->text().trimmed();
            if (name.isEmpty()) {
              Toast::show(this, QStringLiteral("请先选择配置模板"), true);
              return;
            }
            if (dts.isEmpty()) {
              Toast::show(this, QStringLiteral("请填写 DTS_TYPE"), true);
              return;
            }
            okGuard->setEnabled(false);
            api()->put(QStringLiteral("config/profiles/%1/dts").arg(name),
                       QJsonObject{{QStringLiteral("dts_type"), dts}},
                       [this, name, dts, dialogGuard, okGuard](
                           const QJsonDocument &, bool ok,
                           const QString &error) {
                         if (!dialogGuard) return;
                         if (!ok) {
                           if (okGuard) okGuard->setEnabled(true);
                           Toast::show(
                               this,
                               QStringLiteral("更新 DTS 失败：%1").arg(error),
                               true);
                           return;
                         }
                         m_profileName = name;
                         m_currentDts = dts;
                         if (m_profileCombo) {
                           const QSignalBlocker blocker(m_profileCombo);
                           const int index = m_profileCombo->findText(name);
                           if (index >= 0) m_profileCombo->setCurrentIndex(index);
                         }
                         updateDtsUi();
                         Toast::show(
                             this, QStringLiteral("已固定 DTS：%1").arg(dts));
                         dialogGuard->accept();
                       });
          });
}

void InterfacePage::scanIpRange() {
  if (m_autoMode) {
    Toast::show(this, QStringLiteral("自动测试运行中，请先停止自动测试"), true);
    return;
  }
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
  appendLog(QStringLiteral("开始扫描 %1 ~ %2（%3 个 IP）")
                .arg(ipToString(first), ipToString(last))
                .arg(last - first + 1));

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
    appendLog(QStringLiteral("扫描完成，发现 %1 台设备").arg(devices.size()));
    Toast::show(this,
                QStringLiteral("扫描完成，发现 %1 台设备").arg(devices.size()));
    updateButtons();
  };
  // 手动扫描始终做全量探测：扫单个 IP（如 SE13 的 192.168.150.1）也要
  // 拿到设备类型/芯片/DDR/SDK；light 模式只留给自动轮询，避免每轮多花 10~15s。
  beginScan(first, last, false, std::move(m_scanDone));
}

void InterfacePage::beginScan(quint32 first, quint32 last, bool light,
                              ScanDone done) {
  m_scanNext = static_cast<int>(first);
  m_scanLast = static_cast<int>(last);
  m_scanLight = light;
  m_scanResults.clear();
  m_scanDone = std::move(done);
  scanNextBatch();
}

void InterfacePage::scanNextBatch() {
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

void InterfacePage::rebuildDeviceTable() {
  if (!m_deviceTable) return;
  m_rebuildingDevices = true;
  m_deviceTable->setRowCountSafe(m_devices.size());
  for (int row = 0; row < m_devices.size(); ++row) {
    const QJsonObject device = m_devices.at(row);
    const QString ip = device.value(QStringLiteral("ip")).toString();

    auto *check = new QTableWidgetItem();
    check->setFlags(Qt::ItemIsEnabled | Qt::ItemIsUserCheckable);
    check->setCheckState(Qt::Unchecked);
    m_deviceTable->setItem(row, 0, check);

    auto *ipItem = new QTableWidgetItem(ip);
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

    const bool tested = m_tested.contains(ip);
    auto *statusItem = new QTableWidgetItem(
        tested ? QStringLiteral("已测")
               : (device.value(QStringLiteral("status")).toString() ==
                          QStringLiteral("online")
                      ? QStringLiteral("在线")
                      : QStringLiteral("未知")));
    statusItem->setForeground(QColor(QString::fromLatin1(
        tested ? Theme::Info : Theme::Success)));
    m_deviceTable->setItem(row, 4, statusItem);

    ipItem->setToolTip(ip);
  }

  m_deviceTable->setVisible(!m_devices.isEmpty());
  m_deviceEmpty->setVisible(m_devices.isEmpty());
  if (m_devices.isEmpty()) m_deviceEmpty->setText(m_deviceMessage);
  // Main InterfaceTestView only shows the discovered-devices card when the
  // list is non-empty.
  m_deviceCard->setVisible(!m_devices.isEmpty());
  m_rebuildingDevices = false;
  updateCaseCardVisibility();
  m_deviceCard->setTitle(
      m_devices.isEmpty()
          ? QStringLiteral("发现设备")
          : QStringLiteral("发现设备（%1 台）").arg(m_devices.size()));
}

void InterfacePage::updateCaseCardVisibility() {
  if (!m_casesCard) return;
  bool selected = false;
  for (int row = 0; row < m_devices.size(); ++row) {
    const QTableWidgetItem *item = m_deviceTable->item(row, 0);
    if (item && item->checkState() == Qt::Checked) {
      selected = true;
      break;
    }
  }
  // Main shows "测试参数" only after devices are selected; keep it visible
  // while a test/auto-run is active so progress stays reachable.
  m_casesCard->setVisible(selected || m_running || m_autoMode);
}

void InterfacePage::rebuildCaseChecks() {
  if (!m_casesGrid) return;
  m_applyingCases = true;
  while (QLayoutItem *item = m_casesGrid->takeAt(0)) {
    if (QWidget *widget = item->widget()) {
      widget->hide();
      widget->deleteLater();
    }
    delete item;
  }
  m_caseChecks.clear();
  for (int i = 0; i < m_cases.size(); ++i) {
    const QJsonObject item = m_cases.at(i);
    const QString name = item.value(QStringLiteral("name")).toString();
    const QString label =
        item.value(QStringLiteral("label")).toString(name);
    auto *box = new QCheckBox(label, m_casesHost);
    box->setToolTip(name);
    box->setChecked(item.value(QStringLiteral("enabled")).toBool());
    connect(box, &QCheckBox::toggled, this, [this, i](bool enabled) {
      if (m_applyingCases) return;
      if (i < 0 || i >= m_cases.size()) return;
      QJsonObject item = m_cases.at(i);
      const QString name = item.value(QStringLiteral("name")).toString();
      item.insert(QStringLiteral("enabled"), enabled);
      m_cases[i] = item;
      updateCaseTitle();
      const QString type = m_testType;
      QPointer<QCheckBox> guard(m_caseChecks.value(i));
      api()->put(QStringLiteral("test-types/%1/cases/%2").arg(type, name),
                 QJsonObject{{QStringLiteral("enabled"), enabled}},
                 [this, guard, type, name, enabled](const QJsonDocument &,
                                                    bool ok,
                                                    const QString &error) {
                   if (ok) return;
                   Toast::show(this,
                               QStringLiteral("更新用例状态失败：%1").arg(error),
                               true);
                   if (!guard || type != m_testType) return;
                   m_applyingCases = true;
                   guard->setChecked(!enabled);
                   m_applyingCases = false;
                   for (QJsonObject &item : m_cases) {
                     if (item.value(QStringLiteral("name")).toString() ==
                         name) {
                       item.insert(QStringLiteral("enabled"), !enabled);
                     }
                   }
                   updateCaseTitle();
                 });
    });
    m_casesGrid->addWidget(box, i / 4, i % 4);
    m_caseChecks.append(box);
  }
  m_applyingCases = false;
  m_casesHost->setVisible(!m_cases.isEmpty());
  updateCaseTitle();
}

void InterfacePage::updateCaseTitle() {
  if (!m_casesCard) return;
  if (m_cases.isEmpty()) {
    m_casesCard->setTitle(QStringLiteral("测试项目"));
    return;
  }
  int enabled = 0;
  for (const QJsonObject &item : m_cases) {
    if (item.value(QStringLiteral("enabled")).toBool()) ++enabled;
  }
  m_casesCard->setTitle(QStringLiteral("测试项目（已选 %1/%2）")
                            .arg(enabled)
                            .arg(m_cases.size()));
}

QJsonObject InterfacePage::selectedTestOptions() const {
  QJsonObject out;
  for (const QJsonObject &item : m_cases) {
    const QString name = item.value(QStringLiteral("name")).toString();
    if (name.isEmpty()) continue;
    out.insert(name, item.value(QStringLiteral("enabled")).toBool());
  }
  return out;
}

bool InterfacePage::hasEnabledTestCases() const {
  for (const QJsonObject &item : m_cases) {
    if (item.value(QStringLiteral("enabled")).toBool()) return true;
  }
  return false;
}

QStringList InterfacePage::checkedIps() const {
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

void InterfacePage::toggleSelectAll() {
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

void InterfacePage::setAllCases(bool enabled) {
  for (int i = 0; i < m_caseChecks.size(); ++i) {
    if (QCheckBox *box = m_caseChecks.at(i)) {
      if (box->isChecked() != enabled) box->setChecked(enabled);
    }
  }
}

void InterfacePage::openOemBurnDialog() {
  const QStringList ips = checkedIps();
  if (ips.isEmpty()) {
    Toast::show(this, QStringLiteral("请先勾选一台设备"), true);
    return;
  }
  if (ips.size() != 1) {
    Toast::show(this, QStringLiteral("OEM 烧录一次只支持勾选一台设备"), true);
    return;
  }
  const QString ip = ips.first();
  const bool isSm13 = m_line == ProductLine::SM13;
  const QString oemLine = oemLineKey(m_line);

  auto *dlg = new QDialog(this);
  dlg->setAttribute(Qt::WA_DeleteOnClose);
  dlg->setWindowTitle(QStringLiteral("%1 OEM 烧录 · %2").arg(oemLine, ip));
  dlg->resize(560, 480);
  auto *layout = new QVBoxLayout(dlg);
  layout->setContentsMargins(18, 16, 18, 14);
  layout->setSpacing(10);

  auto *deviceLabel = new QLabel(ip, dlg);
  auto *existingLabel = new QLabel(QStringLiteral("读取中…"), dlg);
  existingLabel->setWordWrap(true);
  auto *macLabel = new QLabel(QStringLiteral("读取中…"), dlg);
  macLabel->setWordWrap(true);
  auto *snEdit = new QLineEdit(dlg);
  snEdit->setReadOnly(isSm13);
  snEdit->setPlaceholderText(
      isSm13 ? QStringLiteral("从 SM13 SN 池选择 DEVICE_SN")
              : QStringLiteral("手输 DEVICE_SN（SN1），或从号池选择"));
  auto *snSource = new QLabel(isSm13 ? QStringLiteral("号池") : QStringLiteral("手输"),
                              dlg);
  auto *pickSnBtn = new QPushButton(QStringLiteral("从 SN 池选择"), dlg);
  auto *snHost = new QWidget(dlg);
  auto *snRow = new QHBoxLayout(snHost);
  snRow->setContentsMargins(0, 0, 0, 0);
  snRow->setSpacing(8);
  snRow->addWidget(snEdit, 1);
  snRow->addWidget(pickSnBtn);
  auto selectedSnId = QSharedPointer<int>::create(0);
  auto selectedSnValue = QSharedPointer<QString>::create();

  // SM13 和 SE13 的 OEM 策略不同：SE13 只写 DEVICE_SN（保留板端 SN/MAC），
  // SM13 必须从号池同时选 SN+MAC，后端才会写完整 OEM。
  auto *macEdit = new QLineEdit(dlg);
  macEdit->setReadOnly(true);
  macEdit->setPlaceholderText(QStringLiteral("从 SM13 MAC 池选择 MAC0/MAC1"));
  auto *pickMacBtn = new QPushButton(QStringLiteral("从 MAC 池选择"), dlg);
  auto *macHost = new QWidget(dlg);
  auto *macRow = new QHBoxLayout(macHost);
  macRow->setContentsMargins(0, 0, 0, 0);
  macRow->setSpacing(8);
  macRow->addWidget(macEdit, 1);
  macRow->addWidget(pickMacBtn);
  auto selectedMacId = QSharedPointer<int>::create(0);
  auto selectedMacValue = QSharedPointer<QString>::create();
  auto *macSource = new QLabel(QStringLiteral("未选择"), dlg);

  auto *productType = new QLineEdit(
      isSm13 ? QStringLiteral("0x16") : QStringLiteral("0x01"), dlg);
  productType->setReadOnly(isSm13);
  auto *moduleType = new QLineEdit(
      isSm13 ? QStringLiteral("S64-N3-83-10") : QStringLiteral("S64-A0-A3-10"), dlg);
  auto *dtsType = new QLineEdit(
      m_currentDts.isEmpty()
          ? (isSm13 ? QStringLiteral("cv84x6_sm13v1_32G")
                    : QStringLiteral("cv84x6_se13v1_32G"))
          : m_currentDts,
      dlg);
  auto *testCode = new QLineEdit(dlg);
  testCode->setPlaceholderText(QStringLiteral("可选，身份回传用"));
  auto *force = new QCheckBox(QStringLiteral("允许重新烧录（板上已有 DEVICE_SN）"), dlg);
  auto *resultLabel = new QLabel(dlg);
  resultLabel->setWordWrap(true);
  resultLabel->setStyleSheet(QStringLiteral("color:#e6a23c;"));

  auto *form = new QFormLayout();
  form->addRow(QStringLiteral("设备 IP"), deviceLabel);
  form->addRow(QStringLiteral("板端 DEVICE_SN"), existingLabel);
  form->addRow(QStringLiteral("板端 MAC0"), macLabel);
  form->addRow(QStringLiteral("烧录 DEVICE_SN"), snHost);
  form->addRow(QStringLiteral("SN 来源"), snSource);
  if (isSm13) {
    form->addRow(QStringLiteral("烧录 MAC"), macHost);
    form->addRow(QStringLiteral("MAC 来源"), macSource);
  }
  form->addRow(QStringLiteral("PRODUCT_TYPE"), productType);
  form->addRow(QStringLiteral("MODULE_TYPE"), moduleType);
  form->addRow(QStringLiteral("DTS_TYPE"), dtsType);
  form->addRow(QStringLiteral("产测码"), testCode);
  layout->addLayout(form);
  layout->addWidget(force);
  layout->addWidget(resultLabel);

  auto *buttons = new QHBoxLayout();
  auto *refreshBtn = new QPushButton(QStringLiteral("刷新设备信息"), dlg);
  auto *skipBtn = new QPushButton(QStringLiteral("跳过烧录"), dlg);
  auto *burnBtn = new QPushButton(QStringLiteral("烧录 OEM"), dlg);
  burnBtn->setObjectName(QStringLiteral("primary"));
  auto *closeBtn = new QPushButton(QStringLiteral("关闭"), dlg);
  buttons->addWidget(refreshBtn);
  buttons->addStretch(1);
  buttons->addWidget(skipBtn);
  buttons->addWidget(burnBtn);
  buttons->addWidget(closeBtn);
  layout->addLayout(buttons);

  auto boardDev = QSharedPointer<QString>::create();
  auto boardMac = QSharedPointer<QString>::create();
  auto boardMacOk = QSharedPointer<bool>::create(false);
  QPointer<QDialog> guard(dlg);

  auto refresh = [this, ip, guard, existingLabel, macLabel,
                  boardDev, boardMac, boardMacOk, isSm13]() {
    if (!guard) return;
    existingLabel->setText(QStringLiteral("读取中…"));
    macLabel->setText(QStringLiteral("读取中…"));
    const QString path =
        QStringLiteral("oem/device-info?device_ip=") +
        QString::fromUtf8(QUrl::toPercentEncoding(ip));
    api()->get(path, [guard, existingLabel, macLabel,
                      boardDev, boardMac, boardMacOk, isSm13](
                         const QJsonDocument &doc, bool ok,
                         const QString &error) {
      if (!guard) return;
      if (!ok) {
        existingLabel->setText(QStringLiteral("读取失败：%1").arg(error.left(160)));
        macLabel->setText(QStringLiteral("读取失败"));
        *boardMacOk = false;
        return;
      }
      const QJsonObject o = doc.object();
      *boardDev = o.value(QStringLiteral("sn1")).toString();
      *boardMac = o.value(QStringLiteral("mac0")).toString();
      QString mac = *boardMac;
      mac.remove(QRegularExpression(QStringLiteral("[^0-9A-Fa-f]")));
      *boardMacOk = (mac.size() == 12 && mac.toUpper() != QStringLiteral("000000000000"));
      existingLabel->setText(boardDev->isEmpty() ? QStringLiteral("（空）")
                                                 : *boardDev);
      macLabel->setText(QStringLiteral("%1%2")
                            .arg(boardMac->isEmpty() ? QStringLiteral("（空）")
                                                     : *boardMac,
                                 *boardMacOk || isSm13
                                     ? QString()
                                     : QStringLiteral("  [异常：不能烧录]")));
    });
  };
  refresh();

  connect(refreshBtn, &QPushButton::clicked, dlg, refresh);
  connect(snEdit, &QLineEdit::textEdited, dlg,
          [selectedSnId, selectedSnValue, snSource](const QString &) {
    *selectedSnId = 0;
    selectedSnValue->clear();
    snSource->setText(QStringLiteral("手输（号池已有则复用，否则创建 MANUAL）"));
  });
  connect(pickSnBtn, &QPushButton::clicked, dlg,
          [this, guard, dlg, snEdit, snSource, selectedSnId,
           selectedSnValue, oemLine]() {
            if (!guard) return;
            OemPickerDialog picker(api(), QStringLiteral("sn"), dlg);
            picker.setLine(oemLine);
            if (picker.exec() != QDialog::Accepted) return;
            const QJsonObject row = picker.selected();
            QString ds = row.value(QStringLiteral("sn1")).toString().trimmed();
            if (ds.isEmpty())
              ds = row.value(QStringLiteral("sn0")).toString().trimmed();
            if (ds.isEmpty()) {
              snSource->setText(QStringLiteral("号池行没有 SN/DEVICE_SN"));
              return;
            }
            *selectedSnId = row.value(QStringLiteral("id")).toInt();
            *selectedSnValue = ds;
            snEdit->setText(ds);
            snSource->setText(
                QStringLiteral("号池 id=%1 · %2 · batch=%3 · sn0=%4")
                    .arg(QString::number(*selectedSnId),
                         row.value(QStringLiteral("status")).toString(),
                         row.value(QStringLiteral("batch")).toString(),
                         row.value(QStringLiteral("sn0")).toString()));
          });
  connect(pickMacBtn, &QPushButton::clicked, dlg,
          [this, guard, dlg, macEdit, macSource, selectedMacId,
           selectedMacValue, oemLine]() {
            if (!guard) return;
            OemPickerDialog picker(api(), QStringLiteral("mac"), dlg);
            picker.setLine(oemLine);
            if (picker.exec() != QDialog::Accepted) return;
            const QJsonObject row = picker.selected();
            const QString mac = row.value(QStringLiteral("mac0")).toString().trimmed();
            if (mac.isEmpty()) {
              macSource->setText(QStringLiteral("号池行没有 MAC0"));
              return;
            }
            *selectedMacId = row.value(QStringLiteral("id")).toInt();
            *selectedMacValue = mac;
            macEdit->setText(mac);
            macSource->setText(
                QStringLiteral("号池 id=%1 · %2 · batch=%3 · mac1=%4")
                    .arg(QString::number(*selectedMacId),
                         row.value(QStringLiteral("status")).toString(),
                         row.value(QStringLiteral("batch")).toString(),
                         row.value(QStringLiteral("mac1")).toString()));
          });
  connect(closeBtn, &QPushButton::clicked, dlg, &QDialog::close);
  connect(skipBtn, &QPushButton::clicked, dlg, [guard, boardDev, boardMacOk,
                                                resultLabel, dlg]() {
    if (!guard) return;
    if (boardDev->trimmed().isEmpty()) {
      resultLabel->setText(QStringLiteral("板上没有 DEVICE_SN，无法跳过烧录"));
      return;
    }
    if (!*boardMacOk) {
      resultLabel->setText(QStringLiteral("板端 MAC0 为空/全零，不能跳过烧录"));
      return;
    }
    resultLabel->setText(QStringLiteral("已跳过烧录（仅做接口测试）"));
    dlg->accept();
  });
  connect(burnBtn, &QPushButton::clicked, dlg,
          [this, guard, ip, isSm13, oemLine, snEdit, macEdit, productType,
           moduleType, dtsType, testCode, force, resultLabel, boardMacOk,
           selectedSnId, selectedSnValue, selectedMacId, selectedMacValue]() {
    if (!guard) return;
    if (!isSm13 && !*boardMacOk) {
      resultLabel->setText(
          QStringLiteral("SE13 板端 MAC0 为空/全零，不能烧录；"
                         "本流程不写 MAC，请先修复出厂 MAC"));
      return;
    }
    const QString ds = snEdit->text().trimmed();
    if (ds.isEmpty()) {
      resultLabel->setText(
          isSm13 ? QStringLiteral("请从 SM13 SN 池选择 Device SN")
                 : QStringLiteral("请手输 DEVICE_SN，或从 SN 池选择"));
      return;
    }
    QJsonArray snIds;
    if (*selectedSnId > 0 && ds == *selectedSnValue) {
      snIds.append(*selectedSnId);
    }
    if (isSm13 && snIds.isEmpty()) {
      resultLabel->setText(QStringLiteral("SM13 必须从 SN 池选择 Device SN，不能手输"));
      return;
    }
    QJsonArray macIds;
    if (isSm13) {
      const QString mac = macEdit->text().trimmed();
      if (*selectedMacId <= 0 || mac.isEmpty() ||
          mac != *selectedMacValue) {
        resultLabel->setText(QStringLiteral("SM13 必须从 MAC 池选择 MAC0"));
        return;
      }
      macIds.append(*selectedMacId);
    }
    if (isSm13 && productType->text().trimmed() != QStringLiteral("0x16")) {
      resultLabel->setText(QStringLiteral("SM13 PRODUCT_TYPE 必须为 0x16"));
      return;
    }
    const QString macText = macEdit->text().trimmed();
    const QString burnConfirm =
        QStringLiteral("确认烧录 OEM？\n\n"
                       "DEVICE_SN：%1\n"
                       "MAC：%2\n"
                       "目标工位：%3（%4）\n\n"
                       "写号不可逆，请核对标签与目标板。")
            .arg(ds,
                 macText.isEmpty() ? QStringLiteral("-") : macText,
                 ip, oemLine);
    if (QMessageBox::question(this, QStringLiteral("确认烧录 OEM"),
                              burnConfirm,
                              QMessageBox::Yes | QMessageBox::No,
                              QMessageBox::No) != QMessageBox::Yes) {
      return;
    }
    QJsonObject body;
    body.insert(QStringLiteral("device_ip"), ip);
    body.insert(QStringLiteral("sn_ids"), snIds);
    body.insert(QStringLiteral("mac_ids"), macIds);
    if (!isSm13 && snIds.isEmpty()) {
      body.insert(QStringLiteral("manual_device_sn"), ds);
    }
    body.insert(QStringLiteral("product_type"), productType->text().trimmed());
    body.insert(QStringLiteral("module_type"), moduleType->text().trimmed());
    body.insert(QStringLiteral("dts_type"), dtsType->text().trimmed());
    body.insert(QStringLiteral("test_code"), testCode->text().trimmed());
    body.insert(QStringLiteral("force"), force->isChecked());
    body.insert(QStringLiteral("operator"), QStringLiteral("qt"));
    resultLabel->setText(QStringLiteral("烧录中…"));
    api()->post(QStringLiteral("oem/burn"), body,
                 [guard, resultLabel, oemLine](const QJsonDocument &doc, bool ok,
                                               const QString &error) {
                   if (!guard) return;
                   const QJsonObject r = doc.object();
                   if (!ok || !r.value(QStringLiteral("success")).toBool()) {
                     const QString msg =
                         r.value(QStringLiteral("message")).toString();
                     resultLabel->setText(
                         QStringLiteral("烧录失败：%1")
                             .arg(!msg.isEmpty() ? msg : error.left(240)));
                     return;
                   }
                   resultLabel->setText(
                       QStringLiteral("%1 烧录成功：DEVICE_SN=%2，MAC0=%3")
                           .arg(oemLine,
                                r.value(QStringLiteral("sn1")).toString(),
                                r.value(QStringLiteral("mac0")).toString()));
                 });
  });

  dlg->exec();
}

void InterfacePage::startManualTests() {
  if (m_autoMode) {
    Toast::show(this, QStringLiteral("自动测试运行中，请先停止"), true);
    return;
  }
  if (m_running) return;
  const QStringList ips = checkedIps();
  if (ips.isEmpty()) {
    Toast::show(this, QStringLiteral("请先勾选设备"), true);
    return;
  }
  if (!m_cases.isEmpty() && !hasEnabledTestCases()) {
    Toast::show(this, QStringLiteral("请至少选择一个测试项"), true);
    return;
  }
  m_queue = ips;
  m_stopRequested = false;
  m_running = true;
  updateCaseCardVisibility();
  updateButtons();
  appendLog(QStringLiteral("开始接口测试：%1 台设备").arg(ips.size()));
  startNextTest();
}

void InterfacePage::startAutoTests() {
  if (m_autoMode) return;
  if (m_running) {
    Toast::show(this, QStringLiteral("已有测试在运行，请先停止"), true);
    return;
  }
  if (m_scanning) {
    Toast::show(this, QStringLiteral("扫描进行中，请稍后再开始自动测试"), true);
    return;
  }
  if (!m_cases.isEmpty() && !hasEnabledTestCases()) {
    Toast::show(this, QStringLiteral("请至少选择一个测试项"), true);
    return;
  }
  m_autoMode = true;
  m_stopRequested = false;
  m_autoState->setText(QStringLiteral("准备扫描…"));
  updateButtons();
  scheduleAutoTick(500);
}

void InterfacePage::stopAllTests(bool confirm) {
  if (confirm &&
      QMessageBox::question(
          this, QStringLiteral("确认停止测试"),
          QStringLiteral("停止当前测试？\n"
                         "当前步骤会中断，已执行结果可能不完整。"),
          QMessageBox::Yes | QMessageBox::No, QMessageBox::No) !=
          QMessageBox::Yes)
    return;
  m_stopRequested = true;
  m_queue.clear();
  m_interactQueue.clear();
  m_handledInteractions.clear();
  if (m_autoMode) {
    m_autoMode = false;
    m_autoTimer->stop();
  }
  m_scanSession++;
  m_scanning = false;
  m_autoBusy = false;
  m_autoState->setText(QStringLiteral("已停止（本次已测 %1 台）")
                           .arg(m_tested.size()));
  if (!m_currentTestId.isEmpty()) {
    const QString id = m_currentTestId;
    m_pollTimer->stop();
    m_currentTestId.clear();
    m_currentIp.clear();
    appendLog(QStringLiteral("停止测试任务 %1").arg(id));
    api()->post(QStringLiteral("tests/%1/stop").arg(id), QJsonObject(),
                [this, id](const QJsonDocument &, bool ok,
                           const QString &error) {
                  appendLog(ok ? QStringLiteral("测试任务 %1 已停止").arg(id)
                               : QStringLiteral("停止任务失败：%1").arg(error));
                });
  }
  m_running = false;
  setProgress(m_progressPercent, QStringLiteral("已停止"));
  appendLog(QStringLiteral("测试已停止"));
  updateButtons();
}

void InterfacePage::startNextTest() {
  if (m_queue.isEmpty()) {
    m_running = false;
    updateButtons();
    if (m_autoMode) {
      m_autoState->setText(QStringLiteral("等待设备接入…（本次已测 %1 台）")
                               .arg(m_tested.size()));
      scheduleAutoTick(3000);
    } else {
      appendLog(QStringLiteral("测试队列已完成"));
      setProgress(100, QStringLiteral("队列已完成"));
    }
    return;
  }
  const QString ip = m_queue.takeFirst();
  beginTest(ip);
}

void InterfacePage::beginTest(const QString &ip) {
  m_running = true;
  m_currentIp = ip;
  m_currentTestId.clear();
  m_handledInteractions.clear();
  m_interactQueue.clear();
  m_lastLoggedStatus.clear();
  m_loggedSteps = 0;
  m_logSeq = 0;
  m_runningStep.clear();
  setProgress(0, QStringLiteral("%1：创建测试任务…").arg(ip));
  appendLog(QStringLiteral("=== %1 开始测试 ===").arg(ip));
  updateButtons();

  QJsonObject params;
  const QJsonObject testOptions = selectedTestOptions();
  if (!testOptions.isEmpty()) {
    // 页面勾选优先于 profile/ini；后端 build_test_steps 会用 test_options 覆盖
    params.insert(QStringLiteral("test_options"), testOptions);
  }
  if (m_writeOem && m_writeOem->isChecked()) {
    params.insert(QStringLiteral("write_oem"), true);
  }
  if (!m_profileName.isEmpty()) {
    params.insert(QStringLiteral("oem_profile"), m_profileName);
  }
  const QString woNo = m_woNoEdit ? m_woNoEdit->text().trimmed() : QString();
  const QString testCode =
      m_testCodeEdit ? m_testCodeEdit->text().trimmed() : QString();
  if (!woNo.isEmpty()) params.insert(QStringLiteral("wo_no"), woNo);
  if (!testCode.isEmpty()) params.insert(QStringLiteral("test_code"), testCode);
  params.insert(QStringLiteral("source"), QStringLiteral("interface_page"));
  const QJsonObject body{
      {QStringLiteral("test_type"), m_testType},
      {QStringLiteral("product_model"), m_productModel},
      {QStringLiteral("device_ip"), ip},
      {QStringLiteral("device_count"), 1},
      {QStringLiteral("params"), params},
  };

  api()->post(QStringLiteral("tests"), body,
              [this, ip](const QJsonDocument &doc, bool ok,
                         const QString &error) {
                if (!ok) {
                  appendLog(QStringLiteral("创建测试失败：%1").arg(error));
                  Toast::show(
                      this, QStringLiteral("创建测试失败：%1").arg(error), true);
                  emit statusMessage(
                      QStringLiteral("创建测试失败：%1").arg(error), true);
                  m_running = false;
                  if (m_autoMode) {
                    m_tested.insert(ip);
                    m_autoState->setText(
                        QStringLiteral("启动失败：%1").arg(error));
                    scheduleAutoTick(3000);
                  } else if (!m_stopRequested) {
                    startNextTest();
                  }
                  updateButtons();
                  return;
                }
                const QString id =
                    doc.object().value(QStringLiteral("test_id")).toString();
                if (id.isEmpty()) {
                  appendLog(QStringLiteral("创建测试失败：缺少 test_id"));
                  m_running = false;
                  if (!m_autoMode && !m_stopRequested) startNextTest();
                  updateButtons();
                  return;
                }
                if (m_stopRequested) {
                  api()->post(QStringLiteral("tests/%1/stop").arg(id),
                              QJsonObject(), nullptr);
                  m_running = false;
                  updateButtons();
                  return;
                }
                setProgress(0, QStringLiteral("%1：启动 %2…").arg(ip, id));
                api()->post(QStringLiteral("tests/%1/start").arg(id),
                            QJsonObject(),
                            [this, id, ip](const QJsonDocument &, bool started,
                                           const QString &startError) {
                              if (!started) {
                                appendLog(
                                    QStringLiteral("启动测试失败：%1")
                                        .arg(startError));
                                Toast::show(this,
                                            QStringLiteral("启动测试失败：%1")
                                                .arg(startError),
                                            true);
                                m_running = false;
                                if (m_autoMode) {
                                  m_tested.insert(ip);
                                  m_autoState->setText(
                                      QStringLiteral("启动失败：%1")
                                          .arg(startError));
                                  scheduleAutoTick(3000);
                                } else if (!m_stopRequested) {
                                  startNextTest();
                                }
                                updateButtons();
                                return;
                              }
                              if (m_stopRequested) {
                                api()->post(
                                    QStringLiteral("tests/%1/stop").arg(id),
                                    QJsonObject(), nullptr);
                                m_running = false;
                                updateButtons();
                                return;
                              }
                              m_currentTestId = id;
                              m_currentIp = ip;
                              appendLog(QStringLiteral("测试任务 %1 已启动")
                                            .arg(id));
                              setProgress(
                                  0, QStringLiteral("%1 · %2").arg(ip, id));
                              m_pollTimer->start(2000);
                              updateButtons();
                            });
              });
}

void InterfacePage::pollCurrentTest() {
  if (m_currentTestId.isEmpty()) return;
  pollTestLogs();
  const QString id = m_currentTestId;
  api()->get(QStringLiteral("tests/%1").arg(id),
             [this, id](const QJsonDocument &doc, bool ok,
                        const QString &error) {
               if (id != m_currentTestId) return;
               if (!ok) {
                 appendLog(QStringLiteral("获取测试状态失败：%1").arg(error));
                 return;
               }
               const QJsonObject task = doc.object();
               const int current =
                   task.value(QStringLiteral("current_step")).toInt();
               const int total =
                   task.value(QStringLiteral("total_steps")).toInt();
               const int percent =
                   total > 0 ? qRound(current * 100.0 / total) : 0;
               const QString status =
                   task.value(QStringLiteral("status")).toString();
               // 后端已带当前脚本名（current_step_name），显示出来才知道
               // 现在卡在哪一步；只在变化时打日志，避免每 2s 刷屏。
               const QString stepName =
                   task.value(QStringLiteral("current_step_name")).toString();
               QString progressText = QStringLiteral("%1 · %2（步骤 %3/%4）")
                                          .arg(m_currentIp, id)
                                          .arg(current)
                                          .arg(total);
               if (!stepName.isEmpty())
                 progressText += QStringLiteral(" · %1").arg(stepName);
               setProgress(percent, progressText);
               if (!stepName.isEmpty() && stepName != m_runningStep &&
                   status == QStringLiteral("running")) {
                 m_runningStep = stepName;
                 appendLog(QStringLiteral("▶ 正在执行：%1（步骤 %2/%3）")
                               .arg(stepName)
                               .arg(current)
                               .arg(total));
               }

               const QJsonArray steps =
                   task.value(QStringLiteral("steps")).toArray();
               for (int i = m_loggedSteps; i < steps.size(); ++i) {
                 const QJsonObject step = steps.at(i).toObject();
                 const QString label =
                     step.value(QStringLiteral("step_label")).toString();
                 const QString result =
                     step.value(QStringLiteral("result")).toString();
                 const int duration =
                     step.value(QStringLiteral("duration_ms")).toInt();
                 appendLog(QStringLiteral("[%1] %2 %3")
                               .arg(result.isEmpty() ? QStringLiteral("...")
                                                     : result,
                                    label.isEmpty()
                                        ? step.value(QStringLiteral("step_name"))
                                              .toString()
                                        : label)
                               .arg(duration > 0
                                        ? QStringLiteral("%1s")
                                              .arg(duration / 1000.0, 0, 'f', 1)
                                        : QString()));
               }
               m_loggedSteps = steps.size();
               if (status != m_lastLoggedStatus) {
                 appendLog(QStringLiteral("状态：%1").arg(statusText(status)));
                 m_lastLoggedStatus = status;
               }
               if (status == QStringLiteral("completed") ||
                   status == QStringLiteral("failed") ||
                   status == QStringLiteral("stopped")) {
                 m_pollTimer->stop();
                 finishCurrentTest(status);
               }
             });
}

// 实时日志增量拉取：后端把每条 on_log 同时写进内存环形缓冲，这里按 seq 续传。
// WebSocket 只推给当时在线的客户端，轮询端必须靠 after_seq 才能不漏不重。
void InterfacePage::pollInteractions() {
  if (!m_active || !isVisible() || m_interactBusy ||
      m_interactDialogOpen || m_currentTestId.isEmpty()) {
    return;
  }
  const QString testId = m_currentTestId;
  const QString ip = m_currentIp;
  m_interactBusy = true;
  api()->get(QStringLiteral("tests/interactions/pending"),
             [this, testId, ip](const QJsonDocument &doc, bool ok,
                                const QString &) {
               m_interactBusy = false;
               if (!ok) return;
               const QJsonArray interactions =
                   doc.object().value(QStringLiteral("interactions")).toArray();
               for (const QJsonValue &value : interactions) {
                 QJsonObject request = value.toObject();
                 if (request.value(QStringLiteral("test_id")).toString() !=
                     testId) {
                   continue;
                 }
                 const QString key = interactionKey(request);
                 if (m_handledInteractions.contains(key)) continue;
                 m_handledInteractions.insert(key);
                 request.insert(
                     QStringLiteral("message"),
                     QStringLiteral("设备 %1：%2")
                         .arg(ip.isEmpty() ? testId : ip,
                              request.value(QStringLiteral("message"))
                                  .toString()));
                 m_interactQueue.append(request);
               }
               if (!m_interactQueue.isEmpty()) {
                 QTimer::singleShot(0, this,
                                    &InterfacePage::showNextInteraction);
               }
             });
}

void InterfacePage::showNextInteraction() {
  if (!m_active || !isVisible()) return;
  if (m_interactDialogOpen || m_interactQueue.isEmpty()) return;
  const QJsonObject request = m_interactQueue.first();
  m_interactQueue.removeFirst();
  const QString key = interactionKey(request);
  const QString testId = request.value(QStringLiteral("test_id")).toString();

  m_interactDialogOpen = true;
  m_interactBusy = true;

  auto *dialog = new InteractDialog(request, this);
  dialog->exec();
  const QJsonObject response = dialog->response();
  dialog->deleteLater();
  m_interactDialogOpen = false;

  if (response.isEmpty()) {
    // 用户按 ESC/关闭：保留该请求，下一轮继续提示
    m_handledInteractions.remove(key);
    m_interactBusy = false;
    QTimer::singleShot(500, this, &InterfacePage::showNextInteraction);
    return;
  }

  api()->post(QStringLiteral("tests/") + testId +
                  QStringLiteral("/interact"),
              response,
              [this, key](const QJsonDocument &, bool ok,
                          const QString &error) {
                if (!ok) {
                  m_handledInteractions.remove(key);
                  Toast::show(this,
                              error.isEmpty()
                                  ? QStringLiteral("人工确认提交失败")
                                  : QStringLiteral("人工确认提交失败：%1")
                                        .arg(error.left(160)),
                              true);
                }
                m_interactBusy = false;
                QTimer::singleShot(500, this,
                                   &InterfacePage::showNextInteraction);
              });
}

void InterfacePage::pollTestLogs() {
  if (m_currentTestId.isEmpty()) return;
  const QString id = m_currentTestId;
  api()->get(QStringLiteral("tests/%1/logs?after_seq=%2").arg(id).arg(m_logSeq),
             [this, id](const QJsonDocument &doc, bool ok,
                        const QString &error) {
               Q_UNUSED(error);
               if (id != m_currentTestId) return;
               if (!ok) return;  // 轮询失败静默，避免错误行刷屏
               const QJsonObject root = doc.object();
               const QJsonArray logs =
                   root.value(QStringLiteral("logs")).toArray();
               for (const QJsonValue &value : logs) {
                 const QJsonObject entry = value.toObject();
                 const QString level =
                     entry.value(QStringLiteral("level")).toString();
                 const QString source =
                     entry.value(QStringLiteral("source")).toString();
                 const QString message =
                     entry.value(QStringLiteral("message")).toString();
                 if (message.isEmpty()) continue;
                 appendLog(QStringLiteral("[%1] %2: %3")
                               .arg(level.isEmpty() ? QStringLiteral("INFO")
                                                    : level,
                                    source, message));
               }
               const qint64 seq = static_cast<qint64>(
                   root.value(QStringLiteral("seq")).toDouble(m_logSeq));
               if (seq > m_logSeq) m_logSeq = seq;
             });
}

void InterfacePage::finishCurrentTest(const QString &status) {
  const QString ip = m_currentIp;
  if (status == QStringLiteral("completed") ||
      status == QStringLiteral("failed")) {
    m_tested.insert(ip);
  }
  appendLog(QStringLiteral("%1 测试结束：%2").arg(ip, statusText(status)));
  m_currentTestId.clear();
  m_currentIp.clear();
  m_handledInteractions.clear();
  m_interactQueue.clear();
  m_running = false;
  if (status == QStringLiteral("completed")) {
    setProgress(100, QStringLiteral("%1：测试完成").arg(ip));
  } else if (status == QStringLiteral("failed")) {
    setProgress(m_progressPercent, QStringLiteral("%1：测试失败").arg(ip));
  } else {
    setProgress(m_progressPercent, QStringLiteral("%1：已停止").arg(ip));
  }
  updateButtons();
  rebuildDeviceTable();

  if (m_autoMode) {
    m_autoState->setText(QStringLiteral("%1 %2，本次已测 %3 台")
                             .arg(ip, statusText(status))
                             .arg(m_tested.size()));
    scheduleAutoTick(3000);
  } else if (!m_stopRequested && !m_queue.isEmpty()) {
    QTimer::singleShot(300, this, [this]() { startNextTest(); });
  } else if (!m_queue.isEmpty()) {
    m_queue.clear();
    appendLog(QStringLiteral("队列已清空"));
  } else {
    appendLog(QStringLiteral("全部设备测试完成"));
  }
}

void InterfacePage::scheduleAutoTick(int milliseconds) {
  if (!m_active || !m_autoMode) return;
  m_autoTimer->start(milliseconds);
}

void InterfacePage::autoTick() {
  if (!m_active || !m_autoMode) return;
  if (m_running || m_autoBusy) return;
  if (m_scanning) {
    scheduleAutoTick(1000);
    return;
  }
  quint32 first = 0;
  quint32 last = 0;
  if (!parseIp(m_startIp->text(), &first) ||
      !parseIp(m_endIp->text(), &last)) {
    m_autoState->setText(QStringLiteral("IP 范围无效，自动测试暂停"));
    return;
  }
  if (last < first || (last - first) > 65535) {
    m_autoState->setText(QStringLiteral("IP 范围无效或过大，自动测试暂停"));
    return;
  }

  m_autoBusy = true;
  m_autoState->setText(QStringLiteral("扫描中…"));
  const int session = m_scanSession;
  beginScan(first, last, last == first,
            [this, session](const QVector<QJsonObject> &devices,
                            const QString &error) {
              if (session != m_scanSession || !m_autoMode) return;
              m_autoBusy = false;
              if (!error.isEmpty()) {
                m_autoState->setText(
                    QStringLiteral("扫描失败：%1").arg(error));
                scheduleAutoTick(5000);
                return;
              }
              m_devices = devices;
              m_deviceMessage = QStringLiteral("未发现设备");
              rebuildDeviceTable();
              QString candidate;
              for (const QJsonObject &device : devices) {
                const QString ip =
                    device.value(QStringLiteral("ip")).toString();
                if (ip.isEmpty() || m_tested.contains(ip)) continue;
                candidate = ip;
                break;
              }
              if (candidate.isEmpty()) {
                m_autoState->setText(
                    QStringLiteral("等待设备接入…（本次已测 %1 台）")
                        .arg(m_tested.size()));
                scheduleAutoTick(3000);
                return;
              }
              m_autoState->setText(
                  QStringLiteral("%1：接口测试中…").arg(candidate));
              m_queue = QStringList{candidate};
              m_stopRequested = false;
              startNextTest();
            });
}

void InterfacePage::resetTestedRecords() {
  m_tested.clear();
  m_autoState->setText(QStringLiteral("已重置已测记录（本次已测 0 台）"));
  rebuildDeviceTable();
  appendLog(QStringLiteral("已重置已测记录"));
}

void InterfacePage::updateButtons() {
  if (!m_startButton) return;
  m_startButton->setEnabled(!m_running && !m_autoMode);
  m_stopButton->setEnabled(m_running || m_autoMode ||
                           !m_currentTestId.isEmpty() || !m_queue.isEmpty());
  m_autoStartButton->setEnabled(!m_running && !m_autoMode);
  m_autoStopButton->setEnabled(m_autoMode || m_running ||
                               !m_currentTestId.isEmpty());
  m_scanButton->setEnabled(!m_scanning && !m_autoMode);
  if (m_oemButton) {
    m_oemButton->setVisible(m_line == ProductLine::X2 ||
                            m_line == ProductLine::SM13);
    m_oemButton->setEnabled(!m_running && !m_autoMode);
  }
  if (m_writeOem) {
    const bool show = m_line == ProductLine::Athena2;
    m_writeOem->setVisible(show);
    if (!show) m_writeOem->setChecked(false);
  }
}

void InterfacePage::setProgress(int percent, const QString &text) {
  m_progressPercent = qBound(0, percent, 100);
  if (m_progress) m_progress->setValue(m_progressPercent);
  if (m_progressLabel) {
    m_progressLabel->setText(text.isEmpty() ? QStringLiteral("空闲") : text);
  }
}

void InterfacePage::appendLog(const QString &line) {
  if (!m_log) return;
  m_log->appendPlainText(QStringLiteral("[%1] %2")
                             .arg(QTime::currentTime().toString(
                                 QStringLiteral("HH:mm:ss")))
                             .arg(line));
}
