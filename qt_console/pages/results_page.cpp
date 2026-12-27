#include "pages/results_page.h"

#include "api_client.h"
#include "ui/theme.h"
#include "ui/widgets.h"

#include <QAbstractItemView>
#include <QBrush>
#include <QColor>
#include <QComboBox>
#include <QDate>
#include <QDateEdit>
#include <QFileDialog>
#include <QGridLayout>
#include <QHBoxLayout>
#include <QHeaderView>
#include <QJsonValue>
#include <QLabel>
#include <QLineEdit>
#include <QPushButton>
#include <QScrollArea>
#include <QSignalBlocker>
#include <QUrl>
#include <QUrlQuery>
#include <QVBoxLayout>

namespace {

struct BadgeSpec {
  QString text;
  StatusTag::Kind kind;
};

BadgeSpec badgeFor(const QString &result) {
  if (result == QStringLiteral("pass") || result == QStringLiteral("completed"))
    return {QStringLiteral("PASS"), StatusTag::Success};
  if (result == QStringLiteral("fail") || result == QStringLiteral("failed"))
    return {QStringLiteral("FAIL"), StatusTag::Danger};
  if (result == QStringLiteral("running"))
    return {QStringLiteral("RUN"), StatusTag::Warning};
  if (result == QStringLiteral("interrupted"))
    return {QStringLiteral("中断"), StatusTag::Warning};
  if (result == QStringLiteral("pending"))
    return {QStringLiteral("WAIT"), StatusTag::Info};
  if (result == QStringLiteral("skip"))
    return {QStringLiteral("SKIP"), StatusTag::Info};
  if (result == QStringLiteral("stopped"))
    return {QStringLiteral("STOP"), StatusTag::Info};
  return {result.isEmpty() ? QStringLiteral("-") : result.toUpper(),
          StatusTag::Info};
}

QString formatDateTime(const QString &iso) {
  if (iso.isEmpty()) return QStringLiteral("-");
  QString text = iso;
  text.replace(QLatin1Char('T'), QLatin1Char(' '));
  if (text.size() > 19) text = text.left(19);
  return text;
}

QString formatDuration(double seconds) {
  if (seconds <= 0) return QStringLiteral("-");
  const int total = static_cast<int>(seconds);
  const int h = total / 3600;
  const int m = (total % 3600) / 60;
  const int s = total % 60;
  if (h > 0)
    return QStringLiteral("%1h %2m %3s").arg(h).arg(m).arg(s);
  if (m > 0) return QStringLiteral("%1m %2s").arg(m).arg(s);
  return QStringLiteral("%1s").arg(s);
}

QWidget *centeredTag(const BadgeSpec &spec, QWidget *parent) {
  auto *host = new QWidget(parent);
  auto *layout = new QHBoxLayout(host);
  layout->setContentsMargins(0, 0, 0, 0);
  layout->setAlignment(Qt::AlignCenter);
  layout->addWidget(new StatusTag(spec.kind, spec.text, host));
  return host;
}

QLabel *statValueLabel(const QString &color, QWidget *parent) {
  auto *label = new QLabel(QStringLiteral("0"), parent);
  label->setAlignment(Qt::AlignCenter);
  label->setStyleSheet(
      QStringLiteral("font-size:28px;font-weight:bold;color:%1;")
          .arg(color));
  return label;
}

QWidget *statCard(const QString &label, QLabel **valueOut, const QString &color,
                  QWidget *parent) {
  auto *card = new Card(QString(), parent);
  auto *value = statValueLabel(color, card);
  *valueOut = value;
  card->addWidget(value);
  auto *caption = new QLabel(label, card);
  caption->setAlignment(Qt::AlignCenter);
  caption->setObjectName(QStringLiteral("muted"));
  card->addWidget(caption);
  return card;
}

QString clusterText(const QJsonObject &batch) {
  return batch.value(QStringLiteral("cluster_id")).toString();
}

}  // namespace

ResultsPage::ResultsPage(ApiClient *api, QWidget *parent)
    : PageWidget(api, parent) {
  // At 1280x720 the statistics + filter + table + pager exceed the viewport;
  // without a scroll area the pager is painted over the last table rows.
  auto *pageLayout = new QVBoxLayout(this);
  pageLayout->setContentsMargins(0, 0, 0, 0);
  pageLayout->setSpacing(0);
  auto *scroll = new QScrollArea(this);
  scroll->setFrameShape(QFrame::NoFrame);
  scroll->setWidgetResizable(true);
  scroll->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
  auto *content = new QWidget(scroll);
  auto *layout = new QVBoxLayout(content);
  layout->setContentsMargins(Theme::ContentPadding, Theme::ContentPadding,
                             Theme::ContentPadding, Theme::ContentPadding);
  layout->setSpacing(16);

  layout->addWidget(new PageHeader(QStringLiteral("测试结果"), this));

  // ---------------- 统计卡 ----------------
  auto *statsRow = new QHBoxLayout();
  statsRow->setSpacing(16);
  statsRow->addWidget(statCard(QStringLiteral("总测试数"), &m_statTotal,
                               QString::fromLatin1(Theme::TextPrimary), this));
  statsRow->addWidget(statCard(QStringLiteral("通过"), &m_statPassed,
                               QString::fromLatin1(Theme::Success), this));
  statsRow->addWidget(statCard(QStringLiteral("失败"), &m_statFailed,
                               QString::fromLatin1(Theme::Danger), this));
  statsRow->addWidget(statCard(QStringLiteral("通过率"), &m_statRate,
                               QString::fromLatin1(Theme::Accent), this));
  layout->addLayout(statsRow);

  // ---------------- 筛选 ----------------
  auto *filterCard = new Card(QStringLiteral("筛选条件"), this);
  auto *grid = new QGridLayout();
  grid->setHorizontalSpacing(10);
  grid->setVerticalSpacing(10);

  auto addField = [&grid](int row, int column, const QString &label,
                          QWidget *widget) {
    grid->addWidget(mutedLabel(label), row, column * 2);
    grid->addWidget(widget, row, column * 2 + 1);
  };

  m_serial = new QLineEdit(filterCard);
  m_serial->setObjectName(QStringLiteral("resultsSerialFilter"));
  m_serial->setPlaceholderText(QStringLiteral("SN"));
  m_serial->setClearButtonEnabled(true);
  addField(0, 0, QStringLiteral("序列号"), m_serial);

  m_testCode = new QLineEdit(filterCard);
  m_testCode->setObjectName(QStringLiteral("resultsTestCodeFilter"));
  m_testCode->setPlaceholderText(QStringLiteral("4–32 位产测码"));
  m_testCode->setClearButtonEnabled(true);
  addField(0, 1, QStringLiteral("产测码"), m_testCode);

  m_woNo = new QLineEdit(filterCard);
  m_woNo->setObjectName(QStringLiteral("resultsWoNoFilter"));
  m_woNo->setPlaceholderText(QStringLiteral("工单号"));
  m_woNo->setClearButtonEnabled(true);
  addField(0, 2, QStringLiteral("工单号"), m_woNo);

  m_deviceSn = new QLineEdit(filterCard);
  m_deviceSn->setObjectName(QStringLiteral("resultsDeviceSnFilter"));
  m_deviceSn->setPlaceholderText(QStringLiteral("DEVICE_SN"));
  m_deviceSn->setClearButtonEnabled(true);
  addField(0, 3, QStringLiteral("Device SN"), m_deviceSn);

  m_testType = new QComboBox(filterCard);
  m_testType->addItem(QStringLiteral("全部"), QString());
  addField(1, 0, QStringLiteral("测试类型"), m_testType);

  m_status = new QComboBox(filterCard);
  m_status->addItem(QStringLiteral("全部"), QString());
  m_status->addItem(QStringLiteral("通过"), QStringLiteral("completed"));
  m_status->addItem(QStringLiteral("失败"), QStringLiteral("failed"));
  m_status->addItem(QStringLiteral("运行中"), QStringLiteral("running"));
  m_status->addItem(QStringLiteral("已中断"), QStringLiteral("interrupted"));
  m_status->addItem(QStringLiteral("已停止"), QStringLiteral("stopped"));
  addField(1, 1, QStringLiteral("状态"), m_status);

  m_batch = new QComboBox(filterCard);
  m_batch->setEditable(true);
  m_batch->setInsertPolicy(QComboBox::NoInsert);
  m_batch->addItem(QString());
  if (m_batch->lineEdit())
    m_batch->lineEdit()->setPlaceholderText(
        QStringLiteral("IDH-工单号 / LOCAL-*"));
  addField(1, 2, QStringLiteral("批次"), m_batch);

  auto *range = new QWidget(filterCard);
  auto *rangeLayout = new QHBoxLayout(range);
  rangeLayout->setContentsMargins(0, 0, 0, 0);
  rangeLayout->setSpacing(6);
  m_startDate = new QDateEdit(range);
  m_startDate->setCalendarPopup(true);
  m_startDate->setDisplayFormat(QStringLiteral("yyyy-MM-dd"));
  m_startDate->setMinimumDate(QDate(2000, 1, 1));
  m_startDate->setSpecialValueText(QStringLiteral("不限"));
  m_startDate->setDate(m_startDate->minimumDate());
  m_endDate = new QDateEdit(range);
  m_endDate->setCalendarPopup(true);
  m_endDate->setDisplayFormat(QStringLiteral("yyyy-MM-dd"));
  m_endDate->setMinimumDate(QDate(2000, 1, 1));
  m_endDate->setSpecialValueText(QStringLiteral("不限"));
  m_endDate->setDate(m_endDate->minimumDate());
  rangeLayout->addWidget(m_startDate);
  rangeLayout->addWidget(mutedLabel(QStringLiteral("至")));
  rangeLayout->addWidget(m_endDate);
  grid->addWidget(mutedLabel(QStringLiteral("日期范围")), 2, 0);
  grid->addWidget(range, 2, 1, 1, 3);

  auto *buttons = new QWidget(filterCard);
  auto *buttonLayout = new QHBoxLayout(buttons);
  buttonLayout->setContentsMargins(0, 0, 0, 0);
  buttonLayout->setSpacing(8);
  m_queryButton = new QPushButton(QStringLiteral("查询"), buttons);
  m_queryButton->setObjectName(QStringLiteral("primary"));
  m_exportButton = new QPushButton(QStringLiteral("导出 CSV"), buttons);
  buttonLayout->addWidget(m_queryButton);
  buttonLayout->addWidget(m_exportButton);
  grid->addWidget(buttons, 2, 5, 1, 3, Qt::AlignRight);

  grid->setColumnStretch(1, 1);
  grid->setColumnStretch(3, 1);
  grid->setColumnStretch(5, 1);
  grid->setColumnStretch(7, 1);
  auto *filterHost = new QWidget(filterCard);
  filterHost->setLayout(grid);
  filterCard->addWidget(filterHost);
  layout->addWidget(filterCard);

  // ---------------- 结果表 ----------------
  auto *tableCard = new Card(QStringLiteral("结果列表"), this);
  auto *headRow = new QHBoxLayout();
  m_selectedHint = new QLabel(QStringLiteral("已勾选 0 台（支持跨页勾选）"),
                              tableCard);
  m_selectedHint->setObjectName(QStringLiteral("muted"));
  auto *clearButton = new QPushButton(QStringLiteral("清空勾选"), tableCard);
  clearButton->setObjectName(QStringLiteral("linkButton"));
  headRow->addWidget(m_selectedHint);
  headRow->addStretch(1);
  headRow->addWidget(clearButton);
  auto *headHost = new QWidget(tableCard);
  headHost->setLayout(headRow);
  tableCard->addWidget(headHost);

  m_table = new DataTable(tableCard);
  m_table->setHeaders({QStringLiteral("选择"),
                       QStringLiteral("测试ID"),
                       QStringLiteral("测试类型"),
                       QStringLiteral("产品型号"),
                       QStringLiteral("序列号"),
                       QStringLiteral("产测码"),
                       QStringLiteral("工单号"),
                       QStringLiteral("Device SN"),
                       QStringLiteral("批次"),
                       QStringLiteral("状态"),
                       QStringLiteral("通过/失败"),
                       QStringLiteral("耗时"),
                       QStringLiteral("创建时间"),
                       QStringLiteral("操作")});
  auto *header = m_table->horizontalHeader();
  header->setSectionResizeMode(QHeaderView::Interactive);
  header->setStretchLastSection(false);
  // Fixed narrow columns, stretch the text columns so the table fits a
  // 1280-wide window as well as 1920/2560.
  const int fixedWidths[14] = {52, 0, 0, 100, 0, 100, 150, 150, 0, 90, 110, 100, 0, 90};
  for (int i = 0; i < 14; ++i) {
    if (fixedWidths[i] > 0)
      m_table->setColumnWidth(i, fixedWidths[i]);
    else
      header->setSectionResizeMode(i, QHeaderView::Stretch);
  }
  m_table->setMinimumHeight(260);
  tableCard->addWidget(m_table);

  m_empty = new EmptyState(QStringLiteral("暂无测试结果"), tableCard);
  m_empty->hide();
  tableCard->addWidget(m_empty);

  auto *pager = new QHBoxLayout();
  m_prevButton = new QPushButton(QStringLiteral("上一页"), tableCard);
  m_nextButton = new QPushButton(QStringLiteral("下一页"), tableCard);
  m_pageInfo = new QLabel(QStringLiteral("共 0 条"), tableCard);
  m_pageInfo->setObjectName(QStringLiteral("muted"));
  pager->addStretch(1);
  pager->addWidget(m_prevButton);
  pager->addWidget(m_pageInfo);
  pager->addWidget(m_nextButton);
  pager->addStretch(1);
  auto *pagerHost = new QWidget(tableCard);
  pagerHost->setLayout(pager);
  tableCard->addWidget(pagerHost);

  layout->addWidget(tableCard, 1);

  scroll->setWidget(content);
  pageLayout->addWidget(scroll);

  connect(m_queryButton, &QPushButton::clicked, this, [this]() {
    m_page = 1;
    fetchStatistics();
    fetchResults();
  });
  connect(m_exportButton, &QPushButton::clicked, this,
          [this]() { exportCsv(); });
  connect(clearButton, &QPushButton::clicked, this,
          [this]() { clearSelection(); });
  connect(m_prevButton, &QPushButton::clicked, this, [this]() {
    if (m_page <= 1 || m_loading) return;
    --m_page;
    fetchResults();
  });
  connect(m_nextButton, &QPushButton::clicked, this, [this]() {
    if (m_page * m_pageSize >= m_total || m_loading) return;
    ++m_page;
    fetchResults();
  });
  connect(m_serial, &QLineEdit::returnPressed, m_queryButton,
          &QPushButton::click);
  connect(m_testCode, &QLineEdit::returnPressed, m_queryButton,
          &QPushButton::click);
  connect(m_woNo, &QLineEdit::returnPressed, m_queryButton,
          &QPushButton::click);
  connect(m_deviceSn, &QLineEdit::returnPressed, m_queryButton,
          &QPushButton::click);
  if (m_batch->lineEdit()) {
    connect(m_batch->lineEdit(), &QLineEdit::returnPressed, m_queryButton,
            &QPushButton::click);
  }
  connect(m_table, &QTableWidget::itemChanged, this,
          [this](QTableWidgetItem *item) {
            if (!item || item->column() != 0) return;
            const QString id = item->data(Qt::UserRole).toString();
            if (id.isEmpty()) return;
            if (item->checkState() == Qt::Checked)
              m_selectedIds.insert(id);
            else
              m_selectedIds.remove(id);
            updateSelectionLabel();
          });

  updatePagination();
}

void ResultsPage::activate() {
  loadMeta();
  refresh();
}

void ResultsPage::deactivate() {}

void ResultsPage::refresh() {
  fetchStatistics();
  fetchResults();
}

void ResultsPage::loadMeta() {
  if (m_metaLoaded) return;

  api()->get(QStringLiteral("test-types"), [this](const QJsonDocument &doc,
                                                 bool ok, const QString &) {
    if (ok && doc.isObject()) {
      m_metaLoaded = true;
      const QJsonArray types =
          doc.object().value(QStringLiteral("types")).toArray();
      const QString current = m_testType->currentData().toString();
      const QSignalBlocker blocker(m_testType);
      m_testType->clear();
      m_testType->addItem(QStringLiteral("全部"), QString());
      for (const QJsonValue &value : types) {
        const QJsonObject type = value.toObject();
        const QString key = type.value(QStringLiteral("type")).toString();
        if (key.isEmpty()) continue;
        QString label = type.value(QStringLiteral("label")).toString();
        if (label.isEmpty()) label = key;
        m_testType->addItem(label, key);
      }
      const int index = m_testType->findData(current);
      m_testType->setCurrentIndex(index >= 0 ? index : 0);
    }
  });

  api()->get(QStringLiteral("result-batches?days=30&limit=30"),
             [this](const QJsonDocument &doc, bool ok, const QString &) {
               if (!ok || !doc.isObject()) return;
               const QJsonArray batches =
                   doc.object().value(QStringLiteral("batches")).toArray();
               const QString current = m_batch->currentText();
               const QSignalBlocker blocker(m_batch);
               m_batch->clear();
               m_batch->addItem(QString());
               for (const QJsonValue &value : batches) {
                 const QString id = clusterText(value.toObject());
                 if (!id.isEmpty()) m_batch->addItem(id);
               }
               if (!current.isEmpty()) {
                 const int index = m_batch->findText(current);
                 m_batch->setCurrentIndex(index >= 0 ? index : 0);
               }
             });
}

QString ResultsPage::dateQuery() const {
  QUrlQuery query;
  if (m_startDate->date() != m_startDate->minimumDate())
    query.addQueryItem(QStringLiteral("start_date"),
                       m_startDate->date().toString(Qt::ISODate));
  if (m_endDate->date() != m_endDate->minimumDate())
    query.addQueryItem(QStringLiteral("end_date"),
                       m_endDate->date().toString(Qt::ISODate));
  return query.query(QUrl::FullyEncoded);
}

QString ResultsPage::buildQuery(bool forExport) const {
  QUrlQuery query;
  const QString serial = m_serial->text().trimmed();
  if (!serial.isEmpty())
    query.addQueryItem(QStringLiteral("serial_number"), serial);
  const QString testCode = m_testCode->text().trimmed().toUpper();
  if (!testCode.isEmpty())
    query.addQueryItem(QStringLiteral("test_code"), testCode);
  const QString woNo = m_woNo->text().trimmed();
  if (!woNo.isEmpty())
    query.addQueryItem(QStringLiteral("wo_no"), woNo);
  const QString deviceSn = m_deviceSn->text().trimmed();
  if (!deviceSn.isEmpty())
    query.addQueryItem(QStringLiteral("device_sn"), deviceSn);
  const QString testType = m_testType->currentData().toString();
  if (!testType.isEmpty())
    query.addQueryItem(QStringLiteral("test_type"), testType);
  const QString status = m_status->currentData().toString();
  if (!status.isEmpty())
    query.addQueryItem(QStringLiteral("status"), status);
  const QString batch = m_batch->currentText().trimmed();
  if (!batch.isEmpty())
    query.addQueryItem(QStringLiteral("batch"), batch);
  if (m_startDate->date() != m_startDate->minimumDate())
    query.addQueryItem(QStringLiteral("start_date"),
                       m_startDate->date().toString(Qt::ISODate));
  if (m_endDate->date() != m_endDate->minimumDate())
    query.addQueryItem(QStringLiteral("end_date"),
                       m_endDate->date().toString(Qt::ISODate));
  if (!forExport) {
    query.addQueryItem(QStringLiteral("page"), QString::number(m_page));
    query.addQueryItem(QStringLiteral("page_size"),
                       QString::number(m_pageSize));
  }
  return query.query(QUrl::FullyEncoded);
}

void ResultsPage::fetchStatistics() {
  const QString dates = dateQuery();
  const QString path = dates.isEmpty()
                           ? QStringLiteral("results/statistics")
                           : QStringLiteral("results/statistics?") + dates;
  api()->get(path, [this](const QJsonDocument &doc, bool ok,
                          const QString &) {
    if (ok && doc.isObject()) applyStatistics(doc.object());
  });
}

void ResultsPage::applyStatistics(const QJsonObject &stats) {
  m_statTotal->setText(
      QString::number(stats.value(QStringLiteral("total")).toInt()));
  m_statPassed->setText(
      QString::number(stats.value(QStringLiteral("completed")).toInt()));
  m_statFailed->setText(
      QString::number(stats.value(QStringLiteral("failed")).toInt()));
  const double rate = stats.value(QStringLiteral("pass_rate")).toDouble();
  m_statRate->setText(QStringLiteral("%1%").arg(QString::number(rate, 'g', 6)));
}

void ResultsPage::fetchResults() {
  if (m_loading) return;
  m_loading = true;
  m_queryButton->setEnabled(false);
  m_exportButton->setEnabled(false);
  m_empty->setText(QStringLiteral("正在加载…"));
  m_empty->show();

  const QString path = QStringLiteral("results?") + buildQuery(false);
  api()->get(path, [this](const QJsonDocument &doc, bool ok,
                          const QString &error) {
    m_loading = false;
    m_queryButton->setEnabled(true);
    m_exportButton->setEnabled(true);
    if (!ok || !doc.isObject()) {
      m_total = 0;
      populateTable(QJsonArray());
      m_empty->setText(QStringLiteral("加载失败：%1").arg(error));
      m_empty->show();
      updatePagination();
      emit statusMessage(QStringLiteral("测试结果加载失败：%1").arg(error),
                         true);
      return;
    }
    const QJsonObject root = doc.object();
    m_total = root.value(QStringLiteral("total")).toInt();
    const QJsonArray items =
        root.value(QStringLiteral("items")).toArray();
    populateTable(items);
    if (items.isEmpty()) {
      m_empty->setText(m_total > 0 ? QStringLiteral("当前页没有数据")
                                   : QStringLiteral("暂无测试结果"));
      m_empty->show();
    } else {
      m_empty->hide();
    }
    updatePagination();
  });
}

void ResultsPage::populateTable(const QJsonArray &items) {
  const QSignalBlocker blocker(m_table);
  m_table->setRowCountSafe(items.size());
  for (int row = 0; row < items.size(); ++row) {
    const QJsonObject item = items.at(row).toObject();
    const QString testId =
        item.value(QStringLiteral("test_id")).toString();

    auto *select = new QTableWidgetItem();
    select->setFlags(Qt::ItemIsEnabled | Qt::ItemIsUserCheckable);
    select->setData(Qt::UserRole, testId);
    select->setCheckState(m_selectedIds.contains(testId) ? Qt::Checked
                                                         : Qt::Unchecked);
    m_table->setItem(row, 0, select);

    m_table->setItem(row, 1, new QTableWidgetItem(testId));
    m_table->setItem(
        row, 2,
        new QTableWidgetItem(
            item.value(QStringLiteral("test_type")).toString()));
    m_table->setItem(
        row, 3,
        new QTableWidgetItem(
            item.value(QStringLiteral("product_model")).toString()));
    m_table->setItem(
        row, 4,
        new QTableWidgetItem(
            item.value(QStringLiteral("serial_number")).toString()));
    // G4 返工追溯列：产测码 / 工单号 / Device SN（与 web TestResultsView 一致）
    const QString testCode =
        item.value(QStringLiteral("test_code")).toString();
    const QString woNo = item.value(QStringLiteral("wo_no")).toString();
    const QString deviceSn =
        item.value(QStringLiteral("device_sn")).toString();
    m_table->setItem(
        row, 5,
        new QTableWidgetItem(testCode.isEmpty() ? QStringLiteral("-")
                                                : testCode));
    m_table->setItem(
        row, 6,
        new QTableWidgetItem(woNo.isEmpty() ? QStringLiteral("-") : woNo));
    m_table->setItem(
        row, 7,
        new QTableWidgetItem(deviceSn.isEmpty() ? QStringLiteral("-")
                                                : deviceSn));

    const QString batch = item.value(QStringLiteral("batch")).toString();
    auto *batchItem = new QTableWidgetItem(
        batch.isEmpty() ? QStringLiteral("-") : batch);
    if (batch.startsWith(QStringLiteral("IDH-")))
      batchItem->setForeground(QBrush(QColor(QString::fromLatin1(
          Theme::Warning))));
    m_table->setItem(row, 8, batchItem);

    const BadgeSpec badge = badgeFor(
        item.value(QStringLiteral("status")).toString());
    m_table->setCellWidget(row, 9, centeredTag(badge, m_table));

    const int passed = item.value(QStringLiteral("passed")).toInt();
    const int failed = item.value(QStringLiteral("failed")).toInt();
    auto *countsHost = new QWidget(m_table);
    auto *countsLayout = new QHBoxLayout(countsHost);
    countsLayout->setContentsMargins(0, 0, 0, 0);
    countsLayout->setAlignment(Qt::AlignCenter);
    auto *counts = new QLabel(
        QStringLiteral("<span style='color:%1'>%2</span> / "
                       "<span style='color:%3'>%4</span>")
            .arg(QString::fromLatin1(Theme::Success))
            .arg(passed)
            .arg(QString::fromLatin1(Theme::Danger))
            .arg(failed),
        countsHost);
    countsLayout->addWidget(counts);
    m_table->setCellWidget(row, 10, countsHost);

    m_table->setItem(
        row, 11,
        new QTableWidgetItem(formatDuration(
            item.value(QStringLiteral("duration_seconds")).toDouble())));
    m_table->setItem(
        row, 12,
        new QTableWidgetItem(formatDateTime(
            item.value(QStringLiteral("created_at")).toString())));

    auto *actionHost = new QWidget(m_table);
    auto *actionLayout = new QHBoxLayout(actionHost);
    actionLayout->setContentsMargins(0, 0, 0, 0);
    actionLayout->setAlignment(Qt::AlignCenter);
    auto *detail = new QPushButton(QStringLiteral("详情"), actionHost);
    detail->setObjectName(QStringLiteral("linkButton"));
    actionLayout->addWidget(detail);
    connect(detail, &QPushButton::clicked, this, [this, testId]() {
      QJsonObject params;
      params.insert(QStringLiteral("id"), testId);
      emit navigate(Route::ResultDetail, params);
    });
    m_table->setCellWidget(row, 13, actionHost);
  }
}

void ResultsPage::updatePagination() {
  const int pages = m_total > 0 ? (m_total + m_pageSize - 1) / m_pageSize : 1;
  if (m_page > pages) m_page = pages;
  m_pageInfo->setText(QStringLiteral("共 %1 条 · 第 %2/%3 页")
                          .arg(m_total)
                          .arg(m_page)
                          .arg(pages));
  m_prevButton->setEnabled(m_page > 1 && !m_loading);
  m_nextButton->setEnabled(m_page < pages && !m_loading);
}

void ResultsPage::updateSelectionLabel() {
  m_selectedHint->setText(
      QStringLiteral("已勾选 %1 台（支持跨页勾选）")
          .arg(m_selectedIds.size()));
}

void ResultsPage::clearSelection() {
  m_selectedIds.clear();
  const QSignalBlocker blocker(m_table);
  for (int row = 0; row < m_table->rowCount(); ++row) {
    if (auto *item = m_table->item(row, 0))
      item->setCheckState(Qt::Unchecked);
  }
  updateSelectionLabel();
}

void ResultsPage::exportCsv() {
  const QString path = QFileDialog::getSaveFileName(
      this, QStringLiteral("导出测试结果"),
      QStringLiteral("test_results.csv"),
      QStringLiteral("CSV 文件 (*.csv)"));
  if (path.isEmpty()) return;

  m_exportButton->setEnabled(false);
  emit statusMessage(QStringLiteral("正在导出 CSV…"), false);
  const QString query = buildQuery(true);
  const QString apiPath = query.isEmpty()
                              ? QStringLiteral("results/export/csv")
                              : QStringLiteral("results/export/csv?") + query;
  api()->download(apiPath, path, [this, path](bool ok, const QString &error) {
    m_exportButton->setEnabled(true);
    if (ok)
      emit statusMessage(QStringLiteral("CSV 已导出：%1").arg(path), false);
    else
      emit statusMessage(QStringLiteral("导出失败：%1").arg(error), true);
  });
}
