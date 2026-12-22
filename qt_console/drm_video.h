#pragma once

#include <QImage>
#include <QString>

#include <cstdint>

struct _drmModeRes;
struct _drmModePlaneRes;

// A single DRM overlay plane used for the camera/video picture.
//
// The Qt UI owns the primary plane.  This class finds an available overlay
// plane on the same CRTC and writes ARGB frames into a dumb buffer.  The
// player-demo / BMCV zero-copy path can replace showImage() later without
// changing the UI: presentBmImage() is the intended integration point.
class DrmVideoPlane {
 public:
  DrmVideoPlane() = default;
  ~DrmVideoPlane();

  DrmVideoPlane(const DrmVideoPlane &) = delete;
  DrmVideoPlane &operator=(const DrmVideoPlane &) = delete;

  bool init(int x, int y, int width, int height, QString *error = nullptr);
  bool showImage(const QImage &image, QString *error = nullptr);
  void hide();
  void close();
  bool ready() const { return m_ready; }
  int width() const { return m_w; }
  int height() const { return m_h; }
  int x() const { return m_x; }
  int y() const { return m_y; }

 private:
  bool ensureFd(QString *error);
  bool ensurePlane(QString *error);
  bool ensureBuffer(QString *error);
  void destroyBuffer();

  int m_fd = -1;
  bool m_ownsFd = false;
  bool m_ready = false;
  struct _drmModeRes *m_res = nullptr;
  struct _drmModePlaneRes *m_planeRes = nullptr;
  uint32_t m_crtcId = 0;
  uint32_t m_planeId = 0;
  int m_x = 0;
  int m_y = 0;
  int m_w = 0;
  int m_h = 0;

  struct Buffer {
    uint32_t fb = 0;
    uint32_t handle = 0;
    uint32_t pitch = 0;
    uint64_t size = 0;
    void *map = nullptr;
  } m_buf;
};
