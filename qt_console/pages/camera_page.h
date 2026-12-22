#pragma once

#include "pages/page_widget.h"

// Placeholder scaffold. The 调机预览 implementation replaces this body while
// keeping the class name and constructor signature.
class CameraPage : public PageWidget {
  Q_OBJECT

 public:
  explicit CameraPage(ApiClient *api, QWidget *parent = nullptr);
  void activate() override;
  void deactivate() override;

 private:
  void refresh();

  QWidget *m_content = nullptr;
};
