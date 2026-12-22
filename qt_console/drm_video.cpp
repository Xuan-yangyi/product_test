#include "drm_video.h"

#include <QByteArray>
#include <QDir>
#include <QFileInfo>

#include <cerrno>
#include <cstring>
#include <fcntl.h>
#include <sys/mman.h>
#include <unistd.h>

#include <drm_fourcc.h>
#include <xf86drm.h>
#include <xf86drmMode.h>

namespace {
void setError(QString *error, const QString &text) {
  if (error) *error = text;
}

uint64_t planeType(int fd, uint32_t planeId) {
  uint64_t type = 0xffffffffu;
  drmModeObjectProperties *props = drmModeObjectGetProperties(
      fd, planeId, DRM_MODE_OBJECT_PLANE);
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

DrmVideoPlane::~DrmVideoPlane() { close(); }

bool DrmVideoPlane::init(int x, int y, int width, int height,
                         QString *error) {
  close();
  m_x = x;
  m_y = y;
  m_w = width;
  m_h = height;
  if (m_w <= 0 || m_h <= 0) {
    setError(error, QStringLiteral("invalid video rectangle"));
    return false;
  }
  if (!ensureFd(error) || !ensurePlane(error) || !ensureBuffer(error)) {
    close();
    return false;
  }
  m_ready = true;
  hide();
  return true;
}

bool DrmVideoPlane::ensureFd(QString *error) {
  // Qt's EGLFS/GBM already opened /dev/dri/card0 and is the DRM master.
  // Reuse that fd; a second fd without DRM master cannot commit planes.
  const QDir fdDir(QStringLiteral("/proc/self/fd"));
  const QStringList entries =
      fdDir.entryList(QDir::Files | QDir::System | QDir::NoDotAndDotDot);
  for (const QString &entry : entries) {
    const QString target =
        QFileInfo(fdDir.filePath(entry)).symLinkTarget();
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

bool DrmVideoPlane::ensurePlane(QString *error) {
  m_res = drmModeGetResources(m_fd);
  if (!m_res || m_res->count_crtcs == 0) {
    setError(error, QStringLiteral("drmModeGetResources failed"));
    return false;
  }

  int crtcIndex = -1;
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
    const bool usable =
        (plane->possible_crtcs & (1u << crtcIndex)) != 0;
    const uint64_t type = planeType(m_fd, id);
    drmModeFreePlane(plane);
    // DRM_PLANE_TYPE_OVERLAY == 0, PRIMARY == 1, CURSOR == 2.
    if (usable && type == 0) {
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

bool DrmVideoPlane::ensureBuffer(QString *error) {
  destroyBuffer();

  drm_mode_create_dumb create{};
  create.width = static_cast<uint32_t>(m_w);
  create.height = static_cast<uint32_t>(m_h);
  create.bpp = 32;
  if (drmIoctl(m_fd, DRM_IOCTL_MODE_CREATE_DUMB, &create) != 0) {
    setError(error, QStringLiteral("DRM_IOCTL_MODE_CREATE_DUMB: %1")
                         .arg(QString::fromLocal8Bit(std::strerror(errno))));
    return false;
  }
  m_buf.handle = create.handle;
  m_buf.pitch = create.pitch;
  m_buf.size = create.size;

  uint32_t handles[4] = {m_buf.handle, 0, 0, 0};
  uint32_t pitches[4] = {m_buf.pitch, 0, 0, 0};
  uint32_t offsets[4] = {0, 0, 0, 0};
  if (drmModeAddFB2(m_fd, static_cast<uint32_t>(m_w),
                    static_cast<uint32_t>(m_h), DRM_FORMAT_ARGB8888,
                    handles, pitches, offsets, &m_buf.fb, 0) != 0) {
    setError(error, QStringLiteral("drmModeAddFB2: %1")
                         .arg(QString::fromLocal8Bit(std::strerror(errno))));
    return false;
  }

  drm_mode_map_dumb map{};
  map.handle = m_buf.handle;
  if (drmIoctl(m_fd, DRM_IOCTL_MODE_MAP_DUMB, &map) != 0) {
    setError(error, QStringLiteral("DRM_IOCTL_MODE_MAP_DUMB: %1")
                         .arg(QString::fromLocal8Bit(std::strerror(errno))));
    return false;
  }
  m_buf.map = mmap(nullptr, m_buf.size, PROT_READ | PROT_WRITE, MAP_SHARED,
                   m_fd, map.offset);
  if (m_buf.map == MAP_FAILED) {
    m_buf.map = nullptr;
    setError(error, QStringLiteral("mmap dumb buffer failed"));
    return false;
  }
  return true;
}

bool DrmVideoPlane::showImage(const QImage &image, QString *error) {
  if (!m_ready || !m_buf.map) {
    setError(error, QStringLiteral("video plane not initialized"));
    return false;
  }
  if (image.isNull()) {
    setError(error, QStringLiteral("empty image"));
    return false;
  }

  QImage scaled = image.scaled(m_w, m_h, Qt::IgnoreAspectRatio,
                               Qt::SmoothTransformation)
                      .convertToFormat(QImage::Format_ARGB32);
  if (scaled.isNull()) {
    setError(error, QStringLiteral("image conversion failed"));
    return false;
  }

  const int rowBytes = m_w * 4;
  for (int y = 0; y < m_h; ++y) {
    std::memcpy(static_cast<char *>(m_buf.map) + y * m_buf.pitch,
                scaled.constScanLine(y), rowBytes);
  }

  if (drmModeSetPlane(m_fd, m_planeId, m_crtcId, m_buf.fb, 0, m_x, m_y,
                      m_w, m_h, 0, 0,
                      static_cast<uint32_t>(m_w) << 16,
                      static_cast<uint32_t>(m_h) << 16) != 0) {
    setError(error, QStringLiteral("drmModeSetPlane: %1")
                         .arg(QString::fromLocal8Bit(std::strerror(errno))));
    return false;
  }
  return true;
}

void DrmVideoPlane::hide() {
  if (m_fd >= 0 && m_planeId != 0 && m_crtcId != 0) {
    drmModeSetPlane(m_fd, m_planeId, m_crtcId, 0, 0, m_x, m_y, m_w, m_h, 0,
                    0, static_cast<uint32_t>(m_w) << 16,
                    static_cast<uint32_t>(m_h) << 16);
  }
}

void DrmVideoPlane::destroyBuffer() {
  if (m_fd >= 0 && m_buf.fb) {
    drmModeRmFB(m_fd, m_buf.fb);
    m_buf.fb = 0;
  }
  if (m_buf.map) {
    munmap(m_buf.map, m_buf.size);
    m_buf.map = nullptr;
  }
  if (m_fd >= 0 && m_buf.handle) {
    drm_mode_destroy_dumb destroy{};
    destroy.handle = m_buf.handle;
    drmIoctl(m_fd, DRM_IOCTL_MODE_DESTROY_DUMB, &destroy);
    m_buf.handle = 0;
  }
  m_buf.pitch = 0;
  m_buf.size = 0;
}

void DrmVideoPlane::close() {
  m_ready = false;
  hide();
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
