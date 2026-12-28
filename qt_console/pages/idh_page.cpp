#include "pages/idh_page.h"

#include "api_client.h"
#include "pages/firmware_prepare_dialog.h"
#include "ui/theme.h"
#include "ui/widgets.h"

#include <QApplication>
#include <QDebug>

#include <functional>
#include <memory>
#include <QCheckBox>
#include <QClipboard>
#include <QComboBox>
#include <QDialog>
#include <QDialogButtonBox>
#include <QFormLayout>
#include <QGridLayout>
#include <QHBoxLayout>
#include <QHeaderView>
#include <QJsonDocument>
#include <QJsonValue>
#include <QInputDialog>
#include <QLabel>
#include <QLineEdit>
#include <QMessageBox>
#include <QPointer>
#include <QPushButton>
#include <QScrollArea>
#include <QSignalBlocker>
#include <QSpinBox>
#include <QTableWidgetItem>
#include <QVBoxLayout>

namespace {

QString jstr(const QJsonObject &object, const char *key,
             const QString &fallback = QString()) {
  return object.value(QString::fromLatin1(key)).toString(fallback);
}

int jint(const QJsonObject &object, const char *key, int fallback = 0) {
  return object.value(QString::fromLatin1(key)).toInt(fallback);
}

// SE13 工单只下发 Device SN；SN/MAC 由设备回读，未回读前不要拿 Device SN 冒充 SN
QString snDisplay(const QJsonObject &entry) {
  const QString sn = jstr(entry, "sn");
  if (!sn.isEmpty()) return sn;
  return entry.value(QStringLiteral("sn_from_device")).toBool()
             ? QStringLiteral("设备回读")
             : QStringLiteral("-");
}

QString macDisplay(const QJsonObject &entry, const char *key) {
  const QString mac = jstr(entry, key);
  if (!mac.isEmpty()) return mac;
  return entry.value(QStringLiteral("sn_from_device")).toBool()
             ? QStringLiteral("设备回读")
             : QStringLiteral("-");
}

bool anySnFromDevice(const QJsonArray &rows) {
  for (const QJsonValue &value : rows) {
    if (value.toObject().value(QStringLiteral("sn_from_device")).toBool())
      return true;
  }
  return false;
}

QString apiError(const QJsonDocument &doc, const QString &fallback) {
  const QJsonValue detail = doc.object().value(QStringLiteral("detail"));
  if (detail.isString() && !detail.toString().isEmpty())
    return detail.toString();
  if (detail.isObject()) {
    const QString message =
        detail.toObject().value(QStringLiteral("message")).toString();
    if (!message.isEmpty()) return message;
  }
  return fallback;
}

QTableWidgetItem *item(const QString &text, bool muted = false) {
  auto *cell = new QTableWidgetItem(text);
  cell->setFlags(cell->flags() & ~Qt::ItemIsEditable);
  if (muted) cell->setForeground(QColor(QString::fromLatin1(Theme::Info)));
  return cell;
}

QString stateColor(const QString &state) {
  if (state == QStringLiteral("PASS")) return QString::fromLatin1(Theme::Success);
  if (state == QStringLiteral("FAIL")) return QString::fromLatin1(Theme::Danger);
  if (state == QStringLiteral("RUNNING"))
    return QString::fromLatin1(Theme::Warning);
  return QString::fromLatin1(Theme::Info);
}

QString joinStrings(const QJsonArray &values) {
  QStringList parts;
  for (const QJsonValue &value : values) {
    const QString text = value.toString();
    if (!text.isEmpty()) parts << text;
  }
  return parts.join(QStringLiteral("；"));
}

QString resultText(const QJsonObject &result) {
  if (result.isEmpty()) return QStringLiteral("-");
  QStringList parts;
  parts << jstr(result, "state");
  const QString time = jstr(result, "time", jstr(result, "finished_at"));
  if (!time.isEmpty()) parts << time;
  const QString error = jstr(result, "error");
  if (!error.isEmpty()) parts << error;
  const QString fails =
      joinStrings(result.value(QStringLiteral("fail_items")).toArray());
  if (!fails.isEmpty()) parts << fails;
  return parts.join(QStringLiteral(" · "));
}

bool jsonFlag(const QJsonObject &object, const char *key, bool fallback) {
  const QJsonValue value = object.value(QString::fromLatin1(key));
  if (value.isUndefined() || value.isNull()) return fallback;
  if (value.isBool()) return value.toBool();
  if (value.isDouble()) return value.toInt() != 0;
  const QString text = value.toString().trimmed().toLower();
  if (text == QStringLiteral("true") || text == QStringLiteral("1") ||
      text == QStringLiteral("yes"))
    return true;
  if (text == QStringLiteral("false") || text == QStringLiteral("0") ||
      text == QStringLiteral("no"))
    return false;
  return fallback;
}

QString orderReasonLabel(const QString &reason) {
  const QString key = reason.trimmed();
  if (key.isEmpty()) return QString();
  if (key == QStringLiteral("rework_sn_not_assigned"))
    return QStringLiteral("返工单尚未下发 SN（rework_sn_not_assigned）");
  return key;
}

QString reworkItemStatusText(const QJsonObject &entry) {
  QStringList parts;
  const QString status = jstr(entry, "status").trimmed();
  const QString reason = jstr(entry, "reason").trimmed();
  const QString replacedBy = jstr(entry, "replaced_by").trimmed();
  if (!status.isEmpty()) parts << status;
  if (!reason.isEmpty()) parts << reason;
  if (!replacedBy.isEmpty())
    parts << QStringLiteral("replaced_by=%1").arg(replacedBy);
  return parts.isEmpty() ? QStringLiteral("-")
                         : parts.join(QStringLiteral(" · "));
}

QString reworkItemPolicy(const QJsonObject &entry) {
  const QString policy = jstr(entry, "identity_policy").trimmed();
  if (!policy.isEmpty()) return policy;
  const QString action = jstr(entry, "action").trimmed();
  if (action == QStringLiteral("reburn")) return QStringLiteral("reburn");
  if (action == QStringLiteral("retest")) return QStringLiteral("keep");
  return QStringLiteral("-");
}

}  // namespace

IdhPage::IdhPage(ApiClient *api, QWidget *parent) : PageWidget(api, parent) {
  buildUi();
}

void IdhPage::buildUi() {
  auto *root = new QVBoxLayout(this);
  root->setContentsMargins(20, 20, 20, 20);
  root->setSpacing(16);

  auto *header = new PageHeader(QStringLiteral("工单任务"), this);
  header->setTitlePixelSize(24);
  root->addWidget(header);

  auto *scroll = new QScrollArea(this);
  scroll->setWidgetResizable(true);
  scroll->setFrameShape(QFrame::NoFrame);
  auto *content = new QWidget(scroll);
  auto *layout = new QVBoxLayout(content);
  layout->setContentsMargins(0, 0, 4, 0);
  layout->setSpacing(16);
  m_contentLayout = layout;
  m_codeCard = buildCodeCard();
  m_historyCard = buildHistoryCard();
  layout->addWidget(m_codeCard);
  layout->addWidget(m_historyCard);
  layout->addWidget(buildOrderCard());
  layout->addWidget(buildReworkCard());
  layout->addStretch(1);
  scroll->setWidget(content);
  root->addWidget(scroll, 1);
}

Card *IdhPage::buildCodeCard() {
  auto *card = new Card(QStringLiteral("输入产测码"), this);
  auto *row = new QWidget(card);
  auto *layout = new QHBoxLayout(row);
  layout->setContentsMargins(0, 0, 0, 0);
  layout->setSpacing(12);
  layout->addWidget(new QLabel(QStringLiteral("产测码"), row));
  m_codeInput = new QLineEdit(row);
  m_codeInput->setObjectName(QStringLiteral("idhCodeInput"));
  m_codeInput->setMaxLength(32);
  m_codeInput->setPlaceholderText(QStringLiteral("请输入产测码（4–32 位，返工码如 AATEKHP8RW1）"));
  m_codeInput->setFixedWidth(260);
  layout->addWidget(m_codeInput);
  m_fetchButton = new QPushButton(QStringLiteral("获取工单"), row);
  m_fetchButton->setObjectName(QStringLiteral("primary"));
  layout->addWidget(m_fetchButton);
  layout->addStretch(1);
  card->addWidget(row);

  m_codeHint = mutedLabel(
      QStringLiteral("输入产测码后自动获取工单号、产品型号、SN、MAC 和 OEM 配置，"
                     "并把本机待测 SN 导入号池。"),
      card);
  m_codeHint->setWordWrap(true);
  card->addWidget(m_codeHint);

  connect(m_fetchButton, &QPushButton::clicked, this, &IdhPage::fetchOrder);
  connect(m_codeInput, &QLineEdit::returnPressed, this, &IdhPage::fetchOrder);
  connect(m_codeInput, &QLineEdit::textChanged, this, [this](const QString &) {
    const QString upper = m_codeInput->text().toUpper();
    if (upper != m_codeInput->text()) {
      const QSignalBlocker blocker(m_codeInput);
      m_codeInput->setText(upper);
    }
  });
  return card;
}

Card *IdhPage::buildHistoryCard() {
  auto *card = new Card(QStringLiteral("历史工单"), this);
  auto *head = new QWidget(card);
  auto *headLayout = new QHBoxLayout(head);
  headLayout->setContentsMargins(0, 0, 0, 0);
  headLayout->setSpacing(8);
  m_historyState = mutedLabel(QStringLiteral("加载中…"), head);
  m_historyRefresh = new QPushButton(QStringLiteral("刷新"), head);
  headLayout->addWidget(m_historyState, 1);
  headLayout->addWidget(m_historyRefresh);
  card->addWidget(head);

  m_historyTable = new DataTable(card);
  m_historyTable->setHeaders(
      {QStringLiteral("产测码"), QStringLiteral("工单号"),
       QStringLiteral("产品型号"), QStringLiteral("SN 数"),
       QStringLiteral("最近更新"), QStringLiteral("操作")});
  m_historyTable->setMinimumHeight(160);
  m_historyTable->horizontalHeader()->setSectionResizeMode(
      2, QHeaderView::Stretch);
  m_historyTable->setColumnWidth(0, 120);
  m_historyTable->setColumnWidth(1, 180);
  m_historyTable->setColumnWidth(3, 70);
  m_historyTable->setColumnWidth(4, 170);
  m_historyTable->setColumnWidth(5, 150);
  m_historyTable->hide();
  card->addWidget(m_historyTable);

  connect(m_historyRefresh, &QPushButton::clicked, this, &IdhPage::loadHistory);
  return card;
}

Card *IdhPage::buildOrderCard() {
  m_orderCard = new Card(QStringLiteral("工单信息"), this);
  m_orderCard->hide();

  auto *head = new QWidget(m_orderCard);
  auto *headLayout = new QHBoxLayout(head);
  headLayout->setContentsMargins(0, 0, 0, 0);
  headLayout->setSpacing(8);
  headLayout->addStretch(1);
  m_fillButton = new QPushButton(QStringLiteral("回填结果"), head);
  m_historyResultButton = new QPushButton(QStringLiteral("历史结果"), head);
  m_typeButton = new QPushButton(QStringLiteral("选择测试类型"), head);
  m_typeButton->setObjectName(QStringLiteral("primary"));
  m_fillHint = mutedLabel(QString(), head);
  m_fillHint->setObjectName(QStringLiteral("reworkFillHint"));
  m_fillHint->setWordWrap(true);
  m_fillHint->hide();
  headLayout->addWidget(m_fillHint);
  headLayout->addWidget(m_fillButton);
  headLayout->addWidget(m_historyResultButton);
  headLayout->addWidget(m_typeButton);
  m_orderCard->addWidget(head);

  auto *gridHost = new QWidget(m_orderCard);
  auto *grid = new QGridLayout(gridHost);
  grid->setContentsMargins(0, 0, 0, 0);
  grid->setHorizontalSpacing(12);
  grid->setVerticalSpacing(8);
  addInfoRow(grid, 0, 0, QStringLiteral("工单号"), &m_infoWo);
  addInfoRow(grid, 0, 1, QStringLiteral("产测码"), &m_infoCode);
  addInfoRow(grid, 0, 2, QStringLiteral("产品型号"), &m_infoModel);
  addInfoRow(grid, 1, 0, QStringLiteral("待测 SN"), &m_infoSnCount);
  addInfoRow(grid, 1, 1, QStringLiteral("IDH 生产商"), &m_infoIdh);
  addInfoRow(grid, 1, 2, QStringLiteral("终端客户"), &m_infoCustomer);
  addInfoRow(grid, 2, 0, QStringLiteral("BOM 版本"), &m_infoBom);
  addInfoRow(grid, 2, 1, QStringLiteral("固件版本"), &m_infoFirmware);
  addInfoRow(grid, 2, 2, QStringLiteral("本机导入"), &m_infoImport);
  grid->setColumnStretch(1, 1);
  grid->setColumnStretch(3, 1);
  grid->setColumnStretch(5, 1);
  m_orderCard->addWidget(gridHost);

  m_oemConfig = mutedLabel(QString(), m_orderCard);
  m_oemConfig->setWordWrap(true);
  m_orderCard->addWidget(m_oemConfig);

  m_fwPrepareNote = mutedLabel(QString(), m_orderCard);
  m_fwPrepareNote->setObjectName(QStringLiteral("fwPrepareNote"));
  m_fwPrepareNote->setWordWrap(true);
  m_fwPrepareNote->hide();
  m_orderCard->addWidget(m_fwPrepareNote);

  auto *snHead = new QWidget(m_orderCard);
  auto *snLayout = new QHBoxLayout(snHead);
  snLayout->setContentsMargins(0, 0, 0, 0);
  snLayout->setSpacing(8);
  m_snHead = new QLabel(QStringLiteral("SN / MAC"), snHead);
  m_snHead->setObjectName(QStringLiteral("sectionTitle"));
  auto *copy = new QPushButton(QStringLiteral("复制 SN"), snHead);
  copy->setObjectName(QStringLiteral("linkButton"));
  snLayout->addWidget(m_snHead);
  snLayout->addStretch(1);
  snLayout->addWidget(copy);
  m_orderCard->addWidget(snHead);

  m_snTable = new DataTable(m_orderCard);
  m_snTable->setObjectName(QStringLiteral("reworkSnTable"));
  m_snTable->setHeaders({QStringLiteral("#"), QStringLiteral("SN"),
                         QStringLiteral("Device SN"), QStringLiteral("MAC0"),
                         QStringLiteral("MAC1")});
  m_snTable->setMinimumHeight(220);
  m_snTable->horizontalHeader()->setSectionResizeMode(1, QHeaderView::Stretch);
  m_snTable->horizontalHeader()->setSectionResizeMode(2, QHeaderView::Stretch);
  m_snTable->setColumnWidth(0, 50);
  m_snTable->setColumnWidth(3, 160);
  m_snTable->setColumnWidth(4, 160);
  m_orderCard->addWidget(m_snTable);

  connect(copy, &QPushButton::clicked, this, &IdhPage::copySns);
  connect(m_fillButton, &QPushButton::clicked, this, &IdhPage::fillResults);
  connect(m_typeButton, &QPushButton::clicked, this, &IdhPage::openTypeDialog);
  connect(m_historyResultButton, &QPushButton::clicked, this, [this]() {
    openHistoryDetail(orderCode());
  });
  return m_orderCard;
}

Card *IdhPage::buildReworkCard() {
  m_reworkCard = new Card(QStringLiteral("返工批次策略"), this);
  m_reworkCard->setObjectName(QStringLiteral("reworkCard"));
  m_reworkCard->setStyleSheet(QStringLiteral(
      "QFrame#reworkCard { background-color:#0f3460; border:1px solid #e6a23c;"
      " border-radius:4px; }"));
  m_reworkCard->hide();

  m_reworkReady = new QLabel(m_reworkCard);
  m_reworkReady->setObjectName(QStringLiteral("reworkReadyLabel"));
  m_reworkReady->setWordWrap(true);
  m_reworkReady->setTextInteractionFlags(Qt::TextSelectableByMouse);
  m_reworkCard->addWidget(m_reworkReady);

  m_reworkInfo = mutedLabel(QString(), m_reworkCard);
  m_reworkInfo->setWordWrap(true);
  m_reworkCard->addWidget(m_reworkInfo);

  auto *row = new QWidget(m_reworkCard);
  auto *layout = new QHBoxLayout(row);
  layout->setContentsMargins(0, 0, 0, 0);
  layout->setSpacing(12);
  layout->addWidget(new QLabel(QStringLiteral("批次身份"), row));
  m_identityPolicy = new QComboBox(row);
  m_identityPolicy->setObjectName(QStringLiteral("identityPolicyCombo"));
  m_identityPolicy->addItem(QStringLiteral("保号（keep）"), QStringLiteral("keep"));
  m_identityPolicy->addItem(QStringLiteral("换号（reburn）"), QStringLiteral("reburn"));
  layout->addWidget(m_identityPolicy);
  layout->addWidget(new QLabel(QStringLiteral("批次固件"), row));
  m_flashPolicy = new QComboBox(row);
  m_flashPolicy->setObjectName(QStringLiteral("flashPolicyCombo"));
  m_flashPolicy->addItem(QStringLiteral("刷固件（flash）"), QStringLiteral("flash"));
  m_flashPolicy->addItem(QStringLiteral("不刷固件（no_flash）"),
                         QStringLiteral("no_flash"));
  m_flashPolicy->setCurrentIndex(1);  // 默认不刷，避免返工误刷机
  layout->addWidget(m_flashPolicy);
  layout->addStretch(1);
  m_reworkCard->addWidget(row);

  m_reworkHint = mutedLabel(QString(), m_reworkCard);
  m_reworkHint->setObjectName(QStringLiteral("reworkHintLabel"));
  m_reworkHint->setWordWrap(true);
  m_reworkCard->addWidget(m_reworkHint);

  m_reworkWarn = new QLabel(m_reworkCard);
  m_reworkWarn->setObjectName(QStringLiteral("reworkPolicyWarnLabel"));
  m_reworkWarn->setWordWrap(true);
  m_reworkWarn->setStyleSheet(
      QStringLiteral("color:%1;").arg(QString::fromLatin1(Theme::Warning)));
  m_reworkWarn->hide();
  m_reworkCard->addWidget(m_reworkWarn);
  connect(m_identityPolicy, QOverload<int>::of(&QComboBox::currentIndexChanged),
          this, [this](int) { updateReworkUi(); });
  connect(m_flashPolicy, QOverload<int>::of(&QComboBox::currentIndexChanged),
          this, [this](int) { updateReworkUi(); });
  return m_reworkCard;
}

bool IdhPage::isReworkOrder() const {
  const QString orderType =
      jstr(m_order, "order_type").trimmed().toLower();
  if (!orderType.isEmpty()) return orderType == QStringLiteral("rework");
  return !jstr(m_order, "rework_of_test_code").isEmpty() ||
         !m_order.value(QStringLiteral("origin_wo_nos")).toArray().isEmpty();
}

bool IdhPage::isOrderReady() const {
  if (m_order.isEmpty()) return true;
  // 旧生产单没有 ready 字段；返工单按契约透传 ready=false/reason。
  if (!isReworkOrder()) return true;
  return jsonFlag(m_order, "ready", true);
}

QString IdhPage::orderReasonText() const {
  return orderReasonLabel(jstr(m_order, "reason"));
}

void IdhPage::configureSnTable(bool rework) {
  if (!m_snTable || m_snTableRework == rework) return;
  m_snTableRework = rework;
  m_snTable->setColumnCount(0);
  if (rework) {
    m_snTable->setHeaders({QStringLiteral("#"), QStringLiteral("SN"),
                           QStringLiteral("Device SN"),
                           QStringLiteral("新 DEVICE_SN(reburn)"),
                           QStringLiteral("来源单"),
                           QStringLiteral("来源状态"),
                           QStringLiteral("身份策略"),
                           QStringLiteral("认领键"),
                           QStringLiteral("状态·原因")});
    m_snTable->horizontalHeader()->setSectionResizeMode(
        2, QHeaderView::Stretch);
    m_snTable->horizontalHeader()->setSectionResizeMode(
        3, QHeaderView::Stretch);
    m_snTable->horizontalHeader()->setSectionResizeMode(
        8, QHeaderView::Stretch);
    m_snTable->setColumnWidth(0, 36);
    m_snTable->setColumnWidth(1, 120);
    m_snTable->setColumnWidth(4, 150);
    m_snTable->setColumnWidth(5, 90);
    m_snTable->setColumnWidth(6, 90);
    m_snTable->setColumnWidth(7, 140);
  } else {
    m_snTable->setHeaders({QStringLiteral("#"), QStringLiteral("SN"),
                           QStringLiteral("Device SN"), QStringLiteral("MAC0"),
                           QStringLiteral("MAC1")});
    m_snTable->horizontalHeader()->setSectionResizeMode(
        1, QHeaderView::Stretch);
    m_snTable->horizontalHeader()->setSectionResizeMode(
        2, QHeaderView::Stretch);
    m_snTable->setColumnWidth(0, 50);
    m_snTable->setColumnWidth(3, 160);
    m_snTable->setColumnWidth(4, 160);
  }
}

void IdhPage::repositionReworkCard(bool rework) {
  if (!m_contentLayout || !m_reworkCard) return;
  if (rework == m_reworkAtTop) return;
  m_reworkAtTop = rework;
  m_contentLayout->removeWidget(m_reworkCard);
  int index = m_contentLayout->indexOf(m_codeCard);
  if (index < 0) index = 0;
  if (rework) {
    // 识别为返工后把“返工批次策略”卡上移到产测码卡下方并高亮
    m_contentLayout->insertWidget(index + 1, m_reworkCard);
  } else {
    const int orderIndex = m_contentLayout->indexOf(m_orderCard);
    m_contentLayout->insertWidget(orderIndex >= 0 ? orderIndex + 1 : 3,
                                  m_reworkCard);
  }
}

QString IdhPage::identityPolicy() const {
  return m_identityPolicy
             ? m_identityPolicy->currentData().toString()
             : QStringLiteral("keep");
}

QString IdhPage::flashPolicy() const {
  return m_flashPolicy
             ? m_flashPolicy->currentData().toString()
             : QStringLiteral("no_flash");
}

void IdhPage::updateReworkUi() {
  if (!m_reworkCard) return;
  const bool rework = isReworkOrder();
  if (!rework) {
    m_reworkCard->hide();
    repositionReworkCard(false);
    if (m_fillButton) {
      m_fillButton->setEnabled(true);
      m_fillButton->setToolTip(QString());
    }
    if (m_fillHint) m_fillHint->hide();
    if (m_typeButton) m_typeButton->setEnabled(!m_busy);
    return;
  }
  repositionReworkCard(true);

  // G1 返工就绪状态条：ready / reason / blocked_count / sn_total / sn_count /
  // origin_wo_nos / inherited_from_wo_no；ready=false 禁用“选择测试类型”。
  const bool ready = isOrderReady();
  QStringList origins;
  for (const QJsonValue &value :
       m_order.value(QStringLiteral("origin_wo_nos")).toArray()) {
    const QString text = value.toString();
    if (!text.isEmpty()) origins << text;
  }
  if (origins.isEmpty()) {
    const QString single = jstr(m_order, "origin_wo_no");
    if (!single.isEmpty()) origins << single;
  }
  const QString inherited = jstr(m_order, "inherited_from_wo_no");
  const int snCount = jint(m_order, "sn_count");
  const int snTotal = m_order.contains(QStringLiteral("sn_total"))
                          ? jint(m_order, "sn_total")
                          : snCount;
  const int blocked = jint(m_order, "blocked_count");
  const QString reason = orderReasonText();
  QStringList readyParts;
  readyParts << (ready ? QStringLiteral("就绪：ready=true")
                       : QStringLiteral("未就绪：ready=false"));
  if (!ready && !reason.isEmpty())
    readyParts << QStringLiteral("原因：%1").arg(reason);
  readyParts << QStringLiteral("blocked_count=%1").arg(blocked);
  readyParts << QStringLiteral("sn_total=%1 / sn_count=%2")
                    .arg(snTotal)
                    .arg(snCount);
  if (!origins.isEmpty())
    readyParts << QStringLiteral("来源生产单：%1")
                      .arg(origins.join(QStringLiteral("、")));
  if (!inherited.isEmpty())
    readyParts << QStringLiteral("继承自：%1").arg(inherited);
  if (m_reworkReady) {
    QString escaped;
    for (QString &part : readyParts) part = part.toHtmlEscaped();
    escaped = readyParts.join(QStringLiteral(" ｜ "));
    m_reworkReady->setTextFormat(Qt::RichText);
    m_reworkReady->setText(
        (ready ? QStringLiteral("<b>返工单就绪</b> ｜ ")
               : QStringLiteral("<b>返工单未就绪（不能创建任务）</b> ｜ ")) +
        escaped);
    m_reworkReady->setStyleSheet(
        QStringLiteral("color:%1;")
            .arg(QString::fromLatin1(ready ? Theme::Success : Theme::Danger)));
  }

  QStringList parts;
  parts << QStringLiteral("订单类型：返工（rework）");
  if (!origins.isEmpty())
    parts << QStringLiteral("来源生产单：%1")
                 .arg(origins.join(QStringLiteral("、")));
  const QString reworkOf = jstr(m_order, "rework_of_test_code");
  if (!reworkOf.isEmpty())
    parts << QStringLiteral("原产测码：%1").arg(reworkOf);
  parts << QStringLiteral("仅支持接口循环测试");
  m_reworkInfo->setText(parts.join(QStringLiteral(" ｜ ")));

  if (m_typeButton) m_typeButton->setEnabled(ready && !m_busy);
  if (m_fillButton) {
    // B2：返工 no_flash 不建 OEM 绑定，手动回填会 400；返工结果由
    // auto_fill_on_complete 自动回填，补传走 outbox。
    m_fillButton->setEnabled(false);
    m_fillButton->setToolTip(QStringLiteral(
        "返工结果测试完成自动回填，补传用 outbox"));
  }
  if (m_fillHint) {
    m_fillHint->setText(QStringLiteral(
        "返工单：测试完成自动回填，补传用 outbox（手动回填已禁用）"));
    m_fillHint->show();
  }

  if (m_identityPolicy)
    m_identityPolicy->setEnabled(true);
  const bool reburn = identityPolicy() == QStringLiteral("reburn");
  const bool noFlash = flashPolicy() == QStringLiteral("no_flash");
  if (m_flashPolicy) {
    // 决策 D7：SM13 reburn 必须刷机（OEM 在 boot1）；SE13 可 no_flash。
    const QString line = inferLine();
    const bool se13 = line == QStringLiteral("SE13") ||
                      line == QStringLiteral("X2");
    if (reburn && !se13) {
      const int index = m_flashPolicy->findData(QStringLiteral("flash"));
      if (index >= 0 && m_flashPolicy->currentIndex() != index) {
        const QSignalBlocker blocker(m_flashPolicy);
        m_flashPolicy->setCurrentIndex(index);
      }
      m_flashPolicy->setEnabled(false);
      m_reworkHint->setText(QStringLiteral(
          "换号（reburn）+ 刷固件：新 DEVICE_SN 写入 OEM；SM13 标签=SN0，"
          "无需重贴标签。"));
    } else if (reburn) {
      m_flashPolicy->setEnabled(true);
      QString hint = QStringLiteral(
          "换号（reburn）：只写新 DEVICE_SN，SN0/MAC 不变；SE13 标签=DEVICE_SN，"
          "完成后必须重贴标签（新 DEVICE_SN 见任务详情）。");
      if (noFlash)
        hint += QStringLiteral("\n不更新固件，将按板端现有版本测试（no_flash）。");
      m_reworkHint->setText(hint);
    } else {
      m_flashPolicy->setEnabled(true);
      QString hint = QStringLiteral(
          "保号（keep）：不写 OEM，按清单校验板端 DEVICE_SN 后直接测试；"
          "允许已 PASS 的 SN 重测。");
      if (noFlash)
        hint += QStringLiteral("\n不更新固件，将按板端现有版本测试（no_flash）。");
      m_reworkHint->setText(hint);
    }
  }
  // 所选批次身份与清单 items[].identity_policy 不一致：黄色警告，不自动改
  if (m_reworkWarn) {
    QStringList mismatch;
    const QJsonArray rows = m_order.value(QStringLiteral("items")).toArray();
    for (int i = 0; i < rows.size(); ++i) {
      const QString itemPolicy =
          jstr(rows.at(i).toObject(), "identity_policy").trimmed().toLower();
      if (!itemPolicy.isEmpty() &&
          itemPolicy != identityPolicy())
        mismatch << QStringLiteral("第 %1 条=%2").arg(i + 1).arg(itemPolicy);
    }
    if (!mismatch.isEmpty()) {
      m_reworkWarn->setText(
          QStringLiteral("注意：所选批次身份 %1 与清单 identity_policy 不一致（%2）")
              .arg(identityPolicy(), mismatch.join(QStringLiteral("、"))));
      m_reworkWarn->show();
    } else {
      m_reworkWarn->clear();
      m_reworkWarn->hide();
    }
  }
  m_reworkCard->show();
}

void IdhPage::addInfoRow(QGridLayout *grid, int row, int column,
                         const QString &label, QLabel **valueOut) {
  auto *key = mutedLabel(label, m_orderCard);
  auto *value = new QLabel(QStringLiteral("-"), m_orderCard);
  value->setTextInteractionFlags(Qt::TextSelectableByMouse);
  value->setWordWrap(true);
  grid->addWidget(key, row, column * 2);
  grid->addWidget(value, row, column * 2 + 1);
  *valueOut = value;
}

void IdhPage::activate() {
  loadStations();
  loadProdConfig();
  loadProfiles();
  loadHistory();
}

void IdhPage::deactivate() {}

void IdhPage::loadStations() {
  api()->get(QStringLiteral("production/stations"),
             [this](const QJsonDocument &doc, bool ok, const QString &) {
               if (!ok) return;
               m_stations =
                   doc.object().value(QStringLiteral("stations")).toArray();
             });
}

void IdhPage::loadProdConfig() {
  api()->get(QStringLiteral("production/config"),
             [this](const QJsonDocument &doc, bool ok, const QString &) {
               if (ok) m_prodConfig = doc.object();
             });
}

void IdhPage::loadProfiles() {
  api()->get(QStringLiteral("config/profiles"),
             [this](const QJsonDocument &doc, bool ok, const QString &) {
               if (ok)
                 m_profiles =
                     doc.object().value(QStringLiteral("profiles")).toArray();
             });
}

QString IdhPage::profileForOrder() const {
  const QJsonObject oem =
      m_order.value(QStringLiteral("oem_config")).toObject();
  QString model =
      jstr(oem, "product", jstr(m_order, "product_model")).toUpper();
  const int paren = model.indexOf(QLatin1Char('('));
  if (paren >= 0) model = model.left(paren);
  model = model.trimmed();
  if (!model.isEmpty()) {
    for (const QJsonValue &value : m_profiles) {
      const QString name =
          value.toObject().value(QStringLiteral("name")).toString();
      if (name.toUpper().contains(model)) return name;
    }
  }
  return jstr(m_prodConfig.value(QStringLiteral("test")).toObject(),
              "profile");
}

void IdhPage::loadHistory() {
  setHistoryState(QStringLiteral("加载中…"));
  api()->get(QStringLiteral("idh/work-orders"),
             [this](const QJsonDocument &doc, bool ok, const QString &error) {
               if (!ok) {
                 setHistoryState(QStringLiteral("加载失败：%1").arg(error), true);
                 return;
               }
               m_history =
                   doc.object().value(QStringLiteral("items")).toArray();
               if (m_history.isEmpty()) {
                 m_historyTable->hide();
                 setHistoryState(QStringLiteral("还没有拉取过工单"));
                 return;
               }
               m_historyTable->setUpdatesEnabled(false);
               m_historyTable->setRowCountSafe(m_history.size());
               for (int row = 0; row < m_history.size(); ++row) {
                 const QJsonObject order = m_history.at(row).toObject();
                 const QString code = jstr(order, "test_code");
                 m_historyTable->setItem(row, 0, item(code));
                 m_historyTable->setItem(
                     row, 1, item(jstr(order, "wo_no", QStringLiteral("-"))));
                 m_historyTable->setItem(
                     row, 2,
                     item(jstr(order, "product_model", QStringLiteral("-"))));
                 m_historyTable->setItem(
                     row, 3,
                     item(QString::number(jint(order, "sn_count"))));
                 m_historyTable->setItem(
                     row, 4,
                     item(jstr(order, "updated_at", QStringLiteral("-")), true));

                 auto *ops = new QWidget(m_historyTable);
                 auto *opsLayout = new QHBoxLayout(ops);
                 opsLayout->setContentsMargins(2, 2, 2, 2);
                 opsLayout->setSpacing(6);
                 auto *detail = new QPushButton(QStringLiteral("查看结果"), ops);
                 detail->setObjectName(QStringLiteral("linkButton"));
                 auto *load = new QPushButton(QStringLiteral("载入"), ops);
                 load->setObjectName(QStringLiteral("linkButton"));
                 connect(detail, &QPushButton::clicked, this,
                         [this, code]() { openHistoryDetail(code); });
                 connect(load, &QPushButton::clicked, this,
                         [this, code, load]() { loadSavedOrder(code, load); });
                 opsLayout->addWidget(detail);
                 opsLayout->addWidget(load);
                 opsLayout->addStretch(1);
                 m_historyTable->setCellWidget(row, 5, ops);
               }
               m_historyTable->setUpdatesEnabled(true);
               m_historyTable->show();
               setHistoryState(QStringLiteral("共 %1 个工单")
                                   .arg(m_history.size()));
             });
}

void IdhPage::setHistoryState(const QString &text, bool error) {
  if (!m_historyState) return;
  m_historyState->setText(text);
  m_historyState->setStyleSheet(
      QStringLiteral("color:%1;")
          .arg(QString::fromLatin1(error ? Theme::Danger : Theme::Info)));
}

void IdhPage::setFwPrepareNote(const QString &text, bool error) {
  if (!m_fwPrepareNote) return;
  m_fwPrepareNote->setText(text);
  m_fwPrepareNote->setStyleSheet(
      QStringLiteral("color:%1;")
          .arg(QString::fromLatin1(error ? Theme::Danger : Theme::Info)));
  m_fwPrepareNote->setVisible(!text.isEmpty());
}

void IdhPage::fetchOrder() {
  const QString code = m_codeInput->text().trimmed().toUpper();
  if (code.isEmpty()) {
    showError(QStringLiteral("请输入产测码"));
    return;
  }
  setBusy(true);
  clearOrder();
  api()->post(
      QStringLiteral("idh/work-order"),
      QJsonObject{{QStringLiteral("test_code"), code}},
      [this, code](const QJsonDocument &doc, bool ok, const QString &error) {
        if (!ok) {
          showError(QStringLiteral("获取工单失败：%1")
                        .arg(apiError(doc, error)));
          setBusy(false);
          return;
        }
        const QJsonObject data =
            doc.object().value(QStringLiteral("data")).toObject();
        m_order = data;
        m_order.insert(QStringLiteral("test_code"), code);
        auto continueOrder = [this, data, code]() {
          loadFwLineConfig();
          m_importInfo = QJsonObject();
          showOrder();
          loadHistory();
          const bool reworkOrder = isReworkOrder();
          const bool ready = isOrderReady();
          const QString reason = orderReasonText();
          emit statusMessage(
              reworkOrder && !ready
                  ? QStringLiteral("工单 %1 未就绪：%2")
                        .arg(jstr(data, "wo_no", QStringLiteral("-")),
                             reason.isEmpty() ? QStringLiteral("ready=false")
                                              : reason)
                  : QStringLiteral("工单 %1，待测 %2 个 SN")
                        .arg(jstr(data, "wo_no", QStringLiteral("-")))
                        .arg(jint(data, "sn_count")),
              reworkOrder && !ready);
          // 返工单就绪校验：ready=false（如 rework_sn_not_assigned）时禁用
          // “选择测试类型”，不导入号池、不弹类型/工位弹窗，不等后端 400。
          if (reworkOrder && !ready) {
            setBusy(false);
            updateReworkUi();
            return;
          }
          // 返工单只有接口循环：获取工单后不再弹“选择测试类型”，直接进工位选择。
          if (reworkOrder) {
            m_testKind = QStringLiteral("interface_loop");
            setBusy(false);
            openStationDialog(m_testKind);
            return;
          }
          const int snCount = jint(data, "sn_count");
          if (snCount > 0) {
            const QJsonObject importBody{
                {QStringLiteral("wo_no"), jstr(data, "wo_no")},
                {QStringLiteral("test_code"), code},
                {QStringLiteral("line"), poolLine()}};
            api()->post(QStringLiteral("idh/import"), importBody,
                        [this](const QJsonDocument &importDoc, bool importOk,
                               const QString &importError) {
                          if (!importOk) {
                            emit statusMessage(
                                QStringLiteral("SN 导入失败：%1")
                                    .arg(apiError(importDoc, importError)),
                                true);
                            setBusy(false);
                            openTypeDialog();
                            return;
                          }
                          m_importInfo =
                              importDoc.object()
                                  .value(QStringLiteral("data"))
                                  .toObject();
                          showOrder();
                          setBusy(false);
                          openTypeDialog();
                        });
          } else {
            setBusy(false);
            openTypeDialog();
          }
        };

        const QJsonObject fw =
            data.value(QStringLiteral("firmware")).toObject();
        if (fw.isEmpty()) {
          continueOrder();
          return;
        }
        // P1-1：拉码成功后单独创建平台 job；flag 关闭时忽略并继续原流程。
        auto jobBody = std::make_shared<QJsonObject>(QJsonObject{
            {QStringLiteral("test_code"), code},
            {QStringLiteral("wo_no"), jstr(data, "wo_no")},
            {QStringLiteral("operator"), QStringLiteral("qt")}});
        auto handler = std::make_shared<std::function<void(
            const QJsonDocument &, bool, const QString &)>>();
        *handler = [this, continueOrder, jobBody, handler](
                       const QJsonDocument &jobDoc, bool jobOk,
                       const QString &jobErr) {
          if (!jobOk) {
            const QJsonObject detail =
                jobDoc.object().value(QStringLiteral("detail")).toObject();
            const QString codeText =
                detail.value(QStringLiteral("code")).toString();
            if (codeText == QStringLiteral("fw_auto_provision_disabled") ||
                jobErr.contains(QStringLiteral("Not Found")) ||
                jobErr.contains(QStringLiteral("404"))) {
              // 后端尚未部署 job API 或 flag 关闭：保持旧拉码流程，但显式
              // 告知操作员当前走的是旧流程，不能静默降级。
              setFwPrepareNote(
                  QStringLiteral("固件准备：旧流程（job 未启用）"));
              qWarning().noquote()
                  << "firmware prepare job unavailable; fallback to legacy pull"
                  << "code=" << codeText << "error=" << jobErr;
              continueOrder();
              return;
            }
            setBusy(false);
            setFwPrepareNote(
                QStringLiteral("固件准备失败：%1")
                    .arg(apiError(jobDoc, jobErr)),
                true);
            showError(QStringLiteral("固件准备失败：%1")
                          .arg(apiError(jobDoc, jobErr)));
            return;
          }
          const QJsonObject job =
              jobDoc.object().value(QStringLiteral("data")).toObject();
          const QString jobId =
              job.value(QStringLiteral("job_id")).toString();
          if (jobId.isEmpty() || job.value(QStringLiteral("ready")).toBool()) {
            setFwPrepareNote(
                QStringLiteral("固件准备：已就绪（跳过）"));
            continueOrder();
            return;
          }
          const QJsonObject target =
              job.value(QStringLiteral("target")).toObject();
          QString targetText =
              target.value(QStringLiteral("release_version")).toString();
          if (targetText.isEmpty())
            targetText = job.value(QStringLiteral("mode")).toString() ==
                                 QStringLiteral("no_flash")
                             ? QStringLiteral("不需要烧录")
                             : QStringLiteral("当前工单固件");
          FirmwarePrepareDialog dlg(
              api(), jobId, targetText,
              job.value(QStringLiteral("mode")).toString() ==
                  QStringLiteral("no_flash"),
              this);
          if (dlg.exec() != QDialog::Accepted) {
            setBusy(false);
            if (!dlg.cancelled()) {
              const QString text =
                  dlg.errorText().isEmpty()
                      ? QStringLiteral("固件准备失败，请上报产线负责人")
                      : dlg.errorText();
              setFwPrepareNote(
                  QStringLiteral("固件准备失败：%1").arg(text), true);
              showError(text);
            }
            return;
          }
          setFwPrepareNote(QStringLiteral("固件准备：完成"));
          continueOrder();
        };
        api()->post(QStringLiteral("firmware/jobs"), *jobBody, *handler);
      });
}

void IdhPage::showOrder() {
  if (!m_orderCard) return;
  m_orderCard->show();
  m_infoWo->setText(jstr(m_order, "wo_no", QStringLiteral("-")));
  m_infoCode->setText(orderCode().isEmpty() ? QStringLiteral("-")
                                            : orderCode());
  m_infoModel->setText(
      jstr(m_order, "product_model", QStringLiteral("-")));
  m_infoSnCount->setText(QString::number(jint(m_order, "sn_count")));
  m_infoIdh->setText(jstr(m_order, "idh_id", QStringLiteral("-")));
  m_infoCustomer->setText(
      jstr(m_order, "customer_id", QStringLiteral("-")));
  m_infoBom->setText(jstr(m_order, "bom_ver", QStringLiteral("-")));
  m_infoFirmware->setText(
      jstr(m_order, "firmware_ver", QStringLiteral("-")));
  if (!m_importInfo.isEmpty()) {
    m_infoImport->setText(
        QStringLiteral("新增 %1 / 跳过 %2")
            .arg(jint(m_importInfo, "inserted"))
            .arg(jint(m_importInfo, "skipped")));
  } else {
    m_infoImport->setText(QStringLiteral("-"));
  }
  const QJsonObject oem =
      m_order.value(QStringLiteral("oem_config")).toObject();
  if (oem.isEmpty()) {
    m_oemConfig->clear();
    m_oemConfig->hide();
  } else {
    QStringList parts;
    for (auto it = oem.begin(); it != oem.end(); ++it)
      parts << QStringLiteral("%1=%2").arg(it.key(), it.value().toVariant().toString());
    m_oemConfig->setText(QStringLiteral("OEM 配置：%1").arg(parts.join(QStringLiteral("  "))));
    m_oemConfig->show();
  }

  QJsonArray rows = m_order.value(QStringLiteral("items")).toArray();
  if (rows.isEmpty()) {
    for (const QJsonValue &value :
         m_order.value(QStringLiteral("sn_list")).toArray()) {
      rows.append(QJsonObject{{QStringLiteral("sn"), value.toString()}});
    }
  }
  const bool rework = isReworkOrder();
  configureSnTable(rework);
  m_snHead->setText(
      QStringLiteral("SN / MAC（%1）%2")
          .arg(rows.size())
          .arg(anySnFromDevice(rows)
                   ? QStringLiteral(" · SE13：SN/MAC 由设备回读")
                   : QString()));
  m_snTable->setUpdatesEnabled(false);
  m_snTable->setRowCountSafe(rows.size());
  for (int row = 0; row < rows.size(); ++row) {
    const QJsonObject entry = rows.at(row).toObject();
    if (rework) {
      // G2 返工 SN 表：SN / Device SN / 新 DEVICE_SN(reburn) / 来源单 /
      // source_status / identity_policy / claim_identity / 状态·原因
      m_snTable->setItem(row, 0, item(QString::number(row + 1), true));
      m_snTable->setItem(row, 1, item(snDisplay(entry)));
      m_snTable->setItem(row, 2, item(jstr(entry, "device_sn")));
      m_snTable->setItem(row, 3, item(jstr(entry, "new_device_sn")));
      m_snTable->setItem(row, 4, item(jstr(entry, "source_wo_no")));
      m_snTable->setItem(row, 5, item(jstr(entry, "source_status")));
      m_snTable->setItem(row, 6, item(reworkItemPolicy(entry)));
      m_snTable->setItem(row, 7, item(jstr(entry, "claim_identity")));
      m_snTable->setItem(row, 8, item(reworkItemStatusText(entry)));
      continue;
    }
    m_snTable->setItem(row, 0, item(QString::number(row + 1), true));
    m_snTable->setItem(row, 1, item(snDisplay(entry)));
    m_snTable->setItem(row, 2, item(jstr(entry, "device_sn")));
    m_snTable->setItem(row, 3, item(macDisplay(entry, "mac0")));
    m_snTable->setItem(row, 4, item(macDisplay(entry, "mac1")));
  }
  m_snTable->setUpdatesEnabled(true);
  updateReworkUi();
}

void IdhPage::clearOrder() {
  m_order = QJsonObject();
  m_fwLineConfig = QJsonObject();
  m_importInfo = QJsonObject();
  if (m_fwPrepareNote) {
    m_fwPrepareNote->clear();
    m_fwPrepareNote->hide();
  }
  if (m_orderCard) m_orderCard->hide();
  updateReworkUi();
}

QString IdhPage::orderCode() const {
  return jstr(m_order, "test_code").isEmpty()
             ? m_codeInput->text().trimmed().toUpper()
             : jstr(m_order, "test_code");
}

QString IdhPage::inferLine() const {
  const QJsonObject oem =
      m_order.value(QStringLiteral("oem_config")).toObject();
  const QString text = QStringLiteral("%1 %2 %3")
                           .arg(jstr(oem, "product"), jstr(oem, "chip"),
                                jstr(m_order, "product_model"))
                           .toUpper();
  if (text.contains(QStringLiteral("SM13")) ||
      text.contains(QStringLiteral("S64-N3")))
    return QStringLiteral("SM13");
  if (text.contains(QStringLiteral("SE13")) ||
      text.contains(QStringLiteral("CV84")))
    return QStringLiteral("X2");
  return productLineKey(loadProductLine());
}

QString IdhPage::poolLine() const {
  const QJsonObject oem =
      m_order.value(QStringLiteral("oem_config")).toObject();
  const QString product = jstr(oem, "product");
  if (!product.isEmpty()) return product;
  const QString line = inferLine();
  if (line == QStringLiteral("SM13")) return QStringLiteral("SM13");
  if (line == QStringLiteral("X2")) return QStringLiteral("SE13");
  return QStringLiteral("SE9");
}

QString IdhPage::testTypeFor(const QString &kind) const {
  const QString line = inferLine();
  const bool aging = kind == QStringLiteral("aging");
  if (line == QStringLiteral("SM13"))
    return aging ? QStringLiteral("sm13_aging_test")
                 : QStringLiteral("sm13_interface_test");
  if (line == QStringLiteral("X2"))
    return aging ? QStringLiteral("se13_aging_test")
                 : QStringLiteral("se13_interface_test");
  return aging ? QStringLiteral("se9_aging_test")
               : QStringLiteral("se9_interface_test");
}

QString IdhPage::kindLabel(const QString &kind) const {
  if (kind == QStringLiteral("production")) return QStringLiteral("生产测试");
  if (kind == QStringLiteral("aging")) return QStringLiteral("老化测试");
  if (kind == QStringLiteral("interface_loop"))
    return QStringLiteral("接口循环测试");
  return QStringLiteral("接口测试");
}

QJsonObject IdhPage::ensureIdhTask() {
  return m_order;
}

void IdhPage::openTypeDialog() {
  QDialog dialog(this);
  dialog.setWindowTitle(QStringLiteral("选择测试类型"));
  dialog.setMinimumWidth(620);
  auto *layout = new QVBoxLayout(&dialog);
  layout->setContentsMargins(20, 18, 20, 16);
  layout->setSpacing(10);
  auto *hint = mutedLabel(
      QStringLiteral("选择要为该工单创建的测试类型，下一步选择工位。"), &dialog);
  layout->addWidget(hint);
  struct Option {
    const char *kind;
    const char *name;
    const char *desc;
  };
  const Option options[] = {
      {"production", "生产测试",
       "烧录 OEM、切换 DTS、执行整机生产流程，按工位创建循环任务"},
      {"interface", "接口测试", "按工位执行接口测试用例，结果自动回填 IDH"},
      {"interface_loop", "接口循环测试",
       "按工位循环执行接口测试；同一个 Device SN 不会重复测，换板后继续"},
      {"aging", "老化测试", "按工位启动老化任务，老化结果单独回填 IDH"},
  };
  QString chosen;
  const bool reworkOrder = isReworkOrder();
  if (reworkOrder) {
    auto *reworkHint = mutedLabel(
        QStringLiteral("当前为返工单（order_type=rework），仅支持「接口循环测试」。"),
        &dialog);
    reworkHint->setWordWrap(true);
    layout->addWidget(reworkHint);
  }
  for (const Option &option : options) {
    auto *button = new QPushButton(&dialog);
    const QString kind = QString::fromLatin1(option.kind);
    const bool disabled = reworkOrder && kind != QStringLiteral("interface_loop");
    button->setText(QStringLiteral("%1\n%2%3")
                        .arg(QString::fromUtf8(option.name),
                             QString::fromUtf8(option.desc),
                             disabled ? QStringLiteral("（返工单不可用）")
                                      : QString()));
    button->setStyleSheet(QStringLiteral("text-align:left;padding:10px 14px;"));
    button->setEnabled(!disabled);
    layout->addWidget(button);
    connect(button, &QPushButton::clicked, &dialog, [&dialog, &chosen, kind]() {
      chosen = kind;
      dialog.accept();
    });
  }
  auto *cancel = new QPushButton(QStringLiteral("取消"), &dialog);
  auto *buttons = new QHBoxLayout();
  buttons->addStretch(1);
  buttons->addWidget(cancel);
  layout->addLayout(buttons);
  connect(cancel, &QPushButton::clicked, &dialog, &QDialog::reject);
  if (dialog.exec() == QDialog::Accepted && !chosen.isEmpty()) {
    m_testKind = chosen;
    if (chosen == QStringLiteral("aging")) {
      openAgingDiscovery();
    } else {
      openStationDialog(chosen);
    }
  }
}

void IdhPage::openAgingDiscovery() {
  QDialog dialog(this);
  dialog.setWindowTitle(QStringLiteral("老化设备发现"));
  dialog.setMinimumSize(920, 620);
  auto *layout = new QVBoxLayout(&dialog);
  layout->setContentsMargins(20, 18, 20, 16);
  layout->setSpacing(10);

  auto *info = mutedLabel(
      QStringLiteral("扫描 eth0 所在网段，通过 SSH 读取 /factory/OEMconfig.ini，"
                     "只列出 DEVICE_SN 属于本工单的设备。"),
      &dialog);
  info->setWordWrap(true);
  layout->addWidget(info);

  auto *top = new QHBoxLayout();
  auto *hours = new QSpinBox(&dialog);
  hours->setRange(1, 240);
  hours->setValue(m_agingHours);
  top->addWidget(new QLabel(QStringLiteral("老化时长（小时）"), &dialog));
  top->addWidget(hours);
  auto *scan = new QPushButton(QStringLiteral("扫描 eth0 网段"), &dialog);
  scan->setObjectName(QStringLiteral("primary"));
  top->addSpacing(12);
  top->addWidget(scan);
  auto *summary = mutedLabel(QStringLiteral("尚未扫描"), &dialog);
  top->addSpacing(8);
  top->addWidget(summary, 1);
  layout->addLayout(top);

  auto *table = new DataTable(&dialog);
  table->setHeaders({QStringLiteral("选择"), QStringLiteral("IP"),
                     QStringLiteral("Device SN"), QStringLiteral("SN"),
                     QStringLiteral("MAC0"), QStringLiteral("型号"),
                     QStringLiteral("状态"), QStringLiteral("说明")});
  table->setColumnWidth(0, 55);
  table->setColumnWidth(1, 130);
  table->setColumnWidth(6, 90);
  table->horizontalHeader()->setSectionResizeMode(2, QHeaderView::Stretch);
  table->horizontalHeader()->setSectionResizeMode(3, QHeaderView::Stretch);
  table->horizontalHeader()->setSectionResizeMode(7, QHeaderView::Stretch);
  layout->addWidget(table, 1);

  auto *actions = new QHBoxLayout();
  auto *selectAll = new QPushButton(QStringLiteral("全选匹配"), &dialog);
  auto *selectNone = new QPushButton(QStringLiteral("清空"), &dialog);
  auto *create = new QPushButton(QStringLiteral("创建老化任务"), &dialog);
  create->setObjectName(QStringLiteral("primary"));
  create->setEnabled(false);
  actions->addWidget(selectAll);
  actions->addWidget(selectNone);
  actions->addStretch(1);
  actions->addWidget(create);
  layout->addLayout(actions);

  const QString code = orderCode();
  QObject::connect(scan, &QPushButton::clicked, &dialog,
                   [this, &dialog, table, summary, create, scan, code]() {
    if (code.isEmpty()) {
      showError(QStringLiteral("缺少产测码"));
      return;
    }
    scan->setEnabled(false);
    summary->setText(QStringLiteral("扫描中（最长 120s）…"));
    table->setRowCountSafe(0);
    QJsonObject body{
        {QStringLiteral("test_code"), code},
        {QStringLiteral("wo_no"), jstr(m_order, "wo_no")},
        {QStringLiteral("interface"), QStringLiteral("eth0")},
        {QStringLiteral("timeout"), 2}};
    api()->post(QStringLiteral("idh/aging/discover"), body,
                [this, &dialog, table, summary, create, scan](
                    const QJsonDocument &doc, bool ok, const QString &error) {
      scan->setEnabled(true);
      if (!ok) {
        summary->setText(QStringLiteral("扫描失败：%1").arg(apiError(doc, error)));
        create->setEnabled(false);
        return;
      }
      const QJsonObject data = doc.object().value(QStringLiteral("data")).toObject();
      const QJsonArray matched = data.value(QStringLiteral("matched")).toArray();
      const QJsonArray unmatched = data.value(QStringLiteral("unmatched")).toArray();
      const QJsonArray missing = data.value(QStringLiteral("missing")).toArray();
      summary->setText(
          QStringLiteral("网段 %1 · 扫描 %2 · 在线 %3 · 匹配 %4 · 缺失 %5")
              .arg(jstr(data, "subnet"))
              .arg(data.value(QStringLiteral("scanned")).toInt())
              .arg(data.value(QStringLiteral("alive")).toInt())
              .arg(matched.size()).arg(missing.size()));
      int row = 0;
      table->setRowCountSafe(matched.size() + unmatched.size());
      auto addRow = [&](const QJsonObject &item, bool matchedRow) {
        auto *check = new QTableWidgetItem();
        check->setFlags(Qt::ItemIsEnabled | Qt::ItemIsUserCheckable |
                        (matchedRow ? Qt::ItemIsSelectable : Qt::NoItemFlags));
        check->setCheckState(matchedRow ? Qt::Checked : Qt::Unchecked);
        table->setItem(row, 0, check);
        table->setItem(row, 1, new QTableWidgetItem(jstr(item, "ip")));
        table->setItem(row, 2, new QTableWidgetItem(jstr(item, "device_sn")));
        table->setItem(row, 3, new QTableWidgetItem(jstr(item, "sn")));
        table->setItem(row, 4, new QTableWidgetItem(jstr(item, "mac0")));
        table->setItem(row, 5, new QTableWidgetItem(jstr(item, "module_type")));
        table->setItem(row, 6,
                       new QTableWidgetItem(matchedRow ? QStringLiteral("匹配")
                                                       : QStringLiteral("未匹配")));
        table->setItem(row, 7, new QTableWidgetItem(jstr(item, "reason")));
        row++;
      };
      for (const QJsonValue &v : matched) addRow(v.toObject(), true);
      for (const QJsonValue &v : unmatched) addRow(v.toObject(), false);
      create->setEnabled(!matched.isEmpty());
    });
  });

  auto setAll = [table](bool on) {
    for (int r = 0; r < table->rowCount(); ++r) {
      auto *check = table->item(r, 0);
      if (check && (check->flags() & Qt::ItemIsUserCheckable))
        check->setCheckState(on ? Qt::Checked : Qt::Unchecked);
    }
  };
  QObject::connect(selectAll, &QPushButton::clicked, &dialog,
                   [setAll]() { setAll(true); });
  QObject::connect(selectNone, &QPushButton::clicked, &dialog,
                   [setAll]() { setAll(false); });
  QObject::connect(create, &QPushButton::clicked, &dialog,
                   [this, &dialog, table, hours]() {
    QStringList ips;
    for (int r = 0; r < table->rowCount(); ++r) {
      auto *check = table->item(r, 0);
      auto *ip = table->item(r, 1);
      if (check && ip && check->checkState() == Qt::Checked)
        ips.append(ip->text());
    }
    if (ips.isEmpty()) {
      showError(QStringLiteral("请选择至少一个匹配设备"));
      return;
    }
    m_agingHours = hours->value();
    dialog.accept();
    createAgingFromIps(ips);
  });

  if (dialog.exec() != QDialog::Accepted) return;
}

void IdhPage::createAgingFromIps(const QStringList &ips) {
  if (ips.isEmpty()) return;
  const QString code = orderCode();
  const QJsonObject oem = m_order.value(QStringLiteral("oem_config")).toObject();
  const QString text =
      (jstr(oem, "chip") + QStringLiteral(" ") + jstr(oem, "product") +
       QStringLiteral(" ") + jstr(m_order, "product_model")).toUpper();
  const bool cv84 = text.contains(QStringLiteral("CV84")) ||
                    text.contains(QStringLiteral("SE13")) ||
                    text.contains(QStringLiteral("SM13"));
  QJsonArray devices;
  for (const QString &ip : ips) {
    QJsonObject params{
        {QStringLiteral("wo_no"), jstr(m_order, "wo_no")},
        {QStringLiteral("test_code"), code}};
    if (cv84) {
      params.insert(QStringLiteral("aging_time"), m_agingHours * 3600);
      params.insert(QStringLiteral("chip_model"), QStringLiteral("cv84x6"));
    } else {
      params.insert(QStringLiteral("loop"), m_agingHours);
      params.insert(QStringLiteral("reboot"), 0);
      params.insert(QStringLiteral("chip_model"), QStringLiteral("bm1688"));
    }
    devices.append(QJsonObject{{QStringLiteral("ip"), ip},
                               {QStringLiteral("params"), params}});
  }
  setBusy(true);
  QJsonObject cluster{
      {QStringLiteral("test_type"), testTypeFor(QStringLiteral("aging"))},
      {QStringLiteral("product_model"),
       jstr(oem, "product", jstr(m_order, "product_model"))},
      {QStringLiteral("devices"), devices},
      {QStringLiteral("write_oem"), false},
      {QStringLiteral("oem_profile"), profileForOrder()}};
  api()->post(QStringLiteral("tests/cluster"), cluster,
              [this](const QJsonDocument &doc, bool ok, const QString &error) {
    if (!ok) {
      setBusy(false);
      showError(QStringLiteral("创建老化任务失败：%1").arg(apiError(doc, error)));
      return;
    }
    const QString clusterId = jstr(doc.object(), "cluster_id");
    api()->post(QStringLiteral("tests/cluster/") + clusterId +
                    QStringLiteral("/start"),
                QJsonObject(),
                [this, clusterId](const QJsonDocument &startDoc, bool startOk,
                                  const QString &startError) {
      setBusy(false);
      if (!startOk) {
        showError(QStringLiteral("启动老化任务失败：%1")
                      .arg(apiError(startDoc, startError)));
        return;
      }
      emit statusMessage(
          QStringLiteral("已创建并启动老化集群 %1").arg(clusterId), false);
      emit navigate(Route::Aging, {});
    });
  });
}

void IdhPage::openStationDialog(const QString &kind) {
  QDialog dialog(this);
  dialog.setWindowTitle(
      QStringLiteral("选择%1工位").arg(kindLabel(kind)));
  dialog.setMinimumWidth(680);
  dialog.setMinimumHeight(420);
  auto *layout = new QVBoxLayout(&dialog);
  layout->setContentsMargins(20, 18, 20, 16);
  layout->setSpacing(10);

  QVector<QJsonObject> enabled;
  for (const QJsonValue &value : m_stations) {
    const QJsonObject station = value.toObject();
    if (station.value(QStringLiteral("enabled")).toBool(true))
      enabled.append(station);
  }
  if (enabled.isEmpty()) {
    auto *empty = mutedLabel(
        QStringLiteral("还没有配置工位 IP。请到「配置管理 → 工位/平台」添加。"),
        &dialog);
    empty->setWordWrap(true);
    layout->addWidget(empty);
    auto *go = new QPushButton(QStringLiteral("去配置管理"), &dialog);
    go->setObjectName(QStringLiteral("primary"));
    layout->addWidget(go);
    connect(go, &QPushButton::clicked, &dialog, [this, &dialog]() {
      dialog.accept();
      emit navigate(Route::Config, QJsonObject());
    });
    dialog.exec();
    return;
  }

  auto *tip = mutedLabel(
      QStringLiteral("工位 IP 在「配置管理 → 工位/平台」中维护，创建后按固定 IP 下发任务。"),
      &dialog);
  tip->setWordWrap(true);
  layout->addWidget(tip);
  if (isReworkOrder()) {
    auto *reworkTip = mutedLabel(
        QStringLiteral("返工单仅支持接口循环测试（order_type=rework）。"),
        &dialog);
    reworkTip->setObjectName(QStringLiteral("reworkStationHint"));
    reworkTip->setWordWrap(true);
    layout->addWidget(reworkTip);
  }

  auto *listHost = new QWidget(&dialog);
  auto *listLayout = new QVBoxLayout(listHost);
  listLayout->setContentsMargins(0, 0, 0, 0);
  listLayout->setSpacing(4);
  QVector<QCheckBox *> checks;
  for (const QJsonObject &station : enabled) {
    auto *box = new QCheckBox(
        QStringLiteral("%1（%2）")
            .arg(jstr(station, "name"),
                 jstr(station, "ip")),
        listHost);
    box->setChecked(true);
    box->setProperty("stationNo", jint(station, "no"));
    listLayout->addWidget(box);
    checks.append(box);
  }
  auto *scroll = new QScrollArea(&dialog);
  scroll->setWidgetResizable(true);
  scroll->setFrameShape(QFrame::NoFrame);
  scroll->setWidget(listHost);
  layout->addWidget(scroll, 1);

  QSpinBox *agingHours = nullptr;
  if (kind == QStringLiteral("aging")) {
    auto *row = new QHBoxLayout();
    row->addWidget(new QLabel(QStringLiteral("老化时长（小时）"), &dialog));
    agingHours = new QSpinBox(&dialog);
    agingHours->setRange(1, 240);
    agingHours->setValue(24);
    row->addWidget(agingHours);
    row->addStretch(1);
    layout->addLayout(row);
  }

  auto *actions = new QHBoxLayout();
  auto *all = new QPushButton(QStringLiteral("全选"), &dialog);
  auto *none = new QPushButton(QStringLiteral("取消全选"), &dialog);
  auto *create = new QPushButton(QStringLiteral("创建任务"), &dialog);
  create->setObjectName(QStringLiteral("primary"));
  actions->addWidget(all);
  actions->addWidget(none);
  actions->addStretch(1);
  actions->addWidget(create);
  layout->addLayout(actions);
  connect(all, &QPushButton::clicked, &dialog,
          [checks]() { for (auto *box : checks) box->setChecked(true); });
  connect(none, &QPushButton::clicked, &dialog,
          [checks]() { for (auto *box : checks) box->setChecked(false); });
  connect(create, &QPushButton::clicked, &dialog, [&dialog, checks]() {
    dialog.accept();
  });
  if (dialog.exec() != QDialog::Accepted) return;

  m_selectedStations.clear();
  for (QCheckBox *box : checks) {
    if (box->isChecked())
      m_selectedStations.append(box->property("stationNo").toInt());
  }
  if (m_selectedStations.isEmpty()) {
    showError(QStringLiteral("请选择至少一个工位"));
    return;
  }
  m_agingHours = agingHours ? agingHours->value() : 24;
  createTasks();
}

bool IdhPage::confirmReworkCreate() {
  const QJsonArray items = m_order.value(QStringLiteral("items")).toArray();
  const int snCount = items.isEmpty()
                          ? jint(m_order, "sn_count")
                          : items.size();
  const QString identity = identityPolicy();
  const QString flash = flashPolicy();
  QStringList lines;
  lines << QStringLiteral("确认创建返工接口循环任务？");
  lines << QString();
  lines << QStringLiteral("产测码：%1").arg(orderCode());
  lines << QStringLiteral("工单号：%1")
               .arg(jstr(m_order, "wo_no", QStringLiteral("-")));
  lines << QStringLiteral("SN 数：%1").arg(snCount);
  lines << QStringLiteral("批次身份：%1").arg(identity);
  lines << QStringLiteral("批次固件：%1").arg(flash);
  if (identity == QStringLiteral("reburn")) {
    QStringList newSns;
    for (int i = 0; i < items.size(); ++i) {
      const QString newSn =
          jstr(items.at(i).toObject(), "new_device_sn").trimmed();
      if (newSn.isEmpty()) {
        showError(QStringLiteral("换号（reburn）缺少 new_device_sn，已拦截创建（第 %1 条）")
                      .arg(i + 1));
        return false;
      }
      newSns << newSn;
    }
    lines << QStringLiteral("新 DEVICE_SN：%1")
                 .arg(newSns.isEmpty() ? QStringLiteral("-")
                                       : newSns.join(QStringLiteral("、")));
  }
  lines << QString();
  lines << QStringLiteral("返工单仅支持接口循环测试。");
  QMessageBox box(this);
  box.setWindowTitle(QStringLiteral("确认创建返工任务"));
  box.setIcon(QMessageBox::Question);
  box.setText(lines.join(QLatin1Char('\n')));
  QPushButton *ok = box.addButton(QStringLiteral("确认创建"),
                                  QMessageBox::AcceptRole);
  box.addButton(QStringLiteral("取消"), QMessageBox::RejectRole);
  box.exec();
  return box.clickedButton() == ok;
}

void IdhPage::createTasks() {
  if (m_order.isEmpty()) {
    showError(QStringLiteral("请先获取工单"));
    return;
  }
  if (isReworkOrder()) {
    if (!isOrderReady()) {
      const QString reason = orderReasonText();
      showError(QStringLiteral("工单未就绪：%1")
                    .arg(reason.isEmpty() ? QStringLiteral("ready=false")
                                          : reason));
      return;
    }
    if (m_testKind == QStringLiteral("production") ||
        m_testKind == QStringLiteral("aging")) {
      showError(QStringLiteral("返工单请使用接口循环"));
      return;
    }
    const QString identity = identityPolicy();
    const QString flash = flashPolicy();
    if (identity != QStringLiteral("keep") &&
        identity != QStringLiteral("reburn")) {
      showError(QStringLiteral("返工批次身份非法：%1").arg(identity));
      return;
    }
    if (flash != QStringLiteral("flash") &&
        flash != QStringLiteral("no_flash")) {
      showError(QStringLiteral("返工批次固件策略非法：%1").arg(flash));
      return;
    }
    if (identity == QStringLiteral("reburn")) {
      const QJsonArray rows = m_order.value(QStringLiteral("items")).toArray();
      for (int i = 0; i < rows.size(); ++i) {
        const QJsonObject row = rows.at(i).toObject();
        if (jstr(row, "new_device_sn").trimmed().isEmpty()) {
          showError(QStringLiteral("换号（reburn）要求清单第 %1 条带 new_device_sn")
                        .arg(i + 1));
          return;
        }
      }
      const QString line = inferLine();
      const bool se13 = line == QStringLiteral("SE13") ||
                        line == QStringLiteral("X2");
      if (!se13 && flash != QStringLiteral("flash")) {
        showError(QStringLiteral("SM13 换号（reburn）必须刷固件（flash）"));
        return;
      }
    }
  }
  QVector<QJsonObject> rows;
  for (const QJsonValue &value : m_stations) {
    const QJsonObject station = value.toObject();
    if (!station.value(QStringLiteral("enabled")).toBool(true)) continue;
    if (!m_selectedStations.contains(jint(station, "no"))) continue;
    rows.append(station);
  }
  if (rows.isEmpty()) {
    showError(QStringLiteral("请选择至少一个工位"));
    return;
  }
  // 本线默认刷机 + 工单未带 firmware 块：开始前确认一次。
  // 返工单以 flash_policy 为准，no_flash 时线默认不生效，不提示。
  const QJsonObject orderFw =
      m_order.value(QStringLiteral("firmware")).toObject();
  const bool reworkSkipsFlash =
      isReworkOrder() && flashPolicy() != QStringLiteral("flash");
  if (orderFw.isEmpty() && !reworkSkipsFlash &&
      m_fwLineConfig.value(QStringLiteral("flash_enabled")).toBool()) {
    QString version =
        m_fwLineConfig.value(QStringLiteral("version")).toString();
    if (version.isEmpty()) version = QStringLiteral("（未绑定版本）");
    if (QMessageBox::question(
            this, QStringLiteral("确认产线默认刷机"),
            QStringLiteral("本线默认刷机：工单未带 firmware 块，"
                           "将按产线默认刷 %1，是否继续？").arg(version),
            QMessageBox::Yes | QMessageBox::No, QMessageBox::No) !=
        QMessageBox::Yes) {
      return;
    }
  }
  setBusy(true);
  const QString code = orderCode();
  const QString kind = m_testKind;
  emit statusMessage(
      QStringLiteral("正在为 %1 创建%2任务…").arg(code, kindLabel(kind)),
      false);

  // IDH 3.0.1：先创建/复用 IDH 测试任务，拿到工单标识与配置快照。
  api()->post(QStringLiteral("idh/task"),
              QJsonObject{{QStringLiteral("test_code"), code}},
              [this, rows, code, kind](const QJsonDocument &taskDoc, bool taskOk,
                                       const QString &taskError) {
                QJsonObject snap =
                    taskDoc.object().value(QStringLiteral("data")).toObject();
                if (!taskOk) {
                  emit statusMessage(
                      QStringLiteral("IDH 创建测试任务失败，使用当前工单信息：%1")
                          .arg(apiError(taskDoc, taskError)),
                      true);
                  snap = m_order;
                }
                for (auto it = snap.begin(); it != snap.end(); ++it)
                  m_order.insert(it.key(), it.value());
                showOrder();
                const QJsonObject oem =
                    m_order.value(QStringLiteral("oem_config")).toObject();
                // 用 inferLine() 归一化，避免 OEM product 是 S64-N3-83-10/
                // SM13 V1 等文案时把非法 line 传给生产任务。
                const QString inferred = inferLine();
                QString line = inferred == QStringLiteral("X2")
                                   ? QStringLiteral("SE13")
                                   : inferred;
                const bool se13 = line == QStringLiteral("SE13");
                const bool sm13 = line == QStringLiteral("SM13");
                auto pick = [&oem](const char *key, const QString &fallback) {
                  const QString v = jstr(oem, key);
                  return v.isEmpty() ? fallback : v;
                };
                const QString productType =
                    se13 ? pick("product_type", QStringLiteral("0x01"))
                         : sm13 ? pick("product_type", QStringLiteral("0x16"))
                                : jstr(oem, "product_type");
                const QString moduleType =
                    se13 ? pick("module_type", QStringLiteral("S64-A0-A3-10"))
                         : sm13 ? pick("module_type", QStringLiteral("S64-N3-83-10"))
                                : jstr(oem, "module_type");
                const QString dtsType =
                    se13 ? pick("dts_type", QStringLiteral("cv84x6_se13v1_32G"))
                         : sm13 ? pick("dts_type", QStringLiteral("cv84x6_sm13v1_32G"))
                                : jstr(oem, "dts_type");
                const QString productName =
                    se13 ? pick("product", QStringLiteral("SE13"))
                         : sm13 ? pick("product", QStringLiteral("SM13"))
                                : jstr(oem, "product");
                const QString chip =
                    se13 ? pick("chip", QStringLiteral("CV84X6"))
                         : sm13 ? pick("chip", QStringLiteral("CV84X6"))
                                : jstr(oem, "chip");
                const QString testType =
                    se13 ? QStringLiteral("se13_interface_test")
                         : sm13 ? QStringLiteral("sm13_interface_test")
                                : jstr(m_prodConfig.value(QStringLiteral("test")).toObject(),
                                       "test_type", testTypeFor(kind));

                if (kind == QStringLiteral("production")) {
                  QJsonArray stationNos;
                  for (const QJsonObject &station : rows)
                    stationNos.append(jint(station, "no"));
                  QJsonObject body{
                      {QStringLiteral("station_nos"), stationNos},
                      {QStringLiteral("wo_no"),
                       jstr(snap, "wo_no", jstr(m_order, "wo_no"))},
                      {QStringLiteral("wo_id"),
                       jstr(snap, "wo_id", jstr(m_order, "wo_id"))},
                      {QStringLiteral("test_code"), code},
                      {QStringLiteral("idh_task_no"), jstr(snap, "task_no")},
                      {QStringLiteral("idh_task_id"), jstr(snap, "task_id")},
                      {QStringLiteral("test_options"),
                       snap.value(QStringLiteral("test_options"))},
                      {QStringLiteral("line"), line},
                      {QStringLiteral("product_type"), productType},
                      {QStringLiteral("module_type"), moduleType},
                      {QStringLiteral("dts_type"), dtsType},
                      {QStringLiteral("restore_dts"),
                       se13 ? QString()
                            : sm13 ? pick("dts_type",
                                          QStringLiteral("cv84x6_sm13v1_32G"))
                                   : jstr(oem, "dts_type")},
                      {QStringLiteral("product"), productName},
                      {QStringLiteral("chip"), chip},
                      {QStringLiteral("hw_version"),
                       pick("hw_version", QStringLiteral("V1.0"))},
                      {QStringLiteral("firmware"),
                       jstr(m_prodConfig.value(QStringLiteral("firmware"))
                                .toObject(),
                            "file")},
                      {QStringLiteral("profile"), profileForOrder()},
                      {QStringLiteral("test_type"), testType}};
                  // 返工单不走生产循环；生产循环接口不接受返工策略字段，
                  // 这里不发送 order_type/identity_policy/flash_policy。
                  api()->post(
                      QStringLiteral("production/loop/tasks/batch"), body,
                      [this](const QJsonDocument &doc, bool ok,
                             const QString &error) {
                        setBusy(false);
                        if (!ok) {
                          showError(QStringLiteral("创建生产任务失败：%1")
                                        .arg(apiError(doc, error)));
                          return;
                        }
                        const QJsonObject data =
                            doc.object().value(QStringLiteral("data")).toObject();
                        const QJsonArray items =
                            data.value(QStringLiteral("items")).toArray();
                        const QJsonArray errors =
                            data.value(QStringLiteral("errors")).toArray();
                        QString message =
                            QStringLiteral("已创建 %1 个生产测试任务")
                                .arg(items.size());
                        if (!errors.isEmpty())
                          message += QStringLiteral("，失败 %1 个")
                                         .arg(errors.size());
                        emit statusMessage(message, !errors.isEmpty());
                        if (!items.isEmpty()) emit navigate(Route::Production, {});
                      });
                  return;
                }

                if (kind == QStringLiteral("interface_loop")) {
                  // 创建前确认弹窗（返工单）：放在工位选择之后、真正建任务前，
                  // 避免重复弹窗；取消则直接返回不建任务。
                  if (isReworkOrder() && !confirmReworkCreate()) {
                    setBusy(false);
                    return;
                  }
                  QJsonArray stationNos;
                  for (const QJsonObject &station : rows)
                    stationNos.append(jint(station, "no"));
                  const QJsonObject loopOptions =
                      snap.value(QStringLiteral("test_options")).toObject();
                  QJsonObject body{
                      {QStringLiteral("station_nos"), stationNos},
                      {QStringLiteral("test_code"), code},
                      {QStringLiteral("wo_no"),
                       jstr(snap, "wo_no", jstr(m_order, "wo_no"))},
                      {QStringLiteral("profile"), profileForOrder()},
                      {QStringLiteral("test_type"), testTypeFor(kind)},
                      {QStringLiteral("product_model"),
                       jstr(oem, "product",
                            jstr(m_order, "product_model"))},
                      {QStringLiteral("test_options"), loopOptions},
                      {QStringLiteral("max_cycles"), 0},
                      {QStringLiteral("max_consecutive_failures"), 3},
                      {QStringLiteral("sn_same_wait_seconds"), 30},
                      {QStringLiteral("sn_same_retries"), 3}};
                  if (isReworkOrder()) {
                    body.insert(QStringLiteral("order_type"),
                                QStringLiteral("rework"));
                    body.insert(QStringLiteral("identity_policy"),
                                identityPolicy());
                    body.insert(QStringLiteral("flash_policy"), flashPolicy());
                  }
                  api()->post(
                      QStringLiteral("interface/loop/tasks/batch"), body,
                      [this](const QJsonDocument &doc, bool ok,
                             const QString &error) {
                        setBusy(false);
                        if (!ok) {
                          showError(
                              QStringLiteral("创建接口循环任务失败：%1")
                                  .arg(apiError(doc, error)));
                          return;
                        }
                        const QJsonObject root = doc.object();
                        const QJsonObject data =
                            root.value(QStringLiteral("data")).toObject();
                        const QJsonArray items =
                            data.contains(QStringLiteral("items"))
                                ? data.value(QStringLiteral("items")).toArray()
                                : root.value(QStringLiteral("items")).toArray();
                        const QJsonArray errors =
                            data.contains(QStringLiteral("errors"))
                                ? data.value(QStringLiteral("errors")).toArray()
                                : root.value(QStringLiteral("errors")).toArray();
                        QString message =
                            QStringLiteral("已创建 %1 个接口循环任务")
                                .arg(items.size());
                        if (!errors.isEmpty())
                          message += QStringLiteral("，失败 %1 个")
                                         .arg(errors.size());
                        emit statusMessage(message, !errors.isEmpty());
                        if (!items.isEmpty()) {
                          const QString firstId =
                              items.first().toObject().value(QStringLiteral("id")).toString();
                          QJsonObject params;
                          if (!firstId.isEmpty())
                            params.insert(QStringLiteral("task_id"), firstId);
                          emit navigate(Route::InterfaceTest, params);
                        }
                      });
                  return;
                }

                QJsonArray devices;
                for (const QJsonObject &station : rows) {
                  QJsonObject params{
                      {QStringLiteral("wo_no"),
                       jstr(snap, "wo_no", jstr(m_order, "wo_no"))},
                      {QStringLiteral("test_code"), code}};
                  if (kind == QStringLiteral("aging")) {
                    params.insert(QStringLiteral("aging_time"),
                                  m_agingHours * 3600);
                    params.insert(QStringLiteral("chip_model"),
                                  QStringLiteral("cv84x6"));
                  } else {
                    params.insert(QStringLiteral("profile"),
                                  profileForOrder());
                    params.insert(QStringLiteral("test_options"),
                                  snap.value(QStringLiteral("test_options")));
                    params.insert(QStringLiteral("source"),
                                  QStringLiteral("idh"));
                  }
                  devices.append(QJsonObject{
                      {QStringLiteral("ip"), jstr(station, "ip")},
                      {QStringLiteral("params"), params}});
                }
                QJsonObject cluster{
                    {QStringLiteral("test_type"), testTypeFor(kind)},
                    {QStringLiteral("product_model"),
                     jstr(oem, "product", jstr(m_order, "product_model"))},
                    {QStringLiteral("devices"), devices},
                    {QStringLiteral("write_oem"), false},
                    {QStringLiteral("oem_profile"), profileForOrder()}};
                api()->post(
                    QStringLiteral("tests/cluster"), cluster,
                    [this, kind](const QJsonDocument &doc, bool ok,
                                 const QString &error) {
                      if (!ok) {
                        setBusy(false);
                        showError(QStringLiteral("创建%1任务失败：%2")
                                      .arg(kindLabel(kind),
                                           apiError(doc, error)));
                        return;
                      }
                      const QString clusterId =
                          jstr(doc.object(), "cluster_id");
                      api()->post(
                          QStringLiteral("tests/cluster/") + clusterId +
                              QStringLiteral("/start"),
                          QJsonObject(),
                          [this, kind, clusterId](const QJsonDocument &startDoc,
                                                  bool startOk,
                                                  const QString &startError) {
                            setBusy(false);
                            if (!startOk) {
                              showError(QStringLiteral("启动%1任务失败：%2")
                                            .arg(kindLabel(kind),
                                                 apiError(startDoc, startError)));
                              return;
                            }
                            emit statusMessage(
                                QStringLiteral("已创建并启动%1集群 %2")
                                    .arg(kindLabel(kind), clusterId),
                                false);
                            emit navigate(
                                kind == QStringLiteral("aging") ? Route::Aging
                                                                : Route::InterfaceTest,
                                {});
                          });
                    });
              });
}

void IdhPage::openHistoryDetail(const QString &testCode) {
  const QString code = testCode.trimmed().toUpper();
  if (code.isEmpty()) {
    showError(QStringLiteral("缺少产测码"));
    return;
  }
  auto *dialog = new QDialog(this);
  dialog->setAttribute(Qt::WA_DeleteOnClose);
  dialog->setWindowTitle(QStringLiteral("工单测试结果"));
  dialog->resize(1100, 620);
  auto *layout = new QVBoxLayout(dialog);
  layout->setContentsMargins(20, 18, 20, 16);
  layout->setSpacing(10);
  auto *summary = mutedLabel(QStringLiteral("加载中…"), dialog);
  summary->setWordWrap(true);
  layout->addWidget(summary);
  auto *table = new DataTable(dialog);
  table->setObjectName(QStringLiteral("historyResultTable"));
  table->setHeaders({QStringLiteral("SN"), QStringLiteral("Device SN"),
                     QStringLiteral("MAC0"), QStringLiteral("MAC1"),
                     QStringLiteral("生产测试"), QStringLiteral("接口测试"),
                     QStringLiteral("老化测试")});
  table->setMinimumHeight(360);
  table->horizontalHeader()->setSectionResizeMode(0, QHeaderView::Stretch);
  table->horizontalHeader()->setSectionResizeMode(1, QHeaderView::Stretch);
  table->setColumnWidth(2, 140);
  table->setColumnWidth(3, 140);
  layout->addWidget(table, 1);
  auto *openHint = mutedLabel(
      QStringLiteral("双击测试结果列可打开测试详情。"), dialog);
  layout->addWidget(openHint);
  connect(table, &QTableWidget::cellDoubleClicked, dialog,
          [this, dialog, table](int row, int column) {
            QTableWidgetItem *cell = table->item(row, column);
            const QString testId =
                cell ? cell->data(Qt::UserRole).toString() : QString();
            if (testId.isEmpty()) return;
            dialog->accept();
            emit navigate(Route::ResultDetail,
                          QJsonObject{{QStringLiteral("id"), testId}});
          });
  auto *buttons = new QHBoxLayout();
  auto *refresh = new QPushButton(QStringLiteral("刷新"), dialog);
  auto *close = new QPushButton(QStringLiteral("关闭"), dialog);
  buttons->addStretch(1);
  buttons->addWidget(refresh);
  buttons->addWidget(close);
  layout->addLayout(buttons);
  connect(close, &QPushButton::clicked, dialog, &QDialog::accept);

  auto load = std::make_shared<std::function<void()>>();
  QPointer<QDialog> dialogGuard(dialog);
  QPointer<QLabel> summaryGuard(summary);
  QPointer<DataTable> tableGuard(table);
  *load = [this, code, dialogGuard, summaryGuard, tableGuard]() {
    if (!dialogGuard || !summaryGuard || !tableGuard) return;
    summaryGuard->setText(QStringLiteral("加载中…"));
    api()->get(
        QStringLiteral("idh/work-orders/") + code,
        [this, dialogGuard, summaryGuard, tableGuard](
            const QJsonDocument &doc, bool ok, const QString &error) {
          if (!dialogGuard || !summaryGuard || !tableGuard) return;
          if (!ok) {
            summaryGuard->setText(QStringLiteral("加载失败：%1")
                                      .arg(apiError(doc, error)));
            summaryGuard->setStyleSheet(QStringLiteral("color:%1;")
                                            .arg(QString::fromLatin1(Theme::Danger)));
            return;
          }
          const QJsonObject data =
              doc.object().value(QStringLiteral("data")).toObject();
          const QJsonObject order =
              data.value(QStringLiteral("order")).toObject();
          const QJsonArray items =
              data.value(QStringLiteral("items")).toArray();
          // G4：返工单历史（B1 修复 37c1c2e 返回 new_device_sn/claim_identity，
          // reburn 结果按候选键/ref_sn 查到）：追加新 DEVICE_SN / 认领键列
          bool reworkOrder =
              jstr(order, "order_type").trimmed().toLower() ==
              QStringLiteral("rework");
          if (!reworkOrder) {
            for (const QJsonValue &value : items) {
              const QJsonObject entry = value.toObject();
              if (!jstr(entry, "new_device_sn").isEmpty() ||
                  !jstr(entry, "claim_identity").isEmpty()) {
                reworkOrder = true;
                break;
              }
            }
          }
          QString summaryText =
              QStringLiteral("产测码 %1 ｜ 工单 %2 ｜ 产品型号 %3 ｜ SN 数 %4 ｜ 最近更新 %5")
                  .arg(jstr(data, "test_code"),
                       jstr(data, "wo_no", QStringLiteral("-")),
                       jstr(data, "product_model", QStringLiteral("-")),
                       QString::number(jint(data, "sn_count")),
                       jstr(data, "updated_at", QStringLiteral("-")));
          if (reworkOrder) {
            summaryText += QStringLiteral(" ｜ 订单类型：返工（rework）");
            const QString reworkOf = jstr(order, "rework_of_test_code");
            if (!reworkOf.isEmpty())
              summaryText += QStringLiteral(" ｜ 原产测码：%1").arg(reworkOf);
          }
          summaryGuard->setText(summaryText);
          const int resultBase = 4;
          if (reworkOrder) {
            tableGuard->setColumnCount(0);
            tableGuard->setHeaders({QStringLiteral("SN"),
                                    QStringLiteral("Device SN"),
                                    QStringLiteral("新 DEVICE_SN"),
                                    QStringLiteral("认领键"),
                                    QStringLiteral("生产测试"),
                                    QStringLiteral("接口测试"),
                                    QStringLiteral("老化测试")});
            tableGuard->horizontalHeader()->setSectionResizeMode(
                0, QHeaderView::Stretch);
            tableGuard->horizontalHeader()->setSectionResizeMode(
                1, QHeaderView::Stretch);
            tableGuard->horizontalHeader()->setSectionResizeMode(
                2, QHeaderView::Stretch);
            tableGuard->setColumnWidth(3, 140);
            tableGuard->setColumnWidth(4, 130);
            tableGuard->setColumnWidth(5, 150);
            tableGuard->setColumnWidth(6, 120);
          } else {
            tableGuard->setColumnCount(0);
            tableGuard->setHeaders({QStringLiteral("SN"),
                                    QStringLiteral("Device SN"),
                                    QStringLiteral("MAC0"),
                                    QStringLiteral("MAC1"),
                                    QStringLiteral("生产测试"),
                                    QStringLiteral("接口测试"),
                                    QStringLiteral("老化测试")});
            tableGuard->horizontalHeader()->setSectionResizeMode(
                0, QHeaderView::Stretch);
            tableGuard->horizontalHeader()->setSectionResizeMode(
                1, QHeaderView::Stretch);
            tableGuard->setColumnWidth(2, 140);
            tableGuard->setColumnWidth(3, 140);
          }
          tableGuard->setUpdatesEnabled(false);
          tableGuard->setRowCountSafe(items.size());
          for (int row = 0; row < items.size(); ++row) {
            const QJsonObject entry = items.at(row).toObject();
            tableGuard->setItem(row, 0, item(snDisplay(entry)));
            tableGuard->setItem(row, 1, item(jstr(entry, "device_sn")));
            if (reworkOrder) {
              tableGuard->setItem(
                  row, 2, item(jstr(entry, "new_device_sn")));
              tableGuard->setItem(
                  row, 3, item(jstr(entry, "claim_identity")));
            } else {
              tableGuard->setItem(row, 2, item(macDisplay(entry, "mac0")));
              tableGuard->setItem(row, 3, item(macDisplay(entry, "mac1")));
            }
            const char *kinds[] = {"production", "interface", "aging"};
            for (int column = 0; column < 3; ++column) {
              auto *cell = new QTableWidgetItem();
              cell->setFlags(cell->flags() & ~Qt::ItemIsEditable);
              const QJsonObject result =
                  entry.value(QString::fromLatin1(kinds[column])).toObject();
              cell->setText(resultText(result));
              cell->setForeground(
                  QColor(stateColor(jstr(result, "state"))));
              const QString testId = jstr(result, "test_id");
              if (!testId.isEmpty()) {
                cell->setData(Qt::UserRole, testId);
                cell->setToolTip(
                    QStringLiteral("双击打开测试详情：%1").arg(testId));
              }
              tableGuard->setItem(row, resultBase + column, cell);
            }
          }
          tableGuard->setUpdatesEnabled(true);
        });
  };
  connect(refresh, &QPushButton::clicked, dialog, [load]() { (*load)(); });
  (*load)();
  dialog->exec();
}

void IdhPage::loadSavedOrder(const QString &testCode, QPushButton *button) {
  const QString code = testCode.trimmed().toUpper();
  if (code.isEmpty()) return;
  runAction(button, QStringLiteral("载入中…"), QStringLiteral("已载入工单"),
            this, [this, code](ActionDone done) {
              api()->get(
                  QStringLiteral("idh/work-orders/") + code,
                  [this, code, done](const QJsonDocument &doc, bool ok,
                                     const QString &error) {
                    if (!ok) {
                      done(false, error);
                      return;
                    }
                    const QJsonObject data =
                        doc.object().value(QStringLiteral("data")).toObject();
                    const QJsonObject order =
                        data.value(QStringLiteral("order")).toObject();
                    if (order.isEmpty()) {
                      done(false, QStringLiteral("工单快照为空"));
                      return;
                    }
                    m_order = order;
                    m_order.insert(QStringLiteral("test_code"),
                                   jstr(data, "test_code", code));
                    m_importInfo = QJsonObject();
                    m_codeInput->setText(code);
                    showOrder();
                    loadFwLineConfig();
                    emit statusMessage(
                        QStringLiteral("已载入工单 %1").arg(code), false);
                    done(true, QString());
                  });
            },
            QStringLiteral("载入失败"));
}

void IdhPage::loadFwLineConfig() {
  const QString line = poolLine();
  if (line.isEmpty()) {
    m_fwLineConfig = QJsonObject();
    return;
  }
  const QPointer<IdhPage> self(this);
  api()->get(QStringLiteral("firmware/state?line=%1").arg(line),
             [self](const QJsonDocument &doc, bool ok, const QString &) {
               if (!self) return;
               self->m_fwLineConfig =
                   ok ? doc.object().value(QStringLiteral("config")).toObject()
                      : QJsonObject();
             });
}

void IdhPage::fillResults() {
  if (m_order.isEmpty()) return;
  if (isReworkOrder()) {
    // B2：返工 no_flash 不建 OEM 绑定，手动回填会 400；结果自动回填。
    emit statusMessage(
        QStringLiteral("返工单测试完成自动回填，补传用 outbox"), false);
    return;
  }
  int fallbackFail = 0;
  const int fallbackPass = countLocalFillResults(&fallbackFail);
  const QString code = orderCode();
  if (!m_fillButton) {
    askFillResults(fallbackPass, fallbackFail);
    return;
  }
  // 先用现有 work-order 详情页数据算“预计”；读不到就退回本地快照。
  m_fillButton->setEnabled(false);
  m_fillButton->setText(QStringLiteral("读取预计结果…"));
  const QPointer<IdhPage> self(this);
  api()->get(
      QStringLiteral("idh/work-orders/") + code,
      [self, fallbackPass, fallbackFail](const QJsonDocument &doc, bool ok,
                                        const QString &) {
        if (!self) return;
        int pass = fallbackPass;
        int fail = fallbackFail;
        bool any = false;
        if (ok) {
          const QJsonArray items =
              doc.object()
                  .value(QStringLiteral("data"))
                  .toObject()
                  .value(QStringLiteral("items"))
                  .toArray();
          int p = 0, f = 0;
          for (const QJsonValue &value : items) {
            const QJsonObject item = value.toObject();
            QString state =
                item.value(QStringLiteral("interface"))
                    .toObject()
                    .value(QStringLiteral("state"))
                    .toString();
            if (state.isEmpty())
              state = item.value(QStringLiteral("production"))
                          .toObject()
                          .value(QStringLiteral("state"))
                          .toString();
            const QString upper = state.trimmed().toUpper();
            if (upper == QStringLiteral("PASS") ||
                upper == QStringLiteral("COMPLETED")) {
              ++p;
              any = true;
            } else if (upper == QStringLiteral("FAIL") ||
                       upper == QStringLiteral("FAILED")) {
              ++f;
              any = true;
            }
          }
          if (any) {
            pass = p;
            fail = f;
          }
        }
        if (self->m_fillButton) {
          self->m_fillButton->setEnabled(true);
          self->m_fillButton->setText(QStringLiteral("回填结果"));
        }
        self->askFillResults(pass, fail);
      });
}

int IdhPage::countLocalFillResults(int *expectedFail) const {
  int pass = 0;
  int fail = 0;
  for (const QJsonValue &value :
       m_order.value(QStringLiteral("items")).toArray()) {
    const QJsonObject item = value.toObject();
    QString state =
        item.value(QStringLiteral("interface"))
            .toObject()
            .value(QStringLiteral("state"))
            .toString();
    if (state.isEmpty())
      state = item.value(QStringLiteral("state")).toString();
    if (state.isEmpty())
      state = item.value(QStringLiteral("status")).toString();
    const QString upper = state.trimmed().toUpper();
    if (upper == QStringLiteral("PASS") || upper == QStringLiteral("COMPLETED"))
      ++pass;
    else if (upper == QStringLiteral("FAIL") ||
             upper == QStringLiteral("FAILED"))
      ++fail;
  }
  if (expectedFail) *expectedFail = fail;
  return pass;
}

void IdhPage::askFillResults(int expectedPass, int expectedFail) {
  const QString woNo = jstr(m_order, "wo_no", QStringLiteral("-"));
  const QString code = orderCode();
  const QString confirmText =
      QStringLiteral("确认回填测试结果？\n\n"
                     "工单号：%1\n"
                     "产测码：%2\n"
                     "写入目标：IDH 工单测试结果（idh/fill）\n"
                     "预计 %3 条通过 / %4 条失败（以实际提交为准）")
          .arg(woNo, code)
          .arg(expectedPass)
          .arg(expectedFail);
  if (QMessageBox::question(this, QStringLiteral("确认回填结果"),
                            confirmText, QMessageBox::Yes | QMessageBox::No,
                            QMessageBox::No) != QMessageBox::Yes) {
    return;
  }
  runAction(m_fillButton, QStringLiteral("回填中…"), QString(), this,
            [this, expectedPass, expectedFail](ActionDone done) {
              api()->post(
                  QStringLiteral("idh/fill"),
                  QJsonObject{{QStringLiteral("wo_no"), jstr(m_order, "wo_no")},
                              {QStringLiteral("test_code"), orderCode()}},
                  [this, done, expectedPass, expectedFail](
                      const QJsonDocument &doc, bool ok,
                      const QString &error) {
                    if (!ok) {
                      done(false, error);
                      return;
                    }
                    const QJsonObject data =
                        doc.object().value(QStringLiteral("data")).toObject();
                    const int updated = jint(data, "updated");
                    const int deduped = jint(data, "deduped");
                    const QString actual =
                        deduped > 0
                            ? QStringLiteral("实际提交 %1 条（去重 %2）")
                                  .arg(updated)
                                  .arg(deduped)
                            : QStringLiteral("实际提交 %1 条").arg(updated);
                    Toast::show(
                        this,
                        QStringLiteral("%1；预计 %2 条通过 / %3 条失败")
                            .arg(actual)
                            .arg(expectedPass)
                            .arg(expectedFail),
                        false, 4000);
                    emit statusMessage(
                        QStringLiteral("已回填 %1 个 SN 测试结果").arg(updated),
                        false);
                    done(true, QString());
                  });
            },
            QStringLiteral("回填失败"));
}

void IdhPage::copySns() {
  QJsonArray rows = m_order.value(QStringLiteral("items")).toArray();
  QStringList sns;
  if (!rows.isEmpty()) {
    for (const QJsonValue &value : rows) {
      const QJsonObject entry = value.toObject();
      QString sn = jstr(entry, "sn");
      if (sn.isEmpty()) sn = jstr(entry, "device_sn");  // SE13：SN 未回读时复制 Device SN
      if (!sn.isEmpty()) sns << sn;
    }
  } else {
    for (const QJsonValue &value :
         m_order.value(QStringLiteral("sn_list")).toArray()) {
      if (!value.toString().isEmpty()) sns << value.toString();
    }
  }
  if (sns.isEmpty()) return;
  QApplication::clipboard()->setText(sns.join(QLatin1Char('\n')));
  emit statusMessage(QStringLiteral("SN 列表已复制"), false);
}

void IdhPage::setBusy(bool busy) {
  m_busy = busy;
  if (m_fetchButton) m_fetchButton->setEnabled(!busy);
  if (m_typeButton)
    m_typeButton->setEnabled(!busy && (!isReworkOrder() || isOrderReady()));
  if (m_fetchButton)
    m_fetchButton->setText(busy ? QStringLiteral("处理中…")
                                : QStringLiteral("获取工单"));
}

void IdhPage::showError(const QString &text) {
  emit statusMessage(text, true);
  Toast::show(this, text, true, 4000);
}
