#pragma once

#include "pages/page_widget.h"

class QComboBox;
class QLabel;
class QPlainTextEdit;
class QPushButton;
class QTabWidget;
class QTextBrowser;
class Card;
class DataTable;
class EmptyState;
class StatusTag;

// 测试详情，对齐 frontend/src/views/ResultDetailView.vue。
class ResultDetailPage : public PageWidget {
  Q_OBJECT

 public:
  explicit ResultDetailPage(ApiClient *api, QWidget *parent = nullptr);
  void activate() override;
  void deactivate() override;
  void setParams(const QJsonObject &params) override;

 private:
  void refresh();
  void loadDetail();
  void loadLogs();
  void loadSyslog();
  void applyDetail(const QJsonObject &detail);
  void showError(const QString &text);
  void setAiBusy(bool busy);
  void runAnalysis(const QString &path, const QString &busyText);
  void runSummary();

  QString m_id;

  Card *m_overviewCard = nullptr;
  Card *m_stepsCard = nullptr;
  Card *m_logCard = nullptr;
  EmptyState *m_empty = nullptr;

  QLabel *m_testIdValue = nullptr;
  QLabel *m_testTypeValue = nullptr;
  QLabel *m_testCodeValue = nullptr;
  QLabel *m_woNoValue = nullptr;
  QLabel *m_productValue = nullptr;
  QLabel *m_serialValue = nullptr;
  QLabel *m_deviceSnValue = nullptr;
  QLabel *m_refSnValue = nullptr;
  QLabel *m_claimKeyValue = nullptr;
  QLabel *m_boardSnValue = nullptr;
  QLabel *m_deviceIpValue = nullptr;
  QLabel *m_stopReasonValue = nullptr;
  QLabel *m_skipAlert = nullptr;
  StatusTag *m_statusTag = nullptr;
  QLabel *m_countsValue = nullptr;
  QLabel *m_durationValue = nullptr;
  QLabel *m_createdValue = nullptr;
  QLabel *m_finishedValue = nullptr;

  DataTable *m_stepsTable = nullptr;
  QTabWidget *m_tabs = nullptr;
  QPlainTextEdit *m_agingLog = nullptr;
  QPlainTextEdit *m_syslog = nullptr;
  QTextBrowser *m_aiBrowser = nullptr;
  QComboBox *m_aiKind = nullptr;
  QLabel *m_aiStatus = nullptr;
  QPushButton *m_aiQuick = nullptr;
  QPushButton *m_aiErrors = nullptr;
  QPushButton *m_aiClaude = nullptr;
  QPushButton *m_aiSummary = nullptr;
};
