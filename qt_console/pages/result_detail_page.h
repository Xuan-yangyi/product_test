#pragma once

#include "pages/page_widget.h"

// Placeholder scaffold. The 测试详情 implementation replaces this body while
// keeping the class name and constructor signature.
class ResultDetailPage : public PageWidget {
  Q_OBJECT

 public:
  explicit ResultDetailPage(ApiClient *api, QWidget *parent = nullptr);
  void activate() override;
  void deactivate() override;
  void setParams(const QJsonObject &params) override;

 private:
  void refresh();

  QWidget *m_content = nullptr;
};
