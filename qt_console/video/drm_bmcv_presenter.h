#pragma once

// This header is compiled only with PT_WITH_BMCV=ON.
#ifdef PT_WITH_BMCV

#include <QString>

#include <bmlib_runtime.h>
#include <bmcv_api_ext.h>

#include <drm_fourcc.h>
#include <xf86drmMode.h>

// Owns one DRM YUV420 dumb buffer and its overlay plane.  The buffer is
// exposed as three bm_device_mem_t planes so a bm_image can attach to it and
// BMCV can write directly into the displayed memory.
class DrmBmcvPresenter {
 public:
  DrmBmcvPresenter() = default;
  ~DrmBmcvPresenter();

  DrmBmcvPresenter(const DrmBmcvPresenter &) = delete;
  DrmBmcvPresenter &operator=(const DrmBmcvPresenter &) = delete;

  bool init(int x, int y, int width, int height, QString *error = nullptr);
  bool attach(bm_image &image, QString *error = nullptr);
  bool present(bm_image &image, QString *error = nullptr);
  void close();

  bm_device_mem_t *memories() { return m_mem; }
  const unsigned int *planeBytes() const { return m_planeBytes; }
  int width() const { return m_w; }
  int height() const { return m_h; }
  bool ready() const { return m_ready; }

 private:
  bool ensureFd(QString *error);
  bool ensurePlane(QString *error);
  bool ensureBuffer(QString *error);
  void destroyBuffer();

  int m_fd = -1;
  bool m_ownsFd = false;
  bool m_ready = false;
  drmModeRes *m_res = nullptr;
  drmModePlaneRes *m_planeRes = nullptr;
  uint32_t m_crtcId = 0;
  uint32_t m_planeId = 0;
  int m_x = 0;
  int m_y = 0;
  int m_w = 0;
  int m_h = 0;

  uint32_t m_fb = 0;
  uint32_t m_handle = 0;
  uint32_t m_pitch = 0;
  uint64_t m_size = 0;
  int m_dmaFd = -1;
  void *m_map = nullptr;

  bm_device_mem_t m_mem[3] = {};
  unsigned int m_planeBytes[3] = {0, 0, 0};
};

#endif  // PT_WITH_BMCV
