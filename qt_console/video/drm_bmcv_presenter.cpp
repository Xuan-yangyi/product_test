#include "drm_bmcv_presenter.h"

#ifdef PT_WITH_BMCV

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
}  // namespace

DrmBmcvPresenter::~DrmBmcvPresenter() { close(); }

bool DrmBmcvPresenter::init(int x, int y, int width, int height,
                            QString *error) {
  close();
  m_x = x;
  m_y = y;
  m_w = width;
  m_h = height;
  if (m_w <= 0 || m_h <= 0 || (m_w & 1) || (m_h & 1)) {
    setError(error, QStringLiteral("video size must be positive even pixels"));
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
    drmModeFreePlane(plane);
    if (usable && type == 0) {  // DRM_PLANE_TYPE_OVERLAY
      m_planeId = id;
      break;
    }
  }
  if (m_planeId == 0) {
    setError(error, QStringLiteral("no usable DRM overlay plane"));
    return false;
  }
  return true;
}

bool DrmBmcvPresenter::ensureBuffer(QString *error) {
  destroyBuffer();

  const uint32_t virtualHeight = static_cast<uint32_t>(m_h) * 3u / 2u;
  drm_mode_create_dumb create{};
  create.width = static_cast<uint32_t>(m_w);
  create.height = virtualHeight;
  create.bpp = 8;
  if (drmIoctl(m_fd, DRM_IOCTL_MODE_CREATE_DUMB, &create) != 0) {
    setError(error, QStringLiteral("DRM_IOCTL_MODE_CREATE_DUMB: %1")
                         .arg(QString::fromLocal8Bit(std::strerror(errno))));
    return false;
  }
  m_handle = create.handle;
  m_pitch = create.pitch;
  m_size = create.size;

  const uint32_t ySize = m_pitch * static_cast<uint32_t>(m_h);
  const uint32_t uvPitch = m_pitch / 2;
  const uint32_t uvSize = uvPitch * static_cast<uint32_t>(m_h) / 2;
  m_planeBytes[0] = ySize;
  m_planeBytes[1] = uvSize;
  m_planeBytes[2] = uvSize;

  uint32_t handles[4] = {m_handle, m_handle, m_handle, 0};
  uint32_t pitches[4] = {m_pitch, uvPitch, uvPitch, 0};
  uint32_t offsets[4] = {0, ySize, ySize + uvSize, 0};
  if (drmModeAddFB2(m_fd, static_cast<uint32_t>(m_w),
                    static_cast<uint32_t>(m_h), DRM_FORMAT_YUV420, handles,
                    pitches, offsets, &m_fb, 0) != 0) {
    setError(error, QStringLiteral("drmModeAddFB2: %1")
                         .arg(QString::fromLocal8Bit(std::strerror(errno))));
    return false;
  }

  if (drmPrimeHandleToFD(m_fd, m_handle, 0, &m_dmaFd) != 0 || m_dmaFd < 0) {
    setError(error, QStringLiteral("drmPrimeHandleToFD failed"));
    return false;
  }
  for (int i = 0; i < 3; ++i) {
    // This mirrors the 1688player VideoConsole path.  bm_mem_from_device()
    // uses the DMA-BUF fd as the device memory handle on this software stack.
    m_mem[i] = bm_mem_from_device(
        static_cast<unsigned long long>(m_dmaFd),
        static_cast<unsigned long long>(m_planeBytes[i]));
  }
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
  if (drmModeSetPlane(m_fd, m_planeId, m_crtcId, m_fb, 0, m_x, m_y, m_w, m_h,
                      0, 0, static_cast<uint32_t>(m_w) << 16,
                      static_cast<uint32_t>(m_h) << 16) != 0) {
    setError(error, QStringLiteral("drmModeSetPlane: %1")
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
  if (m_dmaFd >= 0) {
    ::close(m_dmaFd);
    m_dmaFd = -1;
  }
  if (m_fd >= 0 && m_handle) {
    drm_mode_destroy_dumb destroy{};
    destroy.handle = m_handle;
    drmIoctl(m_fd, DRM_IOCTL_MODE_DESTROY_DUMB, &destroy);
    m_handle = 0;
  }
  m_pitch = 0;
  m_size = 0;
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
}

#endif  // PT_WITH_BMCV
