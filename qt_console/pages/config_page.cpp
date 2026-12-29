#include "pages/config_page.h"
#include "pages/firmware_page.h"

#include "api_client.h"
#include "ui/dialogs.h"
#include "ui/product_line.h"
#include "ui/theme.h"
#include "ui/widgets.h"

#include <QAbstractItemView>
#include <QCheckBox>
#include <QComboBox>
#include <QDialog>
#include <QDialogButtonBox>
#include <QDir>
#include <QDoubleSpinBox>
#include <QFont>
#include <QFormLayout>
#include <QFrame>
#include <QGridLayout>
#include <QHeaderView>
#include <QHash>
#include <QHBoxLayout>
#include <QIntValidator>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLabel>
#include <QLineEdit>
#include <QMessageBox>
#include <QListWidget>
#include <QPlainTextEdit>
#include <QProgressBar>
#include <QPointer>
#include <QPushButton>
#include <QRegularExpression>
#include <QScrollArea>
#include <QSharedPointer>
#include <QSize>
#include <QStringList>
#include <QSignalBlocker>
#include <QSpinBox>
#include <QStackedWidget>
#include <QTabWidget>
#include <QTimer>
#include <QTableWidgetItem>
#include <QTemporaryFile>
#include <QUrl>
#include <QVBoxLayout>
#include <QVector>

namespace {

enum TabIndex { TabDetail = 0, TabAi = 1, TabNetwork = 2, TabStorage = 3 };

QString encodePathSegment(const QString &value) {
  return QString::fromLatin1(QUrl::toPercentEncoding(value));
}

// FastAPI error bodies always carry {"detail": ...}; surface it instead of the
// raw "HTTP 400: {...}" string produced by ApiClient.
QString detailOf(const QJsonDocument &doc, const QString &fallback) {
  if (doc.isObject()) {
    const QJsonValue detail = doc.object().value(QStringLiteral("detail"));
    if (detail.isString()) return detail.toString();
    if (detail.isArray()) {
      QStringList parts;
      for (const QJsonValue &value : detail.toArray()) {
        QString message = value.toObject().value(QStringLiteral("msg")).toString();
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
      if (inner.isObject()) {
        const QJsonValue detail =
            inner.object().value(QStringLiteral("detail"));
        if (detail.isString()) return detail.toString();
      }
    }
  }
  return fallback;
}

QString formatTimestamp(const QString &iso) {
  if (iso.isEmpty()) return QStringLiteral("-");
  QString text = iso;
  text.replace(QLatin1Char('T'), QLatin1Char(' '));
  if (text.size() > 16) text = text.left(16);
  return text;
}

// Labels copied from ConfigManageView.vue so the native console reads the
// same as the main Vue console (backend labels are used as fallback).
const QHash<QString, QString> &caseLabels() {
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
      {QStringLiteral("phoenix_check"), QStringLiteral("凤凰端子检查")},
      {QStringLiteral("power_key_check"), QStringLiteral("电源键检查")},
      {QStringLiteral("reset_key_check"), QStringLiteral("复位键检查")},
      {QStringLiteral("rtc_cell_check"), QStringLiteral("RTC电池检查")},
      {QStringLiteral("audio_check"), QStringLiteral("音频检查")},
      {QStringLiteral("sdcard_check"), QStringLiteral("SD卡检测")},
      {QStringLiteral("audio_digital_loopback_check"),
       QStringLiteral("音频数字回环")},
      {QStringLiteral("can_loopback_check"), QStringLiteral("CAN回环")},
      {QStringLiteral("fan_tach_check"), QStringLiteral("风扇转速")},
      {QStringLiteral("pcie_loopback_check"), QStringLiteral("PCIE回环")},
      {QStringLiteral("usb1_uart0_loopback_check"),
       QStringLiteral("USB1+UART0回环")},
      {QStringLiteral("usb0_rtc_uart_loopback_check"),
       QStringLiteral("USB0+RTC UART回环")},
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
      {QStringLiteral("burn_mac"), QStringLiteral("烧录MAC")},
      {QStringLiteral("burn_sn"), QStringLiteral("烧录SN")},
      {QStringLiteral("rs232_check"), QStringLiteral("RS232检查")},
      {QStringLiteral("rs485_check"), QStringLiteral("RS485检查")},
      {QStringLiteral("io_check"), QStringLiteral("IO检查")},
      {QStringLiteral("can_check"), QStringLiteral("CAN检测")},
      {QStringLiteral("set_interface_flag"), QStringLiteral("设置接口标志")},
      {QStringLiteral("remove_test_files"), QStringLiteral("清理测试文件")},
  };
  return labels;
}

struct CaseGroupDef {
  QString label;
  QStringList names;
};

const QVector<CaseGroupDef> &caseGroups() {
  static const QVector<CaseGroupDef> groups = {
      {QStringLiteral("烧录"),
       {QStringLiteral("burn_emmc"), QStringLiteral("burn_oem"),
        QStringLiteral("burn_board_sn"), QStringLiteral("burn_device_sn"),
        QStringLiteral("set_interface_flag")}},
      {QStringLiteral("基础检查"),
       {QStringLiteral("chip_type_check"), QStringLiteral("ddr_size_check"),
        QStringLiteral("firmware_version_check"),
        QStringLiteral("emmc_check")}},
      {QStringLiteral("外设自动检查"),
       {QStringLiteral("audio_check"),
        QStringLiteral("audio_digital_loopback_check"),
        QStringLiteral("usb_check"), QStringLiteral("sdcard_check"),
        QStringLiteral("hdmi_camera_check"),
        QStringLiteral("i2c_pmbus_check"), QStringLiteral("i2c_rtc_check"),
        QStringLiteral("uart_loopback_check"),
        QStringLiteral("can_loopback_check"), QStringLiteral("fan_tach_check"),
        QStringLiteral("pcie_loopback_check"),
        QStringLiteral("usb1_uart0_loopback_check"),
        QStringLiteral("usb0_rtc_uart_loopback_check"),
        QStringLiteral("can_check"), QStringLiteral("phoenix_check"),
        QStringLiteral("rs232_check"),
        QStringLiteral("rs485_check"), QStringLiteral("io_check")}},
      {QStringLiteral("网络检查"),
       {QStringLiteral("eth_check"), QStringLiteral("4g_check"),
        QStringLiteral("5g_check"), QStringLiteral("wifi_check"),
        QStringLiteral("bluetooth_check")}},
      {QStringLiteral("存储/文件"),
       {QStringLiteral("drive_check"), QStringLiteral("upload_test_files"),
        QStringLiteral("remove_test_files")}},
      {QStringLiteral("外设人工检查"),
       {QStringLiteral("led_check"), QStringLiteral("hdmi_check"),
        QStringLiteral("power_key_check"), QStringLiteral("reset_key_check"),
        QStringLiteral("rtc_cell_check")}},
  };
  return groups;
}

QString lineTextForProfile(const QJsonObject &profile, ProductLine line) {
  const QString testType = profile.value(QStringLiteral("test_type")).toString();
  const QString productType =
      profile.value(QStringLiteral("product_type")).toString();
  QString text;
  if (testType.startsWith(QStringLiteral("se9"))) {
    text = QStringLiteral("Athena2");
  } else if (testType.startsWith(QStringLiteral("se13"))) {
    text = QStringLiteral("X2 / SE13");
  } else if (testType.startsWith(QStringLiteral("sm13"))) {
    text = QStringLiteral("SM13");
  } else {
    text = productLineLabel(line);
  }
  if (!productType.isEmpty() && productType != text) {
    text += QStringLiteral("（%1）").arg(productType);
  }
  if (!testType.isEmpty()) text += QStringLiteral(" · %1").arg(testType);
  return text;
}

// 配置列表里的型号决定固件升级 tab 的产品线，避免工人手选错线。
ProductLine profileProductLine(const QJsonObject &profile, ProductLine fallback) {
  const QString model =
      profile.value(QStringLiteral("product_model")).toString().trimmed().toUpper();
  const QString testType =
      profile.value(QStringLiteral("test_type")).toString().trimmed().toLower();
  if (model == QStringLiteral("SM13") || testType.startsWith(QStringLiteral("sm13")))
    return ProductLine::SM13;
  if (model == QStringLiteral("SE13") || model == QStringLiteral("X2") ||
      testType.startsWith(QStringLiteral("se13")))
    return ProductLine::X2;
  if (model == QStringLiteral("SE9") || model == QStringLiteral("ATHENA2") ||
      model == QStringLiteral("EVB") || model == QStringLiteral("BM1688") ||
      testType.startsWith(QStringLiteral("se9")) ||
      testType.startsWith(QStringLiteral("evb")))
    return ProductLine::Athena2;
  // 未知型号也不能默认落到当前产线，交给固件页显示“不走固件升级”。
  if (!model.isEmpty() || !testType.isEmpty()) return ProductLine::Athena2;
  return fallback;
}

QWidget *makeProfileItemWidget(const QJsonObject &profile) {
  auto *widget = new QWidget;
  widget->setAttribute(Qt::WA_TransparentForMouseEvents);
  auto *layout = new QVBoxLayout(widget);
  layout->setContentsMargins(2, 3, 2, 3);
  layout->setSpacing(2);

  const QString name = profile.value(QStringLiteral("name")).toString();
  auto *nameLabel = new QLabel(name, widget);
  QFont nameFont = nameLabel->font();
  nameFont.setBold(true);
  nameLabel->setFont(nameFont);
  nameLabel->setToolTip(name);

  QStringList meta;
  const QString model = profile.value(QStringLiteral("product_model")).toString();
  if (!model.isEmpty()) meta << model;
  const QString stamp = formatTimestamp(
      profile.value(QStringLiteral("updated_at")).toString().isEmpty()
          ? profile.value(QStringLiteral("created_at")).toString()
          : profile.value(QStringLiteral("updated_at")).toString());
  if (stamp != QStringLiteral("-")) meta << stamp;

  auto *metaLabel = new QLabel(meta.join(QStringLiteral(" · ")), widget);
  metaLabel->setObjectName(QStringLiteral("subtle"));
  metaLabel->setToolTip(meta.join(QStringLiteral(" · ")));

  layout->addWidget(nameLabel);
  layout->addWidget(metaLabel);
  return widget;
}

// 新建配置对话框：名称 + 产品线 + 可选 OEM 文件。
// Backend POST config/profiles requires an oem_file; when the operator leaves
// it empty the page uploads a generated one-section stub instead.
class CreateProfileDialog : public QDialog {
 public:
  CreateProfileDialog(ProductLine line, QWidget *parent)
      : QDialog(parent) {
    setWindowTitle(QStringLiteral("新建配置"));
    setMinimumWidth(520);

    auto *layout = new QVBoxLayout(this);
    layout->setContentsMargins(20, 18, 20, 16);
    layout->setSpacing(12);

    auto *form = new QFormLayout();
    form->setSpacing(10);

    auto *nameBox = new QWidget(this);
    auto *nameLayout = new QVBoxLayout(nameBox);
    nameLayout->setContentsMargins(0, 0, 0, 0);
    nameLayout->setSpacing(4);
    m_name = new QLineEdit(nameBox);
    m_name->setPlaceholderText(QStringLiteral("如 SE9-16-BP1-18"));
    nameLayout->addWidget(m_name);
    auto *nameHint = mutedLabel(
        QStringLiteral("格式：产品型号-模块型号，如 SE9-16-BP1-18"), nameBox);
    nameLayout->addWidget(nameHint);
    form->addRow(QStringLiteral("配置名称"), nameBox);

    m_line = new QComboBox(this);
    for (ProductLine value :
         {ProductLine::Athena2, ProductLine::X2, ProductLine::SM13}) {
      m_line->addItem(productLineLabel(value), productLineKey(value));
    }
    const int lineIndex = m_line->findData(productLineKey(line));
    if (lineIndex >= 0) m_line->setCurrentIndex(lineIndex);
    form->addRow(QStringLiteral("产品线"), m_line);

    auto *fileBox = new QWidget(this);
    auto *fileLayout = new QVBoxLayout(fileBox);
    fileLayout->setContentsMargins(0, 0, 0, 0);
    fileLayout->setSpacing(4);
    auto *fileRow = new QHBoxLayout();
    m_oemPath = new QLineEdit(fileBox);
    m_oemPath->setPlaceholderText(
        QStringLiteral("可选，留空生成占位 OEMconfig.ini"));
    auto *browse = new QPushButton(QStringLiteral("选择文件"), fileBox);
    fileRow->addWidget(m_oemPath, 1);
    fileRow->addWidget(browse);
    fileLayout->addLayout(fileRow);
    auto *fileHint = mutedLabel(
        QStringLiteral("支持 .ini/.cfg/.conf；后端要求必须携带文件，留空时自动生成 [base] PRODUCT 占位文件"),
        fileBox);
    fileHint->setWordWrap(true);
    fileLayout->addWidget(fileHint);
    form->addRow(QStringLiteral("OEM 配置文件"), fileBox);

    layout->addLayout(form);

    m_error = new StatusTag(StatusTag::Danger, QString(), this);
    m_error->setWordWrap(true);
    m_error->hide();
    layout->addWidget(m_error);

    auto *buttons = new QDialogButtonBox(this);
    buttons->addButton(QStringLiteral("取消"), QDialogButtonBox::RejectRole);
    auto *create = buttons->addButton(QStringLiteral("创建"),
                                      QDialogButtonBox::AcceptRole);
    create->setObjectName(QStringLiteral("primary"));
    create->setDefault(true);
    layout->addWidget(buttons);

    connect(browse, &QPushButton::clicked, this, [this]() {
      UploadDialog dialog(QStringLiteral("选择 OEM 配置文件"),
                          {QStringLiteral("ini"), QStringLiteral("cfg"),
                           QStringLiteral("conf")},
                          this);
      if (dialog.exec() == QDialog::Accepted && !dialog.filePath().isEmpty()) {
        m_oemPath->setText(dialog.filePath());
      }
    });
    connect(buttons, &QDialogButtonBox::rejected, this, &QDialog::reject);
    connect(buttons, &QDialogButtonBox::accepted, this, [this]() {
      const QString name = m_name->text().trimmed();
      if (name.isEmpty()) {
        showError(QStringLiteral("请输入配置名称"));
        return;
      }
      static const QRegularExpression valid(
          QStringLiteral("^[A-Za-z0-9_-]+$"));
      if (!valid.match(name).hasMatch()) {
        showError(QStringLiteral(
            "配置名称仅支持字母、数字、下划线、连字符（不能包含点或空格）"));
        return;
      }
      accept();
    });
  }

  QString profileName() const { return m_name->text().trimmed(); }
  QString lineKey() const { return m_line->currentData().toString(); }
  QString oemPath() const { return m_oemPath->text().trimmed(); }

 private:
  void showError(const QString &text) {
    m_error->setText(text);
    m_error->show();
  }

  QLineEdit *m_name = nullptr;
  QComboBox *m_line = nullptr;
  QLineEdit *m_oemPath = nullptr;
  StatusTag *m_error = nullptr;
};

}  // namespace

ConfigPage::ConfigPage(ApiClient *api, QWidget *parent)
    : PageWidget(api, parent) {
  m_line = loadProductLine();
  buildUi();
}

void ConfigPage::showOtaDialog() {
  if (!m_otaWidget) return;
  auto *dlg = new QDialog(this);
  dlg->setAttribute(Qt::WA_DeleteOnClose, true);
  dlg->setWindowTitle(QStringLiteral("软件升级"));
  dlg->resize(900, 680);
  auto *lay = new QVBoxLayout(dlg);
  lay->setContentsMargins(12, 12, 12, 12);
  m_otaWidget->setParent(dlg);
  m_otaWidget->show();
  lay->addWidget(m_otaWidget, 1);
  auto *box = new QDialogButtonBox(QDialogButtonBox::Close, dlg);
  connect(box, &QDialogButtonBox::rejected, dlg, &QDialog::reject);
  lay->addWidget(box);
  connect(dlg, &QDialog::finished, this, [this](int) {
    if (!m_otaWidget) return;
    m_otaWidget->setParent(this);
    m_otaWidget->hide();
  });
  loadOta();
  refreshOtaStatus();
  dlg->open();
}

void ConfigPage::buildUi() {
  auto *layout = new QVBoxLayout(this);
  layout->setContentsMargins(20, 20, 20, 20);
  layout->setSpacing(16);

  auto *header = new PageHeader(QStringLiteral("配置管理"), this);
  auto *networkButton = new QPushButton(QStringLiteral("网络配置"), this);
  auto *storageButton = new QPushButton(QStringLiteral("存储配置"), this);
  auto *refreshButton = new QPushButton(QStringLiteral("刷新"), this);
  auto *createButton = new QPushButton(QStringLiteral("新建配置"), this);
  createButton->setObjectName(QStringLiteral("primary"));
  header->addAction(networkButton);
  header->addAction(storageButton);
  header->addAction(refreshButton);
  header->addAction(createButton);
  layout->addWidget(header);

  auto *body = new QHBoxLayout();
  body->setSpacing(16);

  m_leftCard = new Card(QStringLiteral("配置列表"), this);
  m_leftCard->setFixedWidth(220);
  m_profileStack = new QStackedWidget(m_leftCard);
  m_profileStack->setMinimumHeight(280);

  m_profileList = new QListWidget(m_profileStack);
  m_profileList->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
  m_profileList->setFrameShape(QFrame::NoFrame);
  m_profileList->setSpacing(2);

  m_profileEmpty = new EmptyState(
      QStringLiteral("暂无配置，点击「新建配置」创建"), m_profileStack);

  m_profileStatus = mutedLabel(QStringLiteral("加载中..."), m_profileStack);
  m_profileStatus->setAlignment(Qt::AlignCenter);
  m_profileStatus->setWordWrap(true);

  m_profileStack->insertWidget(0, m_profileList);
  m_profileStack->insertWidget(1, m_profileEmpty);
  m_profileStack->insertWidget(2, m_profileStatus);
  m_leftCard->addWidget(m_profileStack);
  body->addWidget(m_leftCard);

  m_rightCard = new Card(QString(), this);
  auto *rightLayout = m_rightCard->body();

  auto *detailHeader = new QHBoxLayout();
  detailHeader->setSpacing(8);
  m_detailTitle = new QLabel(QStringLiteral("配置详情"), m_rightCard);
  m_detailTitle->setObjectName(QStringLiteral("cardTitle"));
  m_moduleTag = new StatusTag(StatusTag::Success, QString(), m_rightCard);
  m_moduleTag->hide();
  m_deleteBtn = new QPushButton(QStringLiteral("删除"), m_rightCard);
  m_deleteBtn->setObjectName(QStringLiteral("danger"));
  m_deleteBtn->hide();
  detailHeader->addWidget(m_detailTitle);
  detailHeader->addWidget(m_moduleTag);
  detailHeader->addStretch(1);
  detailHeader->addWidget(m_deleteBtn);
  rightLayout->addLayout(detailHeader);

  m_tabs = new QTabWidget(m_rightCard);
  m_tabs->addTab(buildDetailTab(), QStringLiteral("配置详情"));
  m_tabs->addTab(buildAiTab(), QStringLiteral("AI 配置"));
  m_tabs->addTab(buildNetworkTab(), QStringLiteral("网络配置"));
  m_tabs->addTab(buildStorageTab(), QStringLiteral("存储配置"));
  m_tabs->addTab(buildStationTab(), QStringLiteral("工位/平台"));
  m_firmwareTab = new FirmwarePage(api(), m_rightCard);
  m_tabs->addTab(m_firmwareTab, QStringLiteral("固件升级"));
  // 软件升级不再放进 tab 行：做成左下导航触发的独立弹窗。
  m_otaWidget = buildOtaTab();
  m_otaWidget->setParent(this);
  m_otaWidget->hide();
  connect(m_tabs, &QTabWidget::currentChanged, this, [this](int) {
    if (m_firmwareTab && m_tabs->currentWidget() == m_firmwareTab)
      m_firmwareTab->activate();
  });
  rightLayout->addWidget(m_tabs, 1);
  body->addWidget(m_rightCard, 1);

  layout->addLayout(body, 1);

  connect(m_profileList, &QListWidget::itemSelectionChanged, this, [this]() {
    if (m_suppressSelection) return;
    auto *item = m_profileList->currentItem();
    if (!item) return;
    const QString name = item->data(Qt::UserRole).toString();
    if (!name.isEmpty() && name != m_selectedName) selectProfile(name);
  });
  connect(m_deleteBtn, &QPushButton::clicked, this,
          &ConfigPage::deleteProfile);
  connect(createButton, &QPushButton::clicked, this,
          &ConfigPage::createProfile);
  connect(refreshButton, &QPushButton::clicked, this, &ConfigPage::refresh);
  connect(networkButton, &QPushButton::clicked, this, [this]() {
    switchTab(TabNetwork);
    loadNetwork();
  });
  connect(storageButton, &QPushButton::clicked, this, [this]() {
    switchTab(TabStorage);
    loadStorage();
  });
}

QWidget *ConfigPage::buildDetailTab() {
  auto *page = new QWidget(this);
  auto *layout = new QVBoxLayout(page);
  layout->setContentsMargins(0, 0, 0, 0);
  layout->setSpacing(0);

  m_detailStack = new QStackedWidget(page);

  auto *empty = new EmptyState(QStringLiteral("请选择左侧配置"), m_detailStack);
  m_detailLoading = mutedLabel(QStringLiteral("加载配置详情..."), m_detailStack);
  m_detailLoading->setAlignment(Qt::AlignCenter);
  m_detailLoading->setWordWrap(true);

  auto *scroll = new QScrollArea(m_detailStack);
  scroll->setWidgetResizable(true);
  scroll->setFrameShape(QFrame::NoFrame);
  scroll->setObjectName(QStringLiteral("plainScroll"));
  scroll->setStyleSheet(QStringLiteral(
      "QScrollArea#plainScroll { background: transparent; border: none; }"
      "QScrollArea#plainScroll > QWidget > QWidget { background: transparent; }"));
  scroll->viewport()->setAutoFillBackground(false);

  m_detailContent = new QWidget(scroll);
  auto *content = new QVBoxLayout(m_detailContent);
  content->setContentsMargins(4, 6, 4, 6);
  content->setSpacing(12);

  // Basic information.
  auto *info = new QWidget(m_detailContent);
  auto *infoForm = new QFormLayout(info);
  infoForm->setContentsMargins(0, 0, 0, 0);
  infoForm->setSpacing(8);
  m_infoName = new QLabel(QStringLiteral("-"), info);
  m_infoModel = new QLabel(QStringLiteral("-"), info);
  m_infoLine = new QLabel(QStringLiteral("-"), info);
  m_infoPath = new QLabel(QStringLiteral("-"), info);
  m_infoPath->setTextInteractionFlags(Qt::TextSelectableByMouse);
  m_infoMeta = mutedLabel(QStringLiteral("-"), info);
  infoForm->addRow(QStringLiteral("名称"), m_infoName);
  infoForm->addRow(QStringLiteral("产品型号"), m_infoModel);
  infoForm->addRow(QStringLiteral("产品线"), m_infoLine);
  infoForm->addRow(QStringLiteral("路径"), m_infoPath);
  infoForm->addRow(QStringLiteral("OEM"), m_infoMeta);
  content->addWidget(info);

  // DTS.
  content->addWidget(new SectionTitle(QStringLiteral("DTS 类型"), m_detailContent));
  auto *dtsRow = new QHBoxLayout();
  dtsRow->setSpacing(8);
  m_dtsCombo = new QComboBox(m_detailContent);
  m_dtsCombo->setEditable(true);
  m_dtsCombo->setInsertPolicy(QComboBox::NoInsert);
  m_dtsCombo->setMinimumWidth(320);
  if (m_dtsCombo->lineEdit()) {
    m_dtsCombo->lineEdit()->setPlaceholderText(
        QStringLiteral("选择或输入 DTS"));
  }
  m_saveDtsBtn = new QPushButton(QStringLiteral("保存 DTS"), m_detailContent);
  m_saveDtsBtn->setObjectName(QStringLiteral("primary"));
  dtsRow->addWidget(m_dtsCombo, 1);
  dtsRow->addWidget(m_saveDtsBtn);
  content->addLayout(dtsRow);
  auto *dtsHint = mutedLabel(
      QStringLiteral("保存在该模板的 OEMconfig.ini，供接口测试页 DTS 配置卡片读取"),
      m_detailContent);
  dtsHint->setWordWrap(true);
  content->addWidget(dtsHint);

  // OEMconfig.ini.
  content->addWidget(
      new SectionTitle(QStringLiteral("OEMconfig.ini"), m_detailContent));
  auto *oemRow = new QHBoxLayout();
  oemRow->addStretch(1);
  auto *replaceButton = new QPushButton(QStringLiteral("替换文件"),
                                        m_detailContent);
  replaceButton->setObjectName(QStringLiteral("primary"));
  oemRow->addWidget(replaceButton);
  content->addLayout(oemRow);
  m_oemView = new QPlainTextEdit(m_detailContent);
  m_oemView->setObjectName(QStringLiteral("logView"));
  m_oemView->setReadOnly(true);
  m_oemView->setMinimumHeight(140);
  m_oemView->setMaximumHeight(260);
  m_oemView->setPlaceholderText(QStringLiteral("(空)"));
  content->addWidget(m_oemView);

  // Test options.
  auto *testHeader = new QHBoxLayout();
  testHeader->setSpacing(8);
  m_testSummary = new QLabel(QStringLiteral("接口测试选项"), m_detailContent);
  m_testSummary->setObjectName(QStringLiteral("sectionTitle"));
  auto *selectAll = new QPushButton(QStringLiteral("全选"), m_detailContent);
  selectAll->setObjectName(QStringLiteral("linkButton"));
  auto *clearAll = new QPushButton(QStringLiteral("取消全选"),
                                   m_detailContent);
  clearAll->setObjectName(QStringLiteral("linkButton"));
  m_saveOptsBtn = new QPushButton(QStringLiteral("保存测试选项"),
                                  m_detailContent);
  m_saveOptsBtn->setObjectName(QStringLiteral("primary"));
  testHeader->addWidget(m_testSummary);
  testHeader->addStretch(1);
  testHeader->addWidget(selectAll);
  testHeader->addWidget(clearAll);
  testHeader->addWidget(m_saveOptsBtn);
  content->addLayout(testHeader);

  m_testHost = new QWidget(m_detailContent);
  m_testGrid = new QGridLayout(m_testHost);
  m_testGrid->setContentsMargins(0, 0, 0, 0);
  m_testGrid->setHorizontalSpacing(18);
  m_testGrid->setVerticalSpacing(12);
  m_testGrid->setColumnStretch(0, 1);
  m_testGrid->setColumnStretch(1, 1);
  m_testGrid->setColumnStretch(2, 1);
  content->addWidget(m_testHost);
  content->addStretch(1);

  scroll->setWidget(m_detailContent);

  m_detailStack->insertWidget(0, empty);
  m_detailStack->insertWidget(1, m_detailLoading);
  m_detailStack->insertWidget(2, scroll);
  layout->addWidget(m_detailStack);

  connect(m_saveDtsBtn, &QPushButton::clicked, this, &ConfigPage::saveDts);
  connect(replaceButton, &QPushButton::clicked, this,
          &ConfigPage::replaceOem);
  connect(m_saveOptsBtn, &QPushButton::clicked, this,
          &ConfigPage::saveTestOptions);
  connect(selectAll, &QPushButton::clicked, this, [this]() {
    for (QCheckBox *check : m_testChecks) check->setChecked(true);
  });
  connect(clearAll, &QPushButton::clicked, this, [this]() {
    for (QCheckBox *check : m_testChecks) check->setChecked(false);
  });

  return page;
}

QWidget *ConfigPage::buildAiTab() {
  auto *page = new QWidget(this);
  auto *layout = new QVBoxLayout(page);
  layout->setContentsMargins(4, 6, 4, 6);
  layout->setSpacing(10);

  auto *form = new QFormLayout();
  form->setSpacing(10);
  form->setLabelAlignment(Qt::AlignLeft);

  m_aiEndpoint = new QLineEdit(page);
  m_aiEndpoint->setPlaceholderText(
      QStringLiteral("https://.../v1/chat/completions"));
  form->addRow(QStringLiteral("API 地址"), m_aiEndpoint);

  m_aiModel = new QLineEdit(page);
  m_aiModel->setPlaceholderText(QStringLiteral("如 DeepSeek-V4.1-Flash-1017"));
  form->addRow(QStringLiteral("模型名"), m_aiModel);

  m_aiKey = new QLineEdit(page);
  m_aiKey->setEchoMode(QLineEdit::Password);
  m_aiKey->setPlaceholderText(QStringLiteral("请输入 API Key"));
  form->addRow(QStringLiteral("API Key"), m_aiKey);

  m_aiProvider = new QComboBox(page);
  m_aiProvider->addItem(QStringLiteral("auto（Claude 优先，失败回退 API）"),
                        QStringLiteral("auto"));
  m_aiProvider->addItem(QStringLiteral("claude（仅本地 Claude CLI）"),
                        QStringLiteral("claude"));
  m_aiProvider->addItem(QStringLiteral("api（仅 API Key）"),
                        QStringLiteral("api"));
  m_aiProvider->setMinimumWidth(260);
  form->addRow(QStringLiteral("引擎偏好"), m_aiProvider);

  m_aiMaxTokens = new QSpinBox(page);
  m_aiMaxTokens->setRange(256, 32768);
  m_aiMaxTokens->setSingleStep(256);
  m_aiMaxTokens->setValue(4096);
  form->addRow(QStringLiteral("max_tokens"), m_aiMaxTokens);

  m_aiTemperature = new QDoubleSpinBox(page);
  m_aiTemperature->setRange(0.0, 2.0);
  m_aiTemperature->setSingleStep(0.1);
  m_aiTemperature->setDecimals(1);
  m_aiTemperature->setValue(0.7);
  form->addRow(QStringLiteral("temperature"), m_aiTemperature);

  auto *autoBox = new QWidget(page);
  auto *autoLayout = new QHBoxLayout(autoBox);
  autoLayout->setContentsMargins(0, 0, 0, 0);
  autoLayout->setSpacing(16);
  m_aiAutoComplete = new QCheckBox(QStringLiteral("完成后自动分析"), autoBox);
  m_aiAutoError = new QCheckBox(QStringLiteral("失败时自动分析"), autoBox);
  autoLayout->addWidget(m_aiAutoComplete);
  autoLayout->addWidget(m_aiAutoError);
  autoLayout->addStretch(1);
  form->addRow(QStringLiteral("启用自动分析"), autoBox);

  layout->addLayout(form);

  auto *buttons = new QHBoxLayout();
  buttons->setSpacing(8);
  m_aiSaveBtn = new QPushButton(QStringLiteral("保存并热加载"), page);
  m_aiSaveBtn->setObjectName(QStringLiteral("primary"));
  m_aiTestBtn = new QPushButton(QStringLiteral("测试连接"), page);
  auto *reloadButton = new QPushButton(QStringLiteral("重新加载"), page);
  buttons->addWidget(m_aiSaveBtn);
  buttons->addWidget(m_aiTestBtn);
  buttons->addWidget(reloadButton);
  buttons->addStretch(1);
  layout->addLayout(buttons);

  m_aiStatus = new StatusTag(StatusTag::Info, QStringLiteral("加载中..."),
                             page);
  m_aiStatus->setWordWrap(true);
  layout->addWidget(m_aiStatus);

  m_aiTest = mutedLabel(QString(), page);
  m_aiTest->setWordWrap(true);
  m_aiTest->hide();
  layout->addWidget(m_aiTest);

  auto *tips = mutedLabel(
      QStringLiteral("提示：Key 保存在服务器 cfg/ai_config.json（权限 600，"
                     "不回显完整值）；留空保存表示保持原 Key 不变。"),
      page);
  tips->setWordWrap(true);
  layout->addWidget(tips);
  layout->addStretch(1);

  connect(m_aiSaveBtn, &QPushButton::clicked, this, &ConfigPage::saveAiConfig);
  connect(m_aiTestBtn, &QPushButton::clicked, this, &ConfigPage::testAiConfig);
  connect(reloadButton, &QPushButton::clicked, this,
          &ConfigPage::reloadAiConfig);

  return page;
}

QWidget *ConfigPage::buildNetworkTab() {
  auto *page = new QWidget(this);
  auto *layout = new QVBoxLayout(page);
  layout->setContentsMargins(4, 6, 4, 6);
  layout->setSpacing(10);

  auto *warning = new QLabel(
      QStringLiteral("修改后 3 秒生效，当前页面会断开，请用新地址重新打开。产测结果保存在本机数据库；"
                     "无网络时 IDH 回填会进入待回传队列，恢复后自动补传。"),
      page);
  warning->setWordWrap(true);
  warning->setObjectName(QStringLiteral("muted"));
  layout->addWidget(warning);

  auto *form = new QFormLayout();
  form->setSpacing(10);
  m_netAddress = new QLineEdit(page);
  m_netAddress->setPlaceholderText(QStringLiteral("如 10.80.40.68"));
  m_netMask = new QLineEdit(page);
  m_netMask->setPlaceholderText(QStringLiteral("255.255.255.0 或 24"));
  m_netGateway = new QLineEdit(page);
  m_netGateway->setPlaceholderText(QStringLiteral("如 10.80.40.254"));
  m_netDns = new QLineEdit(page);
  m_netDns->setPlaceholderText(
      QStringLiteral("多个用逗号分隔，如 10.80.10.10,114.114.114.114"));
  m_netLive = mutedLabel(QStringLiteral("当前生效：未知"), page);
  form->addRow(QStringLiteral("IP 地址"), m_netAddress);
  form->addRow(QStringLiteral("子网掩码"), m_netMask);
  form->addRow(QStringLiteral("默认网关"), m_netGateway);
  form->addRow(QStringLiteral("DNS"), m_netDns);
  form->addRow(QStringLiteral("当前生效"), m_netLive);
  layout->addLayout(form);

  m_netApplyState = new StatusTag(StatusTag::Info, QString(), page);
  m_netApplyState->setWordWrap(true);
  m_netApplyState->hide();
  layout->addWidget(m_netApplyState);

  m_netStatus = mutedLabel(QString(), page);
  m_netStatus->setWordWrap(true);
  m_netStatus->hide();
  layout->addWidget(m_netStatus);

  auto *buttons = new QHBoxLayout();
  m_netSaveBtn = new QPushButton(QStringLiteral("保存并应用"), page);
  m_netSaveBtn->setObjectName(QStringLiteral("primary"));
  m_netSaveBtn->setEnabled(false);
  buttons->addWidget(m_netSaveBtn);
  buttons->addStretch(1);
  layout->addLayout(buttons);
  layout->addStretch(1);

  connect(m_netSaveBtn, &QPushButton::clicked, this, &ConfigPage::saveNetwork);
  return page;
}

QWidget *ConfigPage::buildStorageTab() {
  auto *page = new QWidget(this);
  auto *layout = new QVBoxLayout(page);
  layout->setContentsMargins(4, 6, 4, 6);
  layout->setSpacing(10);

  m_storageInfo = mutedLabel(QStringLiteral("可用 -G / 共 -G"), page);
  layout->addWidget(m_storageInfo);

  auto *form = new QFormLayout();
  form->setSpacing(10);
  auto *rootRow = new QHBoxLayout();
  rootRow->setSpacing(8);
  m_storageRoot = new QComboBox(page);
  m_storageRoot->setMinimumWidth(420);
  m_storageSaveBtn = new QPushButton(QStringLiteral("保存"), page);
  m_storageSaveBtn->setObjectName(QStringLiteral("primary"));
  rootRow->addWidget(m_storageRoot, 1);
  rootRow->addWidget(m_storageSaveBtn);
  form->addRow(QStringLiteral("保存到"), rootRow);
  layout->addLayout(form);

  m_storageDetail = mutedLabel(QString(), page);
  m_storageDetail->setWordWrap(true);
  layout->addWidget(m_storageDetail);

  m_storageStatus = mutedLabel(QString(), page);
  m_storageStatus->setWordWrap(true);
  m_storageStatus->hide();
  layout->addWidget(m_storageStatus);

  auto *tip = mutedLabel(
      QStringLiteral("测试日志、SN 抓拍图、AI 报告写到该目录下的 log/、sn_captures/、"
                     "ai_reports/；数据库 results.db 仍保留在 /data。接入 SSD 并挂载后，"
                     "挂载点会出现在下拉里。"),
      page);
  tip->setWordWrap(true);
  layout->addWidget(tip);
  layout->addStretch(1);

  connect(m_storageSaveBtn, &QPushButton::clicked, this,
          &ConfigPage::saveStorage);
  return page;
}

void ConfigPage::activate() {
  refresh();
  loadStations();
  loadIdhPlatform();
  loadOta();
}

void ConfigPage::deactivate() {
  if (m_otaTimer) m_otaTimer->stop();
}

void ConfigPage::onProductLineChanged(ProductLine line) {
  m_line = line;
  if (m_firmwareTab) m_firmwareTab->onProductLineChanged(line);
  loadProfiles(defaultProfileForLine());
}

void ConfigPage::refresh() {
  loadDtsOptions();
  loadProfiles(m_selectedName);
  loadStorage();
  loadNetwork();
  loadAiConfig();
}

namespace {

// 串口下拉：落盘存 by-id，界面显示 ttyUSBn（插拔后 tty 编号会变，by-id 不变）。
void fillSerialPortCombo(QComboBox *combo, const QJsonArray &ports,
                         const QString &current) {
  combo->clear();
  combo->setToolTip(QString());
  combo->addItem(QStringLiteral("未绑定"), QString());
  bool found = current.isEmpty();
  for (const QJsonValue &value : ports) {
    const QJsonObject port = value.toObject();
    const QString byId = port.value(QStringLiteral("by_id")).toString();
    if (byId.isEmpty()) continue;  // 没有 by-id 的端口无法稳定绑定
    const QString tty = port.value(QStringLiteral("tty")).toString();
    const QString desc = port.value(QStringLiteral("description")).toString();
    const QString external = port.value(QStringLiteral("external")).toString();
    QString label = tty;
    const QString shortDesc = desc.section(QStringLiteral(" - "), 0, 0);
    if (!shortDesc.isEmpty() && shortDesc != tty)
      label += QStringLiteral(" (%1)").arg(shortDesc);
    if (!external.isEmpty())
      label += QStringLiteral(" · 被占用: %1").arg(external);
    combo->addItem(label, byId);
    combo->setItemData(combo->count() - 1,
                       QStringLiteral("%1\n%2").arg(byId, desc), Qt::ToolTipRole);
    if (byId == current) found = true;
  }
  if (!found) {
    combo->addItem(QStringLiteral("%1 (未检测到)")
                       .arg(current.section(QLatin1Char('/'), -1)),
                   current);
    combo->setItemData(combo->count() - 1,
                       QStringLiteral("该 by-id 当前不在 /dev/serial/by-id 中，"
                                      "请确认转换器已插好，或重新选择"),
                       Qt::ToolTipRole);
  }
  const int idx = combo->findData(current);
  combo->setCurrentIndex(idx >= 0 ? idx : 0);
}

QComboBox *makeBaudCombo(QWidget *parent, int baud) {
  auto *combo = new QComboBox(parent);
  combo->setEditable(true);
  combo->addItems({QStringLiteral("115200"), QStringLiteral("1500000"),
                   QStringLiteral("921600"), QStringLiteral("460800")});
  combo->setCurrentText(QString::number(baud > 0 ? baud : 115200));
  if (combo->lineEdit())
    combo->lineEdit()->setValidator(new QIntValidator(1200, 4000000, combo));
  return combo;
}

}  // namespace

QWidget *ConfigPage::buildStationTab() {
  auto *page = new QWidget(this);
  auto *layout = new QVBoxLayout(page);
  layout->setContentsMargins(16, 16, 16, 16);
  layout->setSpacing(12);

  layout->addWidget(new SectionTitle(QStringLiteral("工位 IP / 串口配置"), page));
  auto *hint = mutedLabel(
      QStringLiteral("最多 10 个工位。IP 固定，批量创建任务时按工位号下发；"
                     "串口按设备唯一 ID（by-id）绑定，插拔后不会错位，同一串口只能绑一个工位。"),
      page);
  hint->setWordWrap(true);
  layout->addWidget(hint);

  m_stationTable = new DataTable(page);
  m_stationTable->setHeaders({QStringLiteral("工位号"), QStringLiteral("名称"),
                              QStringLiteral("固定 IP"), QStringLiteral("串口"),
                              QStringLiteral("波特率"), QStringLiteral("启用")});
  m_stationTable->setEditTriggers(QAbstractItemView::DoubleClicked |
                                  QAbstractItemView::SelectedClicked |
                                  QAbstractItemView::EditKeyPressed);
  m_stationTable->horizontalHeader()->setSectionResizeMode(
      0, QHeaderView::ResizeToContents);
  m_stationTable->horizontalHeader()->setSectionResizeMode(1,
                                                           QHeaderView::Stretch);
  m_stationTable->setColumnWidth(2, 150);
  m_stationTable->setColumnWidth(3, 240);
  m_stationTable->setColumnWidth(4, 100);
  m_stationTable->horizontalHeader()->setSectionResizeMode(
      5, QHeaderView::ResizeToContents);
  m_stationTable->setMinimumHeight(180);
  layout->addWidget(m_stationTable, 1);

  auto *toolbar = new QHBoxLayout();
  auto *add = new QPushButton(QStringLiteral("添加工位"), page);
  auto *remove = new QPushButton(QStringLiteral("删除选中"), page);
  auto *save = new QPushButton(QStringLiteral("保存工位配置"), page);
  save->setObjectName(QStringLiteral("primary"));
  toolbar->addWidget(add);
  toolbar->addWidget(remove);
  toolbar->addStretch(1);
  toolbar->addWidget(save);
  layout->addLayout(toolbar);
  connect(add, &QPushButton::clicked, this, &ConfigPage::addStationRow);
  connect(remove, &QPushButton::clicked, this, &ConfigPage::removeStationRow);
  connect(save, &QPushButton::clicked, this, &ConfigPage::saveStations);

  layout->addSpacing(12);
  layout->addWidget(new SectionTitle(QStringLiteral("工单平台"), page));
  auto *idhHint = mutedLabel(
      QStringLiteral("管理员配置；操作员在「IDH 工单」页输入产测码。"),
      page);
  idhHint->setWordWrap(true);
  layout->addWidget(idhHint);

  auto *form = new QFormLayout();
  form->setLabelAlignment(Qt::AlignRight | Qt::AlignVCenter);
  form->setHorizontalSpacing(12);
  form->setVerticalSpacing(10);
  m_idhBaseUrl = new QLineEdit(page);
  m_idhBaseUrl->setPlaceholderText(
      QStringLiteral("http://<平台IP>:<端口>/api"));
  form->addRow(QStringLiteral("平台地址"), m_idhBaseUrl);
  m_idhEnabled = new QCheckBox(QStringLiteral("启用对接"), page);
  form->addRow(QStringLiteral("启用"), m_idhEnabled);
  m_idhAutoFill = new QCheckBox(QStringLiteral("测试完成后自动回填"), page);
  m_idhAutoFill->setChecked(true);
  form->addRow(QStringLiteral("自动回填"), m_idhAutoFill);
  layout->addLayout(form);

  auto *idhRow = new QHBoxLayout();
  idhRow->addStretch(1);
  auto *saveIdh = new QPushButton(QStringLiteral("保存平台配置"), page);
  saveIdh->setObjectName(QStringLiteral("primary"));
  idhRow->addWidget(saveIdh);
  layout->addLayout(idhRow);
  connect(saveIdh, &QPushButton::clicked, this, &ConfigPage::saveIdhPlatform);

  layout->addStretch(1);
  return page;
}

void ConfigPage::loadStations() {
  if (!m_stationTable) return;
  // 先取端口列表再渲染，保证下拉里是当前实际插着的转换器
  api()->get(QStringLiteral("serial/ports"),
             [this](const QJsonDocument &portsDoc, bool portsOk, const QString &) {
               const QJsonArray ports =
                   portsOk ? portsDoc.object().value(QStringLiteral("ports")).toArray()
                           : QJsonArray();
               m_serialPorts = ports;
               api()->get(
                   QStringLiteral("production/stations"),
                   [this, ports](const QJsonDocument &doc, bool ok,
                                 const QString &error) {
                     if (!ok) {
                       showStatus(
                           QStringLiteral("工位配置加载失败：%1").arg(error), true);
                       return;
                     }
                     const QJsonArray stations =
                         doc.object().value(QStringLiteral("stations")).toArray();
                     m_stationTable->setUpdatesEnabled(false);
                     m_stationTable->setRowCountSafe(stations.size());
                     for (int row = 0; row < stations.size(); ++row) {
                       const QJsonObject station = stations.at(row).toObject();
                       const QJsonObject serial =
                           station.value(QStringLiteral("serial")).toObject();
                       auto *no = new QTableWidgetItem(QString::number(
                           station.value(QStringLiteral("no")).toInt()));
                       auto *name = new QTableWidgetItem(
                           station.value(QStringLiteral("name")).toString());
                       auto *ip = new QTableWidgetItem(
                           station.value(QStringLiteral("ip")).toString());
                       auto *portCombo = new QComboBox(m_stationTable);
                       fillSerialPortCombo(
                           portCombo, ports,
                           serial.value(QStringLiteral("port_id")).toString());
                       auto *baudCombo = makeBaudCombo(
                           m_stationTable,
                           serial.value(QStringLiteral("baudrate")).toInt(115200));
                       auto *enabled = new QTableWidgetItem();
                       enabled->setFlags(Qt::ItemIsEnabled | Qt::ItemIsSelectable |
                                         Qt::ItemIsUserCheckable);
                       enabled->setCheckState(
                           station.value(QStringLiteral("enabled")).toBool(true)
                               ? Qt::Checked
                               : Qt::Unchecked);
                       for (QTableWidgetItem *item : {no, name, ip})
                         item->setFlags(item->flags() | Qt::ItemIsEditable);
                       m_stationTable->setItem(row, 0, no);
                       m_stationTable->setItem(row, 1, name);
                       m_stationTable->setItem(row, 2, ip);
                       m_stationTable->setCellWidget(row, 3, portCombo);
                       m_stationTable->setCellWidget(row, 4, baudCombo);
                       m_stationTable->setItem(row, 5, enabled);
                     }
                     m_stationTable->setUpdatesEnabled(true);
                   });
             });
}

void ConfigPage::addStationRow() {
  if (!m_stationTable) return;
  if (m_stationTable->rowCount() >= 10) {
    showStatus(QStringLiteral("最多配置 10 个工位"), true);
    return;
  }
  QSet<int> used;
  for (int row = 0; row < m_stationTable->rowCount(); ++row) {
    if (auto *item = m_stationTable->item(row, 0))
      used.insert(item->text().toInt());
  }
  int no = 1;
  while (used.contains(no) && no <= 10) ++no;
  const int row = m_stationTable->rowCount();
  m_stationTable->insertRow(row);
  auto *noItem = new QTableWidgetItem(QString::number(qMin(no, 10)));
  auto *nameItem = new QTableWidgetItem(
      QStringLiteral("工位%1").arg(qMin(no, 10)));
  auto *ipItem = new QTableWidgetItem();
  auto *enabled = new QTableWidgetItem();
  enabled->setFlags(Qt::ItemIsEnabled | Qt::ItemIsSelectable |
                    Qt::ItemIsUserCheckable);
  enabled->setCheckState(Qt::Checked);
  for (QTableWidgetItem *item : {noItem, nameItem, ipItem})
    item->setFlags(item->flags() | Qt::ItemIsEditable);
  m_stationTable->setItem(row, 0, noItem);
  m_stationTable->setItem(row, 1, nameItem);
  m_stationTable->setItem(row, 2, ipItem);
  m_stationTable->setCellWidget(row, 3, new QComboBox(m_stationTable));
  m_stationTable->setCellWidget(row, 4, makeBaudCombo(m_stationTable, 115200));
  m_stationTable->setItem(row, 5, enabled);
  if (auto *combo = qobject_cast<QComboBox *>(m_stationTable->cellWidget(row, 3)))
    fillSerialPortCombo(combo, m_serialPorts, QString());
  m_stationTable->setCurrentCell(row, 0);
  m_stationTable->editItem(noItem);
}

void ConfigPage::removeStationRow() {
  if (!m_stationTable) return;
  const int row = m_stationTable->currentRow();
  if (row < 0) return;
  m_stationTable->removeRow(row);
}

void ConfigPage::saveStations() {
  if (!m_stationTable) return;
  QJsonArray stations;
  QHash<QString, int> portOwner;  // by_id -> 工位号，保存前先查冲突
  for (int row = 0; row < m_stationTable->rowCount(); ++row) {
    const QString no = m_stationTable->item(row, 0)
                           ? m_stationTable->item(row, 0)->text().trimmed()
                           : QString();
    const QString name = m_stationTable->item(row, 1)
                             ? m_stationTable->item(row, 1)->text().trimmed()
                             : QString();
    const QString ip = m_stationTable->item(row, 2)
                           ? m_stationTable->item(row, 2)->text().trimmed()
                           : QString();
    if (no.isEmpty() && name.isEmpty() && ip.isEmpty()) continue;
    auto *portCombo =
        qobject_cast<QComboBox *>(m_stationTable->cellWidget(row, 3));
    auto *baudCombo =
        qobject_cast<QComboBox *>(m_stationTable->cellWidget(row, 4));
    const QString portId =
        portCombo ? portCombo->currentData().toString() : QString();
    int baud = baudCombo ? baudCombo->currentText().toInt() : 115200;
    if (baud < 1200 || baud > 4000000) baud = 115200;
    if (!portId.isEmpty()) {
      const int stationNo = no.toInt();
      if (portOwner.contains(portId)) {
        QMessageBox::warning(
            this, QStringLiteral("串口冲突"),
            QStringLiteral("工位 %1 和工位 %2 绑定了同一个串口，"
                           "一个串口只能给一个工位用。")
                .arg(portOwner.value(portId))
                .arg(stationNo));
        m_stationTable->setCurrentCell(row, 3);
        return;
      }
      portOwner.insert(portId, stationNo);
    }
    stations.append(QJsonObject{
        {QStringLiteral("no"), no.toInt()},
        {QStringLiteral("name"), name},
        {QStringLiteral("ip"), ip},
        {QStringLiteral("serial"),
         QJsonObject{{QStringLiteral("port_id"), portId},
                     {QStringLiteral("baudrate"), baud},
                     {QStringLiteral("enabled"), true}}},
        {QStringLiteral("enabled"),
         m_stationTable->item(row, 5) &&
             m_stationTable->item(row, 5)->checkState() == Qt::Checked}});
  }
  runAction(qobject_cast<QPushButton *>(sender()), QStringLiteral("保存中…"),
            QStringLiteral("工位配置已保存"), this,
            [this, stations](ActionDone done) {
              api()->put(QStringLiteral("production/stations"),
                         QJsonObject{{QStringLiteral("stations"), stations}},
                         [this, done](const QJsonDocument &, bool ok,
                                      const QString &error) {
                           if (!ok) {
                             done(false, error);
                             return;
                           }
                           showStatus(QStringLiteral("工位配置已保存"), false);
                           loadStations();
                           done(true, QString());
                         });
            },
            QStringLiteral("保存失败"));
}

void ConfigPage::loadIdhPlatform() {
  api()->get(QStringLiteral("idh/config"),
             [this](const QJsonDocument &doc, bool ok, const QString &) {
               if (!ok) return;
               const QJsonObject obj = doc.object();
               if (m_idhBaseUrl)
                 m_idhBaseUrl->setText(
                     obj.value(QStringLiteral("base_url")).toString());
               if (m_idhEnabled)
                 m_idhEnabled->setChecked(
                     obj.value(QStringLiteral("enabled")).toBool(false));
               if (m_idhAutoFill)
                 m_idhAutoFill->setChecked(
                     obj.value(QStringLiteral("auto_fill")).toBool(true));
             });
}

void ConfigPage::saveIdhPlatform() {
  QJsonObject body;
  if (m_idhBaseUrl)
    body.insert(QStringLiteral("base_url"), m_idhBaseUrl->text().trimmed());
  if (m_idhEnabled)
    body.insert(QStringLiteral("enabled"), m_idhEnabled->isChecked());
  if (m_idhAutoFill)
    body.insert(QStringLiteral("auto_fill"), m_idhAutoFill->isChecked());
  runAction(qobject_cast<QPushButton *>(sender()), QStringLiteral("保存中…"),
            QStringLiteral("工单平台配置已保存"), this,
            [this, body](ActionDone done) {
              api()->post(QStringLiteral("idh/config"), body,
                          [this, done](const QJsonDocument &, bool ok,
                                       const QString &error) {
                            if (!ok) {
                              done(false, error);
                              return;
                            }
                            showStatus(
                                QStringLiteral("工单平台配置已保存"), false);
                            done(true, QString());
                          });
            },
            QStringLiteral("保存失败"));
}

QWidget *ConfigPage::buildOtaTab() {
  auto *page = new QWidget(this);
  auto *layout = new QVBoxLayout(page);
  layout->setContentsMargins(16, 16, 16, 16);
  layout->setSpacing(12);

  layout->addWidget(new SectionTitle(QStringLiteral("软件升级"), page));
  m_otaCurrent = mutedLabel(QStringLiteral("当前版本 -"), page);
  layout->addWidget(m_otaCurrent);

  auto *form = new QFormLayout();
  form->setLabelAlignment(Qt::AlignRight | Qt::AlignVCenter);
  form->setHorizontalSpacing(12);
  form->setVerticalSpacing(10);
  m_otaManifest = new QLineEdit(page);
  m_otaManifest->setPlaceholderText(QStringLiteral(
      "http://123.56.73.173/product-test-ota/product_test_update.json"));
  form->addRow(QStringLiteral("版本清单地址"), m_otaManifest);
  m_otaAutoCheck = new QCheckBox(QStringLiteral("定期检测"), page);
  form->addRow(QStringLiteral("定期检测"), m_otaAutoCheck);
  m_otaInterval = new QDoubleSpinBox(page);
  m_otaInterval->setRange(0.25, 168.0);
  m_otaInterval->setSingleStep(0.5);
  m_otaInterval->setDecimals(2);
  m_otaInterval->setSuffix(QStringLiteral(" 小时"));
  form->addRow(QStringLiteral("检测间隔"), m_otaInterval);
  layout->addLayout(form);

  auto *buttons = new QHBoxLayout();
  m_otaSave = new QPushButton(QStringLiteral("保存"), page);
  m_otaCheck = new QPushButton(QStringLiteral("检查更新"), page);
  m_otaCheck->setObjectName(QStringLiteral("primary"));
  buttons->addWidget(m_otaSave);
  buttons->addWidget(m_otaCheck);
  buttons->addStretch(1);
  layout->addLayout(buttons);

  m_otaNotes = mutedLabel(QString(), page);
  m_otaNotes->setWordWrap(true);
  m_otaNotes->hide();
  layout->addWidget(m_otaNotes);

  auto *startRow = new QHBoxLayout();
  m_otaStart = new QPushButton(QStringLiteral("立即更新"), page);
  m_otaStart->setObjectName(QStringLiteral("success"));
  m_otaStart->hide();
  startRow->addWidget(m_otaStart);
  startRow->addStretch(1);
  layout->addLayout(startRow);

  m_otaState = mutedLabel(QStringLiteral("状态：空闲"), page);
  layout->addWidget(m_otaState);
  m_otaProgress = new QProgressBar(page);
  m_otaProgress->setRange(0, 100);
  m_otaProgress->setValue(0);
  m_otaProgress->setTextVisible(true);
  m_otaProgress->hide();
  layout->addWidget(m_otaProgress);
  m_otaMessage = mutedLabel(QString(), page);
  m_otaMessage->setWordWrap(true);
  layout->addWidget(m_otaMessage);

  auto *tip = mutedLabel(
      QStringLiteral("升级会重启产测服务；有测试任务运行时禁止升级。"
                     "升级失败会自动回滚旧版本。"),
      page);
  tip->setWordWrap(true);
  layout->addWidget(tip);
  layout->addStretch(1);

  m_otaTimer = new QTimer(this);
  m_otaTimer->setInterval(1500);
  connect(m_otaTimer, &QTimer::timeout, this, &ConfigPage::refreshOtaStatus);

  connect(m_otaSave, &QPushButton::clicked, this, &ConfigPage::saveOtaConfig);
  connect(m_otaCheck, &QPushButton::clicked, this, &ConfigPage::checkOta);
  connect(m_otaStart, &QPushButton::clicked, this, &ConfigPage::startOta);
  return page;
}

void ConfigPage::loadOta() {
  api()->get(QStringLiteral("system/update/config"),
             [this](const QJsonDocument &doc, bool ok, const QString &) {
               if (!ok) return;
               const QJsonObject cfg = doc.object();
               if (m_otaCurrent)
                 m_otaCurrent->setText(
                     QStringLiteral("当前版本 %1")
                         .arg(cfg.value(QStringLiteral("current_version"))
                                  .toString(QStringLiteral("-"))));
               if (m_otaManifest)
                 m_otaManifest->setText(
                     cfg.value(QStringLiteral("manifest_url")).toString());
               if (m_otaAutoCheck)
                 m_otaAutoCheck->setChecked(
                     cfg.value(QStringLiteral("auto_check")).toBool(true));
               if (m_otaInterval)
                 m_otaInterval->setValue(
                     cfg.value(QStringLiteral("interval_hours")).toDouble(6.0));
               refreshOtaStatus();
             });
}

void ConfigPage::refreshOtaStatus() {
  api()->get(QStringLiteral("system/update/status"),
             [this](const QJsonDocument &doc, bool ok, const QString &) {
               if (!ok) return;  // 升级重启服务期间 API 会短暂不可达
               updateOtaUi(doc.object());
             });
}

void ConfigPage::updateOtaUi(const QJsonObject &status) {
  static const QStringList busyStates = {
      QStringLiteral("starting"),   QStringLiteral("downloading"),
      QStringLiteral("verifying"),  QStringLiteral("extracting"),
      QStringLiteral("backing_up"), QStringLiteral("installing"),
      QStringLiteral("restarting"), QStringLiteral("rolling_back")};
  static const QMap<QString, QString> labels = {
      {QStringLiteral("idle"), QStringLiteral("空闲")},
      {QStringLiteral("starting"), QStringLiteral("准备")},
      {QStringLiteral("downloading"), QStringLiteral("下载中")},
      {QStringLiteral("verifying"), QStringLiteral("校验中")},
      {QStringLiteral("extracting"), QStringLiteral("解压中")},
      {QStringLiteral("backing_up"), QStringLiteral("备份中")},
      {QStringLiteral("installing"), QStringLiteral("安装中")},
      {QStringLiteral("restarting"), QStringLiteral("重启服务")},
      {QStringLiteral("rolling_back"), QStringLiteral("回滚中")},
      {QStringLiteral("done"), QStringLiteral("完成")},
      {QStringLiteral("failed"), QStringLiteral("失败")}};

  const QString state =
      status.value(QStringLiteral("state")).toString(QStringLiteral("idle"));
  const QString stateText =
      labels.value(state, state.isEmpty() ? QStringLiteral("空闲") : state);
  const int percent = status.value(QStringLiteral("percent")).toInt();
  const QString message =
      status.value(QStringLiteral("message")).toString();
  const QString error = status.value(QStringLiteral("error")).toString();
  const QString currentVersion =
      status.value(QStringLiteral("current_version")).toString();
  m_otaCurrentVersion = currentVersion;
  const QJsonArray activeTests =
      status.value(QStringLiteral("active_tests")).toArray();
  QStringList activeNames;
  for (const QJsonValue &value : activeTests) {
    const QString name = value.toString().trimmed();
    if (!name.isEmpty()) activeNames << name;
  }
  m_otaActiveSummary = activeNames.isEmpty()
                           ? QStringLiteral("无运行中工位任务")
                           : activeNames.join(QStringLiteral("、"));
  if (m_otaCurrent && !currentVersion.isEmpty())
    m_otaCurrent->setText(QStringLiteral("当前版本 %1").arg(currentVersion));

  if (m_otaState) m_otaState->setText(
      QStringLiteral("状态：%1%2")
          .arg(stateText,
               message.isEmpty() ? QString()
                                 : QStringLiteral(" · ") + message));
  if (m_otaProgress) {
    m_otaProgress->setValue(qBound(0, percent, 100));
    m_otaProgress->setVisible(state != QStringLiteral("idle"));
  }
  if (m_otaMessage) {
    m_otaMessage->setText(error);
    m_otaMessage->setVisible(!error.isEmpty());
    m_otaMessage->setStyleSheet(
        QStringLiteral("color:%1;").arg(QString::fromLatin1(Theme::Danger)));
  }

  const QJsonObject update =
      status.value(QStringLiteral("update")).toObject();
  const bool available =
      update.value(QStringLiteral("available")).toBool(false);
  m_otaLatestVersion =
      available ? update.value(QStringLiteral("latest_version")).toString()
                : QString();
  const QString active = status.value(QStringLiteral("active_tests"))
                             .toArray()
                             .isEmpty()
                             ? QString()
                             : QStringLiteral("有测试任务运行中，暂不能升级");
  if (m_otaNotes) {
    if (available) {
      QString text = QStringLiteral("发现新版本 %1（当前 %2）")
                         .arg(update.value(QStringLiteral("latest_version"))
                                  .toString(),
                              currentVersion);
      const QString notes =
          update.value(QStringLiteral("notes")).toString();
      if (!notes.isEmpty()) text += QStringLiteral("\n") + notes;
      if (!active.isEmpty()) text += QStringLiteral("\n") + active;
      m_otaNotes->setText(text);
      m_otaNotes->show();
    } else {
      const QString checkError =
          status.value(QStringLiteral("check_error")).toString();
      if (!checkError.isEmpty()) {
        m_otaNotes->setText(QStringLiteral("检查更新失败：%1").arg(checkError));
        m_otaNotes->show();
      } else {
        m_otaNotes->hide();
      }
    }
  }
  if (m_otaStart) {
    m_otaStart->setVisible(available);
    m_otaStart->setEnabled(
        status.value(QStringLiteral("can_update")).toBool(true));
    m_otaStart->setToolTip(active);
  }

  const bool busy = busyStates.contains(state);
  if (m_otaTimer) {
    if (busy) {
      if (!m_otaTimer->isActive()) m_otaTimer->start();
    } else {
      m_otaTimer->stop();
    }
  }
}

void ConfigPage::saveOtaConfig() {
  QJsonObject body;
  if (m_otaManifest)
    body.insert(QStringLiteral("manifest_url"),
                m_otaManifest->text().trimmed());
  if (m_otaAutoCheck)
    body.insert(QStringLiteral("auto_check"), m_otaAutoCheck->isChecked());
  if (m_otaInterval)
    body.insert(QStringLiteral("interval_hours"), m_otaInterval->value());
  runAction(m_otaSave, QStringLiteral("保存中…"),
            QStringLiteral("升级配置已保存"), this,
            [this, body](ActionDone done) {
              api()->post(QStringLiteral("system/update/config"), body,
                          [this, done](const QJsonDocument &doc, bool ok,
                                       const QString &error) {
                            if (!ok) {
                              done(false, error);
                              return;
                            }
                            showStatus(QStringLiteral("升级配置已保存"), false);
                            const QString version =
                                doc.object()
                                    .value(QStringLiteral("current_version"))
                                    .toString();
                            if (m_otaCurrent && !version.isEmpty())
                              m_otaCurrent->setText(
                                  QStringLiteral("当前版本 %1").arg(version));
                            refreshOtaStatus();
                            done(true, QString());
                          });
            },
            QStringLiteral("保存失败"));
}

void ConfigPage::checkOta() {
  if (m_otaCheck) m_otaCheck->setEnabled(false);
  api()->post(
      QStringLiteral("system/update/check"), QJsonObject(),
      [this](const QJsonDocument &doc, bool ok, const QString &error) {
        if (m_otaCheck) m_otaCheck->setEnabled(true);
        if (!ok) {
          showStatus(QStringLiteral("检查更新失败：%1").arg(error), true);
          refreshOtaStatus();
          return;
        }
        const QJsonObject result = doc.object();
        if (result.value(QStringLiteral("available")).toBool(false)) {
          showStatus(QStringLiteral("发现新版本 %1")
                         .arg(result.value(QStringLiteral("latest_version"))
                                  .toString()),
                     false);
        } else {
          showStatus(QStringLiteral("当前已是最新版本 %1")
                         .arg(result.value(QStringLiteral("current_version"))
                                  .toString()),
                     false);
        }
        refreshOtaStatus();
      });
}

void ConfigPage::startOta() {
  const QString current = m_otaCurrentVersion.isEmpty()
                              ? (m_otaCurrent ? m_otaCurrent->text()
                                              : QStringLiteral("-"))
                              : m_otaCurrentVersion;
  const QString target = m_otaLatestVersion.isEmpty()
                             ? QStringLiteral("未知（请先检查更新）")
                             : m_otaLatestVersion;
  const QString confirmText =
      QStringLiteral("确认立即更新？\n\n"
                     "当前版本：%1\n"
                     "目标版本：%2\n"
                     "影响工位：%3\n\n"
                     "升级会重启产测服务，期间工位任务会中断。")
          .arg(current, target,
               m_otaActiveSummary.isEmpty() ? QStringLiteral("未知")
                                            : m_otaActiveSummary);
  if (QMessageBox::question(this, QStringLiteral("确认立即更新"),
                            confirmText, QMessageBox::Yes | QMessageBox::No,
                            QMessageBox::No) != QMessageBox::Yes) {
    return;
  }
  if (m_otaStart) m_otaStart->setEnabled(false);
  api()->post(
      QStringLiteral("system/update/start"), QJsonObject(),
      [this](const QJsonDocument &doc, bool ok, const QString &error) {
        if (m_otaStart) m_otaStart->setEnabled(true);
        if (!ok) {
          showStatus(QStringLiteral("启动升级失败：%1").arg(error), true);
          return;
        }
        showStatus(QStringLiteral("已开始升级，请勿断电"), false);
        updateOtaUi(doc.object());
        if (m_otaTimer && !m_otaTimer->isActive()) m_otaTimer->start();
      });
}

void ConfigPage::switchTab(int index) { m_tabs->setCurrentIndex(index); }

void ConfigPage::showStatus(const QString &text, bool error) {
  emit statusMessage(text, error);
}

bool ConfigPage::profileExists(const QString &name) const {
  for (const QJsonValue &value : m_profiles) {
    if (value.toObject().value(QStringLiteral("name")).toString() == name) {
      return true;
    }
  }
  return false;
}

QString ConfigPage::defaultProfileForLine() const {
  for (const QString &candidate : defaultProfiles(m_line)) {
    if (profileExists(candidate)) return candidate;
  }
  return QString();
}

void ConfigPage::loadProfiles(const QString &selectAfter) {
  m_profileStatus->setText(QStringLiteral("加载中..."));
  m_profileStack->setCurrentIndex(2);

  const QPointer<ConfigPage> self(this);
  api()->get(QStringLiteral("config/profiles"),
             [self, selectAfter](const QJsonDocument &doc, bool ok,
                                 const QString &error) {
               if (!self) return;
               if (!ok) {
                 const QString detail = detailOf(doc, error);
                 if (self->m_profiles.isEmpty()) {
                   self->m_profileStatus->setText(
                       QStringLiteral("加载失败：%1").arg(detail));
                   self->m_profileStack->setCurrentIndex(2);
                 } else {
                   emit self->statusMessage(
                       QStringLiteral("加载配置列表失败：%1").arg(detail), true);
                 }
                 return;
               }

               self->m_profiles =
                   doc.object().value(QStringLiteral("profiles")).toArray();

               QString desired = selectAfter;
               if (desired.isEmpty() && !self->m_selectedName.isEmpty() &&
                   self->profileExists(self->m_selectedName)) {
                 desired = self->m_selectedName;
               }
               if (desired.isEmpty()) desired = self->defaultProfileForLine();

               int desiredRow = -1;
               self->m_suppressSelection = true;
               self->m_profileList->clear();
               for (int i = 0; i < self->m_profiles.size(); ++i) {
                 const QJsonObject profile = self->m_profiles.at(i).toObject();
                 const QString name =
                     profile.value(QStringLiteral("name")).toString();
                 auto *item = new QListWidgetItem(self->m_profileList);
                 item->setData(Qt::UserRole, name);
                 item->setSizeHint(QSize(0, 52));
                 self->m_profileList->setItemWidget(
                     item, makeProfileItemWidget(profile));
                 if (name == desired) desiredRow = i;
               }
               if (desiredRow >= 0) {
                 self->m_profileList->setCurrentRow(desiredRow);
               }
               self->m_suppressSelection = false;

               self->m_leftCard->setTitle(
                   QStringLiteral("配置列表 (%1)")
                       .arg(self->m_profiles.size()));

               if (self->m_profiles.isEmpty()) {
                 self->m_profileStack->setCurrentIndex(1);
                 self->m_selectedName.clear();
                 self->m_selectedProfile = QJsonObject();
                 self->showDetailEmpty();
                 return;
               }

               self->m_profileStack->setCurrentIndex(0);
               if (desiredRow >= 0) {
                 self->selectProfile(desired);
               } else {
                 self->m_selectedName.clear();
                 self->m_selectedProfile = QJsonObject();
                 self->showDetailEmpty();
               }
             });
}

void ConfigPage::showDetailEmpty() {
  ++m_detailSeq;  // invalidate in-flight detail requests
  m_detailStack->setCurrentIndex(0);
  m_detailTitle->setText(QStringLiteral("配置详情"));
  m_moduleTag->hide();
  m_deleteBtn->hide();
  m_dtsCombo->setEditText(QString());
  m_oemView->clear();
  m_infoName->setText(QStringLiteral("-"));
  m_infoModel->setText(QStringLiteral("-"));
  m_infoLine->setText(QStringLiteral("-"));
  m_infoPath->setText(QStringLiteral("-"));
  m_infoMeta->setText(QStringLiteral("-"));
  clearTestOptions(QStringLiteral("请选择左侧配置"));
}

void ConfigPage::selectProfile(const QString &name) {
  if (name.isEmpty()) {
    showDetailEmpty();
    return;
  }
  m_selectedName = name;
  m_detailTitle->setText(name);
  m_detailLoading->setText(QStringLiteral("加载配置详情..."));
  m_detailStack->setCurrentIndex(1);

  const int seq = ++m_detailSeq;
  const QPointer<ConfigPage> self(this);
  api()->get(QStringLiteral("config/profiles/%1").arg(encodePathSegment(name)),
             [self, seq](const QJsonDocument &doc, bool ok,
                         const QString &error) {
               if (!self || seq != self->m_detailSeq) return;
               if (!ok) {
                 const QString detail = detailOf(doc, error);
                 self->m_detailLoading->setText(
                     QStringLiteral("加载配置详情失败：%1").arg(detail));
                 emit self->statusMessage(
                     QStringLiteral("加载配置详情失败：%1").arg(detail), true);
                 return;
               }

               self->m_selectedProfile = doc.object();
               self->fillProfileDetail();
               self->m_detailStack->setCurrentIndex(2);

               QString testType = self->m_selectedProfile
                                      .value(QStringLiteral("test_type"))
                                      .toString();
               if (testType.isEmpty()) testType = interfaceTestType(self->m_line);
               self->loadTestCaseDefs(
                   testType, seq,
                   self->m_selectedProfile.value(QStringLiteral("test_options"))
                       .toObject());
             });
}

void ConfigPage::fillProfileDetail() {
  const QJsonObject profile = m_selectedProfile;
  if (m_firmwareTab)
    m_firmwareTab->onProductLineChanged(profileProductLine(profile, m_line));
  const QString name = profile.value(QStringLiteral("name")).toString();
  const QString moduleType =
      profile.value(QStringLiteral("module_type")).toString();

  m_detailTitle->setText(name);
  m_moduleTag->setVisible(!moduleType.isEmpty());
  if (!moduleType.isEmpty()) {
    m_moduleTag->setTextAndKind(moduleType, StatusTag::Success);
  }
  m_deleteBtn->show();

  m_infoName->setText(name);
  const QString model =
      profile.value(QStringLiteral("product_model")).toString();
  m_infoModel->setText(model.isEmpty() ? QStringLiteral("-") : model);
  m_infoLine->setText(lineTextForProfile(profile, m_line));
  m_infoPath->setText(
      QStringLiteral("cfg/profiles/%1/OEMconfig.ini").arg(name));

  const int oemSize = profile.value(QStringLiteral("oem_size")).toInt();
  const QString updated = formatTimestamp(
      profile.value(QStringLiteral("updated_at")).toString());
  m_infoMeta->setText(QStringLiteral("%1 字节 · 更新于 %2")
                          .arg(oemSize)
                          .arg(updated));

  m_dtsCombo->setEditText(
      profile.value(QStringLiteral("dts_type")).toString());
  const QString oem =
      profile.value(QStringLiteral("oem_content")).toString();
  m_oemView->setPlainText(oem.isEmpty() ? QStringLiteral("(空)") : oem);
}

void ConfigPage::loadDtsOptions() {
  const QPointer<ConfigPage> self(this);
  api()->get(QStringLiteral("oem/rules"),
             [self](const QJsonDocument &doc, bool ok, const QString &) {
               if (!self || !ok) return;
               const QJsonObject groups =
                   doc.object().value(QStringLiteral("dts_groups")).toObject();
               if (groups.isEmpty()) return;

               const QString current = self->m_dtsCombo->currentText();
               QSignalBlocker blocker(self->m_dtsCombo);
               self->m_dtsCombo->clear();
               for (auto it = groups.constBegin(); it != groups.constEnd();
                    ++it) {
                 for (const QJsonValue &value : it.value().toArray()) {
                   const QString dts = value.toString();
                   if (!dts.isEmpty()) self->m_dtsCombo->addItem(dts);
                 }
               }
               if (!current.isEmpty()) {
                 self->m_dtsCombo->setEditText(current);
               }
             });
}

void ConfigPage::loadTestCaseDefs(const QString &testType, int seq,
                                  const QJsonObject &savedOptions) {
  m_testSummary->setText(QStringLiteral("加载测试项目中..."));
  const QPointer<ConfigPage> self(this);
  api()->get(QStringLiteral("test-types/%1/cases")
                 .arg(encodePathSegment(testType)),
             [self, seq, savedOptions](const QJsonDocument &doc, bool ok,
                                       const QString &error) {
               if (!self || seq != self->m_detailSeq) return;
               if (!ok) {
                 const QString detail = detailOf(doc, error);
                 self->clearTestOptions(
                     QStringLiteral("加载测试项目失败：%1").arg(detail));
                 return;
               }

               QJsonArray defs;
               for (const QJsonValue &value :
                    doc.object().value(QStringLiteral("cases")).toArray()) {
                 const QJsonObject item = value.toObject();
                 const QString name =
                     item.value(QStringLiteral("name")).toString();
                 if (name.isEmpty() || name == QStringLiteral("burn_sn") ||
                     name == QStringLiteral("burn_mac")) {
                   continue;
                 }
                 QString label = caseLabels().value(name);
                 if (label.isEmpty()) {
                   label = item.value(QStringLiteral("label")).toString();
                 }
                 if (label.isEmpty()) label = name;
                 defs.append(QJsonObject{{QStringLiteral("name"), name},
                                         {QStringLiteral("label"), label}});
               }
               self->m_testCaseDefs = defs;
               self->rebuildTestOptions(savedOptions);
             });
}

void ConfigPage::rebuildTestOptions(const QJsonObject &savedOptions) {
  while (QLayoutItem *item = m_testGrid->takeAt(0)) {
    if (QWidget *widget = item->widget()) widget->deleteLater();
    delete item;
  }
  m_testChecks.clear();

  if (m_testCaseDefs.isEmpty()) {
    m_testSummary->setText(QStringLiteral("暂无可配置的测试项目"));
    m_saveOptsBtn->setEnabled(false);
    return;
  }

  QHash<QString, QString> labels;
  for (const QJsonValue &value : m_testCaseDefs) {
    const QJsonObject item = value.toObject();
    labels.insert(item.value(QStringLiteral("name")).toString(),
                  item.value(QStringLiteral("label")).toString());
  }

  int groupIndex = 0;
  for (const CaseGroupDef &groupDef : caseGroups()) {
    QStringList available;
    for (const QString &name : groupDef.names) {
      if (labels.contains(name)) available << name;
    }
    if (available.isEmpty()) continue;

    auto *group = new QWidget(m_testHost);
    auto *groupLayout = new QVBoxLayout(group);
    groupLayout->setContentsMargins(0, 0, 0, 0);
    groupLayout->setSpacing(4);

    auto *title = new QLabel(groupDef.label, group);
    title->setObjectName(QStringLiteral("muted"));
    QFont titleFont = title->font();
    titleFont.setBold(true);
    title->setFont(titleFont);
    groupLayout->addWidget(title);

    auto *divider = new QFrame(group);
    divider->setObjectName(QStringLiteral("cardDivider"));
    divider->setFrameShape(QFrame::HLine);
    divider->setFixedHeight(1);
    groupLayout->addWidget(divider);

    for (const QString &name : available) {
      auto *check = new QCheckBox(labels.value(name), group);
      check->setChecked(
          savedOptions.value(name).toBool(false));
      connect(check, &QCheckBox::toggled, this,
              [this](bool) { updateTestSummary(); });
      m_testChecks.insert(name, check);
      groupLayout->addWidget(check);
    }
    groupLayout->addStretch(1);

    m_testGrid->addWidget(group, groupIndex / 3, groupIndex % 3);
    ++groupIndex;
  }

  updateTestSummary();
}

void ConfigPage::clearTestOptions(const QString &hint) {
  while (QLayoutItem *item = m_testGrid->takeAt(0)) {
    if (QWidget *widget = item->widget()) widget->deleteLater();
    delete item;
  }
  m_testChecks.clear();
  m_testCaseDefs = QJsonArray();
  m_testSummary->setText(hint);
  m_saveOptsBtn->setEnabled(false);
}

void ConfigPage::updateTestSummary() {
  int enabled = 0;
  for (QCheckBox *check : m_testChecks) {
    if (check->isChecked()) ++enabled;
  }
  m_testSummary->setText(QStringLiteral("接口测试选项（已选 %1/%2）")
                             .arg(enabled)
                             .arg(m_testChecks.size()));
  m_saveOptsBtn->setEnabled(!m_testChecks.isEmpty() &&
                            !m_selectedName.isEmpty());
}

void ConfigPage::saveDts() {
  if (m_selectedName.isEmpty()) return;
  const QString dts = m_dtsCombo->currentText().trimmed();
  if (dts.isEmpty()) {
    showStatus(QStringLiteral("DTS_TYPE 不能为空"), true);
    return;
  }

  m_saveDtsBtn->setEnabled(false);
  const QString name = m_selectedName;
  const QPointer<ConfigPage> self(this);
  api()->put(
      QStringLiteral("config/profiles/%1/dts").arg(encodePathSegment(name)),
      QJsonObject{{QStringLiteral("dts_type"), dts}},
      [self](const QJsonDocument &doc, bool ok, const QString &error) {
        if (!self) return;
        if (!ok) {
          self->showStatus(
              QStringLiteral("保存 DTS 失败：%1").arg(detailOf(doc, error)),
              true);
          self->m_saveDtsBtn->setEnabled(true);
          return;
        }
        self->m_selectedProfile = doc.object();
        self->fillProfileDetail();
        self->showStatus(QStringLiteral("DTS 已保存"), false);
        self->m_saveDtsBtn->setEnabled(true);
      });
}

void ConfigPage::replaceOem() {
  if (m_selectedName.isEmpty()) return;
  UploadDialog dialog(QStringLiteral("替换 OEM 配置文件"),
                      {QStringLiteral("ini"), QStringLiteral("cfg"),
                       QStringLiteral("conf")},
                      this);
  if (dialog.exec() != QDialog::Accepted) return;
  const QString filePath = dialog.filePath();
  if (filePath.isEmpty()) return;

  const QString name = m_selectedName;
  if (QMessageBox::question(
          this, QStringLiteral("确认替换 OEM 配置"),
          QStringLiteral("替换配置「%1」的 OEM 文件？\n"
                         "将覆盖旧 OEM 配置文件，旧文件不会自动备份。")
              .arg(name),
          QMessageBox::Yes | QMessageBox::No, QMessageBox::No) !=
      QMessageBox::Yes) {
    return;
  }
  const QPointer<ConfigPage> self(this);
  api()->putMultipart(
      QStringLiteral("config/profiles/%1/oem").arg(encodePathSegment(name)),
      QMap<QString, QString>(), QStringLiteral("oem_file"), filePath,
      [self, name](const QJsonDocument &doc, bool ok, const QString &error) {
        if (!self) return;
        if (!ok) {
          self->showStatus(
              QStringLiteral("更新 OEM 配置失败：%1").arg(detailOf(doc, error)),
              true);
          return;
        }
        self->showStatus(QStringLiteral("OEM 配置已更新"), false);
        self->selectProfile(name);
      });
}

void ConfigPage::saveTestOptions() {
  if (m_selectedName.isEmpty() || m_testChecks.isEmpty()) return;

  QJsonObject options;
  for (auto it = m_testChecks.constBegin(); it != m_testChecks.constEnd();
       ++it) {
    options.insert(it.key(), it.value()->isChecked());
  }

  const QString name = m_selectedName;
  const QPointer<ConfigPage> self(this);
  runAction(m_saveOptsBtn, QStringLiteral("保存中…"),
            QStringLiteral("测试选项已保存"), this,
            [this, self, options, name](ActionDone done) {
              api()->put(QStringLiteral("config/profiles/%1/test-options")
                             .arg(encodePathSegment(name)),
                         QJsonObject{{QStringLiteral("test_options"), options}},
                         [self, options, done](const QJsonDocument &, bool ok,
                                               const QString &error) {
                           if (!self) {
                             done(false, error);
                             return;
                           }
                           if (!ok) {
                             done(false, error);
                             return;
                           }
                           self->m_selectedProfile.insert(
                               QStringLiteral("test_options"), options);
                           self->showStatus(
                               QStringLiteral("测试选项已保存"), false);
                           done(true, QString());
                         });
            },
            QStringLiteral("保存失败"));
}

void ConfigPage::createProfile() {
  CreateProfileDialog dialog(m_line, this);
  if (dialog.exec() != QDialog::Accepted) return;

  const QString name = dialog.profileName();
  QString filePath = dialog.oemPath();
  QSharedPointer<QTemporaryFile> temporary;
  if (filePath.isEmpty()) {
    temporary.reset(new QTemporaryFile(QDir::tempPath() +
                                       QStringLiteral("/pt-profile-XXXXXX")));
    temporary->setAutoRemove(true);
    if (!temporary->open()) {
      showStatus(QStringLiteral("无法创建临时 OEM 文件"), true);
      return;
    }
    QString product = name;
    const int dash = product.indexOf(QLatin1Char('-'));
    if (dash > 0) product = product.left(dash);
    temporary->write(
        QStringLiteral("[base]\nPRODUCT = %1\n").arg(product).toUtf8());
    temporary->close();
    filePath = temporary->fileName();
  }

  QMap<QString, QString> fields;
  fields.insert(QStringLiteral("name"), name);
  // Backend currently ignores "line" (profiles are shared across lines); the
  // field is sent for forward compatibility with config_api.create_profile.
  fields.insert(QStringLiteral("line"), dialog.lineKey());

  const QPointer<ConfigPage> self(this);
  api()->postMultipart(
      QStringLiteral("config/profiles"), fields, QStringLiteral("oem_file"),
      filePath,
      [self, temporary, name](const QJsonDocument &doc, bool ok,
                              const QString &error) {
        if (!self) return;
        if (!ok) {
          self->showStatus(
              QStringLiteral("创建失败：%1").arg(detailOf(doc, error)), true);
          return;
        }
        self->showStatus(QStringLiteral("创建成功"), false);
        self->loadProfiles(name);
      });
}

void ConfigPage::deleteProfile() {
  if (m_selectedName.isEmpty()) return;
  const QString name = m_selectedName;
  if (!ConfirmDialog::ask(
          this, QStringLiteral("确认删除"),
          QStringLiteral("确定要删除配置「%1」吗？此操作不可恢复。").arg(name))) {
    return;
  }

  const QPointer<ConfigPage> self(this);
  api()->del(QStringLiteral("config/profiles/%1").arg(encodePathSegment(name)),
             [self, name](const QJsonDocument &doc, bool ok,
                          const QString &error) {
               if (!self) return;
               if (!ok) {
                 self->showStatus(
                     QStringLiteral("删除失败：%1").arg(detailOf(doc, error)),
                     true);
                 return;
               }
               if (self->m_selectedName == name) {
                 self->m_selectedName.clear();
                 self->m_selectedProfile = QJsonObject();
                 self->showDetailEmpty();
               }
               self->showStatus(QStringLiteral("已删除"), false);
               self->loadProfiles();
             });
}

void ConfigPage::loadAiConfig() {
  m_aiStatus->setTextAndKind(QStringLiteral("加载中..."), StatusTag::Info);
  const QPointer<ConfigPage> self(this);
  api()->get(QStringLiteral("ai/config"),
             [self](const QJsonDocument &doc, bool ok, const QString &error) {
               if (!self) return;
               if (!ok) {
                 self->m_aiStatus->setTextAndKind(
                     QStringLiteral("加载 AI 配置失败：%1")
                         .arg(detailOf(doc, error)),
                     StatusTag::Danger);
                 return;
               }
               const QJsonObject config = doc.object();
               self->m_aiHasKey =
                   config.value(QStringLiteral("has_key")).toBool(
                       config.value(QStringLiteral("configured")).toBool());
               self->m_aiEndpoint->setText(
                   config.value(QStringLiteral("endpoint")).toString());
               self->m_aiModel->setText(
                   config.value(QStringLiteral("model")).toString());

               const QString provider =
                   config.value(QStringLiteral("provider")).toString();
               int providerIndex = self->m_aiProvider->findData(provider);
               if (providerIndex < 0) providerIndex = 0;
               self->m_aiProvider->setCurrentIndex(providerIndex);

               self->m_aiMaxTokens->setValue(
                   config.value(QStringLiteral("max_tokens")).toInt(4096));
               self->m_aiTemperature->setValue(
                   config.value(QStringLiteral("temperature")).toDouble(0.7));
               self->m_aiAutoComplete->setChecked(
                   config.value(QStringLiteral("auto_analyze_on_complete"))
                       .toBool(true));
               self->m_aiAutoError->setChecked(
                   config.value(QStringLiteral("auto_analyze_on_error"))
                       .toBool(true));

               self->m_aiKey->clear();
               const QString hint =
                   config.value(QStringLiteral("key_hint")).toString();
               self->m_aiKey->setPlaceholderText(
                   self->m_aiHasKey
                       ? QStringLiteral("已配置（%1），留空保持不变")
                             .arg(hint.isEmpty() ? QStringLiteral("****")
                                                 : hint)
                       : QStringLiteral("请输入 API Key"));

               const QString endpoint =
                   config.value(QStringLiteral("endpoint")).toString();
               const QString model =
                   config.value(QStringLiteral("model")).toString();
               self->m_aiStatus->setTextAndKind(
                   QStringLiteral("端点：%1 · 模型：%2 · 引擎：%3 · Key：%4")
                       .arg(endpoint.isEmpty() ? QStringLiteral("-") : endpoint,
                            model.isEmpty() ? QStringLiteral("-") : model,
                            provider.isEmpty() ? QStringLiteral("auto")
                                               : provider,
                            self->m_aiHasKey
                                ? QStringLiteral("已配置 %1")
                                      .arg(hint.isEmpty() ? QStringLiteral("****")
                                                          : hint)
                                : QStringLiteral("未配置")),
                   self->m_aiHasKey || !endpoint.isEmpty()
                       ? StatusTag::Success
                       : StatusTag::Warning);
             });
}

void ConfigPage::saveAiConfig() {
  const QString endpoint = m_aiEndpoint->text().trimmed();
  const QString model = m_aiModel->text().trimmed();
  const QString key = m_aiKey->text().trimmed();
  if (!endpoint.startsWith(QStringLiteral("http://")) &&
      !endpoint.startsWith(QStringLiteral("https://"))) {
    showStatus(QStringLiteral("API 端点必须以 http:// 或 https:// 开头"), true);
    return;
  }
  if (model.isEmpty()) {
    showStatus(QStringLiteral("模型名不能为空"), true);
    return;
  }
  if (key.isEmpty() && !m_aiHasKey) {
    showStatus(QStringLiteral("请填写 API Key"), true);
    return;
  }

  QJsonObject payload{
      {QStringLiteral("api_endpoint"), endpoint},
      {QStringLiteral("model"), model},
      {QStringLiteral("provider"), m_aiProvider->currentData().toString()},
      {QStringLiteral("max_tokens"), m_aiMaxTokens->value()},
      {QStringLiteral("temperature"), m_aiTemperature->value()},
      {QStringLiteral("auto_analyze_on_complete"),
       m_aiAutoComplete->isChecked()},
      {QStringLiteral("auto_analyze_on_error"), m_aiAutoError->isChecked()},
  };
  if (!key.isEmpty()) {
    payload.insert(QStringLiteral("api_key"), key);
  }

  m_aiSaveBtn->setEnabled(false);
  const QPointer<ConfigPage> self(this);
  api()->put(QStringLiteral("ai/config"), payload,
             [self](const QJsonDocument &doc, bool ok, const QString &error) {
               if (!self) return;
               self->m_aiSaveBtn->setEnabled(true);
               if (!ok) {
                 self->showStatus(
                     QStringLiteral("保存 AI 配置失败：%1")
                         .arg(detailOf(doc, error)),
                     true);
                 return;
               }
               const QJsonObject config = doc.object();
               self->m_aiHasKey = config.value(QStringLiteral("has_key")).toBool(
                   config.value(QStringLiteral("configured")).toBool());
               self->m_aiKey->clear();
               if (self->m_aiHasKey) {
                 const QString hint =
                     config.value(QStringLiteral("key_hint")).toString();
                 self->m_aiKey->setPlaceholderText(
                     QStringLiteral("已配置（%1），留空保持不变")
                         .arg(hint.isEmpty() ? QStringLiteral("****") : hint));
               }
               self->showStatus(QStringLiteral("AI 配置已保存并热加载"), false);
             });
}

void ConfigPage::testAiConfig() {
  m_aiTest->setText(QStringLiteral("测试连接中..."));
  m_aiTest->show();
  const QPointer<ConfigPage> self(this);
  api()->post(QStringLiteral("ai/config/test"), QJsonObject(),
              [self](const QJsonDocument &doc, bool ok, const QString &error) {
                if (!self) return;
                if (!ok) {
                  self->m_aiTest->setText(
                      QStringLiteral("连接失败：%1").arg(detailOf(doc, error)));
                  self->showStatus(QStringLiteral("AI 连接测试失败"), true);
                  return;
                }
                const QJsonObject result = doc.object();
                const bool connected =
                    result.value(QStringLiteral("ok")).toBool();
                if (connected) {
                  self->m_aiTest->setText(
                      QStringLiteral("连接成功：模型 %1 · 延迟 %2 ms · 回复：%3")
                          .arg(result.value(QStringLiteral("model")).toString(),
                               QString::number(
                                   result.value(QStringLiteral("latency_ms"))
                                       .toInt()),
                               result.value(QStringLiteral("reply"))
                                   .toString()));
                  self->showStatus(QStringLiteral("AI 连接成功"), false);
                } else {
                  self->m_aiTest->setText(
                      QStringLiteral("连接失败：%1")
                          .arg(result.value(QStringLiteral("error"))
                                   .toString()));
                  self->showStatus(QStringLiteral("AI 连接失败"), true);
                }
              });
}

void ConfigPage::reloadAiConfig() {
  const QPointer<ConfigPage> self(this);
  runAction(qobject_cast<QPushButton *>(sender()), QStringLiteral("加载中…"),
            QStringLiteral("AI 配置已重新加载"), this,
            [this, self](ActionDone done) {
              api()->post(QStringLiteral("ai/config/reload"), QJsonObject(),
                          [self, done](const QJsonDocument &, bool ok,
                                       const QString &error) {
                            if (!ok) {
                              done(false, error);
                              return;
                            }
                            if (self) {
                              self->showStatus(
                                  QStringLiteral("AI 配置已重新加载"), false);
                              self->loadAiConfig();
                            }
                            done(true, QString());
                          });
            },
            QStringLiteral("重新加载失败"));
}

void ConfigPage::loadNetwork() {
  m_netStatus->setText(QStringLiteral("加载中..."));
  m_netStatus->show();
  m_netSaveBtn->setEnabled(false);

  const QPointer<ConfigPage> self(this);
  api()->get(QStringLiteral("config/network"),
             [self](const QJsonDocument &doc, bool ok, const QString &error) {
               if (!self) return;
               if (!ok) {
                 self->m_netStatus->setText(
                     QStringLiteral("加载网络配置失败：%1")
                         .arg(detailOf(doc, error)));
                 return;
               }

               const QJsonObject data = doc.object();
               self->m_netAddress->setText(
                   data.value(QStringLiteral("address")).toString());
               self->m_netMask->setText(
                   data.value(QStringLiteral("netmask")).toString());
               self->m_netGateway->setText(
                   data.value(QStringLiteral("gateway")).toString());

               QStringList dns;
               for (const QJsonValue &value :
                    data.value(QStringLiteral("dns")).toArray()) {
                 dns << value.toString();
               }
               self->m_netDns->setText(dns.join(QStringLiteral(",")));

               QString live = data.value(QStringLiteral("current_ip")).toString();
               if (live.isEmpty()) {
                 live = data.value(QStringLiteral("self_ip")).toString();
               }
               self->m_netLive->setText(
                   QStringLiteral("当前生效：%1")
                       .arg(live.isEmpty() ? QStringLiteral("未知") : live));

               const QJsonObject applyState =
                   data.value(QStringLiteral("apply_state")).toObject();
               const QString stateText =
                   applyState.value(QStringLiteral("status")).toString();
               if (!stateText.isEmpty() &&
                   stateText != QStringLiteral("idle")) {
                 StatusTag::Kind kind = StatusTag::Info;
                 if (stateText == QStringLiteral("ok")) {
                   kind = StatusTag::Success;
                 } else if (stateText == QStringLiteral("applying")) {
                   kind = StatusTag::Warning;
                 } else {
                   kind = StatusTag::Danger;
                 }
                 const QString message =
                     applyState.value(QStringLiteral("message")).toString();
                 self->m_netApplyState->setTextAndKind(
                     message.isEmpty()
                         ? stateText
                         : QStringLiteral("%1：%2").arg(stateText, message),
                     kind);
                 self->m_netApplyState->show();
               } else {
                 self->m_netApplyState->hide();
               }

               self->m_netStatus->setText(QString());
               self->m_netStatus->hide();
               self->m_netSaveBtn->setEnabled(true);
             });
}

void ConfigPage::saveNetwork() {
  const QString address = m_netAddress->text().trimmed();
  if (address.isEmpty()) {
    showStatus(QStringLiteral("请填写 IP 地址"), true);
    return;
  }
  if (!ConfirmDialog::ask(
          this, QStringLiteral("确认修改网络"),
          QStringLiteral("将把 eth0 改为 %1，%2 秒后生效，当前页面会断开。继续？")
              .arg(address)
              .arg(m_networkDelay))) {
    return;
  }

  QJsonArray dns;
  for (const QString &part :
       m_netDns->text().split(QLatin1Char(','), Qt::SkipEmptyParts)) {
    const QString value = part.trimmed();
    if (!value.isEmpty()) dns.append(value);
  }

  QJsonObject payload{
      {QStringLiteral("address"), address},
      {QStringLiteral("gateway"), m_netGateway->text().trimmed()},
      {QStringLiteral("dns"), dns},
  };
  const QString netmask = m_netMask->text().trimmed();
  if (!netmask.isEmpty()) {
    payload.insert(QStringLiteral("netmask"), netmask);
  }

  m_netSaveBtn->setEnabled(false);
  const QPointer<ConfigPage> self(this);
  api()->put(QStringLiteral("config/network"), payload,
             [self, address](const QJsonDocument &doc, bool ok,
                            const QString &error) {
               if (!self) return;
               self->m_netSaveBtn->setEnabled(true);
               if (!ok) {
                 self->showStatus(
                     QStringLiteral("保存网络配置失败：%1")
                         .arg(detailOf(doc, error)),
                     true);
                 return;
               }
               const QJsonObject result = doc.object();
               const int delay =
                   result.value(QStringLiteral("delay_seconds")).toInt(3);
               self->m_networkDelay = delay > 0 ? delay : 3;
               QString url = result.value(QStringLiteral("access_url")).toString();
               if (url.isEmpty()) url = address;
               self->showStatus(
                   QStringLiteral("已提交，%1 秒后生效：%2")
                       .arg(self->m_networkDelay)
                       .arg(url),
                   false);
               self->m_netApplyState->setTextAndKind(
                   QStringLiteral("applying：等待新地址生效"), StatusTag::Warning);
               self->m_netApplyState->show();
             });
}

void ConfigPage::loadStorage() {
  m_storageStatus->setText(QStringLiteral("加载中..."));
  m_storageStatus->show();
  m_storageSaveBtn->setEnabled(false);

  const QPointer<ConfigPage> self(this);
  api()->get(QStringLiteral("config/storage"),
             [self](const QJsonDocument &doc, bool ok, const QString &error) {
               if (!self) return;
               if (!ok) {
                 self->m_storageStatus->setText(
                     QStringLiteral("加载存储配置失败：%1")
                         .arg(detailOf(doc, error)));
                 return;
               }

               const QJsonObject data = doc.object();
               const QString root =
                   data.value(QStringLiteral("root")).toString();

               QSignalBlocker blocker(self->m_storageRoot);
               self->m_storageRoot->clear();
               const QJsonArray locations =
                   data.value(QStringLiteral("locations")).toArray();
               for (const QJsonValue &value : locations) {
                 const QJsonObject location = value.toObject();
                 const QString path =
                     location.value(QStringLiteral("path")).toString();
                 QString label = QStringLiteral("%1（可用 %2G / 共 %3G）")
                                     .arg(path,
                                          location.value(QStringLiteral("free_gb"))
                                              .toVariant()
                                              .toString(),
                                          location.value(QStringLiteral("total_gb"))
                                              .toVariant()
                                              .toString());
                 const QString note =
                     location.value(QStringLiteral("note")).toString();
                 if (!note.isEmpty()) {
                   label += QStringLiteral(" · %1").arg(note);
                 }
                 self->m_storageRoot->addItem(label, path);
               }
               if (self->m_storageRoot->count() == 0 && !root.isEmpty()) {
                 self->m_storageRoot->addItem(root, root);
               }
               const int rootIndex =
                   self->m_storageRoot->findData(root);
               if (rootIndex >= 0) self->m_storageRoot->setCurrentIndex(rootIndex);
               blocker.unblock();

               self->m_storageInfo->setText(
                   QStringLiteral("可用 %1G / 共 %2G")
                       .arg(data.value(QStringLiteral("free_gb"))
                                .toVariant()
                                .toString(),
                            data.value(QStringLiteral("total_gb"))
                                .toVariant()
                                .toString()));
               self->m_storageDetail->setText(
                   QStringLiteral("日志：%1 · 抓拍：%2 · 报告：%3")
                       .arg(data.value(QStringLiteral("logs_dir")).toString(),
                            data.value(QStringLiteral("captures_dir")).toString(),
                            data.value(QStringLiteral("reports_dir")).toString()));

               self->m_storageStatus->setText(QString());
               self->m_storageStatus->hide();
               self->m_storageSaveBtn->setEnabled(true);
             });
}

void ConfigPage::saveStorage() {
  QString root = m_storageRoot->currentData().toString();
  if (root.isEmpty()) root = m_storageRoot->currentText().trimmed();
  if (root.isEmpty()) {
    showStatus(QStringLiteral("请选择保存目录"), true);
    return;
  }

  m_storageSaveBtn->setEnabled(false);
  const QPointer<ConfigPage> self(this);
  api()->put(QStringLiteral("config/storage"),
             QJsonObject{{QStringLiteral("root"), root}},
             [self](const QJsonDocument &doc, bool ok, const QString &error) {
               if (!self) return;
               self->m_storageSaveBtn->setEnabled(true);
               if (!ok) {
                 self->m_storageStatus->setText(
                     QStringLiteral("保存失败：%1").arg(detailOf(doc, error)));
                 self->m_storageStatus->show();
                 self->showStatus(
                     QStringLiteral("保存数据保存位置失败：%1")
                         .arg(detailOf(doc, error)),
                     true);
                 return;
               }
               self->showStatus(QStringLiteral("数据保存位置已更新"), false);
               self->loadStorage();
             });
}
