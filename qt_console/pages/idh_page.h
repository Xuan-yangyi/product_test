#pragma once

#include "pages/page_widget.h"

// Placeholder scaffold. The IDH 工单 implementation replaces this body while
// keeping the class name and constructor signature.
class IdhPage : public PageWidget {
  Q_OBJECT

 public:
  explicit IdhPage(ApiClient *api, QWidget *parent = nullptr);
  void activate() override;
  void deactivate() override;

 private:
  void refresh();

  QWidget *m_content = nullptr;
};
