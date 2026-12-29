#include "pages/firmware_page.h"

#include "api_client.h"
#include "ui/product_line.h"
#include "ui/widgets.h"

#include <QCheckBox>
#include <QComboBox>
#include <QHBoxLayout>
#include <QHeaderView>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLabel>
#include <QLineEdit>
#include <QColor>
#include <QFormLayout>
#include <QInputDialog>
#include <QDialog>
#include <QDialogButtonBox>
#include <QMessageBox>
#include <QProgressDialog>
#include <QDateTime>
#include <QSignalBlocker>
#include <QTimer>

#include <memory>
#include <QPushButton>
#include <QTableWidget>
#include <QTableWidgetItem>
#include <QUrl>
#include <QVBoxLayout>

namespace {
QString detailText(const QJsonDocument &doc, const QString &fallback) {
  const QJsonValue detail = doc.object().value(QStringLiteral("detail"));
  if (detail.isString() && !detail.toString().isEmpty())
    return detail.toString();
  return fallback;
}

QTableWidgetItem *cell(const QString &text) {
  auto *item = new QTableWidgetItem(text);
  item->setFlags(item->flags() & ~Qt::ItemIsEditable);
  return item;
}

QString identityColor(const QString &level) {
  if (level == QStringLiteral("ok")) return QStringLiteral("#2e7d32");
  if (level == QStringLiteral("attested")) return QStringLiteral("#b26a00");
  if (level == QStringLiteral("suspect")) return QStringLiteral("#c62828");
  return QStringLiteral("#757575");
}

QString identityText(const QString &level, bool eligibleAuto) {
  if (level == QStringLiteral("ok"))
    return eligibleAuto ? QStringLiteral("可自动匹配")
                        : QStringLiteral("可用");
  if (level == QStringLiteral("attested"))
    return QStringLiteral("人工确认可用");
  if (level == QStringLiteral("suspect"))
    return QStringLiteral("不可用（请停止使用并上报）");
  return QStringLiteral("未校验（请先点校验）");
}

QString displayVersion(const QJsonObject &item, const QString &fallback) {
  QString text = item.value(QStringLiteral("release_version")).toString().trimmed();
  if (text.isEmpty()) text = fallback;
  const QString build = item.value(QStringLiteral("build_id")).toString().trimmed();
  if (!build.isEmpty() && build != text) text += QStringLiteral(" (%1)").arg(build);
  return text;
}

// 同步长操作（校验/替换/清理）没有百分比回调，用不确定进度条 + 已等待秒数，
// 明确告诉现场“还在做、别断电”；有真实进度后再改成确定范围。
QProgressDialog *makeElapsedProgress(QWidget *parent, const QString &title,
                                     const QString &label) {
  auto *progress = new QProgressDialog(parent);
  progress->setWindowTitle(title);
  progress->setLabelText(label);
  progress->setRange(0, 0);
  progress->setCancelButton(nullptr);
  progress->setWindowModality(Qt::WindowModal);
  progress->setMinimumDuration(0);
  progress->setAutoClose(false);
  progress->setAutoReset(false);
  progress->setMinimumWidth(460);
  progress->show();
  auto *tick = new QTimer(progress);
  const QDateTime started = QDateTime::currentDateTime();
  QObject::connect(tick, &QTimer::timeout, progress,
                   [progress, label, started]() {
                     const qint64 secs =
                         started.secsTo(QDateTime::currentDateTime());
                     progress->setLabelText(
                         QStringLiteral("%1\n已等待 %2 秒").arg(label).arg(secs));
                   });
  tick->start(1000);
  return progress;
}

void finishElapsedProgress(QProgressDialog *progress) {
  if (!progress) return;
  if (auto *tick = progress->findChild<QTimer *>()) tick->stop();
  progress->close();
  progress->deleteLater();
}

// 后端 reason 是给程序看的 code（部分还带绝对路径），这里翻成工人能懂的短句。
QString reasonText(const QString &raw) {
  if (raw.startsWith(QStringLiteral("manifest_parse_error")))
    return QStringLiteral("版本清单解析失败");
  const int eq = raw.indexOf(QLatin1Char('='));
  const QString code = eq >= 0 ? raw.left(eq) : raw;
  const QString value = eq >= 0 ? raw.mid(eq + 1) : QString();
  if (code == QStringLiteral("no_fw_version_json") ||
      code == QStringLiteral("no_manifest"))
    return QStringLiteral("缺少版本清单");
  if (code == QStringLiteral("no_md5_txt"))
    return QStringLiteral("包内没有 MD5 校验文件");
  if (code == QStringLiteral("md5_failed"))
    return QStringLiteral("MD5 校验失败，包可能损坏");
  if (code == QStringLiteral("manifest_line_mismatch"))
    return QStringLiteral("版本清单的产线与当前产线不一致");
  if (code == QStringLiteral("manifest_unknown_line"))
    return QStringLiteral("版本清单包含未知产线");
  if (code == QStringLiteral("manifest_invalid_line"))
    return QStringLiteral("版本清单包含空产线");
  if (code == QStringLiteral("manifest_lines_invalid"))
    return QStringLiteral("版本清单 lines 字段格式不正确");
  if (code == QStringLiteral("manifest_parse_error"))
    return QStringLiteral("版本清单解析失败");
  if (code == QStringLiteral("manifest_invalid"))
    return QStringLiteral("版本清单格式不正确");
  if (code == QStringLiteral("manifest_no_line"))
    return QStringLiteral("版本清单缺少产线字段");
  if (code == QStringLiteral("missing_boot_scripts")) {
    return value.isEmpty() ? QStringLiteral("缺少启动脚本")
                           : QStringLiteral("缺少启动脚本（%1）").arg(value);
  }
  if (code == QStringLiteral("shared_inode_with") ||
      code == QStringLiteral("shared_with_global_template"))
    return QStringLiteral("与其他模板共用固件文件");
  if (code == QStringLiteral("shared_firmware(declared)"))
    return QStringLiteral("已声明多产线共用固件");
  if (code == QStringLiteral("attested_by_admin"))
    return QStringLiteral("已人工确认可用");
  return QStringLiteral("包内容无法读取或校验异常");
}

QStringList packageReasons(const QJsonObject &item) {
  QStringList primary;
  QStringList rest;
  const QJsonArray reasons =
      item.value(QStringLiteral("identity_detail"))
          .toObject()
          .value(QStringLiteral("reasons"))
          .toArray();
  for (const QJsonValue &v : reasons) {
    const QString text = reasonText(v.toString());
    if (primary.contains(text) || rest.contains(text)) continue;
    if (text.contains(QStringLiteral("人工确认")) ||
        text.contains(QStringLiteral("共用固件")))
      primary << text;
    else
      rest << text;
  }
  return primary + rest;
}

QString friendlyErrorText(const QString &detail) {
  if (detail.contains(QStringLiteral("attested")) ||
      detail.contains(QStringLiteral("allow_unverified"))) {
    return QStringLiteral(
        "该固件包是人工确认包：请勾选“允许使用未验证固件”，填写原因后再保存/应用。");
  }
  if (detail.contains(QStringLiteral("identity=unknown")))
    return QStringLiteral("该固件包尚未校验：请先点“校验”，确认可用后再操作。");
  if (detail.contains(QStringLiteral("identity=suspect")))
    return QStringLiteral("该固件包身份异常，禁止使用。");
  if (detail.contains(QStringLiteral("尚未绑定")))
    return QStringLiteral("尚未绑定使用版本：请在“产线设置”里选择“本线使用版本”并保存。");
  if (detail.contains(QStringLiteral("未开启烧录")))
    return QStringLiteral(
        "本线未允许烧录：请在“产线设置”里勾选“允许本线烧录固件”。");
  if (detail.contains(QStringLiteral("运行中任务")) ||
      detail.contains(QStringLiteral("有运行中")))
    return QStringLiteral("当前产线有运行中任务，请先停止任务再操作。");
  if (detail.contains(QStringLiteral("manifest")) ||
      detail.contains(QStringLiteral("md5")) ||
      detail.contains(QStringLiteral("identity")))
    return QStringLiteral("固件包校验未通过，请查看详情或上报产线负责人。");
  return QStringLiteral("操作失败，请刷新后重试；如仍失败请上报产线负责人。");
}

void showWorkerError(QWidget *parent, const QString &title,
                     const QString &detail) {
  QMessageBox box(QMessageBox::Warning, title, friendlyErrorText(detail),
                  QMessageBox::Ok, parent);
  box.setDetailedText(detail);
  box.exec();
}
}  // namespace

FirmwarePage::FirmwarePage(ApiClient *api, QWidget *parent)
    : PageWidget(api, parent), m_productLine(loadProductLine()) {
  auto *root = new QVBoxLayout(this);
  root->setContentsMargins(16, 16, 16, 16);
  root->setSpacing(10);

  auto *head = new QHBoxLayout();
  auto *title = new QLabel(QStringLiteral("固件升级"), this);
  title->setObjectName(QStringLiteral("pageTitle"));
  head->addWidget(title);
  head->addSpacing(12);
  head->addWidget(new QLabel(QStringLiteral("产品线"), this));
  m_line = new QComboBox(this);
  m_line->addItems({QStringLiteral("SE13"), QStringLiteral("SM13")});
  m_line->setMinimumWidth(150);
  m_line->setCurrentText(m_productLine == ProductLine::SM13
                             ? QStringLiteral("SM13")
                             : QStringLiteral("SE13"));
  head->addWidget(m_line);
  m_refresh = new QPushButton(QStringLiteral("刷新"), this);
  m_refresh->setMinimumSize(80, 36);
  head->addWidget(m_refresh);
  m_usbImport = new QPushButton(QStringLiteral("导入固件"), this);
  m_usbImport->setMinimumSize(112, 36);
  head->addWidget(m_usbImport);
  m_detail = new QPushButton(QStringLiteral("查看详情"), this);
  m_detail->setMinimumSize(112, 36);
  m_detail->setEnabled(false);
  head->addWidget(m_detail);
  m_advancedToggle = new QPushButton(QStringLiteral("产线设置 ▾"), this);
  m_advancedToggle->setMinimumSize(112, 36);
  m_advancedToggle->setCheckable(true);
  head->addWidget(m_advancedToggle);
  head->addStretch(1);
  m_status = new QLabel(this);
  head->addWidget(m_status);
  root->addLayout(head);

  auto *hint = mutedLabel(
      QStringLiteral("① 点一行选择固件包 ② 点“校验” ③ 状态显示“可用/可自动匹配/"
                     "人工确认可用”后点“应用”。"),
      this);
  hint->setWordWrap(true);
  m_hint = hint;
  root->addWidget(hint);

  m_flashHint = mutedLabel(
      QStringLiteral("本线未允许烧录：可以校验/查看，不能应用；"
                     "上料/换线前在“产线设置”里勾选“允许本线烧录固件”并保存后才能应用。"),
      this);
  m_flashHint->setWordWrap(true);
  m_flashHint->setStyleSheet(QStringLiteral("color:#b26a00;"));
  m_flashHint->hide();
  root->addWidget(m_flashHint);

  m_unsupported = mutedLabel(
      QStringLiteral("该产线不走固件升级。\n请选择 SE13 或 SM13 的配置。"), this);
  m_unsupported->setAlignment(Qt::AlignCenter);
  m_unsupported->setWordWrap(true);
  m_unsupported->hide();
  root->addWidget(m_unsupported, 1);

  m_table = new QTableWidget(this);
  m_table->setColumnCount(5);
  m_table->setHorizontalHeaderLabels(
      {QStringLiteral("版本"), QStringLiteral("大小"),
       QStringLiteral("状态"), QStringLiteral("说明"),
       QStringLiteral("操作")});
  m_table->verticalHeader()->setVisible(false);
  m_table->verticalHeader()->setDefaultSectionSize(48);
  m_table->setSelectionBehavior(QAbstractItemView::SelectRows);
  m_table->setSelectionMode(QAbstractItemView::SingleSelection);
  m_table->setWordWrap(false);
  auto *header = m_table->horizontalHeader();
  header->setSectionResizeMode(0, QHeaderView::Stretch);
  header->setSectionResizeMode(1, QHeaderView::ResizeToContents);
  header->setSectionResizeMode(2, QHeaderView::ResizeToContents);
  header->setSectionResizeMode(3, QHeaderView::Stretch);
  header->setSectionResizeMode(4, QHeaderView::Fixed);
  // 操作列需同时容纳 校验/应用/删除 三个按钮（每个 96px + 6px 间距 -> 300px），
  // 预留单元格内边距，360px 保证 1920x1080 下删除键完整可见。
  m_table->setColumnWidth(4, 360);
  root->addWidget(m_table, 1);

  m_advanced = new QWidget(this);
  auto *adv = new QVBoxLayout(m_advanced);
  adv->setContentsMargins(12, 10, 12, 10);
  adv->setSpacing(8);
  auto *advTitle = new QLabel(QStringLiteral("产线设置（上料/换线前一次）"), m_advanced);
  advTitle->setObjectName(QStringLiteral("cardTitle"));
  adv->addWidget(advTitle);

  auto *advLead = mutedLabel(
      QStringLiteral("日常只需两步：① 勾选“允许本线烧录固件”并保存；"
                     "② 回列表选包 → 校验 → 应用。只校验/查看时不要开启烧录。"),
      m_advanced);
  advLead->setWordWrap(true);
  adv->addWidget(advLead);

  // 特性开关：固件版本管理。未启用时导入/清理固件会被后端拒绝（400），
  // 现场原先只能去 Web 页开启，这里提供同等入口。
  auto *advFeatureRow = new QHBoxLayout();
  advFeatureRow->setSpacing(8);
  m_featureToggle = new QCheckBox(QStringLiteral("启用固件版本管理"), m_advanced);
  m_featureToggle->setToolTip(QStringLiteral(
      "开启后允许导入/清理固件；关闭后只能查看，已导入的包不会被删除。"));
  auto *featureHint = mutedLabel(
      QStringLiteral("关闭时只能查看，无法导入或清理固件"), m_advanced);
  advFeatureRow->addWidget(m_featureToggle);
  advFeatureRow->addWidget(featureHint);
  advFeatureRow->addStretch(1);
  adv->addLayout(advFeatureRow);
  connect(m_featureToggle, &QCheckBox::clicked, this,
          [this](bool on) { setFeatureEnabled(on); });

  auto *advRow1 = new QHBoxLayout();
  advRow1->setSpacing(8);
  m_flash = new QCheckBox(QStringLiteral("允许本线烧录固件"), m_advanced);
  m_flash->setToolTip(QStringLiteral(
      "开启后才能把固件写入本线 TFTP 根；开启后板子重启会按 TFTP 根自动刷机。"));
  m_version = new QComboBox(m_advanced);
  m_version->setMinimumWidth(260);
  m_operator = new QLineEdit(m_advanced);
  QString operatorName = QString::fromLocal8Bit(qgetenv("USER")).trimmed();
  if (operatorName.isEmpty() || operatorName == QStringLiteral("root"))
    operatorName = QStringLiteral("operator");
  m_operator->setText(operatorName);
  m_operator->setReadOnly(true);
  m_operator->setMinimumWidth(160);
  m_operator->setMaximumWidth(240);
  m_operator->setPlaceholderText(QStringLiteral("姓名或工号"));
  m_operatorEdit = new QCheckBox(QStringLiteral("修改操作人"), m_advanced);
  m_save = new QPushButton(QStringLiteral("保存设置"), m_advanced);
  m_save->setObjectName(QStringLiteral("primary"));
  m_save->setMinimumWidth(96);
  advRow1->addWidget(m_flash);
  advRow1->addWidget(new QLabel(QStringLiteral("本线使用版本"), m_advanced));
  advRow1->addWidget(m_version);
  advRow1->addSpacing(8);
  advRow1->addWidget(new QLabel(QStringLiteral("操作人"), m_advanced));
  advRow1->addWidget(m_operator);
  advRow1->addWidget(m_operatorEdit);
  advRow1->addWidget(m_save);
  advRow1->addStretch(1);
  adv->addLayout(advRow1);

  auto *flashNote = mutedLabel(
      QStringLiteral("“允许本线烧录固件”只控制本线能不能应用固件；开启后板子重启会按 "
                     "TFTP 根自动刷机。“本线使用版本”必须与应用时选中的包一致。"),
      m_advanced);
  flashNote->setWordWrap(true);
  adv->addWidget(flashNote);

  auto *advRow2 = new QHBoxLayout();
  advRow2->setSpacing(12);
  m_allow = new QCheckBox(QStringLiteral("允许使用未验证固件"), m_advanced);
  m_allow->setToolTip(QStringLiteral(
      "仅用于没有版本清单的包；勾选后保存/应用需要填写原因。"));
  m_remoteImport = new QPushButton(QStringLiteral("远程导入"), m_advanced);
  m_attest = new QPushButton(QStringLiteral("标记所选包可用"), m_advanced);
  m_attest->setMinimumSize(140, 36);
  m_attest->setToolTip(QStringLiteral("人工确认未校验的固件包可用"));
  m_attest->setEnabled(false);
  advRow2->addWidget(m_allow);
  advRow2->addWidget(m_remoteImport);
  advRow2->addWidget(m_attest);
  advRow2->addStretch(1);
  adv->addLayout(advRow2);

  auto *allowNote = mutedLabel(
      QStringLiteral("“允许使用未验证固件”只影响没有版本清单的包，和烧录开关无关；"
                     "不确定时不要勾选。"), m_advanced);
  allowNote->setWordWrap(true);
  adv->addWidget(allowNote);

  auto *advRow3 = new QHBoxLayout();
  advRow3->setSpacing(12);
  m_clean = new QPushButton(QStringLiteral("清理 TFTP 根目录"), m_advanced);
  auto *advNote = mutedLabel(
      QStringLiteral("高风险操作，仅在上料/换线前由当班人员操作；会影响整条产线。"), m_advanced);
  advRow3->addWidget(m_clean);
  advRow3->addWidget(advNote, 1);
  adv->addLayout(advRow3);

  m_advanced->hide();
  root->addWidget(m_advanced);

  connect(m_refresh, &QPushButton::clicked, this, [this]() { load(); });
  connect(m_line, QOverload<int>::of(&QComboBox::currentIndexChanged), this,
          [this](int) {
            m_productLine = m_line->currentText() == QStringLiteral("SM13")
                                ? ProductLine::SM13
                                : ProductLine::X2;
            if (m_active) load();
          });
  connect(m_detail, &QPushButton::clicked, this,
          [this]() { showPackageDetail(); });
  connect(m_table, &QTableWidget::itemSelectionChanged, this,
          [this]() { refreshDetailButton(); });
  connect(m_advancedToggle, &QPushButton::toggled, this, [this](bool on) {
    if (on &&
        QMessageBox::question(
            this, QStringLiteral("进入产线设置"),
            QStringLiteral("产线设置包含允许烧录、清理 TFTP 根等高风险操作，"
                           "建议在上料/换线前由当班人员确认。确认进入？")) != QMessageBox::Yes) {
      QSignalBlocker blocker(m_advancedToggle);
      m_advancedToggle->setChecked(false);
      m_advanced->hide();
      m_advancedToggle->setText(QStringLiteral("产线设置 ▾"));
      return;
    }
    m_advanced->setVisible(on);
    m_advancedToggle->setText(on ? QStringLiteral("收起设置")
                                 : QStringLiteral("产线设置 ▾"));
  });
  connect(m_allow, &QCheckBox::clicked, this, [this](bool on) {
    if (!on) return;
    if (QMessageBox::question(
            this, QStringLiteral("允许使用未验证固件"),
            QStringLiteral("允许未校验的固件参与烧录会增加产线风险，确认允许？")) !=
        QMessageBox::Yes) {
      QSignalBlocker blocker(m_allow);
      m_allow->setChecked(false);
    }
  });
  connect(m_operatorEdit, &QCheckBox::toggled, this, [this](bool on) {
    m_operator->setReadOnly(!on);
  });
  connect(m_attest, &QPushButton::clicked, this, [this]() {
    const int row = m_table->currentRow();
    auto *item = row >= 0 ? m_table->item(row, 0) : nullptr;
    if (item) attest(item->data(Qt::UserRole).toString());
  });
  connect(m_save, &QPushButton::clicked, this, [this]() { saveConfig(); });
  connect(m_clean, &QPushButton::clicked, this, [this]() { cleanRoot(); });
  connect(m_usbImport, &QPushButton::clicked, this, [this]() { openUsbImport(); });
  connect(m_remoteImport, &QPushButton::clicked, this, [this]() { openRemoteImport(); });

  setSupported(m_productLine != ProductLine::Athena2);
}

QString FirmwarePage::lineId() const {
  return m_supported ? m_line->currentText() : QString();
}

QString FirmwarePage::applyBlockedReason(const QString &version) const {
  if (!m_supported) return QStringLiteral("该产线不走固件升级");
  const QJsonValue enabled = m_state.value(QStringLiteral("enabled"));
  if (enabled.isBool() && !enabled.toBool())
    return QStringLiteral("固件版本管理未启用：请先在“产线设置”里打开功能开关后再应用。");
  const QJsonObject pkg = m_state.value(QStringLiteral("pool"))
                              .toObject()
                              .value(version)
                              .toObject();
  if (pkg.value(QStringLiteral("is_test_placeholder")).toBool())
    return QStringLiteral("测试占位包，不可用于现场替换。");
  const QJsonArray activeTasks =
      m_state.value(QStringLiteral("active_tasks")).toArray();
  if (!activeTasks.isEmpty()) {
    QStringList ids;
    for (const QJsonValue &v : activeTasks) ids << v.toString();
    return QStringLiteral("当前产线有运行/暂停任务（%1），请先停止任务再应用。")
        .arg(ids.mid(0, 3).join(QStringLiteral(", ")));
  }
  const QString level =
      pkg.value(QStringLiteral("identity")).toString(QStringLiteral("unknown"));
  if (level == QStringLiteral("suspect"))
    return QStringLiteral("包身份异常，禁止应用：请查看详情并上报产线负责人。");
  if (level == QStringLiteral("unknown"))
    return QStringLiteral("请先校验/确认可用：未校验的包不能应用。");
  const QJsonObject cfg = m_state.value(QStringLiteral("config")).toObject();
  if (!cfg.value(QStringLiteral("flash_enabled")).toBool()) {
    return QStringLiteral(
        "本线未允许烧录。请打开“产线设置”，勾选“允许本线烧录固件”，"
        "把“本线使用版本”设为 %1 并保存设置。").arg(version);
  }
  const QString bound = cfg.value(QStringLiteral("version")).toString();
  if (bound.isEmpty()) {
    return QStringLiteral(
        "尚未绑定使用版本。请打开“产线设置”，把“本线使用版本”设为 %1 并保存设置。")
        .arg(version);
  }
  if (bound != version) {
    return QStringLiteral(
        "已绑定版本 %1，与当前包 %2 不一致。请打开“产线设置”，把“本线使用版本”"
        "改为 %2 并保存设置。").arg(bound, version);
  }
  return QString();
}

QString FirmwarePage::deleteBlockedReason(const QJsonObject &item,
                                          const QString &version) const {
  if (!m_supported) return QStringLiteral("该产线不走固件升级");
  if (item.value(QStringLiteral("applied")).toBool()) {
    return QStringLiteral("该版本已 apply，需先 clean/解除 apply 后才能删除");
  }
  const QJsonObject cfg = m_state.value(QStringLiteral("config")).toObject();
  const QString bound = cfg.value(QStringLiteral("version")).toString();
  if (!version.isEmpty() && version == bound) {
    return QStringLiteral("该版本已被 %1 绑定，需先解绑/修改配置后才能删除")
        .arg(lineId());
  }
  return QString();
}

void FirmwarePage::setSupported(bool supported) {
  m_supported = supported;
  m_line->setEnabled(supported);
  m_refresh->setEnabled(supported);
  m_usbImport->setEnabled(supported);
  m_advancedToggle->setEnabled(supported);
  m_table->setVisible(supported);
  m_unsupported->setVisible(!supported);
  if (m_hint) m_hint->setVisible(supported);
  if (m_flashHint) m_flashHint->setVisible(false);
  QSignalBlocker lineBlocker(m_line);
  if (!supported) {
    if (m_line->findText(QStringLiteral("SE9（不支持）")) < 0)
      m_line->addItem(QStringLiteral("SE9（不支持）"));
    m_line->setCurrentText(QStringLiteral("SE9（不支持）"));
    QSignalBlocker blocker(m_advancedToggle);
    m_advancedToggle->setChecked(false);
    m_advancedToggle->setText(QStringLiteral("产线设置 ▾"));
    m_advanced->hide();
    m_table->clearContents();
    m_table->setRowCount(0);
    m_version->clear();
    m_detail->setEnabled(false);
    m_attest->setEnabled(false);
    m_status->setText(QStringLiteral("该产线不走固件升级"));
  } else {
    const int idx = m_line->findText(QStringLiteral("SE9（不支持）"));
    if (idx >= 0) m_line->removeItem(idx);
  }
}

void FirmwarePage::applyLine(ProductLine line, bool reload) {
  m_productLine = line;
  if (line == ProductLine::Athena2) {
    setSupported(false);
    return;
  }
  setSupported(true);
  {
    QSignalBlocker blocker(m_line);
    m_line->setCurrentText(line == ProductLine::SM13 ? QStringLiteral("SM13")
                                                     : QStringLiteral("SE13"));
  }
  if (reload) load();
}

void FirmwarePage::activate() {
  m_active = true;
  if (!m_supported) return;
  loadFeature();
  load();
}

void FirmwarePage::deactivate() { m_active = false; }

void FirmwarePage::onProductLineChanged(ProductLine line) {
  applyLine(line, m_active);
}

void FirmwarePage::loadFeature() {
  api()->get(QStringLiteral("firmware/feature"),
             [this](const QJsonDocument &doc, bool ok, const QString &) {
               if (!ok) return;
               m_featureEnabled =
                   doc.object().value(QStringLiteral("enabled")).toBool();
               if (m_featureToggle) {
                 QSignalBlocker block(m_featureToggle);
                 m_featureToggle->setChecked(m_featureEnabled);
               }
               if (!m_featureEnabled) {
                 m_flashHint->setStyleSheet(QStringLiteral("color:#b26a00;"));
                 m_flashHint->setText(QStringLiteral(
                     "固件版本管理未启用：请在上方勾选“启用固件版本管理”。"));
                 m_flashHint->show();
                 m_advancedToggle->setEnabled(false);
               } else {
                 m_flashHint->hide();
                 m_advancedToggle->setEnabled(true);
               }
             });
}

void FirmwarePage::setFeatureEnabled(bool on) {
  const auto answer = QMessageBox::question(
      this, on ? QStringLiteral("确认开启") : QStringLiteral("确认关闭"),
      on ? QStringLiteral("开启后允许导入/清理固件，操作将记录在平台日志。继续？")
         : QStringLiteral("关闭后将无法导入/清理固件，已导入的包保留。继续？"),
      QMessageBox::Yes | QMessageBox::No, QMessageBox::No);
  if (answer != QMessageBox::Yes) {
    if (m_featureToggle) {
      QSignalBlocker block(m_featureToggle);
      m_featureToggle->setChecked(!on);
    }
    return;
  }
  if (m_featureToggle) m_featureToggle->setEnabled(false);
  if (m_status)
    m_status->setText(on ? QStringLiteral("正在启用固件版本管理…")
                         : QStringLiteral("正在关闭固件版本管理…"));
  api()->put(QStringLiteral("firmware/feature"),
             QJsonObject{{QStringLiteral("enabled"), on}},
             [this, on](const QJsonDocument &, bool ok, const QString &err) {
               if (m_featureToggle) m_featureToggle->setEnabled(true);
               if (!ok) {
                 // 失败必须回弹，否则界面显示“已开启”而后端仍是关闭。
                 if (m_featureToggle) {
                   QSignalBlocker block(m_featureToggle);
                   m_featureToggle->setChecked(!on);
                 }
                 const QString text = QStringLiteral("设置失败：%1").arg(err);
                 if (m_status) m_status->setText(text);
                 Toast::show(this, text, true, 4000);
                 return;
               }
               m_featureEnabled = on;
               Toast::show(this,
                           on ? QStringLiteral("已开启固件版本管理")
                              : QStringLiteral("已关闭固件版本管理"));
               // 就地刷新：解锁/收敛“高级”，并刷新池列表，无需重进页面。
               loadFeature();
               load();
             });
}

void FirmwarePage::load() {
  if (!m_supported) return;
  setBusy(true);
  m_status->setText(QStringLiteral("读取中…"));
  const QString line = lineId();
  api()->get(QStringLiteral("firmware/state?line=%1").arg(line),
             [this](const QJsonDocument &doc, bool ok, const QString &err) {
               setBusy(false);
               if (!ok) {
                 m_status->setText(err);
                 refreshDetailButton();
                 return;
               }
               renderState(doc.object());
             });
}

void FirmwarePage::renderState(const QJsonObject &state) {
  m_state = state;
  const QJsonObject cfg = state.value(QStringLiteral("config")).toObject();
  const bool flashEnabled = cfg.value(QStringLiteral("flash_enabled")).toBool();
  m_flash->setChecked(flashEnabled);
  m_flashHint->hide();
  m_flashHint->setStyleSheet(QStringLiteral("color:#c62828;"));
  const QString bound = cfg.value(QStringLiteral("version")).toString();
  const QJsonObject pool = state.value(QStringLiteral("pool")).toObject();
  const QString warning = state.value(QStringLiteral("warning")).toString();
  m_status->setText(warning.isEmpty() ? QStringLiteral("已刷新") : warning);
  m_status->setStyleSheet(warning.isEmpty()
                              ? QString()
                              : QStringLiteral("color:#b26a00;"));

  m_version->clear();
  m_version->addItem(QString(), QString());
  for (auto it = pool.begin(); it != pool.end(); ++it) {
    const QJsonObject item = it.value().toObject();
    const QString level =
        item.value(QStringLiteral("identity")).toString(QStringLiteral("unknown"));
    const bool autoOk = item.value(QStringLiteral("eligible_auto")).toBool();
    const bool placeholder =
        item.value(QStringLiteral("is_test_placeholder")).toBool();
    m_version->addItem(
        placeholder
            ? QStringLiteral("%1 [测试占位]").arg(displayVersion(item, it.key()))
            : QStringLiteral("%1 [%2]").arg(displayVersion(item, it.key()),
                                              identityText(level, autoOk)),
        it.key());
    if (it.key() == bound) m_version->setCurrentIndex(m_version->count() - 1);
  }

  m_table->setRowCount(pool.size());
  int row = 0;
  for (auto it = pool.begin(); it != pool.end(); ++it, ++row) {
    const QJsonObject item = it.value().toObject();
    const QString version = it.key();
    const QString level =
        item.value(QStringLiteral("identity")).toString(QStringLiteral("unknown"));
    const bool autoOk = item.value(QStringLiteral("eligible_auto")).toBool();
    const bool placeholder =
        item.value(QStringLiteral("is_test_placeholder")).toBool();
    auto *versionItem = cell(displayVersion(item, version));
    versionItem->setData(Qt::UserRole, version);
    versionItem->setToolTip(version);
    m_table->setItem(row, 0, versionItem);
    m_table->setItem(row, 1,
                     cell(QStringLiteral("%1 MB")
                              .arg(item.value(QStringLiteral("size_mb")).toDouble(),
                                   0, 'f', 1)));
    auto *tag = cell(placeholder ? QStringLiteral("测试占位包")
                                 : identityText(level, autoOk));
    tag->setForeground(QColor(placeholder ? QStringLiteral("#c62828")
                                          : identityColor(level)));
    m_table->setItem(row, 2, tag);
    QStringList why = placeholder
                          ? QStringList{QStringLiteral(
                                "测试占位包，不可用于现场替换")}
                          : packageReasons(item);
    if (why.isEmpty()) {
      if (level == QStringLiteral("unknown"))
        why << QStringLiteral("缺少版本清单，需要人工确认");
      else if (level == QStringLiteral("attested"))
        why << QStringLiteral("已人工确认可用");
    }
    auto *reasonItem =
        cell(why.mid(0, 2).join(QStringLiteral("；")) +
             (why.size() > 2 ? QStringLiteral(" …") : QString()));
    reasonItem->setToolTip(why.join(QStringLiteral("\n")));
    m_table->setItem(row, 3, reasonItem);

    auto *ops = new QWidget(m_table);
    auto *lay = new QHBoxLayout(ops);
    lay->setContentsMargins(0, 0, 0, 0);
    lay->setSpacing(6);
    auto *dry = new QPushButton(QStringLiteral("校验"), ops);
    dry->setMinimumSize(96, 36);
    lay->addWidget(dry);
    auto *app = new QPushButton(QStringLiteral("应用"), ops);
    app->setMinimumSize(96, 36);
    const QString blocked = applyBlockedReason(version);
    const bool identityReady =
        level == QStringLiteral("ok") || level == QStringLiteral("attested");
    app->setEnabled(identityReady && blocked.isEmpty());
    if (!blocked.isEmpty()) app->setToolTip(blocked);
    else if (level == QStringLiteral("attested"))
      app->setToolTip(QStringLiteral("人工确认包：应用前需要填写允许未验证原因"));
    lay->addWidget(app);
    connect(app, &QPushButton::clicked, this,
            [this, version]() { applyVersion(version); });
    auto *del = new QPushButton(QStringLiteral("删除"), ops);
    del->setObjectName(QStringLiteral("danger"));
    del->setMinimumSize(96, 36);
    const QString deleteBlocked = deleteBlockedReason(item, version);
    del->setEnabled(deleteBlocked.isEmpty());
    if (!deleteBlocked.isEmpty()) del->setToolTip(deleteBlocked);
    else del->setToolTip(QStringLiteral("从固件池删除该版本（压缩包、meta 与索引行）"));
    lay->addWidget(del);
    connect(del, &QPushButton::clicked, this,
            [this, version]() { deleteVersion(version); });
    lay->addStretch(1);
    m_table->setCellWidget(row, 4, ops);
    connect(dry, &QPushButton::clicked, this, [this, version]() { dryRun(version); });
  }

  int selectRow = -1;
  for (int i = 0; i < m_table->rowCount(); ++i) {
    auto *v = m_table->item(i, 0);
    if (v && !bound.isEmpty() && v->data(Qt::UserRole).toString() == bound) {
      selectRow = i;
      break;
    }
  }
  if (selectRow < 0 && m_table->rowCount() > 0) selectRow = 0;
  if (selectRow >= 0) m_table->setCurrentCell(selectRow, 0);
  if (m_supported && selectRow >= 0) {
    auto *selected = m_table->item(selectRow, 0);
    const QString selectedVersion =
        selected ? selected->data(Qt::UserRole).toString() : QString();
    const QString blocked = applyBlockedReason(selectedVersion);
    if (!blocked.isEmpty()) {
      m_flashHint->setText(blocked);
      m_flashHint->show();
    }
  }
  refreshDetailButton();
}

void FirmwarePage::refreshDetailButton() {
  const int row = m_table->currentRow();
  auto *versionItem = row >= 0 ? m_table->item(row, 0) : nullptr;
  const bool valid = m_supported && versionItem;
  m_detail->setEnabled(valid);
  bool unknown = false;
  QString level;
  if (valid) {
    const QString version = versionItem->data(Qt::UserRole).toString();
    const QJsonObject pkg = m_state.value(QStringLiteral("pool"))
                                .toObject()
                                .value(version)
                                .toObject();
    level = pkg.value(QStringLiteral("identity")).toString(
        QStringLiteral("unknown"));
    unknown = level == QStringLiteral("unknown");
  }
  m_attest->setEnabled(valid && unknown);
  if (m_flashHint) {
    if (valid) {
      const QString blocked =
          applyBlockedReason(versionItem->data(Qt::UserRole).toString());
      if (!blocked.isEmpty()) {
        m_flashHint->setStyleSheet(QStringLiteral("color:#c62828;"));
        m_flashHint->setText(blocked);
        m_flashHint->show();
      } else if (level == QStringLiteral("attested")) {
        m_flashHint->setStyleSheet(QStringLiteral("color:#b26a00;"));
        m_flashHint->setText(
            QStringLiteral("该包为人工确认包：应用前需要确认未验证并填写原因。"));
        m_flashHint->show();
      } else {
        m_flashHint->hide();
      }
    } else {
      m_flashHint->hide();
    }
  }
}

void FirmwarePage::showPackageDetail() {
  const int row = m_table->currentRow();
  auto *versionItem = row >= 0 ? m_table->item(row, 0) : nullptr;
  if (!versionItem) return;
  const QString version = versionItem->data(Qt::UserRole).toString();
  const QJsonObject pkg = m_state.value(QStringLiteral("pool"))
                              .toObject()
                              .value(version)
                              .toObject();
  const QString level =
      pkg.value(QStringLiteral("identity")).toString(QStringLiteral("unknown"));
  const bool autoOk = pkg.value(QStringLiteral("eligible_auto")).toBool();
  QStringList shared;
  for (const QJsonValue &v :
       pkg.value(QStringLiteral("shared_lines")).toArray())
    shared << v.toString();
  QStringList reasons = packageReasons(pkg);
  if (reasons.isEmpty())
    reasons << QStringLiteral("校验通过，没有异常说明");

  QString manifest = pkg.value(QStringLiteral("release_version")).toString();
  const QString buildId = pkg.value(QStringLiteral("build_id")).toString();
  const QString buildTime = pkg.value(QStringLiteral("build_time")).toString();
  if (!buildId.isEmpty()) manifest += QStringLiteral(" / %1").arg(buildId);
  if (!buildTime.isEmpty()) manifest += QStringLiteral(" / %1").arg(buildTime);
  if (manifest.trimmed().isEmpty()) manifest = QStringLiteral("无");

  QString text;
  text += QStringLiteral("版本：%1\n").arg(displayVersion(pkg, version));
  text += QStringLiteral("文件名：%1\n").arg(version);
  text += QStringLiteral("大小：%1 MB\n")
              .arg(pkg.value(QStringLiteral("size_mb")).toDouble(), 0, 'f', 1);
  text += QStringLiteral("状态：%1\n").arg(identityText(level, autoOk));
  text += QStringLiteral("版本清单：%1\n").arg(manifest);
  text += QStringLiteral("共用产线：%1\n")
              .arg(shared.isEmpty() ? QStringLiteral("无") : shared.join(", "));
  const QString sha = pkg.value(QStringLiteral("sha256")).toString();
  if (!sha.isEmpty()) text += QStringLiteral("SHA256：%1\n").arg(sha);
  text += QStringLiteral("\n校验说明：\n- %1").arg(reasons.join(QStringLiteral("\n- ")));

  QDialog dlg(this);
  dlg.setWindowTitle(QStringLiteral("固件详情"));
  dlg.resize(620, 460);
  auto *lay = new QVBoxLayout(&dlg);
  auto *body = new QLabel(text, &dlg);
  body->setWordWrap(true);
  body->setTextInteractionFlags(Qt::TextSelectableByMouse);
  body->setAlignment(Qt::AlignTop | Qt::AlignLeft);
  lay->addWidget(body, 1);
  auto *box = new QDialogButtonBox(QDialogButtonBox::Close, &dlg);
  if (auto *closeBtn = box->button(QDialogButtonBox::Close))
    closeBtn->setText(QStringLiteral("关闭"));
  connect(box, &QDialogButtonBox::rejected, &dlg, &QDialog::reject);
  connect(box, &QDialogButtonBox::accepted, &dlg, &QDialog::accept);
  lay->addWidget(box);
  dlg.exec();
}

void FirmwarePage::showDetail(const QJsonObject &doc, const QString &fallback,
                              bool ok) {
  Q_UNUSED(doc);
  if (!ok) {
    showWorkerError(this, QStringLiteral("固件升级"), fallback);
    return;
  }
  emit statusMessage(QStringLiteral("操作成功"), false);
  load();
}

void FirmwarePage::dryRun(const QString &version) {
  if (!m_supported) return;
  setBusy(true);
  auto *progress = new QProgressDialog(this);
  progress->setWindowTitle(QStringLiteral("正在校验固件包"));
  progress->setLabelText(
      QStringLiteral("正在解压并校验，1.4G 包约 1 分钟，请勿断电…"));
  progress->setRange(0, 0);
  progress->setCancelButton(nullptr);
  progress->setWindowModality(Qt::WindowModal);
  progress->setMinimumDuration(0);
  progress->setAutoClose(false);
  progress->setAutoReset(false);
  progress->setMinimumWidth(460);
  progress->show();
  auto *tick = new QTimer(progress);
  const QDateTime started = QDateTime::currentDateTime();
  connect(tick, &QTimer::timeout, progress, [progress, started]() {
    const qint64 secs = started.secsTo(QDateTime::currentDateTime());
    progress->setLabelText(
        QStringLiteral("正在解压并校验，1.4G 包约 1 分钟，请勿断电…\n"
                       "已等待 %1 秒").arg(secs));
  });
  tick->start(1000);

  api()->post(QStringLiteral("firmware/apply"),
              QJsonObject{{QStringLiteral("line"), lineId()},
                          {QStringLiteral("version"), version},
                          {QStringLiteral("dry_run"), true}},
              [this, progress, tick](const QJsonDocument &doc, bool ok,
                                     const QString &err) {
                tick->stop();
                progress->close();
                progress->deleteLater();
                setBusy(false);
                if (!ok) {
                  showWorkerError(this, QStringLiteral("校验失败"),
                                  detailText(doc, err));
                  return;
                }
                const QJsonObject d =
                    doc.object().value(QStringLiteral("data")).toObject();
                const QString level =
                    d.value(QStringLiteral("identity")).toString();
                QMessageBox::information(
                    this, QStringLiteral("校验完成"),
                    QStringLiteral("结果：%1\nMD5：%2\n文件数：%3")
                        .arg(level.isEmpty() ? QStringLiteral("未返回")
                                             : identityText(level, false),
                             d.value(QStringLiteral("md5_ok")).toBool()
                                 ? QStringLiteral("通过")
                                 : QStringLiteral("未通过"),
                             QString::number(d.value(QStringLiteral("entries")).toInt())));
                load();
              });
}

void FirmwarePage::attest(const QString &version) {
  if (!m_supported) return;
  bool ok = false;
  const QString reason = QInputDialog::getText(
      this, QStringLiteral("确认未验证固件"),
      QStringLiteral("%1 没有版本清单，确认它属于 %2 并填写原因：")
          .arg(version, lineId()),
      QLineEdit::Normal,
      QStringLiteral("官方发布包，无版本清单"), &ok);
  if (!ok || reason.trimmed().isEmpty()) return;
  setBusy(true);
  api()->post(QStringLiteral("firmware/apply"),
              QJsonObject{{QStringLiteral("line"), lineId()},
                          {QStringLiteral("version"), version},
                          {QStringLiteral("dry_run"), true},
                          {QStringLiteral("allow_unverified"), true},
                          {QStringLiteral("reason"), reason.trimmed()},
                          {QStringLiteral("operator"), m_operator->text()}},
              [this](const QJsonDocument &doc, bool okd, const QString &err) {
                setBusy(false);
                if (!okd) {
                  showWorkerError(this, QStringLiteral("确认失败"),
                                  detailText(doc, err));
                  return;
                }
                load();
              });
}

void FirmwarePage::applyVersion(const QString &version) {
  if (!m_supported) return;
  const QString blocked = applyBlockedReason(version);
  if (!blocked.isEmpty()) {
    QMessageBox::information(this, QStringLiteral("应用前置检查未通过"),
                             blocked);
    return;
  }
  const QJsonObject pkg = m_state.value(QStringLiteral("pool"))
                              .toObject()
                              .value(version)
                              .toObject();
  const QString level =
      pkg.value(QStringLiteral("identity")).toString(QStringLiteral("unknown"));
  QString applyReason;
  if (level == QStringLiteral("attested")) {
    bool ok = false;
    applyReason = QInputDialog::getText(
        this, QStringLiteral("人工确认包应用"),
        QStringLiteral("%1 是人工确认可用的包，应用时会按人工确认方式放行。"
                       "请填写原因：").arg(version),
        QLineEdit::Normal,
        QStringLiteral("上料前已确认，工单允许"), &ok);
    if (!ok || applyReason.trimmed().isEmpty()) return;
  }
  if (QMessageBox::question(
          this, QStringLiteral("确认应用"),
          QStringLiteral("将 %1 应用到 %2 的 TFTP 根目录（保留 oem_* 与压缩包）？")
              .arg(version, lineId())) != QMessageBox::Yes)
    return;
  setBusy(true);
  QProgressDialog *progress = makeElapsedProgress(
      this, QStringLiteral("正在替换固件"),
      QStringLiteral("正在解压并写入 TFTP 根，1.4G 包约 1 分钟，请勿断电…"));
  QJsonObject body{
      {QStringLiteral("line"), lineId()},
      {QStringLiteral("version"), version},
      {QStringLiteral("dry_run"), false},
      {QStringLiteral("operator"), m_operator->text()}};
  if (level == QStringLiteral("attested")) {
    body[QStringLiteral("allow_unverified")] = true;
    body[QStringLiteral("reason")] = applyReason.trimmed();
  }
  api()->post(QStringLiteral("firmware/apply"), body,
              [this, version, progress](const QJsonDocument &doc, bool ok,
                                        const QString &err) {
                finishElapsedProgress(progress);
                setBusy(false);
                if (!ok) {
                  const QString detail = detailText(doc, err);
                  if (detail.contains(QStringLiteral("未开启烧录")) ||
                      detail.contains(QStringLiteral("配置绑定的版本"))) {
                    const QString hint = applyBlockedReason(version);
                    QMessageBox::information(
                        this, QStringLiteral("需要先配置烧录"),
                        hint.isEmpty()
                            ? QStringLiteral("后端拒绝应用：请先在“产线设置”中"
                                             "允许本线烧录并绑定当前版本，保存后再试。")
                            : hint);
                    load();
                  } else if (detail.contains(QStringLiteral("unverified_package")) ||
                             detail.contains(QStringLiteral("identity=suspect"))) {
                    QMessageBox::information(
                        this, QStringLiteral("固件身份未通过"),
                        QStringLiteral("该包未通过身份校验：请先“校验”，"
                                       "并在“产线设置”里确认可用后再应用；"
                                       "人工确认包应用时需要允许未验证并填写原因。"));
                    load();
                  } else if (detail.contains(QStringLiteral("运行中任务")) ||
                             detail.contains(QStringLiteral("有运行中"))) {
                    QMessageBox::information(
                        this, QStringLiteral("当前产线忙"),
                        QStringLiteral("当前产线有运行中任务，暂不能应用。"
                                       "请等任务结束后刷新再试。"));
                  } else if (detail.contains(QStringLiteral("版本管理未启用")) ||
                             detail.contains(QStringLiteral("version_management"))) {
                    QMessageBox::information(
                        this, QStringLiteral("固件版本管理未启用"),
                        QStringLiteral("请先在“产线设置”里打开固件版本管理功能开关，"
                                       "再应用固件。"));
                  } else {
                    showWorkerError(this, QStringLiteral("应用失败"), detail);
                  }
                  return;
                }
                load();
              });
}

void FirmwarePage::deleteVersion(const QString &version) {
  if (!m_supported) return;
  const QJsonObject pkg = m_state.value(QStringLiteral("pool"))
                              .toObject()
                              .value(version)
                              .toObject();
  const QString blocked = deleteBlockedReason(pkg, version);
  if (!blocked.isEmpty()) {
    QMessageBox::information(this, QStringLiteral("删除前置检查未通过"),
                             blocked);
    return;
  }
  QStringList shared;
  for (const QJsonValue &v :
       pkg.value(QStringLiteral("shared_lines")).toArray()) {
    const QString line = v.toString();
    if (!line.isEmpty() && line != lineId() && !shared.contains(line))
      shared << line;
  }
  for (const QJsonValue &v :
       pkg.value(QStringLiteral("shared_with")).toArray()) {
    const QString path = v.toString();
    if (!path.isEmpty() && !shared.contains(path)) shared << path;
  }
  const QString sharedText =
      shared.isEmpty()
          ? QString()
          : QStringLiteral("\n共享信息：仍被 %1 共享（只删除本线路径）")
                .arg(shared.join(QStringLiteral("；")));
  const double sizeMb = pkg.value(QStringLiteral("size_mb")).toDouble();
  const QString message =
      QStringLiteral("将从 %1 固件池移除 %2（%3 MB）%4。\n"
                     "会删除该版本压缩包、meta 与索引行；"
                     "不影响 TFTP 根、其他版本与 oem_*。继续？")
          .arg(lineId(), version)
          .arg(sizeMb, 0, 'f', 1)
          .arg(sharedText);
  QMessageBox confirm(QMessageBox::Warning, QStringLiteral("确认删除固件包"),
                      message, QMessageBox::Yes | QMessageBox::No, this);
  confirm.setDefaultButton(QMessageBox::No);
  confirm.setButtonText(QMessageBox::Yes, QStringLiteral("删除"));
  confirm.setButtonText(QMessageBox::No, QStringLiteral("取消"));
  if (confirm.exec() != QMessageBox::Yes) return;
  setBusy(true);
  const QString path = QStringLiteral("firmware/pool/%1/%2?operator=%3&reason=%4")
                           .arg(QString::fromLatin1(QUrl::toPercentEncoding(lineId())),
                                QString::fromLatin1(QUrl::toPercentEncoding(version)),
                                QString::fromLatin1(QUrl::toPercentEncoding(m_operator->text())),
                                QString::fromLatin1(QUrl::toPercentEncoding(QStringLiteral("Qt 手动删除"))));
  api()->del(path, [this, version](const QJsonDocument &doc, bool ok,
                                   const QString &err) {
    setBusy(false);
    if (!ok) {
      const QString detail = detailText(doc, err);
      QString friendly;
      if (detail.contains(QStringLiteral("绑定")))
        friendly = QStringLiteral("该版本正被产线绑定，不能删除；请先解绑/修改配置后再试。");
      else if (detail.contains(QStringLiteral("apply")) ||
               detail.contains(QStringLiteral("已应用到")))
        friendly = QStringLiteral("该版本已 apply，不能删除；请先 clean/解除 apply 后再试。");
      else if (detail.contains(QStringLiteral("没有该版本")) ||
               detail.contains(QStringLiteral("不存在")))
        friendly = QStringLiteral("固件池里没有该版本（可能已被删除），请刷新列表。");
      else if (detail.contains(QStringLiteral("运行中任务")) ||
               detail.contains(QStringLiteral("有运行中")))
        friendly = QStringLiteral("当前产线有运行中任务，暂不能删除；请等任务结束再试。");
      else if (detail.contains(QStringLiteral("版本管理未启用")))
        friendly = QStringLiteral("固件版本管理未启用：请先在“产线设置”里打开功能开关。");
      else if (detail.contains(QStringLiteral("非法")))
        friendly = QStringLiteral("参数非法：产品线或版本名不正确。");
      else
        friendly = QStringLiteral("删除失败，请刷新后重试；如仍失败请上报产线负责人。");
      QMessageBox box(QMessageBox::Warning, QStringLiteral("删除失败"),
                      friendly, QMessageBox::Ok, this);
      box.setDetailedText(detail);
      box.exec();
      return;
    }
    const QJsonObject data = doc.object().value(QStringLiteral("data")).toObject();
    const QString deletedVersion =
        data.value(QStringLiteral("version")).toString(version);
    const qint64 removedBytes =
        static_cast<qint64>(data.value(QStringLiteral("removed_bytes")).toDouble());
    const int indexRemoved = data.value(QStringLiteral("index_removed")).toInt();
    QStringList warns;
    for (const QJsonValue &v : data.value(QStringLiteral("warnings")).toArray())
      warns << v.toString();
    const QString note = data.value(QStringLiteral("note")).toString();
    QString message2 = QStringLiteral("已删除 %1（%2 字节，索引行 %3）")
                           .arg(deletedVersion)
                           .arg(removedBytes)
                           .arg(indexRemoved);
    if (!note.isEmpty()) message2 += QStringLiteral("；%1").arg(note);
    if (!warns.isEmpty())
      message2 += QStringLiteral("；注意：%1").arg(warns.join(QStringLiteral("；")));
    m_status->setText(message2);
    emit statusMessage(message2, false);
    if (m_version) {
      const int idx = m_version->findData(version);
      if (idx >= 0) m_version->setCurrentIndex(0);
    }
    load();
  });
}

void FirmwarePage::saveConfig() {
  if (!m_supported) return;
  const QString selectedVersion = m_version->currentData().toString();
  if (m_flash->isChecked() && selectedVersion.isEmpty()) {
    QMessageBox::information(
        this, QStringLiteral("请选择本线使用版本"),
        QStringLiteral("开启“允许本线烧录固件”前，请先在“本线使用版本”里"
                       "选择要应用的包。"));
    return;
  }
  QString reason;
  if (m_allow->isChecked()) {
    if (QMessageBox::question(
            this, QStringLiteral("再次确认允许使用未验证固件"),
            QStringLiteral("未校验的固件可能损坏或不属于当前产线，确认允许？")) !=
        QMessageBox::Yes) {
      QSignalBlocker blocker(m_allow);
      m_allow->setChecked(false);
      return;
    }
    bool ok = false;
    reason = QInputDialog::getText(
        this, QStringLiteral("允许使用未验证固件"),
        QStringLiteral("人工确认包需要填写原因："),
        QLineEdit::Normal, QString(), &ok);
    if (!ok || reason.trimmed().isEmpty()) {
      QSignalBlocker blocker(m_allow);
      m_allow->setChecked(false);
      return;
    }
  }
  setBusy(true);
  const QString version = selectedVersion;
  api()->put(QStringLiteral("firmware/config"),
             QJsonObject{{QStringLiteral("line"), lineId()},
                         {QStringLiteral("flash_enabled"), m_flash->isChecked()},
                         {QStringLiteral("version"), version},
                         {QStringLiteral("verify_work_order_fw"), true},
                         {QStringLiteral("operator"), m_operator->text()},
                         {QStringLiteral("allow_unverified"), m_allow->isChecked()},
                         {QStringLiteral("reason"), reason}},
             [this](const QJsonDocument &doc, bool ok, const QString &err) {
               setBusy(false);
               if (!ok) {
                 showWorkerError(this, QStringLiteral("保存失败"),
                                 detailText(doc, err));
                 return;
               }
               // 未验证放行只对本次保存有效，避免下次误带 allow_unverified。
               {
                 QSignalBlocker blocker(m_allow);
                 m_allow->setChecked(false);
               }
               load();
             });
}

void FirmwarePage::cleanRoot() {
  if (!m_supported) return;
  // P1（2026-12-28 17:22 SE13 清理事件）：清理/卸载固件属于不可逆操作，
  // 二次确认必须给出线 / 版本 / 文件数 / 总字节，并写明重刷需重新准备。
  const QJsonObject cfg = m_state.value(QStringLiteral("config")).toObject();
  const QJsonObject root = m_state.value(QStringLiteral("root")).toObject();
  const QJsonObject applied = root.value(QStringLiteral("applied")).toObject();
  const bool flashEnabled =
      cfg.value(QStringLiteral("flash_enabled")).toBool();
  const QString bound = cfg.value(QStringLiteral("version")).toString();
  const QString appliedVersion =
      applied.value(QStringLiteral("version")).toString();
  QString versionText = bound.isEmpty() ? QStringLiteral("（未绑定版本）") : bound;
  if (!appliedVersion.isEmpty() && appliedVersion != bound) {
    versionText += QStringLiteral("（已应用 %1）").arg(appliedVersion);
  }
  const bool haveRoot = root.contains(QStringLiteral("files"));
  const QString filesText =
      haveRoot ? QString::number(root.value(QStringLiteral("files")).toInt())
               : QStringLiteral("未知（请先刷新）");
  const qint64 bytes =
      static_cast<qint64>(root.value(QStringLiteral("bytes")).toDouble());
  const QString bytesText = haveRoot
      ? QStringLiteral("%1 字节（约 %2 MB）")
            .arg(bytes)
            .arg(bytes / 1048576.0, 0, 'f', 1)
      : QStringLiteral("未知（请先刷新）");
  const QString consequence = flashEnabled
      ? QStringLiteral("本线已开烧录：保留烧录包，仅清除已应用标记与临时目录。")
      : QStringLiteral("本线未开烧录：会删除 TFTP 根内的烧录包文件。");
  const QString summaryText = QStringLiteral(
      "线：%1\n"
      "版本：%2\n"
      "文件数：%3\n"
      "总字节：%4\n\n"
      "删除后如要烧录需重新准备（分钟级）。\n"
      "%5\n"
      "oem_*.bin / config.txt / fw_version.json 永不删除。")
      .arg(lineId(), versionText, filesText, bytesText, consequence);

  QMessageBox first(QMessageBox::Question, QStringLiteral("确认清理"),
                    QStringLiteral("清理 %1 的 TFTP 根目录？").arg(lineId()),
                    QMessageBox::Yes | QMessageBox::No, this);
  first.setDefaultButton(QMessageBox::No);
  if (first.exec() != QMessageBox::Yes) return;

  QMessageBox second(QMessageBox::Warning,
                     QStringLiteral("再次确认：清理/卸载固件"), summaryText,
                     QMessageBox::Yes | QMessageBox::No, this);
  second.setDefaultButton(QMessageBox::No);
  second.setButtonText(QMessageBox::Yes, QStringLiteral("确认清理"));
  if (second.exec() != QMessageBox::Yes) return;
  setBusy(true);
  QProgressDialog *progress = makeElapsedProgress(
      this, QStringLiteral("正在清理 TFTP 根"),
      QStringLiteral("正在删除 TFTP 根目录中的固件文件，请勿断电…"));
  api()->post(QStringLiteral("firmware/clean"),
              QJsonObject{{QStringLiteral("line"), lineId()},
                          {QStringLiteral("operator"), m_operator->text()}},
              [this, progress](const QJsonDocument &doc, bool ok,
                               const QString &err) {
                finishElapsedProgress(progress);
                setBusy(false);
                if (!ok) {
                  showWorkerError(this, QStringLiteral("清理失败"),
                                  detailText(doc, err));
                  return;
                }
                load();
              });
}


void FirmwarePage::openUsbImport() {
  auto *dlg = new QDialog(this);
  dlg->setAttribute(Qt::WA_DeleteOnClose, true);
  dlg->setWindowTitle(QStringLiteral("U 盘 / SD 固件导入"));
  dlg->resize(760, 520);
  auto *lay = new QVBoxLayout(dlg);

  auto *top = new QHBoxLayout();
  auto *dev = new QComboBox(dlg);
  dev->setMinimumWidth(300);
  auto *mount = new QPushButton(QStringLiteral("挂载(只读)"), dlg);
  auto *browse = new QPushButton(QStringLiteral("浏览"), dlg);
  auto *import = new QPushButton(QStringLiteral("导入选中"), dlg);
  auto *umount = new QPushButton(QStringLiteral("卸载"), dlg);
  top->addWidget(new QLabel(QStringLiteral("设备"), dlg));
  top->addWidget(dev, 1);
  top->addWidget(mount);
  top->addWidget(browse);
  top->addWidget(import);
  top->addWidget(umount);
  lay->addLayout(top);

  auto *table = new QTableWidget(0, 3, dlg);
  // 选择列放最前，紧贴文件名：原来的“选择”在最右且要精确点到小方块，
  // 现场只会点文件名，表现为“能看到文件但选不了”。
  table->setHorizontalHeaderLabels(
      {QStringLiteral("选择"), QStringLiteral("文件"), QStringLiteral("大小")});
  table->verticalHeader()->setVisible(false);
  table->horizontalHeader()->setStretchLastSection(false);
  table->horizontalHeader()->setSectionResizeMode(0, QHeaderView::Fixed);
  table->setColumnWidth(0, 64);
  table->horizontalHeader()->setSectionResizeMode(1, QHeaderView::Stretch);
  table->horizontalHeader()->setSectionResizeMode(2, QHeaderView::Fixed);
  table->setColumnWidth(2, 110);
  lay->addWidget(table, 1);
  auto *status = new QLabel(QStringLiteral("选择设备后先挂载"), dlg);
  lay->addWidget(status);

  api()->get(QStringLiteral("firmware/import/devices"),
             [dev, status](const QJsonDocument &doc, bool ok, const QString &err) {
               if (!ok) { status->setText(err); return; }
               const QJsonArray items =
                   doc.object().value(QStringLiteral("devices")).toArray();
               dev->clear();
               for (const QJsonValue &v : items) {
                 const QJsonObject d = v.toObject();
                 dev->addItem(QStringLiteral("%1 %2 %3G")
                                  .arg(d.value(QStringLiteral("device")).toString(),
                                       d.value(QStringLiteral("label")).toString())
                                  .arg(d.value(QStringLiteral("size")).toDouble() /
                                           1073741824.0, 0, 'f', 1),
                              d.value(QStringLiteral("device")).toString());
               }
               status->setText(items.isEmpty() ? QStringLiteral("没有可移动设备")
                                               : QStringLiteral("请先挂载"));
             });

  // 勾选/汇总：整行点击即切换（itemClicked），不要求精确点到勾选框。
  auto updateSel = [table, status]() {
    int n = 0;
    double bytes = 0;
    for (int row = 0; row < table->rowCount(); ++row) {
      auto *chk = table->item(row, 0);
      if (chk && (chk->flags() & Qt::ItemIsUserCheckable) &&
          chk->checkState() == Qt::Checked) {
        ++n;
        bytes += chk->data(Qt::UserRole + 1).toDouble();
      }
    }
    status->setText(
        n == 0 ? QStringLiteral("共 %1 个文件，已选 0 个").arg(table->rowCount())
               : QStringLiteral("共 %1 个文件，已选 %2 个 / 合计 %3 MB")
                     .arg(table->rowCount())
                     .arg(n)
                     .arg(bytes / 1048576.0, 0, 'f', 1));
  };
  connect(table, &QTableWidget::itemClicked, this,
          [table, updateSel](QTableWidgetItem *it) {
            if (!it) return;
            auto *chk = table->item(it->row(), 0);
            if (!chk || !(chk->flags() & Qt::ItemIsUserCheckable)) return;
            chk->setCheckState(chk->checkState() == Qt::Checked ? Qt::Unchecked
                                                                : Qt::Checked);
            updateSel();
          });

  auto browseNow = [this, dev, table, status, updateSel]() {
    const QString device = dev->currentData().toString();
    if (device.isEmpty()) return;
    api()->get(QStringLiteral("firmware/import/files?device=%1&path=/")
                   .arg(QString::fromUtf8(QUrl::toPercentEncoding(device))),
               [table, status, updateSel](const QJsonDocument &doc, bool ok,
                                          const QString &err) {
                 if (!ok) { status->setText(err); return; }
                 const QJsonArray files =
                     doc.object().value(QStringLiteral("items")).toArray();
                 table->setRowCount(0);
                 for (const QJsonValue &v : files) {
                   const QJsonObject f = v.toObject();
                   if (f.value(QStringLiteral("is_dir")).toBool()) continue;
                   const int row = table->rowCount();
                   table->insertRow(row);
                   const QString name =
                       f.value(QStringLiteral("name")).toString();
                   const double sizeBytes =
                       f.value(QStringLiteral("size")).toDouble();
                   const bool selectable =
                       f.value(QStringLiteral("selectable")).toBool();
                   // 不可选时必须说明原因：只把勾选框置灰，现场只会认为“坏了”。
                   QString reason;
                   if (!selectable) {
                     const QString lower = name.toLower();
                     const bool okSuffix =
                         lower.endsWith(QStringLiteral(".tgz")) ||
                         lower.endsWith(QStringLiteral(".tar.gz")) ||
                         lower.endsWith(QStringLiteral(".tar"));
                     reason = okSuffix
                                  ? QStringLiteral("超过 8GB")
                                  : QStringLiteral("后缀不支持（仅 .tgz/.tar.gz/.tar）");
                   }
                   auto *chk = new QTableWidgetItem();
                   if (selectable) {
                     chk->setFlags(Qt::ItemIsUserCheckable |
                                   Qt::ItemIsEnabled | Qt::ItemIsSelectable);
                     chk->setCheckState(Qt::Unchecked);
                   } else {
                     chk->setFlags(Qt::NoItemFlags);
                     chk->setToolTip(reason);
                   }
                   chk->setData(Qt::UserRole,
                                f.value(QStringLiteral("path")).toString());
                   chk->setData(Qt::UserRole + 1, sizeBytes);
                   table->setItem(row, 0, chk);
                   QString nameText = name;
                   if (!reason.isEmpty())
                     nameText += QStringLiteral("  （%1）").arg(reason);
                   auto *nameItem = cell(nameText);
                   if (!reason.isEmpty()) {
                     nameItem->setForeground(QColor(150, 150, 150));
                     nameItem->setToolTip(reason);
                   }
                   table->setItem(row, 1, nameItem);
                   table->setItem(
                       row, 2,
                       cell(QStringLiteral("%1 MB").arg(sizeBytes / 1048576.0, 0,
                                                        'f', 1)));
                 }
                 updateSel();
               });
  };

  connect(mount, &QPushButton::clicked, this, [this, dev, status, browseNow]() {
    const QString device = dev->currentData().toString();
    if (device.isEmpty()) return;
    status->setText(QStringLiteral("挂载中…"));
    api()->post(QStringLiteral("firmware/import/mount"),
                QJsonObject{{QStringLiteral("device"), device}},
                [status, browseNow](const QJsonDocument &doc, bool ok,
                                    const QString &err) {
                  if (!ok) { status->setText(err); return; }
                  const QJsonObject d =
                      doc.object().value(QStringLiteral("data")).toObject();
                  status->setText(QStringLiteral("已挂载 %1")
                                      .arg(d.value(QStringLiteral("mountpoint")).toString()));
                  browseNow();
                });
  });
  connect(browse, &QPushButton::clicked, this, browseNow);
  connect(umount, &QPushButton::clicked, this,
          [this, dev, status, umount, dlg]() {
            const QString device = dev->currentData().toString();
            if (device.isEmpty()) {
              status->setText(QStringLiteral("请选择设备"));
              return;
            }
            runAction(umount, QStringLiteral("卸载中…"),
                      QStringLiteral("已卸载"), dlg,
                      [this, device, status](ActionDone done) {
                        api()->post(
                            QStringLiteral("firmware/import/umount"),
                            QJsonObject{{QStringLiteral("device"), device}},
                            [status, done](const QJsonDocument &, bool ok,
                                           const QString &err) {
                              if (!ok) {
                                done(false, err);
                                return;
                              }
                              status->setText(QStringLiteral("已卸载"));
                              done(true, QString());
                            });
                      },
                      QStringLiteral("卸载失败"));
          });

  auto job = std::make_shared<QString>();
  connect(import, &QPushButton::clicked, this,
          [this, dev, table, status, job, import, dlg]() {
            QStringList files;
            for (int row = 0; row < table->rowCount(); ++row) {
              auto *chk = table->item(row, 0);
              if (chk && (chk->flags() & Qt::ItemIsUserCheckable) &&
                  chk->checkState() == Qt::Checked)
                files << chk->data(Qt::UserRole).toString();
            }
            if (files.isEmpty()) { status->setText(QStringLiteral("先勾选文件")); return; }
            QJsonArray arr;
            for (const QString &f : files) arr.append(f);
            runAction(
                import, QStringLiteral("导入中…"),
                QStringLiteral("导入任务已结束"), dlg,
                [this, dev, status, job, arr](ActionDone done) {
                  api()->post(
                      QStringLiteral("firmware/import"),
                      QJsonObject{{QStringLiteral("line"), lineId()},
                                  {QStringLiteral("device"),
                                   dev->currentData().toString()},
                                  {QStringLiteral("files"), arr},
                                  {QStringLiteral("reason"), QStringLiteral("U盘导入")},
                                  {QStringLiteral("operator"), m_operator->text()}},
                      [this, status, job, done](const QJsonDocument &doc, bool ok,
                                                const QString &err) {
                        if (!ok) {
                          done(false, err);
                          return;
                        }
                        *job = doc.object().value(QStringLiteral("data"))
                                   .toObject()
                                   .value(QStringLiteral("job_id"))
                                   .toString();
                        status->setText(QStringLiteral("导入中… %1").arg(*job));
                        auto *timer = new QTimer(this);
                        timer->setInterval(1000);
                        connect(timer, &QTimer::timeout, this,
                                [this, status, job, timer, done]() {
                                  api()->get(
                                      QStringLiteral("firmware/import/jobs/%1").arg(*job),
                                      [this, status, timer, done](
                                          const QJsonDocument &d, bool okd,
                                          const QString &e) {
                                        if (!okd) {
                                          timer->stop();
                                          status->setText(e);
                                          done(false, e);
                                          return;
                                        }
                                        const QJsonObject j =
                                            d.object().value(QStringLiteral("data")).toObject();
                                        status->setText(
                                            QStringLiteral("%1 %2 %3%")
                                                .arg(j.value(QStringLiteral("state")).toString(),
                                                     j.value(QStringLiteral("stage")).toString())
                                                .arg(j.value(QStringLiteral("progress")).toDouble(), 0, 'f', 1));
                                        const QString st =
                                            j.value(QStringLiteral("state")).toString();
                                        if (st == QStringLiteral("success") ||
                                            st == QStringLiteral("failed") ||
                                            st == QStringLiteral("cancelled")) {
                                          timer->stop();
                                          if (st == QStringLiteral("success")) {
                                            load();
                                            done(true, QString());
                                          } else if (st == QStringLiteral("failed")) {
                                            done(false,
                                                 j.value(QStringLiteral("error"))
                                                     .toString());
                                          } else {
                                            done(true, QString());
                                          }
                                        }
                                      });
                                });
                        timer->start();
                      });
                },
                QStringLiteral("导入失败"), 0);
          });
  auto *buttons = new QDialogButtonBox(QDialogButtonBox::Close, dlg);
  connect(buttons, &QDialogButtonBox::rejected, dlg, &QDialog::reject);
  lay->addWidget(buttons);
  dlg->open();
}

void FirmwarePage::openRemoteImport() {
  auto *dlg = new QDialog(this);
  dlg->setAttribute(Qt::WA_DeleteOnClose, true);
  dlg->setWindowTitle(QStringLiteral("dfss 远程导入"));
  dlg->resize(760, 260);
  auto *lay = new QVBoxLayout(dlg);
  auto *url = new QLineEdit(
      QStringLiteral("open@sophgo.com:product-test/images/%1/tftp.tgz").arg(lineId()),
      dlg);
  auto *server = new QComboBox(dlg);
  server->addItem(QStringLiteral("3 · 172.26.166.163"), 3);
  server->addItem(QStringLiteral("0 · 172.26.175.10"), 0);
  server->addItem(QStringLiteral("4 · 106.38.208.114"), 4);
  auto *reason = new QLineEdit(QStringLiteral("dfss 远程导入"), dlg);
  auto *start = new QPushButton(QStringLiteral("开始下载"), dlg);
  auto *cancel = new QPushButton(QStringLiteral("取消任务"), dlg);
  auto *status = new QLabel(QStringLiteral("就绪"), dlg);
  status->setWordWrap(true);
  auto *form = new QFormLayout();
  form->addRow(QStringLiteral("URL"), url);
  form->addRow(QStringLiteral("服务器"), server);
  form->addRow(QStringLiteral("原因"), reason);
  lay->addLayout(form);
  auto *row = new QHBoxLayout();
  row->addWidget(start); row->addWidget(cancel); row->addStretch(1);
  lay->addLayout(row);
  lay->addWidget(status);

  auto job = std::make_shared<QString>();
  auto pendingDone = std::make_shared<ActionDone>();
  auto *timer = new QTimer(dlg);
  timer->setInterval(1000);
  connect(timer, &QTimer::timeout, dlg,
          [this, status, job, timer, pendingDone]() {
    if (job->isEmpty()) return;
    api()->get(QStringLiteral("firmware/import/jobs/%1").arg(*job),
               [this, status, timer, pendingDone](const QJsonDocument &doc,
                                                  bool ok, const QString &err) {
                 if (!ok) {
                   timer->stop();
                   status->setText(err);
                   if (*pendingDone) {
                     (*pendingDone)(false, err);
                     *pendingDone = ActionDone();
                   }
                   return;
                 }
                 const QJsonObject j =
                     doc.object().value(QStringLiteral("data")).toObject();
                 status->setText(
                     QStringLiteral("%1 / %2 · %3 MB / %4 MB · %5 MB/s · %6%")
                         .arg(j.value(QStringLiteral("state")).toString(),
                              j.value(QStringLiteral("stage")).toString())
                         .arg(j.value(QStringLiteral("bytes")).toDouble() / 1048576.0,
                              0, 'f', 1)
                         .arg(j.value(QStringLiteral("total_bytes")).toDouble() / 1048576.0,
                              0, 'f', 1)
                         .arg(j.value(QStringLiteral("speed_bps")).toDouble() / 1048576.0,
                              0, 'f', 2)
                         .arg(j.value(QStringLiteral("progress")).toDouble(), 0, 'f', 1));
                 const QString st = j.value(QStringLiteral("state")).toString();
                 if (st == QStringLiteral("success") ||
                     st == QStringLiteral("failed") ||
                     st == QStringLiteral("cancelled")) {
                   timer->stop();
                   if (st == QStringLiteral("success")) load();
                   if (*pendingDone) {
                     if (st == QStringLiteral("failed")) {
                       (*pendingDone)(
                           false,
                           QStringLiteral("HTTP 200: 下载任务失败：%1")
                               .arg(j.value(QStringLiteral("error"))
                                        .toString()));
                     } else {
                       (*pendingDone)(true, QString());
                     }
                     *pendingDone = ActionDone();
                   }
                 }
               });
  });
  connect(start, &QPushButton::clicked, this,
          [this, url, server, reason, status, job, timer, start, dlg,
           pendingDone]() {
            if (url->text().trimmed().isEmpty()) {
              status->setText(QStringLiteral("请输入下载地址"));
              return;
            }
            runAction(
                start, QStringLiteral("下载中…"),
                QStringLiteral("下载任务已结束"), dlg,
                [this, url, server, reason, status, job, timer,
                 pendingDone](ActionDone done) {
                  *pendingDone = done;
                  api()->post(
                      QStringLiteral("firmware/import/remote"),
                      QJsonObject{{QStringLiteral("line"), lineId()},
                                  {QStringLiteral("url"), url->text().trimmed()},
                                  {QStringLiteral("reason"), reason->text()},
                                  {QStringLiteral("operator"), m_operator->text()},
                                  {QStringLiteral("force_server"),
                                   server->currentData().toInt()}},
                      [status, job, timer, pendingDone, done](
                          const QJsonDocument &doc, bool ok,
                          const QString &err) {
                        if (!ok) {
                          *pendingDone = ActionDone();
                          done(false, err);
                          return;
                        }
                        *job = doc.object().value(QStringLiteral("data"))
                                   .toObject()
                                   .value(QStringLiteral("job_id"))
                                   .toString();
                        if (job->isEmpty()) {
                          *pendingDone = ActionDone();
                          done(false,
                               QStringLiteral("下载任务缺少 job_id"));
                          return;
                        }
                        status->setText(
                            QStringLiteral("任务 %1 已启动").arg(*job));
                        timer->start();
                        // 长任务：按钮保持“下载中…”，等 job 终态再 done()。
                      });
                },
                QStringLiteral("启动失败"), 0);
          });
  connect(cancel, &QPushButton::clicked, this,
          [this, status, job, cancel, dlg]() {
            if (job->isEmpty()) {
              status->setText(QStringLiteral("没有进行中的任务"));
              return;
            }
            runAction(cancel, QStringLiteral("取消中…"),
                      QStringLiteral("已取消"), dlg,
                      [this, status, job](ActionDone done) {
                        api()->post(
                            QStringLiteral("firmware/import/jobs/%1/cancel")
                                .arg(*job),
                            QJsonObject(),
                            [status, done](const QJsonDocument &, bool ok,
                                           const QString &err) {
                              if (!ok) {
                                done(false, err);
                                return;
                              }
                              status->setText(QStringLiteral("已取消"));
                              done(true, QString());
                            });
                      },
                      QStringLiteral("取消失败"), 0);
          });
  auto *buttons = new QDialogButtonBox(QDialogButtonBox::Close, dlg);
  connect(buttons, &QDialogButtonBox::rejected, dlg, &QDialog::reject);
  lay->addWidget(buttons);
  dlg->open();
}

void FirmwarePage::setBusy(bool busy) {
  m_busy = busy;
  for (QWidget *w : {static_cast<QWidget *>(m_refresh),
                     static_cast<QWidget *>(m_save),
                     static_cast<QWidget *>(m_clean),
                     static_cast<QWidget *>(m_usbImport),
                     static_cast<QWidget *>(m_remoteImport),
                     static_cast<QWidget *>(m_detail),
                     static_cast<QWidget *>(m_attest),
                     static_cast<QWidget *>(m_advancedToggle),
                     static_cast<QWidget *>(m_table)})
    w->setEnabled(!busy);
}
