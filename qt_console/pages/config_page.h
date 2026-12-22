#pragma once

#include "pages/page_widget.h"

// Placeholder scaffold. The 配置管理 implementation replaces this body while
// keeping the class name and constructor signature.
class ConfigPage : public PageWidget {
  Q_OBJECT

 public:
  explicit ConfigPage(ApiClient *api, QWidget *parent = nullptr);
  void activate() override;
  void deactivate() override;

 private:
  void refresh();

  QWidget *m_content = nullptr;
};
