#include "pages/oem_page.h"

#include "api_client.h"
#include "ui/dialogs.h"
#include "ui/product_line.h"
#include "ui/widgets.h"

#include <QComboBox>
#include <QDate>
#include <QDateEdit>
#include <QElapsedTimer>
#include <QDir>
#include <QFileDialog>
#include <QHBoxLayout>
#include <QHeaderView>
#include <QJsonArray>
#include <QJsonObject>
#include <QLabel>
#include <QLineEdit>
#include <QPushButton>
#include <QSignalBlocker>
#include <QTabWidget>
#include <QTableWidgetItem>
#include <QUrl>
#include <QVBoxLayout>

namespace {

QString enc(const QString &value) {
  return QString::fromUtf8(QUrl::toPercentEncoding(value));
}

// FastAPI 错误体：{"detail": "..."} 或校验错误数组。ApiClient 在失败时也会
// 把响应体解析到 doc 里，所以优先用 detail，而不是 "HTTP 400: ..." 原文。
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
    const QJsonDocument embedded = QJsonDocument::fromJson(
        message.mid(brace).toUtf8());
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

QDateEdit *makeDateEdit(QWidget *parent) {
  auto *edit = new QDateEdit(parent);
  edit->setCalendarPopup(true);
  edit->setDisplayFormat(QStringLiteral("yyyy-MM-dd"));
  edit->setMinimumDate(QDate(2000, 1, 1));
  edit->setSpecialValueText(QStringLiteral("不限"));
  edit->setDate(edit->minimumDate());
  return edit;
}

QString dateValue(const QDateEdit *edit) {
  return edit->date() == edit->minimumDate()
             ? QString()
             : edit->date().toString(QStringLiteral("yyyy-MM-dd"));
}

QString statusCounts(const QJsonObject &counts) {
  QStringList parts;
  const QStringList order = {QStringLiteral("unused"),
                             QStringLiteral("reserved"),
                             QStringLiteral("burning"),
                             QStringLiteral("used"),
                             QStringLiteral("failed")};
  for (const QString &key : order) {
    const int value = counts.value(key).toInt();
    if (value > 0 || key == QStringLiteral("unused")) {
      if (!parts.isEmpty()) parts << QStringLiteral("·");
      parts << QStringLiteral("%1 %2").arg(key).arg(value);
    }
  }
  return parts.join(QLatin1Char(' '));
}

}  // namespace

OemPage::OemPage(ApiClient *api, QWidget *parent) : PageWidget(api, parent) {
  auto *layout = new QVBoxLayout(this);
  layout->setContentsMargins(20, 20, 20, 20);
  layout->setSpacing(12);

  auto *header = new PageHeader(QStringLiteral("OEM 数据"), this);
  m_lineLabel = new QLabel(this);
  m_lineLabel->setObjectName(QStringLiteral("muted"));
  header->addAction(m_lineLabel);
  layout->addWidget(header);

  m_tabs = new QTabWidget(this);
  m_tabs->addTab(buildPoolTab(QStringLiteral("sn"), &m_sn),
                 QStringLiteral("SN 号池"));
  m_tabs->addTab(buildPoolTab(QStringLiteral("mac"), &m_mac),
                 QStringLiteral("MAC 号池"));
  m_tabs->addTab(buildBindingsTab(), QStringLiteral("绑定关系"));
  layout->addWidget(m_tabs, 1);

  m_line = oemLineKey(loadProductLine());
  updateLineLabel();

  connect(m_tabs, &QTabWidget::currentChanged, this,
          [this](int index) { loadTab(index); });
}

QWidget *OemPage::buildPoolTab(const QString &kind, PoolUi *ui) {
  const bool isSn = kind == QStringLiteral("sn");
  auto *page = new QWidget(this);
  auto *layout = new QVBoxLayout(page);
  layout->setContentsMargins(12, 12, 12, 12);
  layout->setSpacing(8);

  auto *actions = new QHBoxLayout();
  ui->counts = new QLabel(page);
  ui->counts->setObjectName(QStringLiteral("muted"));
  actions->addWidget(ui->counts);
  actions->addStretch(1);
  actions->addWidget(mutedLabel(QStringLiteral("批次（导入）"), page));
  ui->importBatch = new QLineEdit(page);
  ui->importBatch->setPlaceholderText(QStringLiteral("可选"));
  ui->importBatch->setFixedWidth(130);
  actions->addWidget(ui->importBatch);
  auto *upload =
      new QPushButton(isSn ? QStringLiteral("上传 SN CSV")
                           : QStringLiteral("上传 MAC CSV"),
                      page);
  upload->setObjectName(QStringLiteral("primary"));
  actions->addWidget(upload);
  auto *fromDir = new QPushButton(QStringLiteral("固定名导入"), page);
  actions->addWidget(fromDir);
  ui->refresh = new QPushButton(QStringLiteral("刷新"), page);
  actions->addWidget(ui->refresh);
  layout->addLayout(actions);

  auto *filters = new QHBoxLayout();
  ui->search = new QLineEdit(page);
  ui->search->setPlaceholderText(isSn ? QStringLiteral("搜索 SN")
                                      : QStringLiteral("搜索 MAC"));
  ui->search->setClearButtonEnabled(true);
  ui->search->setFixedWidth(190);
  filters->addWidget(ui->search);

  ui->status = new QComboBox(page);
  ui->status->addItem(QStringLiteral("全部状态"), QString());
  ui->status->addItem(QStringLiteral("未使用"), QStringLiteral("unused"));
  ui->status->addItem(QStringLiteral("占用中"), QStringLiteral("reserved"));
  ui->status->addItem(QStringLiteral("烧录中"), QStringLiteral("burning"));
  ui->status->addItem(QStringLiteral("已使用"), QStringLiteral("used"));
  ui->status->addItem(QStringLiteral("烧录失败"), QStringLiteral("failed"));
  ui->status->setFixedWidth(120);
  filters->addWidget(ui->status);

  ui->batch = new QComboBox(page);
  ui->batch->addItem(QStringLiteral("全部批次"), QString());
  ui->batch->setMinimumWidth(200);
  filters->addWidget(ui->batch);

  ui->hint = new QLabel(page);
  ui->hint->setObjectName(QStringLiteral("muted"));
  filters->addWidget(ui->hint, 1);
  layout->addLayout(filters);

  ui->table = new DataTable(page);
  ui->table->setHeaders(
      {QStringLiteral("ID"), isSn ? QStringLiteral("SN0")
                                  : QStringLiteral("MAC0"),
       isSn ? QStringLiteral("SN1") : QStringLiteral("MAC1"),
       QStringLiteral("状态"), QStringLiteral("批次"),
       QStringLiteral("使用时间"), QStringLiteral("使用产品型号")});
  {
    // ResizeToContents scans every row for every column; with 100+ pool rows
    // on SE9 the first repaint after a fill took 6.3 s.  Use fixed widths for
    // the narrow columns and let the two SN/MAC columns stretch instead.
    auto *header = ui->table->horizontalHeader();
    header->setSectionResizeMode(QHeaderView::Interactive);
    ui->table->setColumnWidth(0, 60);
    ui->table->setColumnWidth(3, 90);
    ui->table->setColumnWidth(4, 170);
    ui->table->setColumnWidth(5, 170);
    header->setSectionResizeMode(1, QHeaderView::Stretch);
    header->setSectionResizeMode(2, QHeaderView::Stretch);
  }
  layout->addWidget(ui->table, 1);
  ui->page = page;

  connect(upload, &QPushButton::clicked, this,
          [this, kind]() { importCsv(kind); });
  connect(fromDir, &QPushButton::clicked, this,
          [this, kind]() { importFromDir(kind); });
  connect(ui->refresh, &QPushButton::clicked, this,
          [this, kind]() { loadPool(kind); });
  connect(ui->status, QOverload<int>::of(&QComboBox::currentIndexChanged),
          this, [this, kind](int) { loadPool(kind); });
  connect(ui->batch, QOverload<int>::of(&QComboBox::currentIndexChanged), this,
          [this, kind](int) { loadPool(kind); });
  connect(ui->search, &QLineEdit::returnPressed, this,
          [this, kind]() { loadPool(kind); });
  return page;
}

QWidget *OemPage::buildBindingsTab() {
  auto *page = new QWidget(this);
  auto *layout = new QVBoxLayout(page);
  layout->setContentsMargins(12, 12, 12, 12);
  layout->setSpacing(8);

  auto *filters = new QHBoxLayout();
  m_bindSearch = new QLineEdit(page);
  m_bindSearch->setPlaceholderText(QStringLiteral("搜索 SN / MAC"));
  m_bindSearch->setClearButtonEnabled(true);
  m_bindSearch->setFixedWidth(190);
  filters->addWidget(m_bindSearch);

  m_bindStart = makeDateEdit(page);
  m_bindEnd = makeDateEdit(page);
  filters->addWidget(m_bindStart);
  filters->addWidget(mutedLabel(QStringLiteral("至"), page));
  filters->addWidget(m_bindEnd);
  auto *clearDates = new QPushButton(QStringLiteral("清除日期"), page);
  clearDates->setObjectName(QStringLiteral("linkButton"));
  filters->addWidget(clearDates);

  auto *query = new QPushButton(QStringLiteral("查询"), page);
  filters->addWidget(query);
  auto *exportButton = new QPushButton(QStringLiteral("导出 CSV"), page);
  exportButton->setObjectName(QStringLiteral("success"));
  filters->addWidget(exportButton);

  m_bindHint = new QLabel(page);
  m_bindHint->setObjectName(QStringLiteral("muted"));
  filters->addWidget(m_bindHint, 1);
  layout->addLayout(filters);

  m_bindTable = new DataTable(page);
  m_bindTable->setHeaders(
      {QStringLiteral("ID"), QStringLiteral("SN0"), QStringLiteral("SN1"),
       QStringLiteral("MAC0"), QStringLiteral("MAC1"),
       QStringLiteral("PRODUCT_TYPE"), QStringLiteral("MODULE_TYPE"),
       QStringLiteral("DTS_TYPE"), QStringLiteral("设备IP"),
       QStringLiteral("操作员")});
  {
    auto *header = m_bindTable->horizontalHeader();
    header->setSectionResizeMode(QHeaderView::Interactive);
    m_bindTable->setColumnWidth(0, 60);
    m_bindTable->setColumnWidth(5, 110);
    m_bindTable->setColumnWidth(6, 140);
    m_bindTable->setColumnWidth(7, 120);
    m_bindTable->setColumnWidth(8, 110);
    m_bindTable->setColumnWidth(9, 90);
    for (int column = 1; column < 5; ++column)
      header->setSectionResizeMode(column, QHeaderView::Stretch);
  }
  layout->addWidget(m_bindTable, 1);

  connect(query, &QPushButton::clicked, this, &OemPage::loadBindings);
  connect(m_bindSearch, &QLineEdit::returnPressed, this,
          &OemPage::loadBindings);
  connect(clearDates, &QPushButton::clicked, this,
          [this]() {
            m_bindStart->setDate(m_bindStart->minimumDate());
            m_bindEnd->setDate(m_bindEnd->minimumDate());
          });
  connect(exportButton, &QPushButton::clicked, this, [this]() {
    const QString path = QFileDialog::getSaveFileName(
        this, QStringLiteral("导出绑定 CSV"),
        QDir::homePath() + QStringLiteral("/oem_bindings.csv"),
        QStringLiteral("CSV (*.csv)"));
    if (path.isEmpty()) return;
    emit statusMessage(QStringLiteral("正在导出绑定 CSV…"), false);
    api()->download(QStringLiteral("oem/bindings/export.csv?line=") +
                        enc(m_line),
                    path, [this](bool ok, const QString &errorOrPath) {
                      if (ok)
                        emit statusMessage(
                            QStringLiteral("已导出到 %1").arg(errorOrPath),
                            false);
                      else
                        emit statusMessage(
                            QStringLiteral("导出失败：%1").arg(errorOrPath),
                            true);
                    });
  });
  return page;
}

void OemPage::activate() {
  m_line = oemLineKey(loadProductLine());
  updateLineLabel();
  for (bool &dirty : m_dirty) dirty = true;
  loadTab(m_tabs->currentIndex());
}

void OemPage::deactivate() {}

void OemPage::onProductLineChanged(ProductLine line) {
  setLine(oemLineKey(line), true);
}

void OemPage::setLine(const QString &line, bool reload) {
  if (line == m_line && !reload) return;
  m_line = line;
  updateLineLabel();
  // 批次属于具体产品线，切产品线必须清掉，否则新线查不到数据。
  for (PoolUi *ui : {&m_sn, &m_mac}) {
    if (!ui->batch) continue;
    ui->batch->blockSignals(true);
    ui->batch->clear();
    ui->batch->addItem(QStringLiteral("全部批次"), QString());
    ui->batch->blockSignals(false);
  }
  if (reload) {
    if (m_sn.table) m_sn.table->setRowCountSafe(0);
    if (m_mac.table) m_mac.table->setRowCountSafe(0);
    if (m_bindTable) m_bindTable->setRowCountSafe(0);
    for (bool &dirty : m_dirty) dirty = true;
    loadTab(m_tabs->currentIndex());
  }
}

void OemPage::updateLineLabel() {
  if (m_lineLabel)
    m_lineLabel->setText(QStringLiteral("当前产品线：%1").arg(m_line));
}

void OemPage::loadTab(int index, bool force) {
  if (index < 0 || index > 2) return;
  if (!force && !m_dirty[index]) return;
  m_dirty[index] = false;
  if (index == 0)
    loadPool(QStringLiteral("sn"));
  else if (index == 1)
    loadPool(QStringLiteral("mac"));
  else
    loadBindings();
}

void OemPage::loadPool(const QString &kind) {
  PoolUi *ui = kind == QStringLiteral("sn") ? &m_sn : &m_mac;
  if (!ui->table) return;
  ui->hint->setText(QStringLiteral("加载中…"));
  const QString line = m_line;
  const QString path =
      QStringLiteral("oem/pool/%1?line=%2&status=%3&batch=%4&q=%5&page=1"
                     "&page_size=200")
          .arg(kind, enc(m_line),
               enc(ui->status->currentData().toString()),
               enc(ui->batch->currentData().toString()),
               enc(ui->search->text().trimmed()));
  api()->get(path, [this, kind, line](const QJsonDocument &doc, bool ok,
                                      const QString &error) {
    // 快速切换产品线时丢弃旧产品线的迟到响应。
    if (line != m_line) return;
    PoolUi *pool =
        kind == QStringLiteral("sn") ? &m_sn : &m_mac;
    if (!ok) {
      pool->hint->setText(QStringLiteral("加载失败：%1")
                              .arg(detailText(doc, error)));
      pool->table->setRowCountSafe(0);
      return;
    }
    const QJsonObject root = doc.object();
    const QJsonArray items = root.value(QStringLiteral("items")).toArray();
    pool->counts->setText(
        statusCounts(root.value(QStringLiteral("counts")).toObject()));
    if (items.isEmpty()) {
      pool->hint->setText(QStringLiteral("暂无数据"));
    } else {
      pool->hint->setText(
          QStringLiteral("共 %1 条")
              .arg(root.value(QStringLiteral("total")).toInt(items.size())));
    }

    // 批次下拉：不受 batch 过滤影响，保留当前选择。
    const QString selected = pool->batch->currentData().toString();
    pool->batch->blockSignals(true);
    pool->batch->clear();
    pool->batch->addItem(QStringLiteral("全部批次"), QString());
    for (const QJsonValue &value :
         root.value(QStringLiteral("batches")).toArray()) {
      const QJsonObject batch = value.toObject();
      const QString name = batch.value(QStringLiteral("batch")).toString();
      if (name.isEmpty()) continue;
      pool->batch->addItem(
          QStringLiteral("%1（未使用 %2）")
              .arg(name)
              .arg(batch.value(QStringLiteral("unused")).toInt()),
          name);
    }
    const int index = pool->batch->findData(selected);
    if (index >= 0) pool->batch->setCurrentIndex(index);
    pool->batch->blockSignals(false);

    QElapsedTimer fillTimer;
    fillTimer.start();
    pool->table->setUpdatesEnabled(false);
    QSignalBlocker blocker(pool->table);
    pool->table->setRowCountSafe(items.size());
    for (int row = 0; row < items.size(); ++row) {
      const QJsonObject item = items.at(row).toObject();
      const QString key =
          kind == QStringLiteral("sn") ? QStringLiteral("sn")
                                       : QStringLiteral("mac");
      pool->table->setItem(
          row, 0,
          cell(QString::number(item.value(QStringLiteral("id")).toInt())));
      pool->table->setItem(
          row, 1, cell(item.value(key + QStringLiteral("0")).toString()));
      pool->table->setItem(
          row, 2, cell(item.value(key + QStringLiteral("1")).toString()));
      pool->table->setItem(
          row, 3,
          cell(item.value(QStringLiteral("status")).toString()));
      pool->table->setItem(
          row, 4, cell(item.value(QStringLiteral("batch")).toString()));
      pool->table->setItem(
          row, 5,
          cell(item.value(QStringLiteral("used_at")).toString()));
      // 「使用产品型号」：优先绑定表的 product（归属型号），回退产品线
      const QString usedModel =
          item.value(QStringLiteral("used_product")).toString().isEmpty()
              ? item.value(QStringLiteral("used_line")).toString()
              : item.value(QStringLiteral("used_product")).toString();
      pool->table->setItem(row, 6, cell(usedModel));
    }
    const qint64 fillMs = fillTimer.elapsed();
    QElapsedTimer repaintTimer;
    repaintTimer.start();
    pool->table->setUpdatesEnabled(true);
    blocker.unblock();
    qInfo() << "OemPage: filled pool" << kind << items.size() << "rows fill"
            << fillMs << "ms repaint" << repaintTimer.elapsed() << "ms";
  });
}

void OemPage::loadBindings() {
  if (!m_bindTable) return;
  m_bindHint->setText(QStringLiteral("加载中…"));
  const QString line = m_line;
  const QString path =
      QStringLiteral("oem/bindings?q=%1&start=%2&end=%3&line=%4&page=1"
                     "&page_size=200")
          .arg(enc(m_bindSearch->text().trimmed()), enc(dateValue(m_bindStart)),
               enc(dateValue(m_bindEnd)), enc(m_line));
  api()->get(path, [this, line](const QJsonDocument &doc, bool ok,
                                const QString &error) {
    if (line != m_line) return;
    if (!ok) {
      m_bindHint->setText(
          QStringLiteral("加载失败：%1").arg(detailText(doc, error)));
      m_bindTable->setRowCountSafe(0);
      return;
    }
    const QJsonObject root = doc.object();
    const QJsonArray items = root.value(QStringLiteral("items")).toArray();
    m_bindHint->setText(
        items.isEmpty()
            ? QStringLiteral("暂无数据")
            : QStringLiteral("共 %1 条")
                  .arg(root.value(QStringLiteral("total")).toInt(items.size())));
    QElapsedTimer fillTimer;
    fillTimer.start();
    m_bindTable->setUpdatesEnabled(false);
    QSignalBlocker blocker(m_bindTable);
    m_bindTable->setRowCountSafe(items.size());
    for (int row = 0; row < items.size(); ++row) {
      const QJsonObject item = items.at(row).toObject();
      const QStringList fields = {
          QString::number(item.value(QStringLiteral("id")).toInt()),
          item.value(QStringLiteral("sn0")).toString(),
          item.value(QStringLiteral("sn1")).toString(),
          item.value(QStringLiteral("mac0")).toString(),
          item.value(QStringLiteral("mac1")).toString(),
          item.value(QStringLiteral("product_type")).toString(),
          item.value(QStringLiteral("module_type")).toString(),
          item.value(QStringLiteral("dts_type")).toString(),
          item.value(QStringLiteral("device_ip")).toString(),
          item.value(QStringLiteral("operator")).toString()};
      for (int column = 0; column < fields.size(); ++column)
        m_bindTable->setItem(row, column, cell(fields.at(column)));
    }
    const qint64 fillMs = fillTimer.elapsed();
    QElapsedTimer repaintTimer;
    repaintTimer.start();
    m_bindTable->setUpdatesEnabled(true);
    blocker.unblock();
    qInfo() << "OemPage: filled bindings" << items.size() << "rows fill"
            << fillMs << "ms repaint" << repaintTimer.elapsed() << "ms";
  });
}

void OemPage::importCsv(const QString &kind) {
  UploadDialog dialog(kind == QStringLiteral("sn")
                          ? QStringLiteral("上传 SN CSV")
                          : QStringLiteral("上传 MAC CSV"),
                      {QStringLiteral("csv")}, this);
  if (dialog.exec() != QDialog::Accepted) return;
  const QString file = dialog.filePath();
  if (file.isEmpty()) return;

  PoolUi *ui = kind == QStringLiteral("sn") ? &m_sn : &m_mac;
  QMap<QString, QString> fields;
  fields.insert(QStringLiteral("batch"), ui->importBatch->text().trimmed());
  fields.insert(QStringLiteral("line"), m_line);
  emit statusMessage(QStringLiteral("正在导入…"), false);
  api()->postMultipart(
      QStringLiteral("oem/import/") + kind, fields, QStringLiteral("file"),
      file,
      [this, kind](const QJsonDocument &doc, bool ok, const QString &error) {
        handleImportResult(kind, QStringLiteral("导入"), doc, ok, error);
      });
}

void OemPage::importFromDir(const QString &kind) {
  emit statusMessage(QStringLiteral("正在从固定文件导入…"), false);
  const QJsonObject body{{QStringLiteral("kind"), kind},
                         {QStringLiteral("line"), m_line}};
  api()->post(
      QStringLiteral("oem/import-from-dir"), body,
      [this, kind](const QJsonDocument &doc, bool ok, const QString &error) {
        handleImportResult(kind, QStringLiteral("从目录导入"), doc, ok, error);
      });
}

void OemPage::handleImportResult(const QString &kind, const QString &prefix,
                                 const QJsonDocument &doc, bool ok,
                                 const QString &error) {
  if (!ok) {
    emit statusMessage(
        QStringLiteral("%1失败：%2").arg(prefix, detailText(doc, error)),
        true);
    return;
  }
  const QJsonObject result = doc.object();
  const int inserted = result.value(QStringLiteral("inserted")).toInt();
  const int skipped = result.value(QStringLiteral("skipped")).toInt();
  QString message =
      QStringLiteral("%1 %2 条").arg(prefix).arg(inserted);
  if (skipped > 0)
    message += QStringLiteral("，跳过 %1 行").arg(skipped);
  emit statusMessage(message, false);
  loadPool(kind);
}
