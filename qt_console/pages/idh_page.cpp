#include "pages/idh_page.h"

#include "api_client.h"
#include "ui/dialogs.h"
#include "ui/theme.h"
#include "ui/widgets.h"

#include <QApplication>
#include <QCheckBox>
#include <QClipboard>
#include <QComboBox>
#include <QGridLayout>
#include <QHBoxLayout>
#include <QJsonArray>
#include <QLabel>
#include <QLineEdit>
#include <QPushButton>
#include <QScrollArea>
#include <QSpinBox>
#include <QTableWidgetItem>
#include <QVBoxLayout>

namespace {

QString detailText(const QJsonDocument &doc, const QString &fallback) {
  const QJsonValue detail = doc.object().value(QStringLiteral("detail"));
  if (detail.isString() && !detail.toString().isEmpty())
    return detail.toString();
  if (detail.isArray()) {
    QStringList parts;
    for (const QJsonValue &value : detail.toArray()) {
      if (value.isObject()) {
        const QString msg =
            value.toObject().value(QStringLiteral("msg")).toString();
        if (!msg.isEmpty()) parts << msg;
      } else if (value.isString()) {
        parts << value.toString();
      }
    }
    if (!parts.isEmpty()) return parts.join(QStringLiteral("；"));
  }
  QString message = fallback;
  const int brace = message.indexOf(QLatin1Char('{'));
  if (brace >= 0) {
    const QJsonDocument embedded =
        QJsonDocument::fromJson(message.mid(brace).toUtf8());
    const QJsonValue embeddedDetail =
        embedded.object().value(QStringLiteral("detail"));
    if (embeddedDetail.isString()) return embeddedDetail.toString();
  }
  return message.isEmpty() ? QStringLiteral("未知错误") : message;
}

QTableWidgetItem *cell(const QString &text) {
  auto *item = new QTableWidgetItem(text);
  item->setFlags(item->flags() & ~Qt::ItemIsEditable);
  return item;
}

QString fieldText(const QJsonObject &object, const QString &key) {
  const QJsonValue value = object.value(key);
  if (value.isUndefined() || value.isNull()) return QStringLiteral("-");
  if (value.isDouble()) {
    const double number = value.toDouble();
    if (number == qint64(number)) return QString::number(qint64(number));
  }
  const QString text = value.toVariant().toString();
  return text.isEmpty() ? QStringLiteral("-") : text;
}

}  // namespace

IdhPage::IdhPage(ApiClient *api, QWidget *parent) : PageWidget(api, parent) {
  auto *layout = new QVBoxLayout(this);
  layout->setContentsMargins(20, 20, 20, 20);
  layout->setSpacing(12);
  layout->addWidget(new PageHeader(QStringLiteral("IDH 工单"), this));

  auto *scroll = new QScrollArea(this);
  scroll->setWidgetResizable(true);
  scroll->setFrameShape(QFrame::NoFrame);
  auto *host = new QWidget(scroll);
  auto *content = new QVBoxLayout(host);
  content->setContentsMargins(0, 0, 0, 0);
  content->setSpacing(12);
  content->addWidget(buildConfigCard());
  content->addWidget(buildOrderCard());
  content->addWidget(buildOutboxCard());
  content->addStretch(1);
  scroll->setWidget(host);
  layout->addWidget(scroll, 1);

  updateButtonState();
}

QWidget *IdhPage::buildConfigCard() {
  auto *card = new Card(QStringLiteral("协同平台配置"), this);
  auto *grid = new QGridLayout();
  grid->setHorizontalSpacing(12);
  grid->setVerticalSpacing(8);
  grid->setColumnStretch(1, 1);
  grid->setColumnStretch(3, 1);

  m_baseUrl = new QLineEdit(card);
  m_baseUrl->setPlaceholderText(QStringLiteral("http://<平台IP>:<端口>"));
  m_baseUrl->setMinimumWidth(240);
  m_woNo = new QLineEdit(card);
  m_woNo->setPlaceholderText(QStringLiteral("WO-20261208-001"));
  m_testCode = new QLineEdit(card);
  m_testCode->setEchoMode(QLineEdit::Password);
  m_testCode->setPlaceholderText(QStringLiteral("6 位数字"));
  m_line = new QComboBox(card);
  m_line->addItem(QStringLiteral("SE13"), QStringLiteral("SE13"));
  m_line->addItem(QStringLiteral("A2"), QStringLiteral("A2"));
  m_line->addItem(QStringLiteral("SM13"), QStringLiteral("SM13"));

  m_autoFill = new QCheckBox(card);
  m_autoFill->setChecked(true);
  m_partitionEnabled = new QCheckBox(card);
  m_autoRelease = new QCheckBox(card);
  m_autoRelease->setChecked(true);
  m_enabled = new QCheckBox(card);

  m_index = new QSpinBox(card);
  m_index->setRange(1, 999);
  m_index->setValue(1);
  m_total = new QSpinBox(card);
  m_total->setRange(1, 999);
  m_total->setValue(1);
  m_segmentSize = new QSpinBox(card);
  m_segmentSize->setRange(0, 99999);
  m_segmentSize->setValue(0);

  auto *sequence = new QWidget(card);
  auto *sequenceLayout = new QHBoxLayout(sequence);
  sequenceLayout->setContentsMargins(0, 0, 0, 0);
  sequenceLayout->setSpacing(6);
  sequenceLayout->addWidget(mutedLabel(QStringLiteral("第"), sequence));
  sequenceLayout->addWidget(m_index);
  sequenceLayout->addWidget(mutedLabel(QStringLiteral("/ 共"), sequence));
  sequenceLayout->addWidget(m_total);
  sequenceLayout->addWidget(mutedLabel(QStringLiteral("台"), sequence));
  sequenceLayout->addStretch(1);

  auto *segment = new QWidget(card);
  auto *segmentLayout = new QHBoxLayout(segment);
  segmentLayout->setContentsMargins(0, 0, 0, 0);
  segmentLayout->setSpacing(6);
  segmentLayout->addWidget(m_segmentSize);
  segmentLayout->addWidget(
      mutedLabel(QStringLiteral("0 = 自动（生产数量 ÷ 台数）"), segment));
  segmentLayout->addStretch(1);

  grid->addWidget(mutedLabel(QStringLiteral("平台地址"), card), 0, 0);
  grid->addWidget(m_baseUrl, 0, 1);
  grid->addWidget(mutedLabel(QStringLiteral("工单号"), card), 0, 2);
  grid->addWidget(m_woNo, 0, 3);

  grid->addWidget(mutedLabel(QStringLiteral("产测码"), card), 1, 0);
  grid->addWidget(m_testCode, 1, 1);
  grid->addWidget(mutedLabel(QStringLiteral("产品线"), card), 1, 2);
  grid->addWidget(m_line, 1, 3);

  grid->addWidget(mutedLabel(QStringLiteral("自动回填"), card), 2, 0);
  grid->addWidget(m_autoFill, 2, 1);
  grid->addWidget(mutedLabel(QStringLiteral("启用对接"), card), 2, 2);
  grid->addWidget(m_enabled, 2, 3);

  grid->addWidget(mutedLabel(QStringLiteral("本机分段"), card), 3, 0);
  grid->addWidget(m_partitionEnabled, 3, 1);
  grid->addWidget(mutedLabel(QStringLiteral("回填后释放"), card), 3, 2);
  grid->addWidget(m_autoRelease, 3, 3);

  grid->addWidget(mutedLabel(QStringLiteral("本机序号"), card), 4, 0);
  grid->addWidget(sequence, 4, 1);
  grid->addWidget(mutedLabel(QStringLiteral("段长"), card), 4, 2);
  grid->addWidget(segment, 4, 3);

  m_save = new QPushButton(QStringLiteral("保存配置"), card);
  m_save->setObjectName(QStringLiteral("primary"));
  grid->addWidget(m_save, 5, 1, 1, 1);
  card->body()->addLayout(grid);

  auto *testHint = mutedLabel(
      QStringLiteral("产测码为平台唯一凭证，保存后不回显；建议启用「自动回填」，"
                     "测试完成后自动上报结果。"),
      card);
  testHint->setWordWrap(true);
  card->addWidget(testHint);

  auto *partitionHint = mutedLabel(
      QStringLiteral("本机分段：同一工单每台盒子必须填不同序号，否则会抢同一个 "
                     "SN。归属按 SN 尾号判定，刷新页面重新拉取也不会错位。"),
      card);
  partitionHint->setWordWrap(true);
  card->addWidget(partitionHint);

  connect(m_save, &QPushButton::clicked, this, &IdhPage::saveConfig);
  connect(m_baseUrl, &QLineEdit::textChanged, this,
          [this](const QString &) { updateButtonState(); });
  connect(m_partitionEnabled, &QCheckBox::toggled, this, [this](bool on) {
    for (QWidget *widget :
         {static_cast<QWidget *>(m_index), static_cast<QWidget *>(m_total),
          static_cast<QWidget *>(m_segmentSize),
          static_cast<QWidget *>(m_autoRelease)})
      widget->setEnabled(on);
    updateButtonState();
  });
  connect(m_total, QOverload<int>::of(&QSpinBox::valueChanged), this,
          [this](int value) {
            m_index->setMaximum(value);
            if (m_index->value() > value) m_index->setValue(value);
          });
  // 初始未启用本机分段时禁用细分项。
  m_partitionEnabled->setChecked(false);
  for (QWidget *widget :
       {static_cast<QWidget *>(m_index), static_cast<QWidget *>(m_total),
        static_cast<QWidget *>(m_segmentSize),
        static_cast<QWidget *>(m_autoRelease)})
    widget->setEnabled(false);
  return card;
}

QWidget *IdhPage::buildOrderCard() {
  auto *card = new Card(QStringLiteral("工单信息"), this);

  auto *actions = new QHBoxLayout();
  m_fetch = new QPushButton(QStringLiteral("拉取工单"), card);
  m_preview = new QPushButton(QStringLiteral("预览号段"), card);
  m_import = new QPushButton(QStringLiteral("导入待测 SN"), card);
  m_import->setObjectName(QStringLiteral("primary"));
  m_release = new QPushButton(QStringLiteral("释放本机号段"), card);
  m_release->setObjectName(QStringLiteral("warning"));
  m_fill = new QPushButton(QStringLiteral("回填测试结果"), card);
  m_fill->setObjectName(QStringLiteral("success"));
  actions->addWidget(m_fetch);
  actions->addWidget(m_preview);
  actions->addWidget(m_import);
  actions->addWidget(m_release);
  actions->addWidget(m_fill);
  actions->addStretch(1);
  card->body()->addLayout(actions);

  m_orderEmpty =
      new EmptyState(QStringLiteral("点击「拉取工单」获取生产信息与待测 SN"),
                     card);
  card->addWidget(m_orderEmpty);

  m_orderBody = new QWidget(card);
  auto *body = new QVBoxLayout(m_orderBody);
  body->setContentsMargins(0, 0, 0, 0);
  body->setSpacing(8);

  m_orderGrid = new QGridLayout();
  m_orderGrid->setHorizontalSpacing(12);
  m_orderGrid->setVerticalSpacing(6);
  m_orderGrid->setColumnStretch(1, 1);
  m_orderGrid->setColumnStretch(3, 1);
  body->addLayout(m_orderGrid);

  m_material = new QLabel(m_orderBody);
  m_material->setObjectName(QStringLiteral("muted"));
  m_material->setWordWrap(true);
  m_material->hide();
  body->addWidget(m_material);

  m_segment = new QLabel(m_orderBody);
  m_segment->setWordWrap(true);
  m_segment->hide();
  body->addWidget(m_segment);

  auto *snHead = new QHBoxLayout();
  m_snTitle = new QLabel(QStringLiteral("待测 SN（0）"), m_orderBody);
  m_snTitle->setStyleSheet(QStringLiteral("font-weight:600;"));
  auto *copy = new QPushButton(QStringLiteral("复制全部"), m_orderBody);
  copy->setObjectName(QStringLiteral("linkButton"));
  snHead->addWidget(m_snTitle);
  snHead->addStretch(1);
  snHead->addWidget(copy);
  body->addLayout(snHead);

  m_snTable = new DataTable(m_orderBody);
  m_snTable->setHeaders({QStringLiteral("#"), QStringLiteral("SN")});
  m_snTable->setMinimumHeight(260);
  body->addWidget(m_snTable);

  m_fillResult = new QLabel(m_orderBody);
  m_fillResult->setWordWrap(true);
  m_fillResult->hide();
  body->addWidget(m_fillResult);

  m_orderBody->setVisible(false);
  card->addWidget(m_orderBody);

  connect(m_fetch, &QPushButton::clicked, this, &IdhPage::fetchOrder);
  connect(m_preview, &QPushButton::clicked, this, &IdhPage::previewSegment);
  connect(m_import, &QPushButton::clicked, this, &IdhPage::importSns);
  connect(m_release, &QPushButton::clicked, this, &IdhPage::releasePool);
  connect(m_fill, &QPushButton::clicked, this, &IdhPage::fillResults);
  connect(copy, &QPushButton::clicked, this, [this]() {
    QStringList sns;
    for (const QJsonValue &value :
         m_order.value(QStringLiteral("sn_list")).toArray())
      sns << value.toString();
    if (sns.isEmpty()) return;
    QApplication::clipboard()->setText(sns.join(QLatin1Char('\n')));
    emit statusMessage(QStringLiteral("SN 列表已复制"), false);
  });
  return card;
}

QWidget *IdhPage::buildOutboxCard() {
  auto *card = new Card(QStringLiteral("待回传"), this);
  auto *head = new QHBoxLayout();
  m_outboxTag = new StatusTag(StatusTag::Success, QStringLiteral("0 条"), card);
  head->addWidget(m_outboxTag);
  head->addStretch(1);
  m_outboxRefresh = new QPushButton(QStringLiteral("刷新"), card);
  m_retry = new QPushButton(QStringLiteral("立即补传"), card);
  m_retry->setObjectName(QStringLiteral("primary"));
  m_retry->setEnabled(false);
  head->addWidget(m_outboxRefresh);
  head->addWidget(m_retry);
  card->body()->addLayout(head);

  auto *hint = mutedLabel(
      QStringLiteral("产线无网络时回填报文不会丢：先存本机数据库并在这里排队，"
                     "网络恢复后每 60 秒自动补传。"),
      card);
  hint->setWordWrap(true);
  card->addWidget(hint);

  m_outboxEmpty = new EmptyState(QStringLiteral("没有待回传记录"), card);
  card->addWidget(m_outboxEmpty);

  m_outboxTable = new DataTable(card);
  m_outboxTable->setHeaders({QStringLiteral("SN"), QStringLiteral("状态"),
                             QStringLiteral("次数"),
                             QStringLiteral("下次重试"),
                             QStringLiteral("失败原因")});
  m_outboxTable->setMinimumHeight(160);
  m_outboxTable->setMaximumHeight(260);
  m_outboxTable->hide();
  card->addWidget(m_outboxTable);

  connect(m_outboxRefresh, &QPushButton::clicked, this, &IdhPage::loadOutbox);
  connect(m_retry, &QPushButton::clicked, this, &IdhPage::retryOutbox);
  return card;
}

void IdhPage::activate() {
  loadConfig();
  loadOutbox();
}

void IdhPage::deactivate() {}

void IdhPage::loadConfig() {
  api()->get(QStringLiteral("idh/config"),
             [this](const QJsonDocument &doc, bool ok, const QString &error) {
               if (!ok) {
                 emit statusMessage(
                     QStringLiteral("读取 IDH 配置失败：%1")
                         .arg(detailText(doc, error)),
                     true);
                 return;
               }
               applyConfig(doc.object());
             });
}

void IdhPage::applyConfig(const QJsonObject &config) {
  m_enabled->setChecked(
      config.value(QStringLiteral("enabled")).toBool(false));
  m_baseUrl->setText(
      config.value(QStringLiteral("base_url")).toString());
  m_woNo->setText(config.value(QStringLiteral("wo_no")).toString());
  m_testCode->clear();
  m_testCodeSet =
      config.value(QStringLiteral("test_code_set")).toBool(false);
  m_testCode->setPlaceholderText(
      m_testCodeSet ? QStringLiteral("已配置，留空则保持不变")
                    : QStringLiteral("6 位数字"));
  m_autoFill->setChecked(
      config.value(QStringLiteral("auto_fill")).toBool(true));

  const QString line = config.value(QStringLiteral("line")).toString();
  const int lineIndex = m_line->findData(line);
  if (lineIndex >= 0) m_line->setCurrentIndex(lineIndex);

  const QJsonObject partition =
      config.value(QStringLiteral("partition")).toObject();
  m_partitionEnabled->setChecked(
      partition.value(QStringLiteral("enabled")).toBool(false));
  m_total->setValue(
      qMax(1, partition.value(QStringLiteral("total")).toInt(1)));
  m_index->setMaximum(m_total->value());
  m_index->setValue(
      qBound(1, partition.value(QStringLiteral("index")).toInt(1),
             m_total->value()));
  m_segmentSize->setValue(
      partition.value(QStringLiteral("segment_size")).toInt(0));
  m_autoRelease->setChecked(
      partition.value(QStringLiteral("auto_release")).toBool(true));
  // setChecked 值未变化时不会触发 toggled，这里显式同步一次。
  const bool partitionOn = m_partitionEnabled->isChecked();
  for (QWidget *widget :
       {static_cast<QWidget *>(m_index), static_cast<QWidget *>(m_total),
        static_cast<QWidget *>(m_segmentSize),
        static_cast<QWidget *>(m_autoRelease)})
    widget->setEnabled(partitionOn);
  updateButtonState();
}

void IdhPage::saveConfig() {
  const QString code = m_testCode->text().trimmed();
  const QJsonObject partition{
      {QStringLiteral("enabled"), m_partitionEnabled->isChecked()},
      {QStringLiteral("index"), m_index->value()},
      {QStringLiteral("total"), m_total->value()},
      {QStringLiteral("segment_size"), m_segmentSize->value()},
      {QStringLiteral("mode"), QStringLiteral("auto")},
      {QStringLiteral("auto_release"), m_autoRelease->isChecked()},
      {QStringLiteral("release_on_single_fill"), false}};
  QJsonObject body{
      {QStringLiteral("enabled"), m_enabled->isChecked()},
      {QStringLiteral("base_url"), m_baseUrl->text().trimmed()},
      {QStringLiteral("wo_no"), m_woNo->text().trimmed()},
      {QStringLiteral("auto_fill"), m_autoFill->isChecked()},
      {QStringLiteral("line"), m_line->currentData().toString()},
      {QStringLiteral("partition"), partition}};
  // 产测码留空 = 保持原值（后端约定）。
  if (!code.isEmpty()) body.insert(QStringLiteral("test_code"), code);

  m_save->setEnabled(false);
  api()->post(QStringLiteral("idh/config"), body,
              [this](const QJsonDocument &doc, bool ok,
                     const QString &error) {
                m_save->setEnabled(true);
                if (!ok) {
                  emit statusMessage(
                      QStringLiteral("保存配置失败：%1")
                          .arg(detailText(doc, error)),
                      true);
                  return;
                }
                applyConfig(doc.object());
                emit statusMessage(QStringLiteral("配置已保存"), false);
              });
}

void IdhPage::fetchOrder() {
  if (m_baseUrl->text().trimmed().isEmpty()) {
    emit statusMessage(QStringLiteral("请先配置平台地址"), true);
    return;
  }
  // 后端 WorkOrderReq 的字段名是 wo_no（frontend 直接传空对象用配置值）。
  const QJsonObject body{
      {QStringLiteral("wo_no"), m_woNo->text().trimmed()}};
  m_fetch->setEnabled(false);
  api()->post(QStringLiteral("idh/work-order"), body,
              [this](const QJsonDocument &doc, bool ok,
                     const QString &error) {
                updateButtonState();
                if (!ok) {
                  emit statusMessage(
                      QStringLiteral("拉取工单失败：%1")
                          .arg(detailText(doc, error)),
                      true);
                  return;
                }
                const QJsonObject data =
                    doc.object().value(QStringLiteral("data")).toObject();
                if (data.isEmpty()) {
                  emit statusMessage(
                      QStringLiteral("拉取工单失败：后端未返回工单数据"), true);
                  return;
                }
                m_order = data;
                populateOrder(data);
                updateButtonState();
                emit statusMessage(
                    QStringLiteral("工单 %1，待测 %2 个 SN")
                        .arg(data.value(QStringLiteral("wo_no")).toString())
                        .arg(data.value(QStringLiteral("sn_count")).toInt()),
                    false);
              });
}

void IdhPage::populateOrder(const QJsonObject &order) {
  while (QLayoutItem *item = m_orderGrid->takeAt(0)) {
    delete item->widget();
    delete item;
  }

  struct Field {
    QString label;
    QString value;
  };
  const QList<Field> fields = {
      {QStringLiteral("工单号"), fieldText(order, QStringLiteral("wo_no"))},
      {QStringLiteral("IDH 生产商"),
       fieldText(order, QStringLiteral("idh_id"))},
      {QStringLiteral("终端客户"),
       fieldText(order, QStringLiteral("customer_id"))},
      {QStringLiteral("生产型号"),
       fieldText(order, QStringLiteral("product_model"))},
      {QStringLiteral("BOM 版本"),
       fieldText(order, QStringLiteral("bom_ver"))},
      {QStringLiteral("固件版本"),
       fieldText(order, QStringLiteral("firmware_ver"))},
      {QStringLiteral("生产数量"),
       fieldText(order, QStringLiteral("production_qty"))},
      {QStringLiteral("待测 SN"),
       fieldText(order, QStringLiteral("sn_count"))}};

  int row = 0;
  int column = 0;
  for (const Field &field : fields) {
    m_orderGrid->addWidget(mutedLabel(field.label, m_orderBody), row, column);
    auto *value = new QLabel(field.value, m_orderBody);
    value->setWordWrap(true);
    value->setTextInteractionFlags(Qt::TextSelectableByMouse);
    m_orderGrid->addWidget(value, row, column + 1);
    column += 2;
    if (column >= 4) {
      column = 0;
      ++row;
    }
  }
  const QString notes = fieldText(order, QStringLiteral("production_notes"));
  m_orderGrid->addWidget(mutedLabel(QStringLiteral("备注"), m_orderBody), row,
                         0);
  auto *notesValue = new QLabel(notes, m_orderBody);
  notesValue->setWordWrap(true);
  notesValue->setTextInteractionFlags(Qt::TextSelectableByMouse);
  m_orderGrid->addWidget(notesValue, row, 1, 1, 3);

  QStringList materials;
  for (const QJsonValue &value :
       order.value(QStringLiteral("lines")).toArray()) {
    const QJsonObject line = value.toObject();
    materials << QStringLiteral("%1 × %2")
                     .arg(line.value(QStringLiteral("material_code"))
                              .toString())
                     .arg(fieldText(line, QStringLiteral("qty_ordered")));
  }
  if (materials.isEmpty()) {
    m_material->hide();
  } else {
    m_material->setText(QStringLiteral("物料明细：") +
                        materials.join(QStringLiteral("；")));
    m_material->show();
  }

  const QJsonArray sns = order.value(QStringLiteral("sn_list")).toArray();
  m_snTitle->setText(QStringLiteral("待测 SN（%1）").arg(sns.size()));
  m_snTable->setRowCountSafe(sns.size());
  for (int index = 0; index < sns.size(); ++index) {
    m_snTable->setItem(index, 0, cell(QString::number(index + 1)));
    m_snTable->setItem(index, 1, cell(sns.at(index).toString()));
  }

  m_segment->hide();
  m_fillResult->hide();
  m_orderEmpty->hide();
  m_orderBody->show();
}

void IdhPage::previewSegment() {
  m_preview->setEnabled(false);
  api()->get(QStringLiteral("idh/segment"),
             [this](const QJsonDocument &doc, bool ok, const QString &error) {
               updateButtonState();
               if (!ok) {
                 emit statusMessage(
                     QStringLiteral("预览号段失败：%1")
                         .arg(detailText(doc, error)),
                     true);
                 return;
               }
               const QJsonObject data =
                   doc.object().value(QStringLiteral("data")).toObject();
               setSegment(data);
               const QJsonObject slice =
                   data.value(QStringLiteral("slice")).toObject();
               emit statusMessage(
                   QStringLiteral("本机第 %1/%2 台，本段待测 %3 个")
                       .arg(slice.value(QStringLiteral("index")).toInt(1))
                       .arg(slice.value(QStringLiteral("total")).toInt(1))
                       .arg(slice.value(QStringLiteral("matched")).toInt()),
                   false);
             });
}

void IdhPage::setSegment(const QJsonObject &data) {
  const QJsonObject slice = data.value(QStringLiteral("slice")).toObject();
  if (slice.isEmpty()) {
    m_segment->hide();
    return;
  }
  QStringList parts;
  parts << QStringLiteral("本机第 %1/%2 台")
               .arg(slice.value(QStringLiteral("index")).toInt(1))
               .arg(slice.value(QStringLiteral("total")).toInt(1));
  const QJsonArray range = slice.value(QStringLiteral("range")).toArray();
  if (range.size() == 2) {
    parts << QStringLiteral("尾号 %1~%2")
                 .arg(range.at(0).toInt())
                 .arg(range.at(1).toInt());
  } else if (slice.value(QStringLiteral("mode")).toString() ==
             QStringLiteral("mod")) {
    parts << QStringLiteral("哈希分片");
  }
  parts << QStringLiteral("本段待测 %1 个 / 工单待测 %2 个")
               .arg(slice.value(QStringLiteral("matched")).toInt())
               .arg(data.value(QStringLiteral("pending_total")).toInt());
  if (data.contains(QStringLiteral("in_pool"))) {
    parts << QStringLiteral("已在本地号池 %1 个")
                 .arg(data.value(QStringLiteral("in_pool")).toInt());
  }
  m_segment->setText(parts.join(QStringLiteral(" · ")));
  m_segment->show();
}

void IdhPage::importSns() {
  m_import->setEnabled(false);
  api()->post(QStringLiteral("idh/import"), QJsonObject(),
              [this](const QJsonDocument &doc, bool ok,
                     const QString &error) {
                updateButtonState();
                if (!ok) {
                  emit statusMessage(
                      QStringLiteral("导入待测 SN 失败：%1")
                          .arg(detailText(doc, error)),
                      true);
                  return;
                }
                const QJsonObject data =
                    doc.object().value(QStringLiteral("data")).toObject();
                if (data.contains(QStringLiteral("slice"))) setSegment(data);
                const QString message =
                    data.value(QStringLiteral("message"))
                        .toString(QStringLiteral("导入完成"));
                emit statusMessage(message, false);
              });
}

void IdhPage::releasePool() {
  m_release->setEnabled(false);
  api()->post(QStringLiteral("idh/release"),
              QJsonObject{{QStringLiteral("dry_run"), true}},
              [this](const QJsonDocument &doc, bool ok,
                     const QString &error) {
                updateButtonState();
                if (!ok) {
                  emit statusMessage(
                      QStringLiteral("释放失败：%1")
                          .arg(detailText(doc, error)),
                      true);
                  return;
                }
                const QJsonObject dry =
                    doc.object().value(QStringLiteral("data")).toObject();
                const int toRelease =
                    dry.value(QStringLiteral("to_release")).toInt();
                if (toRelease <= 0) {
                  emit statusMessage(
                      QStringLiteral("本机号池没有未使用的号需要释放"), false);
                  return;
                }
                const QString text =
                    QStringLiteral(
                        "将释放 %1 个未使用 SN（已用 %2 个与全部绑定记录保留）。\n"
                        "删除前会先落一份 CSV，确认继续？")
                        .arg(toRelease)
                        .arg(dry.value(QStringLiteral("kept_used")).toInt());
                if (!ConfirmDialog::ask(this, QStringLiteral("释放本机号段"),
                                        text))
                  return;
                api()->post(
                    QStringLiteral("idh/release"),
                    QJsonObject{{QStringLiteral("dry_run"), false}},
                    [this](const QJsonDocument &result, bool released,
                           const QString &releaseError) {
                      if (!released) {
                        emit statusMessage(
                            QStringLiteral("释放失败：%1")
                                .arg(detailText(result, releaseError)),
                            true);
                        return;
                      }
                      const QJsonObject data =
                          result.object()
                              .value(QStringLiteral("data"))
                              .toObject();
                      emit statusMessage(
                          QStringLiteral("已释放 %1 个未使用 SN")
                              .arg(data.value(QStringLiteral("released"))
                                       .toInt()),
                          false);
                    });
              });
}

void IdhPage::fillResults() {
  m_fill->setEnabled(false);
  m_fillResult->hide();
  api()->post(QStringLiteral("idh/fill"), QJsonObject(),
              [this](const QJsonDocument &doc, bool ok,
                     const QString &error) {
                updateButtonState();
                if (!ok) {
                  const QString message =
                      QStringLiteral("回填失败：%1")
                          .arg(detailText(doc, error));
                  m_fillResult->setStyleSheet(
                      QStringLiteral("color:%1;")
                          .arg(QString::fromLatin1(Theme::Danger)));
                  m_fillResult->setText(message);
                  m_fillResult->show();
                  emit statusMessage(message, true);
                  return;
                }
                const QJsonObject root = doc.object();
                const QJsonObject data =
                    root.value(QStringLiteral("data")).toObject();
                QStringList details;
                if (data.contains(QStringLiteral("updated")))
                  details << QStringLiteral("已回填 %1 个 SN")
                                 .arg(data.value(QStringLiteral("updated"))
                                          .toInt());
                const QJsonObject release =
                    data.value(QStringLiteral("release")).toObject();
                if (!release.isEmpty())
                  details << QStringLiteral("已释放 %1 个未使用 SN")
                                 .arg(release.value(QStringLiteral("released"))
                                          .toInt());
                const QString message =
                    root.value(QStringLiteral("message"))
                        .toString(QStringLiteral("回填成功"));
                m_fillResult->setStyleSheet(
                    QStringLiteral("color:%1;")
                        .arg(QString::fromLatin1(Theme::Success)));
                m_fillResult->setText(
                    details.isEmpty()
                        ? message
                        : message + QStringLiteral("：") +
                              details.join(QStringLiteral("；")));
                m_fillResult->show();
                emit statusMessage(QStringLiteral("回填成功"), false);
              });
}

void IdhPage::loadOutbox() {
  api()->get(QStringLiteral("idh/outbox"),
             [this](const QJsonDocument &doc, bool ok,
                    const QString &error) {
               if (!ok) {
                 m_outboxTag->setTextAndKind(
                     QStringLiteral("读取失败"), StatusTag::Danger);
                 return;
               }
               const QJsonObject root = doc.object();
               m_outboxPending =
                   root.value(QStringLiteral("pending")).toInt();
               m_outboxTag->setTextAndKind(
                   QStringLiteral("%1 条").arg(m_outboxPending),
                   m_outboxPending > 0 ? StatusTag::Warning
                                       : StatusTag::Success);

               const QJsonArray items =
                   root.value(QStringLiteral("items")).toArray();
               m_outboxTable->setRowCountSafe(items.size());
               for (int row = 0; row < items.size(); ++row) {
                 const QJsonObject item = items.at(row).toObject();
                 const QString status =
                     item.value(QStringLiteral("status")).toString();
                 const int attempts =
                     item.value(QStringLiteral("attempts")).toInt();
                 QString statusText;
                 if (status == QStringLiteral("sent"))
                   statusText = QStringLiteral("已回传");
                 else if (status == QStringLiteral("dead"))
                   statusText = QStringLiteral("已失败");
                 else if (attempts > 0)
                   statusText = QStringLiteral("重试中");
                 else
                   statusText = QStringLiteral("待回传");

                 m_outboxTable->setItem(
                     row, 0,
                     cell(item.value(QStringLiteral("sn")).toString()));
                 m_outboxTable->setItem(row, 1, cell(statusText));
                 m_outboxTable->setItem(row, 2,
                                        cell(QString::number(attempts)));
                 m_outboxTable->setItem(
                     row, 3,
                     cell(item.value(QStringLiteral("next_retry_at"))
                              .toString()));
                 m_outboxTable->setItem(
                     row, 4,
                     cell(item.value(QStringLiteral("last_error"))
                              .toString()));
               }
               const bool empty = items.isEmpty();
               m_outboxEmpty->setVisible(empty);
               m_outboxTable->setVisible(!empty);
               updateButtonState();
             });
}

void IdhPage::retryOutbox() {
  m_retry->setEnabled(false);
  api()->post(QStringLiteral("idh/outbox/retry"), QJsonObject(),
              [this](const QJsonDocument &doc, bool ok,
                     const QString &error) {
                if (!ok) {
                  emit statusMessage(
                      QStringLiteral("补传失败：%1")
                          .arg(detailText(doc, error)),
                      true);
                  updateButtonState();
                  return;
                }
                const QJsonObject data =
                    doc.object().value(QStringLiteral("data")).toObject();
                const QString message =
                    data.value(QStringLiteral("message"))
                        .toString(QStringLiteral("补传完成：成功 %1，失败 %2")
                                      .arg(data.value(QStringLiteral("sent"))
                                               .toInt())
                                      .arg(data.value(QStringLiteral("failed"))
                                               .toInt()));
                emit statusMessage(message, false);
                loadOutbox();
              });
}

void IdhPage::updateButtonState() {
  const bool configured = m_baseUrl && !m_baseUrl->text().trimmed().isEmpty();
  const bool hasOrder = !m_order.isEmpty();
  const bool partition = m_partitionEnabled && m_partitionEnabled->isChecked();
  if (m_fetch) m_fetch->setEnabled(configured);
  if (m_preview)
    m_preview->setEnabled(configured && hasOrder && partition);
  if (m_import) m_import->setEnabled(configured && hasOrder);
  if (m_release)
    m_release->setEnabled(configured && hasOrder && partition);
  if (m_fill) m_fill->setEnabled(configured && m_testCodeSet);
  if (m_retry)
    m_retry->setEnabled(configured && m_outboxPending > 0);
}
