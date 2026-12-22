#pragma once

// This header is compiled only with PT_WITH_BMCV=ON.
#ifdef PT_WITH_BMCV

#include <QString>

#include <bmlib_runtime.h>
#include <bmcv_api_ext.h>

#include <drm_fourcc.h>
#include <xf86drmMode.h>

// A DRM overlay plane backed by BMCV-allocated device memory.  The memory is
// exported as a dma-buf, imported into DRM with drmPrimeFDToHandle(), and then
// attached directly to a bm_image.  This keeps the decoded/converted frame in
// device memory and avoids the fd-as-device-address hack used by the old
// 1688player sample (which does not work with the current bmlib).
class DrmBmcvPresenter {
 public:
  DrmBmcvPresenter() = default;
  ~DrmBmcvPresenter();

  DrmBmcvPresenter(const DrmBmcvPresenter &) = delete;
  DrmBmcvPresenter &operator=(const DrmBmcvPresenter &) = delete;

  bool init(int x, int y, int width, int height, bm_handle_t bmHandle,
            QString *error = nullptr);
  bool attach(bm_image &image, QString *error = nullptr);
  bool present(bm_image &image, QString *error = nullptr);
  void close();

  bm_device_mem_t *memories() { return m_mem; }
  const unsigned int *planeBytes() const { return m_planeBytes; }
  int width() const { return m_w; }
  int height() const { return m_h; }
  int planeCount() const { return m_planeCount; }
  uint32_t planeId() const { return m_planeId; }
  uint32_t crtcId() const { return m_crtcId; }
  bool isRgb() const { return m_drmFormat == DRM_FORMAT_ARGB8888; }
  bool ready() const { return m_ready; }

 private:
  bool ensureFd(QString *error);
  bool ensurePlane(QString *error);
  bool ensureBuffer(QString *error);
  void destroyBuffer();

  int m_fd = -1;
  bool m_ownsFd = false;
  bool m_ready = false;
  bm_handle_t m_bmHandle = nullptr;
  drmModeRes *m_res = nullptr;
  drmModePlaneRes *m_planeRes = nullptr;
  uint32_t m_crtcId = 0;
  uint32_t m_planeId = 0;
  int m_x = 0;
  int m_y = 0;
  int m_w = 0;
  int m_h = 0;

  uint32_t m_fb = 0;
  uint32_t m_gemHandles[3] = {0, 0, 0};
  bm_device_mem_t m_mem[3] = {};
  bool m_allocated[3] = {false, false, false};
  unsigned int m_planeBytes[3] = {0, 0, 0};
  uint32_t m_drmFormat = 0;
  int m_planeCount = 3;
};

#endif  // PT_WITH_BMCV
