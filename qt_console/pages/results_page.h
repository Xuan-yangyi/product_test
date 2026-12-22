#pragma once

#include "pages/page_widget.h"

// Placeholder scaffold. The 测试结果 implementation replaces this body while
// keeping the class name and constructor signature.
class ResultsPage : public PageWidget {
  Q_OBJECT

 public:
  explicit ResultsPage(ApiClient *api, QWidget *parent = nullptr);
  void activate() override;
  void deactivate() override;

 private:
  void refresh();

  QWidget *m_content = nullptr;
};
