#pragma once

#include "pages/page_widget.h"

#include <memory>

// 调机预览 page (frontend/src/views/CameraPreviewView.vue).
//
// The Vue page uses WebRTC; the native console has no WebRTC stack, so this
// page uses the backend MJPEG relay first and falls back to periodic JPEG
// snapshots when the stream is unavailable.  Brightness/contrast are applied
// locally in the video widget because the backend camera API has no such
// endpoint.
class CameraPage : public PageWidget {
  Q_OBJECT

 public:
  explicit CameraPage(ApiClient *api, QWidget *parent = nullptr);
  ~CameraPage() override;

  void activate() override;
  void deactivate() override;

 private:
  struct Impl;
  std::unique_ptr<Impl> m_impl;
};
