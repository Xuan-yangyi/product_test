#include "pages/production_page.h"

#include "api_client.h"
#include "pages/interface_page.h"
#include "ui/dialogs.h"
#include "ui/product_line.h"
#include "ui/rework_relabel.h"
#include "ui/theme.h"
#include "ui/widgets.h"

#include <QComboBox>
#include <QDialog>
#include <QDialogButtonBox>
#include <QFont>
#include <QFormLayout>
#include <QGridLayout>
#include <QFrame>
#include <QHBoxLayout>
#include <QHeaderView>
#include <QJsonDocument>
#include <QLabel>
#include <QLineEdit>
#include <QMessageBox>
#include <QPlainTextEdit>
#include <QProgressBar>
#include <QPushButton>
#include <QScrollArea>
#include <QScrollBar>
#include <QDateTime>
#include <QSettings>
#include <QSpinBox>
#include <QTabWidget>
#include <QTableWidget>
#include <QTimer>
#include <QVBoxLayout>

#include <algorithm>

namespace {

const char *kStepNames[] = {"prepare",      "uboot",   "booting",
                            "testing",      "restore_dts", "done"};
const char *kStepTitles[] = {"准备", "u-boot", "启动检测",
                             "接口测试", "恢复 DTS", "完成"};
constexpr int kStepCount = 6;

QString jstr(const QJsonObject &object, const char *key,
             const QString &fallback = QString()) {
  return object.value(QString::fromLatin1(key)).toString(fallback);
}

int jint(const QJsonObject &object, const char *key, int fallback = 0) {
  return object.value(QString::fromLatin1(key)).toInt(fallback);
}

bool jbool(const QJsonObject &object, const char *key, bool fallback = false) {
  return object.value(QString::fromLatin1(key)).toBool(fallback);
}

QString stepText(const QString &step) {
  if (step == QStringLiteral("prepare")) return QStringLiteral("准备");
  if (step == QStringLiteral("preparing")) return QStringLiteral("准备（固件/OEM）");
  if (step == QStringLiteral("uboot")) return QStringLiteral("u-boot");
  if (step == QStringLiteral("upgrading")) return QStringLiteral("TFTP 升级固件");
  if (step == QStringLiteral("waiting_flash"))
    return QStringLiteral("等待重启刷机（请重启板子）");
  if (step == QStringLiteral("booting")) return QStringLiteral("启动检测");
  if (step == QStringLiteral("testing")) return QStringLiteral("接口测试");
  if (step == QStringLiteral("restore_dts")) return QStringLiteral("恢复 DTS");
  if (step == QStringLiteral("waiting_power_off")) return QStringLiteral("等待上电");
  if (step == QStringLiteral("idle")) return QStringLiteral("空闲");
  if (step == QStringLiteral("done")) return QStringLiteral("完成");
  if (step == QStringLiteral("failed")) return QStringLiteral("失败");
  if (step == QStringLiteral("paused")) return QStringLiteral("已暂停");
  if (step == QStringLiteral("stopped")) return QStringLiteral("已停止");
  return step.isEmpty() ? QStringLiteral("-") : step;
}

// 状态列第二行：生产工位无串口，只显示 TFTP/刷机/测试进度；无进度数据用「—」，
// 不再回退复制 current_step/message（避免和右侧「当前步骤」列重复）。
QString stationProgressText(const QJsonObject &task) {
  const QString status = jstr(task, "status");
  const QString step = jstr(task, "current_step");
  const int tftpTotal = jint(task, "tftp_total");
  if (status == QStringLiteral("running") && tftpTotal > 0) {
    return QStringLiteral("TFTP 升级 %1/%2 个文件")
        .arg(jint(task, "tftp_done"))
        .arg(tftpTotal);
  }
  if (status == QStringLiteral("paused") ||
      status == QStringLiteral("pausing"))
    return QStringLiteral("—");
  if (status != QStringLiteral("stopped") &&
      status != QStringLiteral("completed")) {
    if (step == QStringLiteral("testing")) {
      const QString testStep = jstr(task, "test_step");
      return testStep.isEmpty()
                 ? QStringLiteral("接口测试中")
                 : QStringLiteral("接口测试：%1").arg(testStep.left(24));
    }
    if (step == QStringLiteral("booting"))
      return QStringLiteral("启动中，等待 sophon login");
    if (step == QStringLiteral("waiting_flash"))
      return QStringLiteral("等待重启刷机");
    if (step == QStringLiteral("waiting_power_off")) {
      if (jint(task, "prefetched_pending") > 0)
        return QStringLiteral("等待断电/换板");
      return QStringLiteral("等待上电");
    }
  }
  return QStringLiteral("—");
}

QString html(const QString &text) { return text.toHtmlEscaped(); }

QString colored(const QString &text, const char *color) {
  return QStringLiteral("<span style=\"color:%1\">%2</span>")
      .arg(QString::fromLatin1(color), html(text));
}

struct LineDefaults {
  QString productType;
  QString moduleType;
  QString dtsType;
  QString restoreDts;
  QString product;
  QString chip;
  QString deviceIp;
  QString ubootIp;
};

LineDefaults lineDefaults(ProductLine line) {
  switch (line) {
    case ProductLine::SM13:
      // SM13：产测直接使用设备正式 dts；刷机后 eth1 固定 192.168.150.1。
      return {QStringLiteral("0x16"), QStringLiteral("S64-N3-83-10"),
              QStringLiteral("cv84x6_sm13v1_32G"),
              QStringLiteral("cv84x6_sm13v1_32G"), QStringLiteral("SM13"),
              QStringLiteral("CV84X6"), QStringLiteral("192.168.150.1"),
              QStringLiteral("192.168.150.1")};
    case ProductLine::X2:
      return {QStringLiteral("0x01"), QStringLiteral("S64-A0-A3-10"),
              QStringLiteral("cv84x6_se13v1_32G"), QString(),
              QStringLiteral("SE13"), QStringLiteral("CV84X6"), QString(),
              QString()};
    case ProductLine::Athena2:
      return {QString(), QString(), QString(), QString(), QStringLiteral("A2"),
              QStringLiteral("BM1688"), QString(), QString()};
  }
  return {};
}

QString productForLine(ProductLine line) {
  return lineDefaults(line).product;
}

// 单次生产：按 DTS_TYPE 判断产品线（cv84x6_se13v1_* / cv84x6_sm13v1_*）
ProductLine lineFromDts(const QString &dts) {
  const QString t = dts.trimmed().toLower();
  if (t.contains(QStringLiteral("se13"))) return ProductLine::X2;
  if (t.contains(QStringLiteral("sm13"))) return ProductLine::SM13;
  return ProductLine::Athena2;
}

QString chipForLine(ProductLine line) { return lineDefaults(line).chip; }

QString preferredProfile(ProductLine line) {
  const QStringList profiles = defaultProfiles(line);
  return profiles.isEmpty() ? QString() : profiles.first();
}

QString taskStatusText(const QString &status) {
  if (status == QStringLiteral("waiting_sn")) return QStringLiteral("等待补号");
  if (status == QStringLiteral("pausing")) return QStringLiteral("暂停中");
  if (status == QStringLiteral("stopping")) return QStringLiteral("取消中");
  if (status == QStringLiteral("interrupted")) return QStringLiteral("已中断");
  if (status == QStringLiteral("running")) return QStringLiteral("运行中");
  if (status == QStringLiteral("paused")) return QStringLiteral("已暂停");
  if (status == QStringLiteral("stopped")) return QStringLiteral("已停止");
  if (status == QStringLiteral("failed")) return QStringLiteral("失败");
  if (status == QStringLiteral("completed")) return QStringLiteral("完成");
  return status;
}

StatusTag::Kind taskStatusKind(const QString &status) {
  if (status == QStringLiteral("running") ||
      status == QStringLiteral("waiting_sn")) {
    return StatusTag::Warning;
  }
  if (status == QStringLiteral("paused") ||
      status == QStringLiteral("pausing") ||
      status == QStringLiteral("stopping")) {
    return StatusTag::Info;
  }
  if (status == QStringLiteral("failed")) return StatusTag::Danger;
  if (status == QStringLiteral("stopped")) return StatusTag::Info;
  return StatusTag::Success;
}

QString testStatusText(const QString &status) {
  if (status == QStringLiteral("pending")) return QStringLiteral("待开始");
  if (status == QStringLiteral("running")) return QStringLiteral("测试中");
  if (status == QStringLiteral("paused")) return QStringLiteral("已暂停");
  if (status == QStringLiteral("completed")) return QStringLiteral("已完成");
  if (status == QStringLiteral("failed")) return QStringLiteral("失败");
  if (status == QStringLiteral("stopped")) return QStringLiteral("已停止");
  return status.isEmpty() ? QStringLiteral("-") : status;
}

StatusTag::Kind testStatusKind(const QString &status) {
  if (status == QStringLiteral("completed")) return StatusTag::Success;
  if (status == QStringLiteral("failed") ||
      status == QStringLiteral("stopped")) {
    return StatusTag::Danger;
  }
  if (status == QStringLiteral("running")) return StatusTag::Warning;
  return StatusTag::Info;
}

StatusTag::Kind flowStatusKind(const QString &status) {
  if (status == QStringLiteral("done")) return StatusTag::Success;
  if (status == QStringLiteral("failed") ||
      status == QStringLiteral("aborted")) {
    return StatusTag::Danger;
  }
  if (status == QStringLiteral("running")) return StatusTag::Warning;
  return StatusTag::Info;
}

QString stageLabel(const QString &stage) {
  if (stage == QStringLiteral("prepare"))
    return QStringLiteral("准备（选号/校验固件）");
  if (stage == QStringLiteral("uboot"))
    return QStringLiteral("u-boot 烧录 OEM / TFTP 刷机");
  if (stage == QStringLiteral("booting"))
    return QStringLiteral("启动检测（等 login）");
  if (stage == QStringLiteral("testing")) return QStringLiteral("接口测试");
  if (stage == QStringLiteral("restore_dts"))
    return QStringLiteral("恢复正式 DTS");
  if (stage == QStringLiteral("done")) return QStringLiteral("完成");
  return stage.isEmpty() ? QStringLiteral("-") : stage;
}

int taskStepIndex(const QString &step) {
  if (step == QStringLiteral("prepare") ||
      step == QStringLiteral("preparing") ||
      step == QStringLiteral("waiting_power_off")) {
    return 0;
  }
  if (step == QStringLiteral("uboot")) return 1;
  if (step == QStringLiteral("booting")) return 2;
  if (step == QStringLiteral("testing")) return 3;
  if (step == QStringLiteral("restore_dts")) return 4;
  if (step == QStringLiteral("done") || step == QStringLiteral("idle")) return 5;
  return -1;
}

QHash<QString, QString> collectFlowSteps(const QJsonObject &flow) {
  QHash<QString, QString> states;
  for (const QJsonValue &value : flow.value(QStringLiteral("steps")).toArray()) {
    const QJsonObject step = value.toObject();
    states.insert(jstr(step, "name"), jstr(step, "status"));
  }
  return states;
}

// 选中任务尚未拿到当前 flow 时，用任务字段推导 6 步状态。
QString stepStateFor(int index, const QHash<QString, QString> &flowStates,
                     const QJsonObject &task) {
  if (!flowStates.isEmpty()) {
    const QString name = QString::fromLatin1(kStepNames[index]);
    return flowStates.value(name);
  }
  if (task.isEmpty()) return QString();

  const QString status = jstr(task, "status");
  const QString step = jstr(task, "current_step");
  const int current = taskStepIndex(step);
  if (current < 0) {
    if (status == QStringLiteral("stopped") &&
        jstr(task, "last_result") == QStringLiteral("pass")) {
      return QStringLiteral("done");
    }
    return QString();
  }
  if (current >= kStepCount) return QStringLiteral("done");
  if (index < current) return QStringLiteral("done");
  if (index > current) return QString();
  if (status == QStringLiteral("failed")) return QStringLiteral("failed");
  if (status == QStringLiteral("paused") ||
      status == QStringLiteral("pausing") ||
      status == QStringLiteral("stopping") ||
      status == QStringLiteral("stopped")) {
    return QString();
  }
  return QStringLiteral("running");
}

QString stepDescription(const QString &state) {
  if (state == QStringLiteral("done")) return QStringLiteral("完成");
  if (state == QStringLiteral("running")) return QStringLiteral("进行中");
  if (state == QStringLiteral("failed")) return QStringLiteral("失败");
  return QStringLiteral("待执行");
}

const char *stepColor(const QString &state) {
  if (state == QStringLiteral("done")) return Theme::Success;
  if (state == QStringLiteral("running")) return Theme::Warning;
  if (state == QStringLiteral("failed")) return Theme::Danger;
  return Theme::Info;
}

QTableWidgetItem *textItem(const QString &text) {
  auto *item = new QTableWidgetItem(text);
  item->setFlags(item->flags() & ~Qt::ItemIsEditable);
  return item;
}

QStringList jsonStringList(const QJsonArray &array) {
  QStringList lines;
  lines.reserve(array.size());
  for (const QJsonValue &value : array) lines << value.toString();
  return lines;
}

QString interactionKey(const QJsonObject &request) {
  const QString created = jstr(request, "created_at");
  if (!created.isEmpty()) {
    return jstr(request, "test_id") + QLatin1Char('|') + created;
  }
  return jstr(request, "test_id") + QLatin1Char('|') +
         jstr(request, "step_name") + QLatin1Char('|') + jstr(request, "message");
}

// 新建循环任务对话框（宽约 560px，字段与 main taskForm 一致）。
class TaskCreateDialog : public QDialog {
 public:
  TaskCreateDialog(const QJsonObject &prefill, const QStringList &firmwares,
                   const QStringList &dtsOptions, QWidget *parent)
      : QDialog(parent) {
    setWindowTitle(QStringLiteral("新建工位循环任务"));
    setMinimumWidth(560);
    setMaximumWidth(560);

    auto *layout = new QVBoxLayout(this);
    layout->setContentsMargins(20, 18, 20, 16);
    layout->setSpacing(12);

    auto *form = new QFormLayout();
    form->setLabelAlignment(Qt::AlignRight | Qt::AlignVCenter);
    form->setHorizontalSpacing(12);
    form->setVerticalSpacing(9);

    m_name = new QLineEdit(jstr(prefill, "name"), this);
    m_name->setPlaceholderText(QStringLiteral("例如 SM13-工位-01"));
    form->addRow(QStringLiteral("工位名称"), m_name);

    m_deviceIp = new QLineEdit(jstr(prefill, "device_ip"), this);
    m_deviceIp->setPlaceholderText(QStringLiteral("u-boot 会把它设为 ipaddr"));
    form->addRow(QStringLiteral("工位设备 IP"), m_deviceIp);

    m_stationNo = new QLineEdit(jstr(prefill, "station_no"), this);
    m_stationNo->setPlaceholderText(QStringLiteral("如 1；留空按 IP 末段"));
    form->addRow(QStringLiteral("工位号"), m_stationNo);

    m_firmware = new QComboBox(this);
    m_firmware->addItems(firmwares);
    if (firmwares.isEmpty()) m_firmware->addItem(QStringLiteral("暂无固件"));
    const QString firmwareName = jstr(prefill, "firmware");
    if (!firmwareName.isEmpty() && m_firmware->findText(firmwareName) >= 0) {
      m_firmware->setCurrentText(firmwareName);
    }
    form->addRow(QStringLiteral("固件"), m_firmware);

    m_tftpRoot = new QLineEdit(jstr(prefill, "tftp_root"), this);
    m_tftpRoot->setPlaceholderText(
        QStringLiteral("留空=固件包目录，如 .../Firmware/cv84x6/tftp"));
    form->addRow(QStringLiteral("TFTP Root"), m_tftpRoot);

    m_profile = new QLineEdit(jstr(prefill, "profile"), this);
    m_profile->setPlaceholderText(QStringLiteral("可选"));
    form->addRow(QStringLiteral("Profile"), m_profile);

    m_dtsType = new QLineEdit(jstr(prefill, "dts_type"), this);
    form->addRow(QStringLiteral("DTS_TYPE"), m_dtsType);

    m_restoreDts = new QComboBox(this);
    m_restoreDts->setEditable(true);
    m_restoreDts->setInsertPolicy(QComboBox::NoInsert);
    m_restoreDts->addItems(dtsOptions);
    m_restoreDts->setCurrentText(jstr(prefill, "restore_dts"));
    form->addRow(QStringLiteral("恢复 DTS"), m_restoreDts);

    m_maxCycles = new QSpinBox(this);
    m_maxCycles->setRange(0, 100000);
    m_maxCycles->setSpecialValueText(QStringLiteral("0（不限）"));
    m_maxCycles->setValue(jint(prefill, "max_cycles", 0));
    form->addRow(QStringLiteral("最大轮次"), m_maxCycles);

    m_maxFailures = new QSpinBox(this);
    m_maxFailures->setRange(1, 100);
    m_maxFailures->setValue(jint(prefill, "max_consecutive_failures", 3));
    form->addRow(QStringLiteral("连续失败停机"), m_maxFailures);

    layout->addLayout(form);

    m_hint = new QLabel(this);
    m_hint->setWordWrap(true);
    m_hint->setStyleSheet(QStringLiteral("color:%1;")
                              .arg(QString::fromLatin1(Theme::Danger)));
    m_hint->hide();
    layout->addWidget(m_hint);

    auto *tip = mutedLabel(
        QStringLiteral("循环产测会自动按 id 取第一个 unused 的 SN/MAC，"
                       "每轮换板请断电后再上电。"),
        this);
    tip->setWordWrap(true);
    layout->addWidget(tip);

    auto *buttons = new QDialogButtonBox(this);
    buttons->addButton(QStringLiteral("取消"), QDialogButtonBox::RejectRole);
    auto *create = buttons->addButton(QStringLiteral("创建任务"),
                                      QDialogButtonBox::AcceptRole);
    create->setObjectName(QStringLiteral("primary"));
    create->setDefault(true);
    layout->addWidget(buttons);

    connect(buttons, &QDialogButtonBox::rejected, this, &QDialog::reject);
    connect(create, &QPushButton::clicked, this, [this]() {
      if (deviceIp().isEmpty()) {
        showHint(QStringLiteral("请填写工位设备 IP"));
        return;
      }
      if (firmware().isEmpty()) {
        showHint(QStringLiteral("请选择固件"));
        return;
      }
      accept();
    });
  }

  QString name() const { return m_name->text().trimmed(); }
  QString deviceIp() const { return m_deviceIp->text().trimmed(); }
  QString stationNo() const { return m_stationNo->text().trimmed(); }
  QString tftpRoot() const { return m_tftpRoot->text().trimmed(); }
  QString firmware() const {
    const QString text = m_firmware->currentText().trimmed();
    return text == QStringLiteral("暂无固件") ? QString() : text;
  }
  QString profile() const { return m_profile->text().trimmed(); }
  QString dtsType() const { return m_dtsType->text().trimmed(); }
  QString restoreDts() const { return m_restoreDts->currentText().trimmed(); }
  int maxCycles() const { return m_maxCycles->value(); }
  int maxConsecutiveFailures() const { return m_maxFailures->value(); }

 private:
  void showHint(const QString &text) {
    m_hint->setText(text);
    m_hint->show();
  }

  QLineEdit *m_name = nullptr;
  QLineEdit *m_deviceIp = nullptr;
  QLineEdit *m_stationNo = nullptr;
  QLineEdit *m_tftpRoot = nullptr;
  QComboBox *m_firmware = nullptr;
  QLineEdit *m_profile = nullptr;
  QLineEdit *m_dtsType = nullptr;
  QComboBox *m_restoreDts = nullptr;
  QSpinBox *m_maxCycles = nullptr;
  QSpinBox *m_maxFailures = nullptr;
  QLabel *m_hint = nullptr;
};

}  // namespace

ProductionPage::ProductionPage(ApiClient *api, QWidget *parent)
    : PageWidget(api, parent), m_line(loadProductLine()) {
  buildUi();
  applyLineDefaults(m_line, false);

  m_taskTimer = new QTimer(this);
  m_taskTimer->setInterval(3000);
  connect(m_taskTimer, &QTimer::timeout, this, [this]() {
    if (!m_active || !isVisible()) return;
    loadTasks();
  });

  m_detailTimer = new QTimer(this);
  m_detailTimer->setInterval(2000);
  connect(m_detailTimer, &QTimer::timeout, this, [this]() {
    if (!m_active || !isVisible() || m_detailTaskId.isEmpty()) return;
    pollTaskDetail();
  });

  m_flowTimer = new QTimer(this);
  m_flowTimer->setInterval(2000);
  connect(m_flowTimer, &QTimer::timeout, this, [this]() {
    if (!m_active || !isVisible()) return;
    pollFlow();
  });

  m_interactionTimer = new QTimer(this);
  m_interactionTimer->setInterval(2000);
  connect(m_interactionTimer, &QTimer::timeout, this, [this]() {
    if (!m_active || !isVisible()) return;
    pollInteractions();
  });

  m_tftpTimer = new QTimer(this);
  m_tftpTimer->setInterval(2000);
  connect(m_tftpTimer, &QTimer::timeout, this, [this]() {
    if (!m_active || !isVisible()) return;
    pollTftp();
  });
}

// ---------------------------------------------------------------------------
// UI
// ---------------------------------------------------------------------------

void ProductionPage::buildUi() {
  auto *root = new QVBoxLayout(this);
  // Main ProductionTestView: padding 16, 420px prepare column, 12px gaps.
  root->setContentsMargins(16, 16, 16, 16);
  root->setSpacing(12);

  // 合并入口：SM13 只有「SM13 接口测试」一页（产测循环自带 TFTP 刷机 + 测试），
  // 不再用「生产流程 / 接口测试」两个 tab；手动测试（不刷机）从页头按钮打开。
  auto *productionTab = new QWidget(this);
  auto *productionLayout = new QVBoxLayout(productionTab);
  productionLayout->setContentsMargins(0, 0, 0, 0);
  productionLayout->setSpacing(12);
  m_productionLayout = productionLayout;
  root->addWidget(productionTab, 1);

  m_header = new PageHeader(QStringLiteral("SM13 接口测试"), this);
  m_header->setTitlePixelSize(18);
  // The main page shows the flow hint as a small tag on the right, not as a
  // second title line.
  auto *flowTag = new StatusTag(
      StatusTag::Info,
      QStringLiteral("u-boot 烧 OEM → TFTP 升级固件 → 串口验启动 → 接口测试"),
      this);
  m_header->addAction(flowTag);
  m_abortButton = new QPushButton(QStringLiteral("中止"), this);
  m_abortButton->setObjectName(QStringLiteral("danger"));
  m_abortButton->hide();
  connect(m_abortButton, &QPushButton::clicked, this,
          &ProductionPage::abortFlow);
  m_header->addAction(m_abortButton);
  productionLayout->addWidget(m_header);

  auto *scroll = new QScrollArea(this);
  scroll->setWidgetResizable(true);
  scroll->setFrameShape(QFrame::NoFrame);
  scroll->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);

  auto *content = new QWidget(scroll);
  auto *columns = new QHBoxLayout(content);
  columns->setContentsMargins(0, 0, 0, 0);
  columns->setSpacing(12);
  columns->setAlignment(Qt::AlignTop);

  auto *prepare = buildPrepareCard();
  m_prepareCard = prepare;
  prepare->setFixedWidth(420);
  columns->addWidget(prepare, 0, Qt::AlignTop);

  QSettings prepSettings(QStringLiteral("product-test"),
                         QStringLiteral("qt-console"));
  const bool prepOpen =
      prepSettings.value(QStringLiteral("production/prep_open"), true).toBool();
  m_prepareCard->setVisible(prepOpen);
  m_prepToggle = new QPushButton(this);
  m_prepToggle->setText(prepOpen ? QStringLiteral("收起工位准备")
                                 : QStringLiteral("展开工位准备"));
  m_header->addAction(m_prepToggle);
  connect(m_prepToggle, &QPushButton::clicked, this, [this]() {
    const bool show = !m_prepareCard->isVisible();
    m_prepareCard->setVisible(show);
    m_prepToggle->setText(show ? QStringLiteral("收起工位准备")
                               : QStringLiteral("展开工位准备"));
    QSettings settings(QStringLiteral("product-test"),
                       QStringLiteral("qt-console"));
    settings.setValue(QStringLiteral("production/prep_open"), show);
  });

  auto *right = new QWidget(content);
  auto *rightLayout = new QVBoxLayout(right);
  rightLayout->setContentsMargins(0, 0, 0, 0);
  rightLayout->setSpacing(12);
  rightLayout->addWidget(buildTasksCard());
  rightLayout->addWidget(buildStatusCard());
  rightLayout->addWidget(buildTestCard());
  rightLayout->addWidget(buildLogCard());
  rightLayout->addStretch(1);

  columns->addWidget(right, 1);
  scroll->setWidget(content);
  productionLayout->addWidget(scroll, 1);

  // 手动接口测试（不刷机）：放进弹窗，避免再多一个 tab；首次打开时创建。
  m_manualButton = new QPushButton(QStringLiteral("展开手动接口测试"), this);
  m_manualButton->setObjectName(QStringLiteral("ghost"));
  m_header->addAction(m_manualButton);
  connect(m_manualButton, &QPushButton::clicked, this,
          &ProductionPage::toggleManualInterface);
}

QWidget *ProductionPage::buildPrepareCard() {
  auto *card = new Card(QStringLiteral("工位准备"), this);

  auto *form = new QFormLayout();
  form->setLabelAlignment(Qt::AlignRight | Qt::AlignVCenter);
  form->setHorizontalSpacing(12);
  form->setVerticalSpacing(14);
  form->setFieldGrowthPolicy(QFormLayout::AllNonFixedFieldsGrow);

  auto *lineRow = new QWidget(card);
  auto *lineLayout = new QHBoxLayout(lineRow);
  lineLayout->setContentsMargins(0, 0, 0, 0);
  lineLayout->setSpacing(8);
  m_lineLabel = new QLabel(lineRow);
  QFont lineFont = m_lineLabel->font();
  lineFont.setBold(true);
  m_lineLabel->setFont(lineFont);
  m_lineLabel->setStyleSheet(QStringLiteral("color:%1;")
                                 .arg(QString::fromLatin1(Theme::Accent)));
  m_testTypeEdit = new QLineEdit(lineRow);
  m_testTypeEdit->setPlaceholderText(QStringLiteral("测试类型"));
  m_testTypeEdit->setMaximumWidth(170);
  lineLayout->addWidget(m_lineLabel);
  lineLayout->addWidget(m_testTypeEdit, 1);
  form->addRow(QStringLiteral("产品线"), lineRow);

  m_ubootIpEdit = new QLineEdit(card);
  m_ubootIpEdit->setPlaceholderText(
      QStringLiteral("TFTP 网用，如 192.168.150.1；留空同系统 IP"));
  form->addRow(QStringLiteral("u-boot IP"), m_ubootIpEdit);

  m_deviceIpEdit = new QLineEdit(card);
  m_deviceIpEdit->setPlaceholderText(
      QStringLiteral("SSH/接口测试用，如 192.168.150.1 或 10.80.40.24"));
  form->addRow(QStringLiteral("系统 IP"), m_deviceIpEdit);

  m_stationNoEdit = new QLineEdit(card);
  m_stationNoEdit->setPlaceholderText(
      QStringLiteral("语音播报用，如 1；留空按 IP 末段"));
  m_stationNoEdit->setMaximumWidth(200);
  form->addRow(QStringLiteral("工位号"), m_stationNoEdit);

  m_profileCombo = new QComboBox(card);
  m_profileCombo->setEditable(true);
  m_profileCombo->setInsertPolicy(QComboBox::NoInsert);
  m_profileCombo->lineEdit()->setPlaceholderText(
      QStringLiteral("配置管理中的接口测试模板"));
  form->addRow(QStringLiteral("测试配置"), m_profileCombo);

  auto *snBox = new QWidget(card);
  auto *snLayout = new QVBoxLayout(snBox);
  snLayout->setContentsMargins(0, 0, 0, 0);
  snLayout->setSpacing(2);
  m_snCombo = new QComboBox(snBox);
  m_snCombo->setMinimumContentsLength(18);
  m_snDetail = mutedLabel(QStringLiteral("加载中…"), snBox);
  m_snDetail->setWordWrap(true);
  snLayout->addWidget(m_snCombo);
  snLayout->addWidget(m_snDetail);
  form->addRow(QStringLiteral("SN"), snBox);

  auto *macBox = new QWidget(card);
  auto *macLayout = new QVBoxLayout(macBox);
  macLayout->setContentsMargins(0, 0, 0, 0);
  macLayout->setSpacing(2);
  m_macCombo = new QComboBox(macBox);
  m_macCombo->setMinimumContentsLength(18);
  m_macDetail = mutedLabel(QStringLiteral("加载中…"), macBox);
  m_macDetail->setWordWrap(true);
  macLayout->addWidget(m_macCombo);
  macLayout->addWidget(m_macDetail);
  form->addRow(QStringLiteral("MAC"), macBox);

  auto *pickRow = new QWidget(card);
  auto *pickLayout = new QHBoxLayout(pickRow);
  pickLayout->setContentsMargins(0, 0, 0, 0);
  pickLayout->setSpacing(8);
  auto *pickSn = new QPushButton(QStringLiteral("选择 SN…"), pickRow);
  auto *pickMac = new QPushButton(QStringLiteral("选择 MAC…"), pickRow);
  pickLayout->addWidget(pickSn);
  pickLayout->addWidget(pickMac);
  pickLayout->addStretch(1);
  connect(pickSn, &QPushButton::clicked, this, &ProductionPage::openSnPicker);
  connect(pickMac, &QPushButton::clicked, this, &ProductionPage::openMacPicker);
  form->addRow(QStringLiteral("号池选号"), pickRow);

  auto *fwBox = new QWidget(card);
  auto *fwLayout = new QVBoxLayout(fwBox);
  fwLayout->setContentsMargins(0, 0, 0, 0);
  fwLayout->setSpacing(2);
  m_firmwareCombo = new QComboBox(fwBox);
  m_flashTip = mutedLabel(QString(), fwBox);
  m_flashTip->setWordWrap(true);
  fwLayout->addWidget(m_firmwareCombo);
  fwLayout->addWidget(m_flashTip);
  form->addRow(QStringLiteral("固件"), fwBox);
  connect(m_firmwareCombo,
          QOverload<int>::of(&QComboBox::currentIndexChanged), this,
          [this](int) { updateFlashHint(); });

  m_tftpRootEdit = new QLineEdit(card);
  m_tftpRootEdit->setPlaceholderText(
      QStringLiteral("留空=固件包目录，如 /data/product_test/data/Firmware/cv84x6/tftp"));
  form->addRow(QStringLiteral("TFTP Root"), m_tftpRootEdit);

  m_productTypeEdit = new QLineEdit(card);
  form->addRow(QStringLiteral("PRODUCT_TYPE"), m_productTypeEdit);

  m_moduleTypeEdit = new QLineEdit(card);
  form->addRow(QStringLiteral("MODULE_TYPE"), m_moduleTypeEdit);

  m_dtsTypeEdit = new QLineEdit(card);
  form->addRow(QStringLiteral("DTS_TYPE"), m_dtsTypeEdit);
  connect(m_dtsTypeEdit, &QLineEdit::editingFinished, this, [this]() {
    const QString dts = m_dtsTypeEdit->text().trimmed();
    const ProductLine inferred = lineFromDts(dts);
    if (inferred == ProductLine::Athena2 || inferred == m_line) return;
    applyLineDefaults(inferred, true);
    m_dtsTypeEdit->setText(dts);   // applyLineDefaults 会重写默认 DTS，保留用户选择
    if (m_active) {
      loadProfiles();
      loadPools();
    }
    emit statusMessage(
        QStringLiteral("已按 DTS_TYPE 切换到 %1 产品线（TFTP 目录 %1）")
            .arg(oemLineKey(inferred)),
        false);
  });

  m_restoreDtsCombo = new QComboBox(card);
  m_restoreDtsCombo->setEditable(true);
  m_restoreDtsCombo->setInsertPolicy(QComboBox::NoInsert);
  m_restoreDtsCombo->lineEdit()->setPlaceholderText(
      QStringLiteral("选择正式 DTS（sm13v1 内存型号）"));
  form->addRow(QStringLiteral("恢复 DTS"), m_restoreDtsCombo);

  card->body()->addLayout(form);

  auto *actions = new QWidget(card);
  auto *actionLayout = new QHBoxLayout(actions);
  actionLayout->setContentsMargins(0, 2, 0, 0);
  actionLayout->setSpacing(8);
  m_startButton = new QPushButton(QStringLiteral("开始生产流程"), actions);
  m_startButton->setObjectName(QStringLiteral("primary"));
  m_newTaskButton = new QPushButton(QStringLiteral("新建循环任务"), actions);
  m_newTaskButton->setObjectName(QStringLiteral("success"));
  m_refreshButton = new QPushButton(QStringLiteral("刷新"), actions);
  actionLayout->addWidget(m_startButton);
  actionLayout->addWidget(m_newTaskButton);
  actionLayout->addWidget(m_refreshButton);
  actionLayout->addStretch(1);
  connect(m_startButton, &QPushButton::clicked, this,
          &ProductionPage::startFlow);
  connect(m_newTaskButton, &QPushButton::clicked, this,
          &ProductionPage::openTaskCreate);
  connect(m_refreshButton, &QPushButton::clicked, this, [this]() {
    refresh();
    loadTasks();
    if (!m_detailTaskId.isEmpty()) pollTaskDetail();
    pollFlow();
  });
  card->addWidget(actions);

  auto *loopTip = mutedLabel(
      QStringLiteral("循环产测会自动按 id 取第一个 unused 的 SN/MAC，"
                     "不需要在上方选择；每轮换板请断电后再上电。"),
      card);
  loopTip->setWordWrap(true);
  card->addWidget(loopTip);

  m_serialTip = mutedLabel(QStringLiteral("串口：加载中…"), card);
  m_serialTip->setWordWrap(true);
  card->addWidget(m_serialTip);

  connect(m_snCombo, QOverload<int>::of(&QComboBox::currentIndexChanged), this,
          [this](int) { updateSelectionLabels(); });
  connect(m_macCombo, QOverload<int>::of(&QComboBox::currentIndexChanged), this,
          [this](int) { updateSelectionLabels(); });

  return card;
}

QWidget *ProductionPage::buildTasksCard() {
  m_tasksCard = new Card(QStringLiteral("工位循环任务（0/10）"), this);

  auto *head = new QWidget(m_tasksCard);
  auto *headLayout = new QHBoxLayout(head);
  headLayout->setContentsMargins(0, 0, 0, 0);
  headLayout->setSpacing(8);
  auto *refresh = new QPushButton(QStringLiteral("刷新"), head);
  auto *create = new QPushButton(QStringLiteral("新建循环任务"), head);
  create->setObjectName(QStringLiteral("success"));
  headLayout->addStretch(1);
  headLayout->addWidget(refresh);
  headLayout->addWidget(create);
  connect(refresh, &QPushButton::clicked, this, &ProductionPage::loadTasks);
  connect(create, &QPushButton::clicked, this,
          &ProductionPage::openTaskCreate);
  m_tasksCard->addWidget(head);

  m_taskTable = new DataTable(m_tasksCard);
  // 状态列两行（第一行状态、第二行启动/测试进度），去掉单独的「测试进度」列；
  // 列宽按 1920×1080 收口，操作列完整可见、不出现横向滚动。
  m_taskTable->setHeaders(
      {QStringLiteral("工位"), QStringLiteral("工单/任务号"),
       QStringLiteral("状态"), QStringLiteral("轮次"),
       QStringLiteral("当前 SN"), QStringLiteral("当前 MAC"),
       QStringLiteral("当前步骤"), QStringLiteral("成功/失败"),
       QStringLiteral("操作")});
  m_taskTable->setMinimumHeight(260);
  m_taskTable->setMaximumHeight(360);
  auto *header = m_taskTable->horizontalHeader();
  header->setStretchLastSection(false);
  header->setSectionResizeMode(QHeaderView::Interactive);
  header->setSectionResizeMode(6, QHeaderView::Stretch);
  m_taskTable->verticalHeader()->setDefaultSectionSize(58);
  m_taskTable->setWordWrap(false);
  m_taskTable->setTextElideMode(Qt::ElideRight);
  m_taskTable->setColumnWidth(0, 120);
  m_taskTable->setColumnWidth(1, 110);
  m_taskTable->setColumnWidth(2, 190);
  m_taskTable->setColumnWidth(3, 40);
  m_taskTable->setColumnWidth(4, 105);
  m_taskTable->setColumnWidth(5, 105);
  m_taskTable->setColumnWidth(7, 60);
  m_taskTable->setColumnWidth(8, 170);
  m_tasksCard->addWidget(m_taskTable);

  m_tasksState = mutedLabel(QStringLiteral("加载中…"), m_tasksCard);
  m_tasksState->setWordWrap(true);
  m_tasksState->setAlignment(Qt::AlignCenter);
  m_tasksCard->addWidget(m_tasksState);

  m_tftpPanel = new QWidget(m_tasksCard);
  m_tftpPanel->setObjectName(QStringLiteral("tftpPanel"));
  m_tftpPanel->setStyleSheet(
      QStringLiteral("QWidget#tftpPanel{background:#16213e;"
                     "border:1px solid #2a2a4a;border-radius:4px;}"));
  auto *tftpPanelLayout = new QVBoxLayout(m_tftpPanel);
  tftpPanelLayout->setContentsMargins(10, 8, 10, 8);
  tftpPanelLayout->setSpacing(6);
  m_tftpHead = new QLabel(QStringLiteral("TFTP 升级进度（按工单）"), m_tftpPanel);
  m_tftpHead->setStyleSheet(
      QStringLiteral("font-size:13px;font-weight:bold;color:#e0e0e0;"));
  tftpPanelLayout->addWidget(m_tftpHead);
  m_tftpOrdersLayout = new QVBoxLayout();
  m_tftpOrdersLayout->setContentsMargins(0, 0, 0, 0);
  m_tftpOrdersLayout->setSpacing(4);
  tftpPanelLayout->addLayout(m_tftpOrdersLayout);
  m_tftpPanel->hide();
  m_tasksCard->addWidget(m_tftpPanel);
  m_taskTable->hide();

  connect(m_taskTable, &QTableWidget::cellDoubleClicked, this,
          [this](int row, int) {
            QTableWidgetItem *item = m_taskTable->item(row, 0);
            if (item) openTaskDetail(item->data(Qt::UserRole).toString());
          });
  return m_tasksCard;
}

QWidget *ProductionPage::buildStatusCard() {
  m_statusCard = new Card(QStringLiteral("流程状态"), this);

  auto *head = new QWidget(m_statusCard);
  auto *headLayout = new QHBoxLayout(head);
  headLayout->setContentsMargins(0, 0, 0, 0);
  headLayout->setSpacing(8);
  m_statusContext =
      new QLabel(QStringLiteral("尚未开始流程或选择任务"), head);
  m_statusContext->setTextFormat(Qt::PlainText);
  m_statusTag = new StatusTag(StatusTag::Info, QStringLiteral("未开始"),
                              head);
  m_closeDetailButton =
      new QPushButton(QStringLiteral("关闭详情"), head);
  m_closeDetailButton->setObjectName(QStringLiteral("linkButton"));
  m_closeDetailButton->hide();
  headLayout->addWidget(m_statusContext, 1);
  headLayout->addWidget(m_statusTag);
  headLayout->addWidget(m_closeDetailButton);
  connect(m_closeDetailButton, &QPushButton::clicked, this,
          &ProductionPage::closeTaskDetail);
  m_statusCard->addWidget(head);

  m_taskSummary = new QLabel(m_statusCard);
  m_taskSummary->setTextFormat(Qt::RichText);
  m_taskSummary->setWordWrap(true);
  m_taskSummary->hide();
  m_statusCard->addWidget(m_taskSummary);

  auto *stepsHost = new QWidget(m_statusCard);
  auto *steps = new QHBoxLayout(stepsHost);
  steps->setContentsMargins(0, 0, 0, 0);
  steps->setSpacing(8);
  for (int i = 0; i < kStepCount; ++i) {
    auto *box = new QFrame(stepsHost);
    box->setMinimumHeight(58);
    box->setSizePolicy(QSizePolicy::Expanding, QSizePolicy::Fixed);
    auto *boxLayout = new QVBoxLayout(box);
    boxLayout->setContentsMargins(8, 6, 8, 6);
    boxLayout->setSpacing(2);
    m_stepTitle[i] = new QLabel(QString::fromUtf8(kStepTitles[i]), box);
    m_stepTitle[i]->setAlignment(Qt::AlignCenter);
    QFont titleFont = m_stepTitle[i]->font();
    titleFont.setBold(true);
    m_stepTitle[i]->setFont(titleFont);
    m_stepDesc[i] = new QLabel(box);
    m_stepDesc[i]->setAlignment(Qt::AlignCenter);
    boxLayout->addWidget(m_stepTitle[i]);
    boxLayout->addWidget(m_stepDesc[i]);
    m_stepBox[i] = box;
    steps->addWidget(box, 1);
  }
  m_statusCard->addWidget(stepsHost);

  m_progressLine = new QLabel(m_statusCard);
  m_progressLine->setTextFormat(Qt::RichText);
  m_progressLine->setWordWrap(true);
  m_statusCard->addWidget(m_progressLine);

  m_errorLabel = new QLabel(m_statusCard);
  m_errorLabel->setTextFormat(Qt::RichText);
  m_errorLabel->setWordWrap(true);
  m_errorLabel->hide();
  m_statusCard->addWidget(m_errorLabel);

  m_md5Label = new QLabel(m_statusCard);
  m_md5Label->setTextFormat(Qt::RichText);
  m_md5Label->setWordWrap(true);
  m_md5Label->hide();
  m_statusCard->addWidget(m_md5Label);

  return m_statusCard;
}

QWidget *ProductionPage::buildTestCard() {
  m_testCard = new Card(QStringLiteral("接口测试进度"), this);

  auto *head = new QWidget(m_testCard);
  auto *headLayout = new QHBoxLayout(head);
  headLayout->setContentsMargins(0, 0, 0, 0);
  headLayout->setSpacing(8);
  m_testStepLabel = new QLabel(head);
  m_testStepLabel->setTextFormat(Qt::RichText);
  m_testTag = new StatusTag(StatusTag::Info, QStringLiteral("-"), head);
  headLayout->addWidget(m_testStepLabel, 1);
  headLayout->addWidget(m_testTag);
  m_testCard->addWidget(head);

  m_testBar = new QProgressBar(m_testCard);
  m_testBar->setRange(0, 100);
  m_testBar->setValue(0);
  m_testBar->setTextVisible(true);
  m_testCard->addWidget(m_testBar);

  m_testIdLabel = mutedLabel(QString(), m_testCard);
  m_testCard->addWidget(m_testIdLabel);

  m_testCard->hide();
  return m_testCard;
}

QWidget *ProductionPage::buildLogCard() {
  m_logCard = new Card(QStringLiteral("实时日志"), this);
  m_logView = new QPlainTextEdit(m_logCard);
  m_logView->setObjectName(QStringLiteral("logView"));
  m_logView->setReadOnly(true);
  m_logView->setMaximumBlockCount(5000);
  m_logView->setMinimumHeight(190);
  m_logCard->addWidget(m_logView);
  return m_logCard;
}

// ---------------------------------------------------------------------------
// 生命周期
// ---------------------------------------------------------------------------

void ProductionPage::toggleManualInterface() {
  // 真正合并到一个页面：手动接口测试不再弹窗，而是同页下方可折叠的一整块区域。
  // 首次展开时才创建 InterfacePage（避免启动就发请求）。
  if (!m_manualSection) {
    m_manualSection = new QWidget(this);
    auto *lay = new QVBoxLayout(m_manualSection);
    lay->setContentsMargins(0, 0, 0, 0);
    lay->setSpacing(6);

    auto *head = new QWidget(m_manualSection);
    auto *headLay = new QHBoxLayout(head);
    headLay->setContentsMargins(0, 0, 0, 0);
    auto *title = new QLabel(QStringLiteral("手动接口测试（不刷机）"), head);
    QFont tf = title->font();
    tf.setBold(true);
    title->setFont(tf);
    headLay->addWidget(title);
    headLay->addStretch(1);
    auto *hint = new QLabel(
        QStringLiteral("已刷机单板复测用；产测循环请用上方「工位循环任务」"), head);
    hint->setStyleSheet(QStringLiteral("color:%1;").arg(
        QString::fromLatin1(Theme::Info)));
    headLay->addWidget(hint);
    lay->addWidget(head);

    if (!m_interfacePage) {
      m_interfacePage = new InterfacePage(api(), this);
    }
    auto *scroll = new QScrollArea(m_manualSection);
    scroll->setWidgetResizable(true);
    scroll->setFrameShape(QFrame::NoFrame);
    scroll->setMinimumHeight(420);
    scroll->setWidget(m_interfacePage);
    lay->addWidget(scroll, 1);
    m_manualScroll = scroll;
    // 与产测循环同页显示（上下分栏），默认收起，点页头按钮展开/收起。
    if (m_productionLayout) m_productionLayout->addWidget(m_manualSection, 1);
    m_manualSection->hide();
  }
  const bool show = !m_manualSection->isVisible();
  m_manualSection->setVisible(show);
  if (m_manualButton) {
    m_manualButton->setText(show ? QStringLiteral("收起手动接口测试")
                                 : QStringLiteral("展开手动接口测试"));
  }
  if (show) {
    m_interfacePage->onProductLineChanged(m_line);
    m_interfacePage->activate();
  } else if (m_interfacePage) {
    m_interfacePage->deactivate();
  }
}

void ProductionPage::setParams(const QJsonObject &params) {
  // /interface-test（SM13）旧路由会带 tab=interface：展开同页的手动接口测试区域，
  // 保持旧书签/IDH 跳转可用。
  if (jstr(params, "tab") == QStringLiteral("interface")) {
    QTimer::singleShot(0, this, [this]() {
      if (m_manualSection && m_manualSection->isVisible()) return;
      toggleManualInterface();
    });
  }
}

void ProductionPage::activate() {
  m_active = true;
  const ProductLine line = loadProductLine();
  if (line != m_line) applyLineDefaults(line, true);
  else updateLineUi();

  refresh();
  loadTasks();
  if (!m_detailTaskId.isEmpty()) pollTaskDetail();
  pollFlow();
  pollInteractions();
  pollTftp();

  m_taskTimer->start();
  m_detailTimer->start();
  m_flowTimer->start();
  m_interactionTimer->start();
  m_tftpTimer->start();
  if (m_manualSection && m_manualSection->isVisible() && m_interfacePage) {
    m_interfacePage->onProductLineChanged(m_line);
    m_interfacePage->activate();
  }
}

void ProductionPage::deactivate() {
  m_active = false;
  m_taskTimer->stop();
  m_detailTimer->stop();
  m_flowTimer->stop();
  m_interactionTimer->stop();
  m_tftpTimer->stop();
  if (m_manualSection && m_manualSection->isVisible() && m_interfacePage) {
    m_interfacePage->deactivate();
  }
}

void ProductionPage::onProductLineChanged(ProductLine line) {
  if (m_interfacePage) m_interfacePage->onProductLineChanged(line);
  if (line == m_line) {
    updateLineUi();
    return;
  }
  applyLineDefaults(line, true);
  if (m_active) {
    loadProfiles();
    loadPools();
  }
}

// ---------------------------------------------------------------------------
// 初始化数据
// ---------------------------------------------------------------------------

void ProductionPage::refresh() {
  loadConfig();
  loadRules();
  loadPools();
  loadProfiles();
  loadFirmware();
}

void ProductionPage::loadConfig() {
  api()->get(QStringLiteral("production/config"),
             [this](const QJsonDocument &doc, bool ok, const QString &error) {
               if (!ok) {
                 m_serialTip->setText(QStringLiteral("串口：配置加载失败（%1）")
                                          .arg(error));
                 return;
               }
               m_cfg = doc.object();
               const QJsonObject serial =
                   m_cfg.value(QStringLiteral("serial")).toObject();
               const QJsonObject ports =
                   m_cfg.value(QStringLiteral("_serial_ports")).toObject();
               QStringList available;
               for (const QJsonValue &value :
                    ports.value(QStringLiteral("available")).toArray()) {
                 available << value.toString();
               }
               m_serialTip->setText(
                   QStringLiteral("串口：SOC %1 / MCU %2（当前在线：%3）")
                       .arg(jstr(serial, "soc", QStringLiteral("-")),
                            jstr(serial, "mcu", QStringLiteral("-")),
                            available.isEmpty()
                                ? QStringLiteral("无")
                                : available.join(QStringLiteral(", "))));
               updateFlashHint();
             });
}

void ProductionPage::loadRules() {
  api()->get(QStringLiteral("oem/rules"),
             [this](const QJsonDocument &doc, bool ok, const QString &) {
               if (!ok) return;
               m_rules = doc.object();
               populateRestoreDts(m_line, false);
               applyRulesProductDefaults(m_line, false);
             });
}

void ProductionPage::loadProfiles() {
  const ProductLine requestedLine = m_line;
  api()->get(QStringLiteral("config/profiles"),
             [this, requestedLine](const QJsonDocument &doc, bool ok,
                                   const QString &) {
               if (requestedLine != m_line) return;
               QStringList all;
               if (ok) {
                 for (const QJsonValue &value :
                      doc.object()
                          .value(QStringLiteral("profiles"))
                          .toArray()) {
                   const QString name = jstr(value.toObject(), "name");
                   if (!name.isEmpty()) all << name;
                 }
               }
               const QString key = productLineKey(m_line);
               QStringList filtered;
               for (const QString &name : all) {
                 if (name.contains(key, Qt::CaseInsensitive)) filtered << name;
               }
               if (filtered.isEmpty()) filtered = defaultProfiles(m_line);
               m_profiles = filtered;

               const QString current = m_profileCombo->currentText().trimmed();
               m_profileCombo->blockSignals(true);
               m_profileCombo->clear();
               m_profileCombo->addItems(m_profiles);
               if (!current.isEmpty() && m_profiles.contains(current)) {
                 m_profileCombo->setCurrentText(current);
               } else if (!m_profiles.isEmpty()) {
                 m_profileCombo->setCurrentText(m_profiles.first());
               } else if (!current.isEmpty()) {
                 m_profileCombo->setCurrentText(current);
               }
               m_profileCombo->blockSignals(false);
             });
}

void ProductionPage::loadFirmware() {
  api()->get(QStringLiteral("production/firmware"),
             [this](const QJsonDocument &doc, bool ok, const QString &error) {
               const QString current = m_firmwareCombo->currentData().toString();
               m_firmwareCombo->blockSignals(true);
               m_firmwareCombo->clear();
               if (!ok) {
                 m_firmwareCombo->addItem(QStringLiteral("固件加载失败"), QString());
                 m_firmwareCombo->blockSignals(false);
                 m_flashTip->setText(
                     QStringLiteral("固件列表加载失败：%1").arg(error));
                 return;
               }
               m_firmwareItems =
                   doc.object().value(QStringLiteral("items")).toArray();
               int defaultIndex = -1;
               for (int i = 0; i < m_firmwareItems.size(); ++i) {
                 const QJsonObject item = m_firmwareItems.at(i).toObject();
                 const QString name = jstr(item, "name");
                 const qint64 size = static_cast<qint64>(
                     item.value(QStringLiteral("size")).toDouble());
                 QString text = name;
                 if (size > 0) {
                   text += QStringLiteral("  (%1MB").arg(size / 1048576);
                   if (item.value(QStringLiteral("verified")).isBool()) {
                     text += jbool(item, "verified")
                                 ? QStringLiteral(", md5 ✓)")
                                 : QStringLiteral(", md5 ✗)");
                   } else {
                     text += QStringLiteral(", 无清单)");
                   }
                 }
                 m_firmwareCombo->addItem(text, name);
                 if (jbool(item, "default")) defaultIndex = i;
               }
               if (m_firmwareItems.isEmpty()) {
                 m_firmwareCombo->addItem(QStringLiteral("暂无固件"), QString());
               }
               int index = -1;
               if (!current.isEmpty()) index = m_firmwareCombo->findData(current);
               if (index < 0) {
                 index = defaultIndex >= 0
                             ? defaultIndex
                             : (m_firmwareItems.isEmpty() ? 0 : 0);
               }
               if (index >= 0) m_firmwareCombo->setCurrentIndex(index);
               m_firmwareCombo->blockSignals(false);
               updateFlashHint();
             });
}

void ProductionPage::loadPools() {
  if (!m_poolsLoaded) {
    m_snDetail->setText(QStringLiteral("加载中…"));
    m_macDetail->setText(QStringLiteral("加载中…"));
  }

  const QString line = lineKey();
  const ProductLine requestedLine = m_line;
  api()->get(QStringLiteral("oem/pool/sn?line=%1&status=unused&page_size=200")
                 .arg(line),
             [this, requestedLine](const QJsonDocument &doc, bool ok,
                                   const QString &error) {
               if (requestedLine != m_line) return;
               m_poolSn = QJsonArray();
               if (ok) {
                 m_poolSn =
                     doc.object().value(QStringLiteral("items")).toArray();
               }
               const int previous = m_snCombo->currentData().toInt();
               m_snCombo->blockSignals(true);
               m_snCombo->clear();
               m_snCombo->addItem(QStringLiteral("（未选择）"), 0);
               for (const QJsonValue &value : m_poolSn) {
                 const QJsonObject item = value.toObject();
                 const int id = jint(item, "id");
                 QString text = jstr(item, "sn0");
                 const QString sn1 = jstr(item, "sn1");
                 if (!sn1.isEmpty()) {
                   text += QStringLiteral(" / ") + sn1;
                 }
                 m_snCombo->addItem(text, id);
               }
               int index = previous > 0 ? m_snCombo->findData(previous) : 0;
               m_snCombo->setCurrentIndex(index < 0 ? 0 : index);
               m_snCombo->blockSignals(false);
               if (!ok) {
                 m_snDetail->setText(
                     QStringLiteral("SN 号池加载失败：%1").arg(error));
               } else if (m_poolSn.isEmpty()) {
                 m_snDetail->setText(
                     QStringLiteral("号池没有未使用的 SN：请先到「OEM 数据」导入"));
               }
               m_poolsLoaded = true;
               updateSelectionLabels();
             });

  api()->get(QStringLiteral("oem/pool/mac?line=%1&status=unused&page_size=200")
                 .arg(line),
             [this, requestedLine](const QJsonDocument &doc, bool ok,
                                   const QString &error) {
               if (requestedLine != m_line) return;
               m_poolMac = QJsonArray();
               if (ok) {
                 m_poolMac =
                     doc.object().value(QStringLiteral("items")).toArray();
               }
               const int previous = m_macCombo->currentData().toInt();
               m_macCombo->blockSignals(true);
               m_macCombo->clear();
               m_macCombo->addItem(QStringLiteral("（未选择）"), 0);
               for (const QJsonValue &value : m_poolMac) {
                 const QJsonObject item = value.toObject();
                 const int id = jint(item, "id");
                 QString text = jstr(item, "mac0");
                 const QString mac1 = jstr(item, "mac1");
                 if (!mac1.isEmpty()) {
                   text += QStringLiteral(" / ") + mac1;
                 }
                 m_macCombo->addItem(text, id);
               }
               int index = previous > 0 ? m_macCombo->findData(previous) : 0;
               m_macCombo->setCurrentIndex(index < 0 ? 0 : index);
               m_macCombo->blockSignals(false);
               if (!ok) {
                 m_macDetail->setText(
                     QStringLiteral("MAC 号池加载失败：%1").arg(error));
               } else if (m_poolMac.isEmpty()) {
                 m_macDetail->setText(
                     QStringLiteral("号池没有未使用的 MAC：请先到「OEM 数据」导入"));
               }
               updateSelectionLabels();
             });
}

void ProductionPage::applyLineDefaults(ProductLine line, bool clearSelection) {
  m_line = line;
  const LineDefaults defaults = lineDefaults(line);

  m_lineLabel->setText(oemLineKey(line));
  m_testTypeEdit->setText(interfaceTestType(line));
  m_productTypeEdit->setText(defaults.productType);
  m_moduleTypeEdit->setText(defaults.moduleType);
  m_dtsTypeEdit->setText(defaults.dtsType);

  m_deviceIpEdit->setText(defaults.deviceIp);
  m_ubootIpEdit->setText(defaults.ubootIp);

  if (clearSelection) {
    m_pickedSn = QJsonObject();
    m_pickedMac = QJsonObject();
    m_snCombo->setCurrentIndex(0);
    m_macCombo->setCurrentIndex(0);
  }

  m_profiles = defaultProfiles(line);
  m_profileCombo->clear();
  m_profileCombo->addItems(m_profiles);
  if (!m_profiles.isEmpty()) m_profileCombo->setCurrentText(m_profiles.first());

  populateRestoreDts(line, true);
  applyRulesProductDefaults(line, true);
  updateSelectionLabels();
  updateFirmwareHint();
}

void ProductionPage::applyRulesProductDefaults(ProductLine line, bool force) {
  const QString key = oemLineKey(line);
  const QJsonArray productTypes =
      m_rules.value(QStringLiteral("product_types")).toArray();
  for (const QJsonValue &value : productTypes) {
    const QJsonObject item = value.toObject();
    if (jstr(item, "line") != key) continue;
    if (force || m_productTypeEdit->text().trimmed().isEmpty()) {
      m_productTypeEdit->setText(jstr(item, "code"));
    }
    if (force || m_moduleTypeEdit->text().trimmed().isEmpty()) {
      m_moduleTypeEdit->setText(jstr(item, "module_type"));
    }
    return;
  }
}

void ProductionPage::populateRestoreDts(ProductLine line, bool force) {
  const QString current = m_restoreDtsCombo->currentText().trimmed();
  QStringList groups;
  if (line == ProductLine::SM13) {
    groups << QStringLiteral("sm13v1") << QStringLiteral("sm13v2");
  } else if (line == ProductLine::X2) {
    groups << QStringLiteral("se13v1");
  } else {
    groups << QStringLiteral("wevb");
  }

  const QJsonObject dtsGroups =
      m_rules.value(QStringLiteral("dts_groups")).toObject();
  QStringList options;
  for (const QString &group : groups) {
    for (const QJsonValue &value :
         dtsGroups.value(group).toArray()) {
      const QString dts = value.toString();
      if (!dts.isEmpty() && !options.contains(dts)) options << dts;
    }
  }
  if (options.isEmpty()) {
    const QString fallback = lineDefaults(line).restoreDts;
    if (!fallback.isEmpty()) options << fallback;
  }
  m_restoreDts = options;

  m_restoreDtsCombo->blockSignals(true);
  m_restoreDtsCombo->clear();
  m_restoreDtsCombo->addItems(m_restoreDts);
  if (!force && !current.isEmpty()) {
    m_restoreDtsCombo->setCurrentText(current);
  } else {
    QString preferred = m_restoreDts.isEmpty() ? QString()
                                               : m_restoreDts.first();
    const QString lineName = productLineKey(line);
    const QJsonObject byLine =
        m_rules.value(QStringLiteral("default_dts_by_line")).toObject();
    const QString fromRules = byLine.value(lineName).toString();
    if (!fromRules.isEmpty()) preferred = fromRules;
    if (preferred.isEmpty()) {
      const QJsonObject restore =
          m_rules.value(QStringLiteral("production_restore_dts")).toObject();
      preferred = restore.value(lineName).toString();
    }
    if (preferred.isEmpty()) preferred = lineDefaults(line).restoreDts;
    m_restoreDtsCombo->setCurrentText(preferred);
  }
  m_restoreDtsCombo->blockSignals(false);
}

void ProductionPage::updateLineUi() {
  m_lineLabel->setText(productLineKey(m_line));
  if (m_testTypeEdit->text().trimmed().isEmpty()) {
    m_testTypeEdit->setText(interfaceTestType(m_line));
  }
}

void ProductionPage::updateSelectionLabels() {
  const QJsonObject sn = selectedSn();
  if (sn.isEmpty()) {
    if (!m_poolSn.isEmpty()) {
      m_snDetail->setText(QStringLiteral("从号池选择 SN（显示 SN0 / SN1）"));
    } else if (m_poolsLoaded) {
      // 上面已经写入了「号池没有未使用的 SN」提示，保留。
      if (m_snDetail->text().isEmpty()) {
        m_snDetail->setText(
            QStringLiteral("号池没有未使用的 SN：请先到「OEM 数据」导入"));
      }
    }
  } else {
    m_snDetail->setText(QStringLiteral("SN0：%1    SN1：%2")
                            .arg(jstr(sn, "sn0", QStringLiteral("-")),
                                 jstr(sn, "sn1", QStringLiteral("-"))));
  }

  const QJsonObject mac = selectedMac();
  if (mac.isEmpty()) {
    if (!m_poolMac.isEmpty()) {
      m_macDetail->setText(QStringLiteral("从号池选择 MAC（显示 MAC0 / MAC1）"));
    } else if (m_poolsLoaded) {
      if (m_macDetail->text().isEmpty()) {
        m_macDetail->setText(
            QStringLiteral("号池没有未使用的 MAC：请先到「OEM 数据」导入"));
      }
    }
  } else {
    m_macDetail->setText(QStringLiteral("MAC0：%1    MAC1：%2")
                             .arg(jstr(mac, "mac0", QStringLiteral("-")),
                                  jstr(mac, "mac1", QStringLiteral("-"))));
  }
}

void ProductionPage::updateFirmwareHint() {
  if (!m_flashTip) return;
  if (m_firmwareItems.isEmpty()) {
    m_flashTip->clear();
    return;
  }
  const QString name = m_firmwareCombo->currentData().toString();
  if (name.isEmpty()) {
    m_flashTip->clear();
    return;
  }
  for (const QJsonValue &value : m_firmwareItems) {
    if (jstr(value.toObject(), "name") == name) {
      const qint64 size = static_cast<qint64>(
          value.toObject().value(QStringLiteral("size")).toDouble());
      const qint64 mb = size / 1048576;
      const double rate =
          m_cfg.value(QStringLiteral("tftp"))
              .toObject()
              .value(QStringLiteral("rate_mibps"))
              .toDouble(3.7);
      if (mb > 0) {
        const double seconds = static_cast<double>(mb) / qMax(0.1, rate);
        const int minutes =
            qMax(1, static_cast<int>(seconds / 60.0) + 2);
        m_flashTip->setText(
            QStringLiteral("固件 %1MB，按实测 %2 MiB/s 预计刷机约 %3 分钟（含重启）")
                .arg(mb)
                .arg(rate, 0, 'f', 1)
                .arg(minutes));
      } else {
        m_flashTip->clear();
      }
      return;
    }
  }
  m_flashTip->clear();
}

void ProductionPage::updateFlashHint() { updateFirmwareHint(); }

QJsonObject ProductionPage::selectedSn() const {
  const int id = m_snCombo->currentData().toInt();
  if (id <= 0) return QJsonObject();
  if (!m_pickedSn.isEmpty() && jint(m_pickedSn, "id") == id) return m_pickedSn;
  return findPoolItem(m_poolSn, id);
}

QJsonObject ProductionPage::selectedMac() const {
  const int id = m_macCombo->currentData().toInt();
  if (id <= 0) return QJsonObject();
  if (!m_pickedMac.isEmpty() && jint(m_pickedMac, "id") == id) return m_pickedMac;
  return findPoolItem(m_poolMac, id);
}

QJsonObject ProductionPage::findPoolItem(const QJsonArray &items,
                                         int id) const {
  for (const QJsonValue &value : items) {
    const QJsonObject item = value.toObject();
    if (jint(item, "id") == id) return item;
  }
  return QJsonObject();
}

QString ProductionPage::lineKey() const { return oemLineKey(m_line); }

QString ProductionPage::currentProfile() const {
  return m_profileCombo->currentText().trimmed();
}

QJsonObject ProductionPage::buildFlowBody() const {
  QJsonObject body;
  const QString dts = m_dtsTypeEdit->text().trimmed();
  const ProductLine dtsLine = lineFromDts(dts);
  const ProductLine effectiveLine =
      dtsLine == ProductLine::Athena2 ? m_line : dtsLine;
  body.insert(QStringLiteral("line"), oemLineKey(effectiveLine));
  body.insert(QStringLiteral("test_type"), m_testTypeEdit->text().trimmed());
  body.insert(QStringLiteral("product_type"),
              m_productTypeEdit->text().trimmed());
  body.insert(QStringLiteral("module_type"),
              m_moduleTypeEdit->text().trimmed());
  body.insert(QStringLiteral("dts_type"), m_dtsTypeEdit->text().trimmed());
  body.insert(QStringLiteral("restore_dts"),
              m_restoreDtsCombo->currentText().trimmed());
  body.insert(QStringLiteral("product"), productForLine(effectiveLine));
  body.insert(QStringLiteral("chip"), chipForLine(effectiveLine));
  body.insert(QStringLiteral("hw_version"), QStringLiteral("V1.0"));
  body.insert(QStringLiteral("uboot_ip"), m_ubootIpEdit->text().trimmed());
  body.insert(QStringLiteral("device_ip"), m_deviceIpEdit->text().trimmed());
  body.insert(QStringLiteral("firmware"),
              m_firmwareCombo->currentData().toString());
  body.insert(QStringLiteral("profile"), currentProfile());
  body.insert(QStringLiteral("station_no"), m_stationNoEdit->text().trimmed());
  body.insert(QStringLiteral("tftp_root"), m_tftpRootEdit->text().trimmed());
  body.insert(QStringLiteral("server_ip"), QString());
  const QJsonObject sn = selectedSn();
  const QJsonObject mac = selectedMac();
  body.insert(QStringLiteral("sn_id"),
              sn.isEmpty() ? QJsonValue(QJsonValue::Null)
                           : QJsonValue(jint(sn, "id")));
  body.insert(QStringLiteral("mac_id"),
              mac.isEmpty() ? QJsonValue(QJsonValue::Null)
                            : QJsonValue(jint(mac, "id")));
  return body;
}

// ---------------------------------------------------------------------------
// 选号
// ---------------------------------------------------------------------------

void ProductionPage::openSnPicker() {
  OemPickerDialog dialog(api(), QStringLiteral("sn"), this);
  dialog.setLine(oemLineKey(m_line));
  if (dialog.exec() != QDialog::Accepted) return;
  const QJsonObject item = dialog.selected();
  if (item.isEmpty()) return;
  m_pickedSn = item;
  const int id = jint(item, "id");
  int index = m_snCombo->findData(id);
  if (index < 0) {
    m_snCombo->addItem(jstr(item, "sn0"), id);
    index = m_snCombo->count() - 1;
  }
  m_snCombo->setCurrentIndex(index);
  updateSelectionLabels();
  emit statusMessage(QStringLiteral("已选择 SN %1").arg(jstr(item, "sn0")),
                     false);
}

void ProductionPage::openMacPicker() {
  OemPickerDialog dialog(api(), QStringLiteral("mac"), this);
  dialog.setLine(oemLineKey(m_line));
  if (dialog.exec() != QDialog::Accepted) return;
  const QJsonObject item = dialog.selected();
  if (item.isEmpty()) return;
  m_pickedMac = item;
  const int id = jint(item, "id");
  int index = m_macCombo->findData(id);
  if (index < 0) {
    m_macCombo->addItem(jstr(item, "mac0"), id);
    index = m_macCombo->count() - 1;
  }
  m_macCombo->setCurrentIndex(index);
  updateSelectionLabels();
  emit statusMessage(QStringLiteral("已选择 MAC %1").arg(jstr(item, "mac0")),
                     false);
}

// ---------------------------------------------------------------------------
// 循环任务
// ---------------------------------------------------------------------------

void ProductionPage::pollTftp() {
  if (!m_active || !isVisible()) return;
  api()->get(QStringLiteral("production/tftp/status"),
             [this](const QJsonDocument &doc, bool ok, const QString &) {
               if (!m_active) return;
               const qint64 now = QDateTime::currentMSecsSinceEpoch();
               if (!ok) {
                 if (m_tftpPanel && now - m_tftpLastGood > 15000)
                   m_tftpPanel->hide();
                 return;
               }
               const QJsonArray orders =
                   doc.object().value(QStringLiteral("orders")).toArray();
               if (!orders.isEmpty()) {
                 m_tftpLastGood = now;
                 renderTftpOrders(orders);
               } else if (now - m_tftpLastGood > 15000) {
                 if (m_tftpPanel) m_tftpPanel->hide();
                 if (m_tftpOrdersLayout) {
                   while (QLayoutItem *item = m_tftpOrdersLayout->takeAt(0)) {
                     if (QWidget *widget = item->widget())
                       widget->deleteLater();
                     delete item;
                   }
                 }
                 m_tftpLastJson.clear();
               }
             });
}

void ProductionPage::renderTftpOrders(const QJsonArray &orders) {
  if (!m_tftpPanel || !m_tftpOrdersLayout) return;
  const QByteArray signature =
      QJsonDocument(orders).toJson(QJsonDocument::Compact);
  if (signature == m_tftpLastJson) {
    m_tftpPanel->show();
    return;
  }
  m_tftpLastJson = signature;

  while (QLayoutItem *item = m_tftpOrdersLayout->takeAt(0)) {
    if (QWidget *widget = item->widget()) widget->deleteLater();
    delete item;
  }
  for (const QJsonValue &value : orders) {
    const QJsonObject order = value.toObject();
    auto *row = new QWidget(m_tftpPanel);
    auto *layout = new QHBoxLayout(row);
    layout->setContentsMargins(0, 0, 0, 0);
    layout->setSpacing(10);

    const QString wo = jstr(order, "wo_no",
                            QStringLiteral("未关联工单"));
    auto *woLabel = new QLabel(wo, row);
    woLabel->setMinimumWidth(170);
    woLabel->setStyleSheet(QStringLiteral("font-weight:bold;"));
    layout->addWidget(woLabel);

    const QString stations = jstr(order, "station_names");
    auto *stationLabel = new QLabel(
        stations.isEmpty() ? QStringLiteral("-") : stations, row);
    stationLabel->setObjectName(QStringLiteral("muted"));
    stationLabel->setToolTip(stations);
    stationLabel->setSizePolicy(QSizePolicy::Expanding, QSizePolicy::Preferred);
    layout->addWidget(stationLabel, 1);

    auto *bar = new QProgressBar(row);
    bar->setRange(0, 100);
    bar->setValue(qBound(
        0, qRound(order.value(QStringLiteral("percent")).toDouble()), 100));
    bar->setFixedWidth(220);
    bar->setTextVisible(true);
    layout->addWidget(bar);

    auto *meta = new QLabel(
        QStringLiteral("%1/%2 个文件 · %3 MB · %4 MiB/s")
            .arg(jint(order, "files_done"))
            .arg(jint(order, "files_total"))
            .arg(QString::number(
                order.value(QStringLiteral("sent_mb")).toDouble(), 'f', 1))
            .arg(QString::number(
                order.value(QStringLiteral("speed_mibps")).toDouble(), 'f', 1)),
        row);
    meta->setObjectName(QStringLiteral("muted"));
    meta->setMinimumWidth(190);
    layout->addWidget(meta);
    m_tftpOrdersLayout->addWidget(row);
  }
  m_tftpHead->setText(
      QStringLiteral("TFTP 升级进度（按工单） · %1 个工单升级中")
          .arg(orders.size()));
  m_tftpPanel->show();
}

void ProductionPage::loadTasks() {
  if (!m_tasksLoaded) setTasksState(QStringLiteral("加载中…"), false);
  api()->get(QStringLiteral("production/loop/tasks"),
             [this](const QJsonDocument &doc, bool ok, const QString &error) {
               if (!ok) {
                 if (!m_tasksLoaded) {
                   setTasksState(QStringLiteral("任务加载失败：%1").arg(error),
                                 true);
                 }
                 return;
               }
               m_tasksLoaded = true;
               const QJsonArray items =
                   doc.object().value(QStringLiteral("items")).toArray();
               renderTasks(items);
             },
             this);
}

void ProductionPage::setTasksState(const QString &text, bool error) {
  m_tasksState->setText(text);
  m_tasksState->setStyleSheet(
      error ? QStringLiteral("color:%1;")
                  .arg(QString::fromLatin1(Theme::Danger))
            : QString());
  m_tasksState->setVisible(!text.isEmpty());
  if (!text.isEmpty()) m_taskTable->hide();
}

void ProductionPage::renderTasks(const QJsonArray &items) {
  const QByteArray signature =
      QJsonDocument(items).toJson(QJsonDocument::Compact);
  if (signature == m_lastTasksJson) {
    if (items.isEmpty()) setTasksState(QStringLiteral("暂无循环任务"), false);
    return;
  }
  m_lastTasksJson = signature;
  m_tasks = items;
  m_tasksCard->setTitle(
      QStringLiteral("工位循环任务（%1/10）").arg(items.size()));

  if (items.isEmpty()) {
    m_taskTable->setVisible(false);
    m_taskTable->setRowCount(0);
    m_taskRows.clear();
    m_taskRowIds.clear();
    setTasksState(QStringLiteral("暂无循环任务"), false);
    return;
  }
  m_taskTable->setVisible(true);
  m_tasksState->hide();

  QStringList ids;
  for (const QJsonValue &value : items) {
    const QString id = jstr(value.toObject(), "id");
    if (!id.isEmpty()) ids << id;
  }
  const bool sameOrder =
      m_taskTable->rowCount() == ids.size() &&
      m_taskRows.size() == ids.size() && m_taskRowIds == ids;
  if (!sameOrder) {
    rebuildTaskTable(items);
  } else {
    m_taskTable->setUpdatesEnabled(false);
    for (int row = 0; row < items.size(); ++row)
      updateTaskRow(row, items.at(row).toObject());
    m_taskTable->setUpdatesEnabled(true);
  }
}

void ProductionPage::rebuildTaskTable(const QJsonArray &items) {
  if (!m_taskTable) return;
  m_taskTable->setUpdatesEnabled(false);
  m_taskTable->setRowCount(0);
  m_taskRows.clear();
  m_taskRowIds.clear();
  const int count = items.size();
  m_taskTable->setRowCount(count);
  m_taskRows.resize(count);
  for (int row = 0; row < count; ++row) {
    const QJsonObject task = items.at(row).toObject();
    m_taskRows[row].taskId = jstr(task, "id");
    m_taskRowIds << m_taskRows[row].taskId;
    ensureTaskRowWidgets(row);
    updateTaskRow(row, task);
    m_taskTable->setRowHeight(row, 58);
  }
  m_taskTable->setUpdatesEnabled(true);
}

void ProductionPage::ensureTaskRowWidgets(int row) {
  if (!m_taskTable || row < 0 || row >= m_taskRows.size()) return;
  TaskRowUi &ui = m_taskRows[row];
  auto ensureItem = [&](int col) {
    QTableWidgetItem *it = m_taskTable->item(row, col);
    if (!it) {
      it = new QTableWidgetItem();
      it->setFlags(it->flags() & ~Qt::ItemIsEditable);
      m_taskTable->setItem(row, col, it);
    }
    return it;
  };
  for (int col : {0, 1, 3, 4, 5, 6, 7}) ensureItem(col);

  if (!ui.stationHost) {
    auto *host = new QWidget(m_taskTable);
    auto *layout = new QVBoxLayout(host);
    layout->setContentsMargins(4, 2, 4, 2);
    layout->setSpacing(0);
    auto *name = new QLabel(host);
    auto *ip = mutedLabel(QString(), host);
    layout->addWidget(name);
    layout->addWidget(ip);
    m_taskTable->setCellWidget(row, 0, host);
    ui.stationHost = host;
    ui.stationName = name;
    ui.stationIp = ip;
  }
  if (!ui.orderHost) {
    auto *host = new QWidget(m_taskTable);
    auto *layout = new QVBoxLayout(host);
    layout->setContentsMargins(4, 2, 4, 2);
    layout->setSpacing(0);
    auto *wo = new QLabel(host);
    wo->setTextFormat(Qt::PlainText);
    auto *idh = mutedLabel(QString(), host);
    layout->addWidget(wo);
    layout->addWidget(idh);
    m_taskTable->setCellWidget(row, 1, host);
    ui.orderHost = host;
    ui.woLabel = wo;
    ui.idhLabel = idh;
  }
  if (!ui.statusHost) {
    auto *host = new QWidget(m_taskTable);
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
    progress->setObjectName(QStringLiteral("taskProgressLabel"));
    progress->setStyleSheet(QStringLiteral("color:%1; font-size:12px;")
                                .arg(QString::fromLatin1(Theme::TextSecondary)));
    layout->addWidget(progress);
    m_taskTable->setCellWidget(row, 2, host);
    ui.statusHost = host;
    ui.statusTag = tag;
    ui.progressLabel = progress;
  }
  if (!ui.stepHost) {
    auto *host = new QWidget(m_taskTable);
    auto *layout = new QVBoxLayout(host);
    layout->setContentsMargins(4, 2, 4, 2);
    layout->setSpacing(2);
    auto *stepLabel = new QLabel(host);
    stepLabel->setTextFormat(Qt::PlainText);
    auto *bar = new QProgressBar(host);
    bar->setRange(0, 100);
    bar->setTextVisible(false);
    bar->setFixedHeight(7);
    bar->setStyleSheet(
        QStringLiteral("QProgressBar{background:#1a1a2e;border:1px solid "
                       "#2a2a4a;border-radius:3px;}"
                       "QProgressBar::chunk{background:#409eff;"
                       "border-radius:2px;}"));
    bar->hide();
    auto *num = mutedLabel(QString(), host);
    num->setStyleSheet(QStringLiteral("font-size:11px;"));
    num->hide();
    layout->addWidget(stepLabel);
    layout->addWidget(bar);
    layout->addWidget(num);
    m_taskTable->setCellWidget(row, 6, host);
    ui.stepHost = host;
    ui.stepLabel = stepLabel;
    ui.tftpBar = bar;
    ui.tftpNum = num;
  }
  if (!ui.opsHost) {
    auto *ops = new QWidget(m_taskTable);
    auto *opsLayout = new QGridLayout(ops);
    opsLayout->setContentsMargins(2, 1, 2, 1);
    opsLayout->setHorizontalSpacing(3);
    opsLayout->setVerticalSpacing(1);
    m_taskTable->setCellWidget(row, 8, ops);
    ui.opsHost = ops;
  }
}

void ProductionPage::rebuildTaskRowOps(int row, const QJsonObject &task) {
  if (!m_taskTable || row < 0 || row >= m_taskRows.size()) return;
  TaskRowUi &ui = m_taskRows[row];
  const QString id = jstr(task, "id");
  const QString status = jstr(task, "status");
  const bool oemBurned = task.value(QStringLiteral("oem_burned")).toBool();
  const bool showPause = status == QStringLiteral("running");
  const bool showResume =
      status == QStringLiteral("paused") ||
      status == QStringLiteral("pausing") ||
      status == QStringLiteral("failed");
  const bool showCancel = status != QStringLiteral("stopped");
  const bool showBad = status == QStringLiteral("failed") && oemBurned;
  const bool showDelete =
      status == QStringLiteral("stopped") ||
      status == QStringLiteral("failed");
  const QString opsKey =
      QStringLiteral("%1%2%3%4%5")
          .arg(showPause ? 1 : 0)
          .arg(showResume ? 1 : 0)
          .arg(showCancel ? 1 : 0)
          .arg(showBad ? 1 : 0)
          .arg(showDelete ? 1 : 0);

  auto *ops = new QWidget(m_taskTable);
  auto *opsLayout = new QGridLayout(ops);
  opsLayout->setContentsMargins(2, 1, 2, 1);
  opsLayout->setHorizontalSpacing(3);
  opsLayout->setVerticalSpacing(1);
  int opIndex = 0;
  auto placeOp = [&opsLayout, &opIndex](QWidget *button) {
    opsLayout->addWidget(button, opIndex / 3, opIndex % 3);
    ++opIndex;
  };
  auto *detail = new QPushButton(QStringLiteral("详情"), ops);
  detail->setObjectName(QStringLiteral("linkButton"));
  detail->setMinimumWidth(0);
  detail->setMaximumHeight(24);
  connect(detail, &QPushButton::clicked, this,
          [this, id]() { openTaskDetail(id); });
  placeOp(detail);
  if (showPause) {
    auto *pause = new QPushButton(QStringLiteral("暂停"), ops);
    pause->setObjectName(QStringLiteral("linkButton"));
    connect(pause, &QPushButton::clicked, this,
            [this, id, pause]() { pauseTask(id, pause); });
    placeOp(pause);
  }
  if (showResume) {
    auto *resume = new QPushButton(QStringLiteral("恢复"), ops);
    resume->setObjectName(QStringLiteral("linkButton"));
    connect(resume, &QPushButton::clicked, this,
            [this, id, resume]() { resumeTask(id, resume); });
    placeOp(resume);
  }
  if (showCancel) {
    auto *cancel = new QPushButton(QStringLiteral("取消"), ops);
    cancel->setObjectName(QStringLiteral("linkButton"));
    cancel->setStyleSheet(
        QStringLiteral("color:%1;").arg(QString::fromLatin1(Theme::Danger)));
    connect(cancel, &QPushButton::clicked, this,
            [this, id, cancel]() { cancelTask(id, cancel); });
    placeOp(cancel);
  }
  if (showBad) {
    auto *bad = new QPushButton(QStringLiteral("不良品"), ops);
    bad->setObjectName(QStringLiteral("linkButton"));
    bad->setStyleSheet(
        QStringLiteral("color:%1;").arg(QString::fromLatin1(Theme::Danger)));
    connect(bad, &QPushButton::clicked, this,
            [this, id]() { markDefective(id); });
    placeOp(bad);
  }
  if (showDelete) {
    auto *del = new QPushButton(QStringLiteral("删除"), ops);
    del->setObjectName(QStringLiteral("linkButton"));
    del->setStyleSheet(
        QStringLiteral("color:%1;").arg(QString::fromLatin1(Theme::Danger)));
    connect(del, &QPushButton::clicked, this,
            [this, id]() { deleteTask(id); });
    placeOp(del);
  }
  m_taskTable->setCellWidget(row, 8, ops);
  ui.opsHost = ops;
  ui.opsKey = opsKey;
}

void ProductionPage::updateTaskRow(int row, const QJsonObject &task) {
  if (!m_taskTable || row < 0 || row >= m_taskRows.size()) return;
  ensureTaskRowWidgets(row);
  TaskRowUi &ui = m_taskRows[row];
  const QString id = jstr(task, "id");
  const QString status = jstr(task, "status");
  const QString name = jstr(task, "name", jstr(task, "station_ip"));
  const QString ip = jstr(task, "station_ip");
  if (ui.stationName && ui.stationName->text() != name)
    ui.stationName->setText(name);
  if (ui.stationIp && ui.stationIp->text() != ip) ui.stationIp->setText(ip);

  const QString woNo = jstr(task, "wo_no");
  const QString idhTaskNo = jstr(task, "idh_task_no");
  if (ui.woLabel) {
    const QString text = woNo.isEmpty() ? QStringLiteral("-") : woNo;
    if (ui.woLabel->text() != text) ui.woLabel->setText(text);
  }
  if (ui.idhLabel) {
    if (ui.idhLabel->text() != idhTaskNo)
      ui.idhLabel->setText(idhTaskNo);
    ui.idhLabel->setVisible(!idhTaskNo.isEmpty());
  }

  const bool failed =
      status == QStringLiteral("failed") ||
      jstr(task, "last_result") == QStringLiteral("fail");
  const QString statusText =
      failed ? QStringLiteral("FAIL") : taskStatusText(status);
  if (ui.statusTag)
    ui.statusTag->setTextAndKind(
        statusText, failed ? StatusTag::Danger : taskStatusKind(status));
  const QString progress = stationProgressText(task);
  if (ui.progressLabel && ui.progressLabel->fullText() != progress)
    ui.progressLabel->setFullText(progress);

  auto setItemText = [&](int col, const QString &text, bool userData) {
    QTableWidgetItem *it = m_taskTable->item(row, col);
    if (!it) return;
    if (userData) {
      if (it->data(Qt::UserRole).toString() != id)
        it->setData(Qt::UserRole, id);
    } else if (it->text() != text) {
      it->setText(text);
    }
  };
  setItemText(0, QString(), true);
  setItemText(1, QString(), true);
  setItemText(3, QString::number(jint(task, "current_cycle")), false);
  setItemText(4, jstr(task, "current_sn", QStringLiteral("-")), false);
  setItemText(5, jstr(task, "current_mac", QStringLiteral("-")), false);
  setItemText(6, QString(), true);
  setItemText(7,
              QStringLiteral("%1 / %2")
                  .arg(jint(task, "total_pass"))
                  .arg(jint(task, "total_fail")),
              false);

  if (ui.stepLabel) {
    const QString text = stepText(jstr(task, "current_step"));
    if (ui.stepLabel->text() != text) ui.stepLabel->setText(text);
  }
  const int tftpTotal = jint(task, "tftp_total");
  if (ui.tftpBar && ui.tftpNum) {
    const bool show = tftpTotal > 0;
    if (ui.tftpBar->isVisible() != show) ui.tftpBar->setVisible(show);
    if (ui.tftpNum->isVisible() != show) ui.tftpNum->setVisible(show);
    if (show) {
      const int done = jint(task, "tftp_done");
      const int pct = qBound(0, qRound(done * 100.0 / tftpTotal), 100);
      if (ui.tftpBar->value() != pct) ui.tftpBar->setValue(pct);
      const QString num = QStringLiteral("%1 / %2 个文件").arg(done).arg(tftpTotal);
      if (ui.tftpNum->text() != num) ui.tftpNum->setText(num);
    }
  }

  const bool oemBurned = task.value(QStringLiteral("oem_burned")).toBool();
  const bool showPause = status == QStringLiteral("running");
  const bool showResume =
      status == QStringLiteral("paused") ||
      status == QStringLiteral("pausing") ||
      status == QStringLiteral("failed");
  const bool showCancel = status != QStringLiteral("stopped");
  const bool showBad = status == QStringLiteral("failed") && oemBurned;
  const bool showDelete =
      status == QStringLiteral("stopped") ||
      status == QStringLiteral("failed");
  const QString opsKey =
      QStringLiteral("%1%2%3%4%5")
          .arg(showPause ? 1 : 0)
          .arg(showResume ? 1 : 0)
          .arg(showCancel ? 1 : 0)
          .arg(showBad ? 1 : 0)
          .arg(showDelete ? 1 : 0);
  if (!ui.opsHost || ui.opsKey != opsKey) rebuildTaskRowOps(row, task);
}

void ProductionPage::applyTaskResponse(const QJsonObject &task) {
  const QString id = jstr(task, "id");
  if (id.isEmpty()) {
    loadTasks();
    return;
  }
  // 取消/删除后后端 hidden=1，列表不再返回该任务；立即从表格移除。
  const bool removed =
      task.value(QStringLiteral("hidden")).toInt() != 0 ||
      task.value(QStringLiteral("hidden")).toBool();
  QJsonArray next;
  bool found = false;
  for (const QJsonValue &value : m_tasks) {
    const QJsonObject t = value.toObject();
    if (jstr(t, "id") == id) {
      found = true;
      if (!removed) next.append(task);
    } else {
      next.append(t);
    }
  }
  if (!found && !removed) next.append(task);
  if (removed && m_detailTaskId == id) closeTaskDetail();
  // 强制走一次 renderTasks（即使 JSON 相同也更新行）。
  m_lastTasksJson.clear();
  renderTasks(next);
}

void ProductionPage::openTaskDetail(const QString &taskId) {
  if (taskId.isEmpty()) return;
  m_detailTaskId = taskId;
  m_taskDetail = QJsonObject();
  m_taskFlow = QJsonObject();
  m_detailTest = QJsonObject();
  for (const QJsonValue &value : m_tasks) {
    const QJsonObject task = value.toObject();
    if (jstr(task, "id") == taskId) {
      m_taskDetail = task;
      break;
    }
  }
  resetLog(QStringLiteral("task:") + taskId);
  renderTaskDetail();
  pollTaskDetail();
}

void ProductionPage::closeTaskDetail() {
  m_detailTaskId.clear();
  m_taskDetail = QJsonObject();
  m_taskFlow = QJsonObject();
  m_detailTest = QJsonObject();
  if (m_flow.isEmpty()) {
    resetLog(QStringLiteral("none"));
  } else {
    resetLog(QStringLiteral("flow:") + jstr(m_flow, "flow_id"));
  }
  renderStatusCard();
  renderTestProgress();
  renderFlow();
}

void ProductionPage::pollTaskDetail() {
  const QString id = m_detailTaskId;
  if (id.isEmpty()) return;
  api()->get(QStringLiteral("production/loop/tasks/") + id,
             [this, id](const QJsonDocument &doc, bool ok, const QString &error) {
               if (id != m_detailTaskId) return;
               if (!ok) {
                 m_statusContext->setText(
                     QStringLiteral("循环任务详情加载失败：%1").arg(error));
                 return;
               }
               m_taskDetail = doc.object();

               const QString flowId =
                   jstr(m_taskDetail, "current_flow_id");
               if (flowId.isEmpty()) {
                 m_taskFlow = QJsonObject();
                 const QString testId =
                     jstr(m_taskDetail, "current_test_id");
                 if (testId.isEmpty()) {
                   m_detailTest = QJsonObject();
                 } else {
                   fetchFlowTest(testId, true);
                 }
                 renderTaskDetail();
                 return;
               }

               api()->get(QStringLiteral("production/flow/") + flowId,
                          [this, id](const QJsonDocument &flowDoc, bool flowOk,
                                     const QString &) {
                            if (id != m_detailTaskId) return;
                            m_taskFlow =
                                flowOk ? flowDoc.object() : QJsonObject();
                            QString testId =
                                jstr(m_taskDetail, "current_test_id");
                            if (testId.isEmpty()) {
                              testId = jstr(m_taskFlow, "test_id");
                            }
                            if (testId.isEmpty()) {
                              m_detailTest = QJsonObject();
                            } else {
                              fetchFlowTest(testId, true);
                            }
                            renderTaskDetail();
                          },
                          this);
             },
             this);
}

void ProductionPage::renderTaskDetail() {
  if (m_detailTaskId.isEmpty()) {
    renderStatusCard();
    renderTestProgress();
    return;
  }
  renderStatusCard();
  renderTestProgress();

  QString context = QStringLiteral("task:") + m_detailTaskId;
  QJsonArray logs =
      m_taskDetail.value(QStringLiteral("logs")).toArray();
  if (logs.isEmpty() && !m_taskFlow.isEmpty()) {
    logs = m_taskFlow.value(QStringLiteral("logs")).toArray();
  }
  updateLogView(context, jsonStringList(logs));
}

void ProductionPage::pauseTask(const QString &taskId, QPushButton *button) {
  runAction(button, QStringLiteral("暂停中…"), QStringLiteral("已请求暂停"), this,
            [this, taskId](ActionDone done) {
              api()->post(
                  QStringLiteral("production/loop/tasks/") + taskId +
                      QStringLiteral("/pause"),
                  QJsonObject(),
                  [this, done](const QJsonDocument &doc, bool ok,
                               const QString &error) {
                    if (!ok) {
                      done(false, error.isEmpty() ? QStringLiteral("暂停失败")
                                                  : error);
                      return;
                    }
                    const QJsonObject data =
                        doc.object().value(QStringLiteral("data")).toObject();
                    if (!data.isEmpty() && !jstr(data, "id").isEmpty())
                      applyTaskResponse(data);
                    else
                      loadTasks();
                    emit statusMessage(
                        QStringLiteral("已请求暂停（当前设备完成后暂停）"), false);
                    if (!m_detailTaskId.isEmpty()) pollTaskDetail();
                    done(true, QString());
                  },
                  this);
            },
            QStringLiteral("暂停失败"));
}

void ProductionPage::resumeTask(const QString &taskId, QPushButton *button) {
  runAction(button, QStringLiteral("恢复中…"), QStringLiteral("任务已恢复"), this,
            [this, taskId](ActionDone done) {
              api()->post(
                  QStringLiteral("production/loop/tasks/") + taskId +
                      QStringLiteral("/resume"),
                  QJsonObject(),
                  [this, done](const QJsonDocument &doc, bool ok,
                               const QString &error) {
                    if (!ok) {
                      done(false, error.isEmpty() ? QStringLiteral("恢复失败")
                                                  : error);
                      return;
                    }
                    m_detailTest = QJsonObject();
                    const QJsonObject data =
                        doc.object().value(QStringLiteral("data")).toObject();
                    if (!data.isEmpty() && !jstr(data, "id").isEmpty())
                      applyTaskResponse(data);
                    else
                      loadTasks();
                    emit statusMessage(
                        QStringLiteral("任务已恢复，测试用例已重置"), false);
                    if (!m_detailTaskId.isEmpty()) pollTaskDetail();
                    done(true, QString());
                  },
                  this);
            },
            QStringLiteral("恢复失败"));
}

void ProductionPage::cancelTask(const QString &taskId, QPushButton *button) {
  if (QMessageBox::question(
          this, QStringLiteral("确认取消任务"),
          QStringLiteral("取消该工位任务？\n"
                         "任务会从列表移除，SN/MAC 按规则释放或保持占用。"),
          QMessageBox::Yes | QMessageBox::No, QMessageBox::No) !=
      QMessageBox::Yes)
    return;
  runAction(button, QStringLiteral("取消中…"), QStringLiteral("任务已取消"), this,
            [this, taskId](ActionDone done) {
              api()->post(
                  QStringLiteral("production/loop/tasks/") + taskId +
                      QStringLiteral("/cancel"),
                  QJsonObject(),
                  [this, taskId, done](const QJsonDocument &doc, bool ok,
                                       const QString &error) {
                    if (!ok) {
                      done(false, error.isEmpty() ? QStringLiteral("取消失败")
                                                  : error);
                      return;
                    }
                    const QJsonObject data =
                        doc.object().value(QStringLiteral("data")).toObject();
                    if (!data.isEmpty() && !jstr(data, "id").isEmpty()) {
                      applyTaskResponse(data);
                    } else {
                      if (m_detailTaskId == taskId) closeTaskDetail();
                      loadTasks();
                    }
                    emit statusMessage(
                        QStringLiteral("任务已取消并从列表移除"), false);
                    done(true, QString());
                  },
                  this);
            },
            QStringLiteral("取消失败"));
}

void ProductionPage::markDefective(const QString &taskId) {
  if (taskId.isEmpty()) return;
  const auto ret = QMessageBox::question(
      this, QStringLiteral("确认不良品"),
      QStringLiteral("将当前产品标记为不良品？\n"
                     "当前 SN/MAC 会标记为 defective 不再分配，"
                     "随后使用下一组 SN/MAC 创建新任务。"),
      QMessageBox::Yes | QMessageBox::No, QMessageBox::No);
  if (ret != QMessageBox::Yes) return;
  QJsonObject body;
  body.insert(QStringLiteral("action"), QStringLiteral("defective"));
  api()->post(QStringLiteral("production/loop/tasks/") + taskId +
                  QStringLiteral("/failure-action"),
              body,
              [this](const QJsonDocument &, bool ok, const QString &error) {
                if (!ok) {
                  emit statusMessage(
                      error.isEmpty() ? QStringLiteral("标记不良品失败") : error,
                      true);
                  return;
                }
                emit statusMessage(QStringLiteral("已标记不良品，已创建下一组号的任务"),
                                   false);
                loadTasks();
              },
              this);
}

void ProductionPage::deleteTask(const QString &taskId) {
  if (taskId.isEmpty()) return;
  const auto ret = QMessageBox::question(
      this, QStringLiteral("确认删除"),
      QStringLiteral("删除该工位任务？\n"
                     "任务配置和轮次记录会被清空；已经写入 OEM 的 SN/MAC "
                     "会保持占用，OEM 检查失败或未写 OEM 的会释放回号池。"),
      QMessageBox::Yes | QMessageBox::No, QMessageBox::No);
  if (ret != QMessageBox::Yes) return;
  api()->del(QStringLiteral("production/loop/tasks/") + taskId,
             [this, taskId](const QJsonDocument &, bool ok,
                            const QString &error) {
               if (!ok) {
                 emit statusMessage(
                     error.isEmpty() ? QStringLiteral("删除失败") : error, true);
                 return;
               }
               if (m_detailTaskId == taskId) closeTaskDetail();
               emit statusMessage(QStringLiteral("任务已删除，SN/MAC 已按规则处理"),
                                  false);
               loadTasks();
             },
             this);
}

void ProductionPage::openTaskCreate() {
  QJsonObject prefill;
  const QString deviceIp = m_deviceIpEdit->text().trimmed();
  prefill.insert(QStringLiteral("name"),
                 deviceIp.isEmpty()
                     ? QString()
                     : QStringLiteral("工位 ") + deviceIp);
  prefill.insert(QStringLiteral("device_ip"), deviceIp);
  prefill.insert(QStringLiteral("firmware"),
                 m_firmwareCombo->currentData().toString());
  prefill.insert(QStringLiteral("profile"), currentProfile());
  prefill.insert(QStringLiteral("dts_type"),
                 m_dtsTypeEdit->text().trimmed().isEmpty()
                     ? lineDefaults(m_line).dtsType
                     : m_dtsTypeEdit->text().trimmed());
  prefill.insert(QStringLiteral("restore_dts"),
                 m_line == ProductLine::X2
                     ? QString()
                     : m_restoreDtsCombo->currentText().trimmed());
  prefill.insert(QStringLiteral("station_no"),
                 m_stationNoEdit->text().trimmed());
  prefill.insert(QStringLiteral("tftp_root"),
                 m_tftpRootEdit->text().trimmed());
  prefill.insert(QStringLiteral("max_cycles"), 0);
  prefill.insert(QStringLiteral("max_consecutive_failures"), 3);

  QStringList firmwares;
  for (const QJsonValue &value : m_firmwareItems) {
    firmwares << jstr(value.toObject(), "name");
  }

  TaskCreateDialog dialog(prefill, firmwares, m_restoreDts, this);
  if (dialog.exec() != QDialog::Accepted) return;

  QJsonObject body;
  body.insert(QStringLiteral("name"), dialog.name());
  body.insert(QStringLiteral("device_ip"), dialog.deviceIp());
  body.insert(QStringLiteral("station_no"), dialog.stationNo());
  body.insert(QStringLiteral("tftp_root"), dialog.tftpRoot());
  body.insert(QStringLiteral("firmware"), dialog.firmware());
  body.insert(QStringLiteral("profile"), dialog.profile());
  body.insert(QStringLiteral("dts_type"), dialog.dtsType());
  body.insert(QStringLiteral("restore_dts"), dialog.restoreDts());
  body.insert(QStringLiteral("max_cycles"), dialog.maxCycles());
  body.insert(QStringLiteral("max_consecutive_failures"),
              dialog.maxConsecutiveFailures());
  body.insert(QStringLiteral("line"), lineKey());
  body.insert(QStringLiteral("test_type"), m_testTypeEdit->text().trimmed());
  body.insert(QStringLiteral("product_type"),
              m_productTypeEdit->text().trimmed());
  body.insert(QStringLiteral("module_type"),
              m_moduleTypeEdit->text().trimmed());
  body.insert(QStringLiteral("product"), productForLine(m_line));
  body.insert(QStringLiteral("chip"), chipForLine(m_line));
  body.insert(QStringLiteral("hw_version"), QStringLiteral("V1.0"));
  body.insert(QStringLiteral("wait_down_timeout"), 600);
  body.insert(QStringLiteral("server_ip"), QString());

  emit statusMessage(QStringLiteral("正在创建循环任务…"), false);
  api()->post(QStringLiteral("production/loop/tasks"), body,
              [this](const QJsonDocument &, bool ok, const QString &error) {
                if (!ok) {
                  emit statusMessage(
                      error.isEmpty() ? QStringLiteral("创建任务失败") : error,
                      true);
                  return;
                }
                emit statusMessage(QStringLiteral("循环任务已创建"), false);
                loadTasks();
              });
}

// ---------------------------------------------------------------------------
// 单次流程
// ---------------------------------------------------------------------------

void ProductionPage::startFlow() {
  if (m_deviceIpEdit->text().trimmed().isEmpty()) {
    emit statusMessage(QStringLiteral("请填写工位设备 IP"), true);
    return;
  }
  const ProductLine dtsLine = lineFromDts(m_dtsTypeEdit->text());
  const ProductLine effectiveLine =
      dtsLine == ProductLine::Athena2 ? m_line : dtsLine;
  const bool needsMac = effectiveLine != ProductLine::X2;
  const QJsonObject sn = selectedSn();
  const QJsonObject mac = selectedMac();
  if (sn.isEmpty() || (needsMac && mac.isEmpty())) {
    emit statusMessage(needsMac ? QStringLiteral("请选择 SN 与 MAC")
                                : QStringLiteral("请选择 Device SN"),
                       true);
    return;
  }

  QString version = m_firmwareCombo->currentText().trimmed();
  if (version.isEmpty()) version = m_firmwareCombo->currentData().toString();
  if (version.isEmpty()) version = QStringLiteral("-");
  const QString stationNo = m_stationNoEdit->text().trimmed();
  const QString deviceIp = m_deviceIpEdit->text().trimmed();
  const QString snText = jstr(sn, "sn0", QStringLiteral("-"));
  const QString macText = jstr(mac, "mac0", QStringLiteral("-"));
  const QString confirmText =
      QStringLiteral("确认开始生产流程？\n\n"
                     "工位/IP：%1 / %2\n"
                     "SN：%3\n"
                     "MAC：%4\n"
                     "版本：%5\n\n"
                     "流程会写 OEM/SN/MAC 并开始生产测试，选错不可逆。")
          .arg(stationNo.isEmpty() ? QStringLiteral("-") : stationNo, deviceIp,
               snText, macText, version);
  if (QMessageBox::question(this, QStringLiteral("确认开始生产流程"),
                            confirmText, QMessageBox::Yes | QMessageBox::No,
                            QMessageBox::No) != QMessageBox::Yes) {
    return;
  }

  emit statusMessage(QStringLiteral("正在启动生产流程…"), false);
  api()->post(QStringLiteral("production/flow"), buildFlowBody(),
              [this](const QJsonDocument &doc, bool ok, const QString &error) {
                if (!ok) {
                  emit statusMessage(
                      error.isEmpty() ? QStringLiteral("启动失败") : error,
                      true);
                  return;
                }
                const QJsonObject data =
                    doc.object().value(QStringLiteral("data")).toObject();
                if (data.isEmpty()) {
                  emit statusMessage(QStringLiteral("启动失败：响应缺少流程数据"),
                                     true);
                  return;
                }
                m_flow = data;
                m_flowTest = QJsonObject();
                m_lastFlowStatus.clear();
                m_detailTaskId.clear();
                m_taskDetail = QJsonObject();
                m_taskFlow = QJsonObject();
                m_detailTest = QJsonObject();
                resetLog(QStringLiteral("flow:") + jstr(m_flow, "flow_id"));
                emit statusMessage(QStringLiteral("流程已启动"), false);
                renderFlow();
                pollFlow();
              });
}

void ProductionPage::abortFlow() {
  const QString flowId = jstr(m_flow, "flow_id");
  if (flowId.isEmpty()) return;
  if (QMessageBox::question(
          this, QStringLiteral("确认中止流程"),
          QStringLiteral("中止当前生产流程？\n"
                         "流程会停在当前步骤，设备可能处于写号/测试中间状态。"),
          QMessageBox::Yes | QMessageBox::No, QMessageBox::No) !=
      QMessageBox::Yes)
    return;
  runAction(m_abortButton, QStringLiteral("中止中…"), QStringLiteral("已请求中止"),
            this, [this, flowId](ActionDone done) {
              api()->post(QStringLiteral("production/flow/") + flowId +
                              QStringLiteral("/abort"),
                          QJsonObject(),
                          [this, done](const QJsonDocument &, bool ok,
                                       const QString &error) {
                            if (!ok) {
                              done(false, error.isEmpty()
                                             ? QStringLiteral("中止失败")
                                             : error);
                              return;
                            }
                            emit statusMessage(QStringLiteral("已请求中止"),
                                               false);
                            done(true, QString());
                          });
            }, QStringLiteral("中止失败"));
}

void ProductionPage::pollFlow() {
  const QString flowId = jstr(m_flow, "flow_id");
  if (flowId.isEmpty()) return;
  if (jstr(m_flow, "status") != QStringLiteral("running")) return;

  api()->getWithStatus(
      QStringLiteral("production/flow/") + flowId,
      [this, flowId](const QJsonDocument &doc, bool ok, const QString &error,
                     int httpStatus) {
        if (flowId != jstr(m_flow, "flow_id")) return;
        if (!ok) {
          if (httpStatus == 404) {
            m_flow.insert(QStringLiteral("status"),
                          QStringLiteral("unknown"));
            emit statusMessage(
                QStringLiteral("流程已不存在（平台可能重启过），请重新开始"),
                true);
            renderFlow();
          }
          Q_UNUSED(error);
          return;
        }
        m_flow = doc.object();
        const QString status = jstr(m_flow, "status");
        if (status != m_lastFlowStatus) {
          m_lastFlowStatus = status;
          if (status == QStringLiteral("done") ||
              status == QStringLiteral("failed") ||
              status == QStringLiteral("aborted")) {
            showDoneDialog(status);
          }
        }
        const QString testId = jstr(m_flow, "test_id");
        if (!testId.isEmpty()) fetchFlowTest(testId, false);
        renderFlow();
      });
}

void ProductionPage::fetchFlowTest(const QString &testId, bool forTask) {
  if (testId.isEmpty()) {
    if (forTask) m_detailTest = QJsonObject();
    else m_flowTest = QJsonObject();
    renderTestProgress();
    return;
  }
  const QString detailId = m_detailTaskId;
  api()->get(QStringLiteral("tests/") + testId,
             [this, testId, forTask, detailId](const QJsonDocument &doc,
                                               bool ok, const QString &) {
               if (forTask && detailId != m_detailTaskId) return;
               QJsonObject test;
               if (ok) {
                 test = doc.object();
                 if (jstr(test, "test_id").isEmpty()) {
                   test.insert(QStringLiteral("test_id"), testId);
                 }
               } else {
                 test = QJsonObject{{QStringLiteral("test_id"), testId},
                                    {QStringLiteral("status"),
                                     QStringLiteral("pending")}};
               }
               if (forTask) m_detailTest = test;
               else m_flowTest = test;
               renderTestProgress();
             });
}

void ProductionPage::showDoneDialog(const QString &status) {
  const bool ok = status == QStringLiteral("done");
  const QJsonObject params =
      m_flow.value(QStringLiteral("params")).toObject();
  const QJsonObject sn = selectedSn();
  const QJsonObject mac = selectedMac();

  const QString sn0 = jstr(params, "sn0", jstr(sn, "sn0"));
  const QString sn1 = jstr(params, "sn1", jstr(sn, "sn1"));
  const QString mac0 = jstr(params, "mac0", jstr(mac, "mac0"));
  const QString mac1 = jstr(params, "mac1", jstr(mac, "mac1"));

  QString stage = jstr(m_flow, "step");
  for (const QJsonValue &value :
       m_flow.value(QStringLiteral("steps")).toArray()) {
    const QJsonObject step = value.toObject();
    if (jstr(step, "status") == QStringLiteral("failed")) {
      stage = jstr(step, "name");
      break;
    }
  }
  const QString error = jstr(m_flow, "error");

  QDialog dialog(this);
  dialog.setWindowTitle(ok ? QStringLiteral("测试完成")
                           : QStringLiteral("测试失败"));
  dialog.setMinimumWidth(480);
  auto *layout = new QVBoxLayout(&dialog);
  layout->setContentsMargins(22, 20, 22, 18);
  layout->setSpacing(10);

  auto *head = new QLabel(ok ? QStringLiteral("测试完成")
                             : QStringLiteral("测试失败"),
                          &dialog);
  QFont headFont = head->font();
  headFont.setPointSize(headFont.pointSize() + 2);
  headFont.setBold(true);
  head->setFont(headFont);
  head->setStyleSheet(
      QStringLiteral("color:%1;")
          .arg(QString::fromLatin1(ok ? Theme::Success : Theme::Danger)));
  layout->addWidget(head);

  auto addRow = [&layout, &dialog](const QString &text) {
    auto *row = new QLabel(text, &dialog);
    row->setTextFormat(Qt::RichText);
    row->setWordWrap(true);
    layout->addWidget(row);
  };

  if (ok) {
    addRow(QStringLiteral("SN0：<b>%1</b>")
               .arg(html(sn0.isEmpty() ? QStringLiteral("-") : sn0)));
    if (!sn1.isEmpty()) addRow(QStringLiteral("SN1：%1").arg(html(sn1)));
    addRow(QStringLiteral("MAC0：<b>%1</b>")
               .arg(html(mac0.isEmpty() ? QStringLiteral("-") : mac0)));
    if (!mac1.isEmpty()) addRow(QStringLiteral("MAC1：%1").arg(html(mac1)));
    auto *tip = mutedLabel(
        QStringLiteral("已绑定上述 SN/MAC。请更换下一台设备，"
                       "重新选择 SN/MAC 后开始测试。"),
        &dialog);
    tip->setWordWrap(true);
    layout->addWidget(tip);
  } else {
    addRow(QStringLiteral("失败阶段：<b>%1</b>").arg(html(stageLabel(stage))));
    if (!error.isEmpty()) {
      auto *err = new QLabel(html(error), &dialog);
      err->setTextFormat(Qt::RichText);
      err->setWordWrap(true);
      err->setStyleSheet(QStringLiteral("color:%1;")
                             .arg(QString::fromLatin1(Theme::Danger)));
      layout->addWidget(err);
    }
    auto *tip = mutedLabel(
        QStringLiteral("请查看对应阶段日志后重试；设备可能已停在产测 DTS，"
                       "必要时先恢复 DTS。"),
        &dialog);
    tip->setWordWrap(true);
    layout->addWidget(tip);
  }

  auto *buttons = new QHBoxLayout();
  buttons->addStretch(1);
  auto *know = new QPushButton(QStringLiteral("知道了"), &dialog);
  know->setObjectName(QStringLiteral("primary"));
  know->setDefault(true);
  connect(know, &QPushButton::clicked, &dialog, &QDialog::accept);
  buttons->addWidget(know);
  layout->addLayout(buttons);

  dialog.exec();
}

void ProductionPage::renderFlow() {
  const bool running = jstr(m_flow, "status") == QStringLiteral("running");
  m_abortButton->setVisible(running);
  m_startButton->setEnabled(!running);

  if (!m_detailTaskId.isEmpty()) {
    // 详情模式：下方卡片跟随选中的循环任务，不显示单次流程。
    return;
  }
  renderStatusCard();
  renderTestProgress();
  if (m_flow.isEmpty()) {
    updateLogView(QStringLiteral("none"), QStringList());
    return;
  }
  updateLogView(QStringLiteral("flow:") + jstr(m_flow, "flow_id"),
                jsonStringList(
                    m_flow.value(QStringLiteral("logs")).toArray()));
}

// ---------------------------------------------------------------------------
// 渲染
// ---------------------------------------------------------------------------

void ProductionPage::renderStatusCard() {
  const bool detail = !m_detailTaskId.isEmpty();
  const QJsonObject task = detail ? m_taskDetail : QJsonObject();
  const QJsonObject flow = detail ? m_taskFlow : m_flow;

  if (detail) {
    const QString name =
        jstr(task, "name", jstr(task, "station_ip", m_detailTaskId));
    m_statusContext->setText(
        QStringLiteral("循环任务：%1（%2） · %3")
            .arg(name, jstr(task, "station_ip", QStringLiteral("-")),
                 m_detailTaskId));
    const bool taskFailed =
        jstr(task, "status") == QStringLiteral("failed") ||
        jstr(task, "last_result") == QStringLiteral("fail");
    m_statusTag->setTextAndKind(
        taskFailed ? QStringLiteral("FAIL")
                   : taskStatusText(jstr(task, "status")),
        taskFailed ? StatusTag::Danger
                   : taskStatusKind(jstr(task, "status")));
    m_closeDetailButton->show();
    m_statusCard->setTitle(QStringLiteral("流程状态（循环任务）"));
  } else if (!m_flow.isEmpty()) {
    m_statusContext->setText(
        QStringLiteral("单次流程：%1").arg(jstr(m_flow, "flow_id")));
    m_statusTag->setTextAndKind(jstr(m_flow, "status"),
                                flowStatusKind(jstr(m_flow, "status")));
    m_closeDetailButton->hide();
    m_statusCard->setTitle(QStringLiteral("流程状态（单次流程）"));
  } else {
    m_statusContext->setText(QStringLiteral("尚未开始流程或选择任务"));
    m_statusTag->setTextAndKind(QStringLiteral("未开始"), StatusTag::Info);
    m_closeDetailButton->hide();
    m_statusCard->setTitle(QStringLiteral("流程状态"));
  }

  if (detail && !task.isEmpty()) {
    QString summary =
        QStringLiteral("轮次 <b>%1</b> ｜ 当前 SN <b>%2</b> ｜ 当前 MAC <b>%3</b>"
                       " ｜ 当前步骤 <b>%4</b> ｜ 成功/失败 <b>%5 / %6</b>"
                       " ｜ 连续失败 <b>%7</b>")
            .arg(jint(task, "current_cycle"))
            .arg(html(jstr(task, "current_sn", QStringLiteral("-"))))
            .arg(html(jstr(task, "current_mac", QStringLiteral("-"))))
            .arg(html(stepText(jstr(task, "current_step", QStringLiteral("-")))))
            .arg(jint(task, "total_pass"))
            .arg(jint(task, "total_fail"))
            .arg(jint(task, "consecutive_failures"));
    const int tftpTotal = jint(task, "tftp_total");
    if (tftpTotal > 0) {
      summary += QStringLiteral(" ｜ TFTP <b>%1 / %2</b> 个文件")
                     .arg(jint(task, "tftp_done"))
                     .arg(tftpTotal);
    }
    const QString woNo = jstr(task, "wo_no");
    const QString testCode = jstr(task, "test_code");
    const QString idhTaskNo = jstr(task, "idh_task_no");
    if (!woNo.isEmpty() || !testCode.isEmpty() || !idhTaskNo.isEmpty()) {
      summary += QStringLiteral("<br/>工单 <b>%1</b> ｜ 产测码 <b>%2</b> ｜ IDH 任务 <b>%3</b>")
                     .arg(html(woNo.isEmpty() ? QStringLiteral("-") : woNo),
                          html(testCode.isEmpty() ? QStringLiteral("-") : testCode),
                          html(idhTaskNo.isEmpty() ? QStringLiteral("-") : idhTaskNo));
    }
    const QString lastResult = jstr(task, "last_result");
    if (!lastResult.isEmpty()) {
      summary += QStringLiteral(" ｜ 最近结果 <b>%1</b>").arg(html(lastResult));
    }
    // 返工批次字段（仅返工任务有值；生产任务保持原界面不变）
    const QString orderType = jstr(task, "order_type");
    if (orderType == QStringLiteral("rework")) {
      QString identity = jstr(task, "identity_policy");
      QString flash = jstr(task, "flash_policy");
      if (identity == QStringLiteral("keep")) identity = QStringLiteral("保号（keep）");
      else if (identity == QStringLiteral("reburn")) identity = QStringLiteral("换号（reburn）");
      if (flash == QStringLiteral("flash")) flash = QStringLiteral("刷固件（flash）");
      else if (flash == QStringLiteral("no_flash")) flash = QStringLiteral("不刷固件（no_flash）");
      // relabel_required 后端为 INTEGER 0/1，也兼容 bool / 字符串
      const bool relabel = ReworkRelabel::required(task);
      summary += QStringLiteral(
                     "<br/>返工 ｜ 订单类型 <b>rework</b> ｜ 身份 <b>%1</b> ｜ 固件 <b>%2</b>"
                     " ｜ 重贴标签 <b>%3</b>")
                     .arg(html(identity.isEmpty() ? QStringLiteral("-") : identity),
                          html(flash.isEmpty() ? QStringLiteral("-") : flash),
                          relabel ? QStringLiteral("需要") : QStringLiteral("不需要"));
      if (relabel) {
        // relabel 新号：规范字段 items[].new_device_sn（relabel_device_sn 仅作旧数据兼容回退）
        const QString newSn = ReworkRelabel::newDeviceSn(task);
        summary += QStringLiteral(
            "<br/><span style=\"color:%1\"><b>请重贴标签（新 DEVICE_SN=%2）</b></span>")
                       .arg(QString::fromLatin1(Theme::Warning),
                            html(newSn.isEmpty() ? QStringLiteral("-") : newSn));
      }
    }
    const QString message = jstr(task, "message");
    if (!message.isEmpty()) {
      summary += QStringLiteral("<br/>消息：%1").arg(html(message));
    }
    m_taskSummary->setText(summary);
    m_taskSummary->show();
  } else {
    m_taskSummary->hide();
  }

  renderStepBoxes(flow, task);

  QString step;
  int passed = 0;
  int failed = 0;
  if (detail) {
    step = jstr(task, "test_step");
    passed = jint(task, "test_passed");
    failed = jint(task, "test_failed");
  }
  const QJsonObject progress =
      flow.value(QStringLiteral("progress")).toObject();
  if (step.isEmpty()) step = jstr(progress, "step");
  if (!progress.isEmpty()) {
    if (detail && step == jstr(task, "test_step")) {
      // 任务字段优先，任务没有测试进度时再退回 flow.progress。
      if (passed == 0 && failed == 0) {
        passed = jint(progress, "passed");
        failed = jint(progress, "failed");
      }
    } else {
      passed = jint(progress, "passed");
      failed = jint(progress, "failed");
    }
  }
  if (step.isEmpty()) {
    m_progressLine->setText(QStringLiteral("测试进度：-"));
  } else {
    m_progressLine->setText(
        QStringLiteral("测试进度：<b>%1</b>　　PASS <b>%2</b>　　FAIL <b>%3</b>")
            .arg(html(step), colored(QString::number(passed), Theme::Success),
                 colored(QString::number(failed), Theme::Danger)));
  }

  const QString error =
      detail ? jstr(task, "last_error", jstr(flow, "error"))
             : jstr(flow, "error");
  if (error.isEmpty()) {
    m_errorLabel->hide();
  } else {
    QString escaped = html(error);
    escaped.replace(QLatin1Char('\n'), QStringLiteral("<br/>"));
    m_errorLabel->setText(
        QStringLiteral("%1 %2")
            .arg(colored(QStringLiteral("错误："), Theme::Danger), escaped));
    m_errorLabel->show();
  }

  const QJsonObject md5 = flow.value(QStringLiteral("md5")).toObject();
  if (md5.isEmpty()) {
    m_md5Label->hide();
  } else {
    const bool ok = jbool(md5, "ok");
    QString text =
        QStringLiteral("固件 md5：%1　%2")
            .arg(html(jstr(md5, "firmware", QStringLiteral("-"))),
                 colored(ok ? QStringLiteral("校验通过")
                            : QStringLiteral("校验失败"),
                         ok ? Theme::Success : Theme::Danger));
    const QString oem = jstr(md5, "oem");
    if (!oem.isEmpty()) {
      text += QStringLiteral("　　OEM md5：%1").arg(html(oem));
    }
    m_md5Label->setText(text);
    m_md5Label->show();
  }
}

void ProductionPage::renderStepBoxes(const QJsonObject &flow,
                                     const QJsonObject &task) {
  const QHash<QString, QString> flowStates = collectFlowSteps(flow);
  for (int i = 0; i < kStepCount; ++i) {
    const QString state = stepStateFor(i, flowStates, task);
    m_stepTitle[i]->setText(QString::fromUtf8(kStepTitles[i]));
    m_stepDesc[i]->setText(stepDescription(state));
    m_stepDesc[i]->setStyleSheet(
        QStringLiteral("color:%1;font-size:12px;")
            .arg(QString::fromLatin1(stepColor(state))));
    m_stepBox[i]->setStyleSheet(
        QStringLiteral("QFrame{background-color:%1;border:1px solid %2;"
                       "border-radius:4px;}")
            .arg(QString::fromLatin1(Theme::BgSecondary),
                 QString::fromLatin1(stepColor(state))));
  }
}

void ProductionPage::renderTestProgress() {
  const bool detail = !m_detailTaskId.isEmpty();
  const QJsonObject test = detail ? m_detailTest : m_flowTest;
  const QJsonObject flow = detail ? m_taskFlow : m_flow;
  const QJsonObject task = detail ? m_taskDetail : QJsonObject();

  QString testId = jstr(test, "test_id");
  if (testId.isEmpty()) testId = jstr(flow, "test_id");
  if (testId.isEmpty() && detail) testId = jstr(task, "current_test_id");

  const bool taskTesting =
      detail &&
      (jstr(task, "current_step") == QStringLiteral("testing") ||
       !jstr(task, "test_step").isEmpty() ||
       jint(task, "test_passed") > 0 || jint(task, "test_failed") > 0 ||
       jstr(task, "last_result") == QStringLiteral("pass") ||
       jstr(task, "last_result") == QStringLiteral("fail"));

  if (testId.isEmpty() && !taskTesting) {
    m_testCard->hide();
    return;
  }
  m_testCard->show();

  QString status = jstr(test, "status");
  if (status.isEmpty() && detail) {
    const QString taskStatus = jstr(task, "status");
    if (taskStatus == QStringLiteral("paused") ||
        taskStatus == QStringLiteral("pausing")) {
      status = QStringLiteral("paused");
    } else if (jstr(task, "current_step") == QStringLiteral("testing")) {
      status = QStringLiteral("running");
    } else if (jstr(task, "last_result") == QStringLiteral("pass")) {
      status = QStringLiteral("completed");
    } else if (jstr(task, "last_result") == QStringLiteral("fail")) {
      status = QStringLiteral("failed");
    }
  }
  if (status.isEmpty() && !flow.isEmpty()) {
    const QString flowStatus = jstr(flow, "status");
    if (flowStatus == QStringLiteral("done")) {
      status = QStringLiteral("completed");
    } else if (flowStatus == QStringLiteral("failed") ||
               flowStatus == QStringLiteral("aborted")) {
      status = QStringLiteral("failed");
    } else if (flowStatus == QStringLiteral("running") &&
               jstr(flow, "step") == QStringLiteral("testing")) {
      status = QStringLiteral("running");
    }
  }

  m_testTag->setTextAndKind(testStatusText(status), testStatusKind(status));

  int current = jint(test, "current_step");
  int total = jint(test, "total_steps");
  if (total <= 0) {
    const QJsonObject progress =
        flow.value(QStringLiteral("progress")).toObject();
    current = jint(progress, "current");
    total = jint(progress, "total");
  }

  if (total > 0) {
    m_testBar->setRange(0, total);
    m_testBar->setValue(qBound(0, current, total));
    m_testBar->setFormat(QStringLiteral("%1 / %2")
                             .arg(current)
                             .arg(total));
  } else if (status == QStringLiteral("running")) {
    m_testBar->setRange(0, 0);
    m_testBar->setFormat(QStringLiteral("测试中"));
  } else {
    m_testBar->setRange(0, 100);
    const bool completed = status == QStringLiteral("completed");
    m_testBar->setValue(completed ? 100 : 0);
    m_testBar->setFormat(completed ? QStringLiteral("100%")
                                   : QStringLiteral("-"));
  }

  QStringList parts;
  if (total > 0) {
    parts << QStringLiteral("第 %1 / %2 步").arg(current).arg(total);
  }
  if (detail) {
    parts << QStringLiteral("PASS %1 / FAIL %2")
                 .arg(jint(task, "test_passed"))
                 .arg(jint(task, "test_failed"));
  } else {
    const QJsonObject progress =
        flow.value(QStringLiteral("progress")).toObject();
    if (!progress.isEmpty()) {
      parts << QStringLiteral("PASS %1 / FAIL %2")
                   .arg(jint(progress, "passed"))
                   .arg(jint(progress, "failed"));
    }
  }
  m_testStepLabel->setText(parts.join(QStringLiteral("　　")));
  m_testIdLabel->setText(
      QStringLiteral("测试 ID：%1")
          .arg(testId.isEmpty() ? QStringLiteral("-") : testId));
}

void ProductionPage::resetLog(const QString &contextKey) {
  m_logContext = contextKey;
  m_logShown.clear();
  m_logPlaceholder = false;
  if (m_logView) m_logView->clear();
}

void ProductionPage::appendLogLines(const QStringList &lines) {
  if (!m_logView || lines.isEmpty()) return;
  for (const QString &line : lines) {
    m_logView->appendPlainText(line);
  }
  QScrollBar *bar = m_logView->verticalScrollBar();
  bar->setValue(bar->maximum());
}

void ProductionPage::mergeLogLines(const QStringList &incoming) {
  if (incoming.isEmpty()) return;
  if (m_logPlaceholder) {
    m_logView->clear();
    m_logPlaceholder = false;
  }

  int maxOverlap = qMin(m_logShown.size(), incoming.size());
  int overlap = 0;
  for (int k = maxOverlap; k > 0; --k) {
    if (m_logShown.mid(m_logShown.size() - k) == incoming.mid(0, k)) {
      overlap = k;
      break;
    }
  }

  QStringList added = incoming.mid(overlap);
  if (added.isEmpty()) return;
  appendLogLines(added);
  m_logShown += added;
  const int overflow = m_logShown.size() - 5000;
  if (overflow > 0) m_logShown = m_logShown.mid(overflow);
}

void ProductionPage::updateLogView(const QString &contextKey,
                                   const QStringList &lines) {
  if (contextKey != m_logContext) resetLog(contextKey);
  mergeLogLines(lines);
  if (m_logShown.isEmpty() && !m_logPlaceholder) {
    m_logView->setPlainText(QStringLiteral("尚无日志"));
    m_logPlaceholder = true;
  }
}

// ---------------------------------------------------------------------------
// 人工交互
// ---------------------------------------------------------------------------

void ProductionPage::pollInteractions() {
  if (!m_active || !isVisible() || m_interactionBusy ||
      m_interactionDialogOpen) {
    return;
  }

  QSet<QString> activeTests;
  for (const QJsonValue &value : m_tasks) {
    const QString testId =
        jstr(value.toObject(), "current_test_id");
    if (!testId.isEmpty()) activeTests.insert(testId);
  }
  const QString flowTest = jstr(m_flow, "test_id");
  if (!flowTest.isEmpty()) activeTests.insert(flowTest);
  const QString detailTest = jstr(m_detailTest, "test_id");
  if (!detailTest.isEmpty()) activeTests.insert(detailTest);

  m_interactionBusy = true;
  api()->get(QStringLiteral("tests/interactions/pending"),
             [this, activeTests](const QJsonDocument &doc, bool ok,
                                 const QString &) {
               m_interactionBusy = false;
               if (!ok) return;
               const QJsonArray interactions =
                   doc.object()
                       .value(QStringLiteral("interactions"))
                       .toArray();
               for (const QJsonValue &value : interactions) {
                 QJsonObject request = value.toObject();
                 const QString testId = jstr(request, "test_id");
                 if (testId.isEmpty() || !activeTests.contains(testId)) {
                   continue;
                 }
                 const QString key = interactionKey(request);
                 if (m_handledInteractions.contains(key)) continue;
                 m_handledInteractions.insert(key);

                 for (const QJsonValue &taskValue : m_tasks) {
                   const QJsonObject task = taskValue.toObject();
                   if (jstr(task, "current_test_id") != testId) continue;
                   const QString label =
                       jstr(task, "name", jstr(task, "station_ip"));
                   request.insert(
                       QStringLiteral("message"),
                       QStringLiteral("工位 %1（%2）：%3")
                           .arg(label, jstr(task, "station_ip"),
                                jstr(request, "message")));
                   break;
                 }
                 m_interactionQueue.append(request);
               }
               if (!m_interactionQueue.isEmpty()) {
                 QTimer::singleShot(0, this,
                                    &ProductionPage::showNextInteraction);
               }
             });
}

void ProductionPage::showNextInteraction() {
  if (!m_active || !isVisible()) return;
  if (m_interactionDialogOpen || m_interactionQueue.isEmpty()) return;

  const QJsonObject request = m_interactionQueue.first().toObject();
  m_interactionQueue.removeFirst();
  const QString key = interactionKey(request);
  const QString testId = jstr(request, "test_id");

  m_interactionDialogOpen = true;
  m_interactionBusy = true;

  auto *dialog = new InteractDialog(request, this);
  dialog->exec();
  const QJsonObject response = dialog->response();
  dialog->deleteLater();
  m_interactionDialogOpen = false;

  if (response.isEmpty()) {
    // 用户按 ESC 关闭：保留请求，下一轮继续提示。
    m_handledInteractions.remove(key);
    m_interactionBusy = false;
    QTimer::singleShot(500, this, &ProductionPage::showNextInteraction);
    return;
  }

  api()->post(QStringLiteral("tests/") + testId +
                  QStringLiteral("/interact"),
              response,
              [this, key](const QJsonDocument &, bool ok,
                          const QString &error) {
                if (!ok) {
                  m_handledInteractions.remove(key);
                  emit statusMessage(
                      error.isEmpty() ? QStringLiteral("人工确认提交失败")
                                      : error,
                      true);
                }
                m_interactionBusy = false;
                QTimer::singleShot(500, this,
                                   &ProductionPage::showNextInteraction);
              });
}
