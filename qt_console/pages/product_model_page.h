#pragma once

#include "pages/page_widget.h"

// Placeholder scaffold. The 新建产品型号 implementation replaces this body while
// keeping the class name and constructor signature.
class ProductModelPage : public PageWidget {
  Q_OBJECT

 public:
  explicit ProductModelPage(ApiClient *api, QWidget *parent = nullptr);
  void activate() override;
  void deactivate() override;

 private:
  void refresh();

  QWidget *m_content = nullptr;
};
