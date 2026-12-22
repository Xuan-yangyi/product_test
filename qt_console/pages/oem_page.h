#pragma once

#include "pages/page_widget.h"

// Placeholder scaffold. The OEM 数据 implementation replaces this body while
// keeping the class name and constructor signature.
class OemPage : public PageWidget {
  Q_OBJECT

 public:
  explicit OemPage(ApiClient *api, QWidget *parent = nullptr);
  void activate() override;
  void deactivate() override;

 private:
  void refresh();

  QWidget *m_content = nullptr;
};
