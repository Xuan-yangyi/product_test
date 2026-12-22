#pragma once

#include "pages/page_widget.h"

// Placeholder scaffold. The AI 分析报告 implementation replaces this body while
// keeping the class name and constructor signature.
class AiReportPage : public PageWidget {
  Q_OBJECT

 public:
  explicit AiReportPage(ApiClient *api, QWidget *parent = nullptr);
  void activate() override;
  void deactivate() override;
  void setParams(const QJsonObject &params) override;

 private:
  void refresh();

  QWidget *m_content = nullptr;
};
