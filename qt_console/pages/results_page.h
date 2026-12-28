#pragma once

#include "pages/page_widget.h"

#include <QJsonArray>
#include <QJsonObject>
#include <QSet>
#include <QString>

class QComboBox;
class QDateEdit;
class QLabel;
class QLineEdit;
class QPushButton;
class DataTable;
class EmptyState;

// 测试结果列表，对齐 frontend/src/views/TestResultsView.vue。
class ResultsPage : public PageWidget {
  Q_OBJECT

 public:
  explicit ResultsPage(ApiClient *api, QWidget *parent = nullptr);
  void activate() override;
  void deactivate() override;

 private:
  void refresh();
  void loadMeta();
  void fetchStatistics();
  void fetchResults();
  void populateTable(const QJsonArray &items);
  void applyStatistics(const QJsonObject &stats);
  void updatePagination();
  void updateSelectionLabel();
  void clearSelection();
  void exportCsv();

  // 组装 results 查询串（不含前导 '?'）。forExport 时不带分页参数。
  QString buildQuery(bool forExport) const;
  QString dateQuery() const;

  QLineEdit *m_serial = nullptr;
  QLineEdit *m_testCode = nullptr;
  QLineEdit *m_woNo = nullptr;
  QLineEdit *m_deviceSn = nullptr;
  QComboBox *m_testType = nullptr;
  QComboBox *m_status = nullptr;
  QComboBox *m_batch = nullptr;
  QDateEdit *m_startDate = nullptr;
  QDateEdit *m_endDate = nullptr;
  QPushButton *m_queryButton = nullptr;
  QPushButton *m_exportButton = nullptr;

  QLabel *m_statTotal = nullptr;
  QLabel *m_statPassed = nullptr;
  QLabel *m_statFailed = nullptr;
  QLabel *m_statRate = nullptr;

  DataTable *m_table = nullptr;
  EmptyState *m_empty = nullptr;
  QLabel *m_pageInfo = nullptr;
  QPushButton *m_prevButton = nullptr;
  QPushButton *m_nextButton = nullptr;
  QLabel *m_selectedHint = nullptr;

  QSet<QString> m_selectedIds;
  int m_page = 1;
  int m_pageSize = 20;
  int m_total = 0;
  bool m_metaLoaded = false;
  bool m_loading = false;
};
