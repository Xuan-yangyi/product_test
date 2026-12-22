#pragma once

#include "pages/page_widget.h"

// Placeholder scaffold. The 设备管理 implementation replaces this body while
// keeping the class name and constructor signature.
class DevicePage : public PageWidget {
  Q_OBJECT

 public:
  explicit DevicePage(ApiClient *api, QWidget *parent = nullptr);
  void activate() override;
  void deactivate() override;

 private:
  void refresh();

  QWidget *m_content = nullptr;
};
