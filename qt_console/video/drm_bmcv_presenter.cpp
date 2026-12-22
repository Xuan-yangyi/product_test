#include "drm_bmcv_presenter.h"

#ifdef PT_WITH_BMCV

#include <QDebug>
#include <QDir>
#include <QFileInfo>

#include <cerrno>
#include <cstring>
#include <fcntl.h>
#include <unistd.h>

#include <xf86drm.h>

namespace {
void setError(QString *error, const QString &text) {
  if (error) *error = text;
}

uint64_t planeType(int fd, uint32_t planeId) {
  uint64_t type = 0xffffffffu;
  drmModeObjectProperties *props =
      drmModeObjectGetProperties(fd, planeId, DRM_MODE_OBJECT_PLANE);
  if (!props) return type;
  for (uint32_t i = 0; i < props->count_props; ++i) {
    drmModePropertyRes *prop = drmModeGetProperty(fd, props->props[i]);
    if (!prop) continue;
    if (std::strcmp(prop->name, "type") == 0) {
      type = props->prop_values[i];
      drmModeFreeProperty(prop);
      break;
    }
    drmModeFreeProperty(prop);
  }
  drmModeFreeObjectProperties(props);
  return type;
}

uint32_t alignUp(uint32_t value, uint32_t alignment) {
  return (value + alignment - 1u) & ~(alignment - 1u);
}
}  // namespace

DrmBmcvPresenter::~DrmBmcvPresenter() { close(); }

bool DrmBmcvPresenter::init(int x, int y, int width, int height,
                            bm_handle_t bmHandle, QString *error) {
  close();
  m_x = x;
  m_y = y;
  m_w = width;
  m_h = height;
  m_bmHandle = bmHandle;
  // Width must be a multiple of 8: BMCV's ARGB path and swscale's BGRA rows
  // both assume that alignment, and keeping it here also makes the DRM pitch
  // match the bytes BmcvVideoSource copies per row.
  if (m_w < 8 || m_h < 2 || (m_w & 7) || (m_h & 1)) {
    setError(error,
             QStringLiteral(
                 "video size must have a multiple-of-8 width and even height"));
    return false;
  }
  if (!ensureFd(error) || !ensurePlane(error) || !ensureBuffer(error)) {
    close();
    return false;
  }
  m_ready = true;
  return true;
}

bool DrmBmcvPresenter::ensureFd(QString *error) {
  const QDir fdDir(QStringLiteral("/proc/self/fd"));
  const QStringList entries =
      fdDir.entryList(QDir::Files | QDir::System | QDir::NoDotAndDotDot);
  for (const QString &entry : entries) {
    const QString target = QFileInfo(fdDir.filePath(entry)).symLinkTarget();
    if (target == QStringLiteral("/dev/dri/card0") ||
        target.endsWith(QStringLiteral("/card0"))) {
      bool ok = false;
      const int fd = entry.toInt(&ok);
      if (ok && fd >= 0) {
        m_fd = fd;
        m_ownsFd = false;
        return true;
      }
    }
  }
  m_fd = ::open("/dev/dri/card0", O_RDWR | O_CLOEXEC);
  if (m_fd < 0) {
    setError(error, QStringLiteral("open /dev/dri/card0: %1")
                         .arg(QString::fromLocal8Bit(std::strerror(errno))));
    return false;
  }
  m_ownsFd = true;
  return true;
}

bool DrmBmcvPresenter::ensurePlane(QString *error) {
  m_res = drmModeGetResources(m_fd);
  if (!m_res || m_res->count_crtcs == 0) {
    setError(error, QStringLiteral("drmModeGetResources failed"));
    return false;
  }
  for (int i = 0; i < m_res->count_connectors && m_crtcId == 0; ++i) {
    drmModeConnector *conn = drmModeGetConnector(m_fd, m_res->connectors[i]);
    if (!conn) continue;
    if (conn->connection == DRM_MODE_CONNECTED && conn->encoder_id) {
      drmModeEncoder *enc = drmModeGetEncoder(m_fd, conn->encoder_id);
      if (enc) {
        m_crtcId = enc->crtc_id;
        drmModeFreeEncoder(enc);
      }
    }
    drmModeFreeConnector(conn);
  }
  if (m_crtcId == 0) m_crtcId = m_res->crtcs[0];
  int crtcIndex = -1;
  for (int i = 0; i < m_res->count_crtcs; ++i) {
    if (m_res->crtcs[i] == m_crtcId) {
      crtcIndex = i;
      break;
    }
  }
  if (crtcIndex < 0) {
    setError(error, QStringLiteral("cannot locate CRTC index"));
    return false;
  }
  m_planeRes = drmModeGetPlaneResources(m_fd);
  if (!m_planeRes) {
    setError(error, QStringLiteral("drmModeGetPlaneResources failed"));
    return false;
  }
  for (uint32_t i = 0; i < m_planeRes->count_planes; ++i) {
    const uint32_t id = m_planeRes->planes[i];
    drmModePlane *plane = drmModeGetPlane(m_fd, id);
    if (!plane) continue;
    const bool usable = (plane->possible_crtcs & (1u << crtcIndex)) != 0;
    const uint64_t type = planeType(m_fd, id);
    bool hasYuv420 = false;
    bool hasArgb8888 = false;
    for (uint32_t f = 0; f < plane->count_formats; ++f) {
      if (plane->formats[f] == DRM_FORMAT_YUV420) hasYuv420 = true;
      if (plane->formats[f] == DRM_FORMAT_ARGB8888) hasArgb8888 = true;
    }
    if (usable && type == 0 && (hasYuv420 || hasArgb8888)) {
      m_planeId = id;
      // The HDMI overlay planes on this kernel expose only ARGB/RGB formats.
      m_drmFormat = hasYuv420 ? DRM_FORMAT_YUV420 : DRM_FORMAT_ARGB8888;
      m_planeCount = hasYuv420 ? 3 : 1;
      qWarning() << "DrmBmcvPresenter: plane" << id << "type" << type
                 << "format" << (hasYuv420 ? "YUV420" : "ARGB8888")
                 << "possible_crtcs" << Qt::hex << plane->possible_crtcs;
      drmModeFreePlane(plane);
      break;
    }
    drmModeFreePlane(plane);
  }
  if (m_planeId == 0) {
    setError(error,
             QStringLiteral("no usable DRM overlay plane with ARGB/YUV420"));
    return false;
  }

  // Keep the overlay inside the active HDMI mode.  Several DRM drivers reject
  // odd destination coordinates or a rectangle that is partly off-screen
  // with EINVAL before looking at the format.
  drmModeCrtc *crtc = drmModeGetCrtc(m_fd, m_crtcId);
  if (crtc) {
    const int maxW = static_cast<int>(crtc->mode.hdisplay);
    const int maxH = static_cast<int>(crtc->mode.vdisplay);
    if (m_x < 0) m_x = 0;
    if (m_y < 0) m_y = 0;
    if (m_x >= maxW) m_x = 0;
    if (m_y >= maxH) m_y = 0;
    m_x &= ~1;
    m_y &= ~1;
    if (m_w > maxW - m_x) m_w = maxW - m_x;
    if (m_h > maxH - m_y) m_h = maxH - m_y;
    // Clamp to the alignment the buffer pitch is built from; otherwise the
    // caller's sws destination stride would not match the DRM row pitch.
    m_w &= ~7;
    m_h &= ~1;
    qWarning() << "DrmBmcvPresenter: crtc" << m_crtcId << "mode" << maxW << "x"
               << maxH << "dest" << m_x << m_y << m_w << m_h;
    drmModeFreeCrtc(crtc);
  }
  if (m_w < 8 || m_h < 2) {
    setError(error,
             QStringLiteral("video rectangle is outside the display mode"));
    return false;
  }
  return true;
}

bool DrmBmcvPresenter::ensureBuffer(QString *error) {
  destroyBuffer();

  const bool rgb = (m_drmFormat == DRM_FORMAT_ARGB8888);
  m_planeCount = rgb ? 1 : 3;
  // Match av_image_alloc(..., 32) in BmcvVideoSource: FFmpeg pads every plane
  // row to 32 bytes, so the DRM pitch must use the same alignment.  If it did
  // not, bm_memcpy_s2d_partial would copy a wider source stride into a
  // narrower destination pitch and the picture would skew.
  const uint32_t pitch = rgb ? static_cast<uint32_t>(m_w) * 4u
                             : alignUp(static_cast<uint32_t>(m_w), 32u);
  const uint32_t uvPitch = rgb ? 0u : alignUp(pitch / 2u, 32u);
  unsigned int sizes[3] = {0, 0, 0};
  if (rgb) {
    sizes[0] = pitch * static_cast<uint32_t>(m_h);
  } else {
    sizes[0] = pitch * static_cast<uint32_t>(m_h);
    sizes[1] = uvPitch * static_cast<uint32_t>(m_h) / 2u;
    sizes[2] = sizes[1];
  }

  uint32_t handles[4] = {0, 0, 0, 0};
  uint32_t pitches[4] = {0, 0, 0, 0};
  uint32_t offsets[4] = {0, 0, 0, 0};
  for (int i = 0; i < m_planeCount; ++i) {
    if (bm_malloc_device_byte(m_bmHandle, &m_mem[i], sizes[i]) != BM_SUCCESS) {
      setError(error, QStringLiteral("bm_malloc_device_byte(%1) failed")
                         .arg(sizes[i]));
      return false;
    }
    m_allocated[i] = true;
    const int dmaFd = m_mem[i].u.device.dmabuf_fd;
    if (dmaFd < 0) {
      setError(error, QStringLiteral("BMCV memory has no dma-buf fd"));
      return false;
    }
    if (drmPrimeFDToHandle(m_fd, dmaFd, &m_gemHandles[i]) != 0) {
      setError(error, QStringLiteral("drmPrimeFDToHandle(fd=%1): %2")
                         .arg(dmaFd)
                         .arg(QString::fromLocal8Bit(std::strerror(errno))));
      return false;
    }
    handles[i] = m_gemHandles[i];
    pitches[i] = (i == 0) ? pitch : uvPitch;
    offsets[i] = 0;
    m_planeBytes[i] = sizes[i];
  }
  if (drmModeAddFB2(m_fd, static_cast<uint32_t>(m_w),
                    static_cast<uint32_t>(m_h), m_drmFormat, handles, pitches,
                    offsets, &m_fb, 0) != 0) {
    setError(error, QStringLiteral("drmModeAddFB2(%1): %2")
                         .arg(rgb ? QStringLiteral("ARGB8888")
                                  : QStringLiteral("YUV420"))
                         .arg(QString::fromLocal8Bit(std::strerror(errno))));
    return false;
  }

  qWarning() << "DrmBmcvPresenter: buffer" << m_w << "x" << m_h << "pitch"
             << pitch << "planes" << m_planeCount << "fb" << m_fb;
  return true;
}

bool DrmBmcvPresenter::attach(bm_image &image, QString *error) {
  if (!m_ready) {
    setError(error, QStringLiteral("presenter not initialized"));
    return false;
  }
  if (bm_image_attach(image, m_mem) != BM_SUCCESS) {
    setError(error, QStringLiteral("bm_image_attach failed"));
    return false;
  }
  return true;
}

bool DrmBmcvPresenter::present(bm_image &, QString *error) {
  if (!m_ready || !m_fb) {
    setError(error, QStringLiteral("presenter not initialized"));
    return false;
  }
  const int rc = drmModeSetPlane(
      m_fd, m_planeId, m_crtcId, m_fb, 0, m_x, m_y, m_w, m_h, 0, 0,
      static_cast<uint32_t>(m_w) << 16, static_cast<uint32_t>(m_h) << 16);
  if (rc != 0) {
    setError(error,
             QStringLiteral("drmModeSetPlane(plane=%1 crtc=%2 fb=%3 "
                            "dest=%4,%5+%6x%7): %8")
                 .arg(m_planeId)
                 .arg(m_crtcId)
                 .arg(m_fb)
                 .arg(m_x)
                 .arg(m_y)
                 .arg(m_w)
                 .arg(m_h)
                 .arg(QString::fromLocal8Bit(std::strerror(errno))));
    return false;
  }
  return true;
}

void DrmBmcvPresenter::destroyBuffer() {
  if (m_fd >= 0 && m_fb) {
    drmModeRmFB(m_fd, m_fb);
    m_fb = 0;
  }
  for (int i = 0; i < 3; ++i) {
    if (m_fd >= 0 && m_gemHandles[i]) {
      drmCloseBufferHandle(m_fd, m_gemHandles[i]);
      m_gemHandles[i] = 0;
    }
    if (m_allocated[i] && m_bmHandle) {
      bm_free_device(m_bmHandle, m_mem[i]);
      m_allocated[i] = false;
    }
    m_mem[i] = bm_device_mem_t{};
    m_planeBytes[i] = 0;
  }
}

void DrmBmcvPresenter::close() {
  m_ready = false;
  if (m_fd >= 0 && m_planeId && m_crtcId) {
    drmModeSetPlane(m_fd, m_planeId, m_crtcId, 0, 0, m_x, m_y, m_w, m_h, 0, 0,
                    static_cast<uint32_t>(m_w) << 16,
                    static_cast<uint32_t>(m_h) << 16);
  }
  destroyBuffer();
  if (m_planeRes) {
    drmModeFreePlaneResources(m_planeRes);
    m_planeRes = nullptr;
  }
  if (m_res) {
    drmModeFreeResources(m_res);
    m_res = nullptr;
  }
  if (m_fd >= 0 && m_ownsFd) ::close(m_fd);
  m_fd = -1;
  m_ownsFd = false;
  m_planeId = 0;
  m_crtcId = 0;
  m_bmHandle = nullptr;
}

#endif  // PT_WITH_BMCV
