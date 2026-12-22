#pragma once

#include "pages/page_widget.h"

class QLabel;
class QPushButton;
class QTextBrowser;
class Card;
class EmptyState;

// AI 汇总报告页，对齐 frontend/src/views/AiReportView.vue。
class AiReportPage : public PageWidget {
  Q_OBJECT

 public:
  explicit AiReportPage(ApiClient *api, QWidget *parent = nullptr);
  void activate() override;
  void deactivate() override;
  void setParams(const QJsonObject &params) override;

 private:
  void refresh();
  void renderReport(const QJsonObject &report);
  void showEmpty(const QString &text);

  QString m_id;
  QTextBrowser *m_browser = nullptr;
  EmptyState *m_empty = nullptr;
  Card *m_reportCard = nullptr;
  QPushButton *m_refreshButton = nullptr;
};
