#pragma once

#include "pages/page_widget.h"

// Placeholder scaffold. The 生产测试 implementation replaces this body while
// keeping the class name and constructor signature.
class ProductionPage : public PageWidget {
  Q_OBJECT

 public:
  explicit ProductionPage(ApiClient *api, QWidget *parent = nullptr);
  void activate() override;
  void deactivate() override;

 private:
  void refresh();

  QWidget *m_content = nullptr;
};
