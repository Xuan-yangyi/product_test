#pragma once

#include "pages/page_widget.h"

// Placeholder scaffold. The SN 抓拍 implementation replaces this body while
// keeping the class name and constructor signature.
class SnCapturePage : public PageWidget {
  Q_OBJECT

 public:
  explicit SnCapturePage(ApiClient *api, QWidget *parent = nullptr);
  void activate() override;
  void deactivate() override;

 private:
  void refresh();

  QWidget *m_content = nullptr;
};
