#pragma once

#include "pages/page_widget.h"

// Placeholder scaffold. The 老化测试 implementation replaces this body while
// keeping the class name and constructor signature.
class AgingPage : public PageWidget {
  Q_OBJECT

 public:
  explicit AgingPage(ApiClient *api, QWidget *parent = nullptr);
  void activate() override;
  void deactivate() override;

 private:
  void refresh();

  QWidget *m_content = nullptr;
};
