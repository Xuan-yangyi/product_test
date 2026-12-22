#include "bmcv_video_source.h"

#include <QDebug>
#include <QString>

#include <atomic>
#include <cstring>
#include <memory>
#include <mutex>
#include <thread>

#ifdef PT_WITH_BMCV

#include "drm_bmcv_presenter.h"

#include <bmlib_runtime.h>
#include <bmcv_api_ext.h>

extern "C" {
#include <libavcodec/avcodec.h>
#include <libavfilter/avfilter.h>
#include <libavfilter/buffersink.h>
#include <libavfilter/buffersrc.h>
#include <libavformat/avformat.h>
#include <libavutil/imgutils.h>
#include <libswscale/swscale.h>
}

namespace {
QString ffError(int err) {
  char buf[256] = {0};
  av_strerror(err, buf, sizeof(buf));
  return QString::fromLocal8Bit(buf);
}
}  // namespace

struct BmcvVideoSource::Impl {
  // Two independently imported DRM buffers: one is scanned out while the
  // next frame is copied into the other.  A single buffer tears because the
  // display controller reads it while bm_memcpy_s2d_partial writes.
  //
  // Both presenters intentionally target the same overlay plane/CRTC; only
  // the framebuffer id passed to drmModeSetPlane changes.  start() verifies
  // that both selected the same plane so a future driver change cannot make
  // the two buffers flap between different overlay planes.
  DrmBmcvPresenter presenters[2];
  std::atomic<bool> running{false};
  std::thread worker;
  mutable std::mutex errMutex;
  QString error;
  int width = 0;
  int height = 0;
  bm_handle_t handle = nullptr;
  int stream = -1;
  bool headless = false;
  FrameCallback frameCallback;

  void setError(const QString &e) {
    std::lock_guard<std::mutex> lock(errMutex);
    error = e;
  }

  // FFmpeg calls this from the worker thread while opening/reading the RTSP
  // socket.  Returning 1 aborts the blocking connect/read immediately, so
  // stop() does not wait for the 5 s RTSP timeout when the camera is
  // unreachable (switching pages used to freeze the GUI for ~6 s).
  static int interruptCallback(void *opaque) {
    auto *self = static_cast<Impl *>(opaque);
    return self->running.load() ? 0 : 1;
  }

  void loop(const QString &url) {
    AVFormatContext *fmt = nullptr;
    AVCodecContext *codec = nullptr;
    SwsContext *sws = nullptr;
    AVFrame *frame = av_frame_alloc();
    AVPacket *pkt = av_packet_alloc();
    bm_image images[2] = {};
    bool imageCreated[2] = {false, false};
    uint8_t *dst[4] = {nullptr, nullptr, nullptr, nullptr};
    int dstLine[4] = {0, 0, 0, 0};
    bool rgb = false;
    AVPixelFormat dstFormat = AV_PIX_FMT_YUV420P;
    int frameCount = 0;
    int presentIndex = 0;
    int ret = 0;
    // Headless frames use Sophon's hardware scale_bm filter (BMCV CSC+resize)
    // when available; software sws_scale cannot keep up with 1080p on SE9.
    AVFilterGraph *filterGraph = nullptr;
    AVFilterContext *filterSrc = nullptr;
    AVFilterContext *filterSink = nullptr;
    AVFrame *filtered = nullptr;
    bool useScaleBm = false;

    auto fail = [&](const QString &e) {
      qWarning() << "BmcvVideoSource:" << e;
      setError(e);
      running = false;
    };

    AVDictionary *opts = nullptr;
    av_dict_set(&opts, "rtsp_transport", "tcp", 0);
    av_dict_set(&opts, "stimeout", "5000000", 0);
    fmt = avformat_alloc_context();
    if (!fmt) {
      av_dict_free(&opts);
      fail(QStringLiteral("avformat_alloc_context failed"));
      goto cleanup;
    }
    fmt->interrupt_callback.callback = &Impl::interruptCallback;
    fmt->interrupt_callback.opaque = this;
    {
      ret = avformat_open_input(&fmt, url.toUtf8().constData(), nullptr,
                                &opts);
      av_dict_free(&opts);
      if (ret < 0) {
        if (running)
          fail(QStringLiteral("open RTSP failed: %1").arg(ffError(ret)));
        goto cleanup;
      }
    }
    if (avformat_find_stream_info(fmt, nullptr) < 0) {
      fail(QStringLiteral("find stream info failed"));
      goto cleanup;
    }

    for (unsigned i = 0; i < fmt->nb_streams; ++i) {
      if (fmt->streams[i]->codecpar->codec_type == AVMEDIA_TYPE_VIDEO) {
        stream = static_cast<int>(i);
        break;
      }
    }
    if (stream < 0) {
      fail(QStringLiteral("no video stream"));
      goto cleanup;
    }

    {
      const AVCodec *dec =
          avcodec_find_decoder(fmt->streams[stream]->codecpar->codec_id);
      if (!dec) {
        fail(QStringLiteral("no decoder"));
        goto cleanup;
      }
      codec = avcodec_alloc_context3(dec);
      if (!codec ||
          avcodec_parameters_to_context(codec,
                                        fmt->streams[stream]->codecpar) < 0 ||
          avcodec_open2(codec, dec, nullptr) < 0) {
        fail(QStringLiteral("open decoder failed"));
        goto cleanup;
      }
    }

    if (headless) {
      // Embedded preview: ask BMCV to resize and convert to RGB24.  The
      // resulting QImage can wrap the rows directly (Format_RGB888).
      const AVFilter *buffersrcFilter = avfilter_get_by_name("buffer");
      const AVFilter *buffersinkFilter = avfilter_get_by_name("buffersink");
      const AVFilter *scaleBmFilter = avfilter_get_by_name("scale_bm");
      filtered = av_frame_alloc();
      if (buffersrcFilter && buffersinkFilter && scaleBmFilter && filtered) {
        filterGraph = avfilter_graph_alloc();
        char sourceArgs[512] = {0};
        snprintf(sourceArgs, sizeof(sourceArgs),
                 "video_size=%dx%d:pix_fmt=%d:time_base=%d/%d:pixel_aspect=1/1",
                 codec->width, codec->height, codec->pix_fmt,
                 fmt->streams[stream]->time_base.num,
                 fmt->streams[stream]->time_base.den);
        char scaleArgs[128] = {0};
        snprintf(scaleArgs, sizeof(scaleArgs), "w=%d:h=%d:format=rgb24",
                 width, height);
        AVFilterContext *scaleContext = nullptr;
        if (filterGraph &&
            avfilter_graph_create_filter(&filterSrc, buffersrcFilter, "in",
                                         sourceArgs, nullptr, filterGraph) >= 0 &&
            avfilter_graph_create_filter(&filterSink, buffersinkFilter, "out",
                                         nullptr, nullptr, filterGraph) >= 0 &&
            avfilter_graph_create_filter(&scaleContext, scaleBmFilter,
                                         "scale_bm", scaleArgs, nullptr,
                                         filterGraph) >= 0 &&
            avfilter_link(filterSrc, 0, scaleContext, 0) >= 0 &&
            avfilter_link(scaleContext, 0, filterSink, 0) >= 0 &&
            avfilter_graph_config(filterGraph, nullptr) >= 0) {
          useScaleBm = true;
        }
      }
      if (!useScaleBm) {
        qWarning() << "BmcvVideoSource: scale_bm unavailable, falling back to"
                      " software sws_scale";
        if (filterGraph) avfilter_graph_free(&filterGraph);
        filterSrc = nullptr;
        filterSink = nullptr;
        av_frame_free(&filtered);
        // Software fallback: BGRA rows for QImage::Format_RGB32.
        rgb = true;
        dstFormat = AV_PIX_FMT_BGRA;
        sws = sws_getContext(codec->width, codec->height, codec->pix_fmt,
                             width, height, dstFormat, SWS_FAST_BILINEAR,
                             nullptr, nullptr, nullptr);
        if (!sws) {
          fail(QStringLiteral("sws_getContext failed"));
          goto cleanup;
        }
        if (av_image_alloc(dst, dstLine, width, height, dstFormat, 32) < 0) {
          fail(QStringLiteral("av_image_alloc failed"));
          goto cleanup;
        }
      }
    } else {
      rgb = presenters[0].isRgb();
      dstFormat = rgb ? AV_PIX_FMT_BGRA : AV_PIX_FMT_YUV420P;
      sws = sws_getContext(codec->width, codec->height, codec->pix_fmt, width,
                           height, dstFormat, SWS_FAST_BILINEAR, nullptr,
                           nullptr, nullptr);
      if (!sws) {
        fail(QStringLiteral("sws_getContext failed"));
        goto cleanup;
      }
      if (av_image_alloc(dst, dstLine, width, height, dstFormat, 32) < 0) {
        fail(QStringLiteral("av_image_alloc failed"));
        goto cleanup;
      }
    }

    if (!headless) {
      for (int i = 0; i < 2; ++i) {
        if (bm_image_create(handle, height, width,
                            rgb ? FORMAT_ARGB_PACKED : FORMAT_YUV420P,
                            DATA_TYPE_EXT_1N_BYTE, &images[i]) != BM_SUCCESS) {
          fail(QStringLiteral("bm_image_create failed"));
          goto cleanup;
        }
        imageCreated[i] = true;
        if (!presenters[i].attach(images[i])) {
          fail(QStringLiteral("bm_image_attach failed"));
          goto cleanup;
        }
      }
    }

    while (running) {
      ret = av_read_frame(fmt, pkt);
      if (ret < 0) {
        if (running)
          fail(QStringLiteral("RTSP read ended: %1").arg(ffError(ret)));
        break;
      }
      if (pkt->stream_index == stream) {
        if (avcodec_send_packet(codec, pkt) < 0) {
          av_packet_unref(pkt);
          continue;
        }
        while (avcodec_receive_frame(codec, frame) == 0) {
          if (!running) break;
          // A small operator-preview rectangle does not need the camera's full
          // 30 fps; halving the conversion/copy rate keeps the console fast.
          // It also means each DRM buffer is only reused after ~2 presented
          // frames (>=100 ms at 15 fps), far longer than a vblank interval, so
          // the legacy SetPlane commit has latched before the buffer is
          // rewritten.  The embedded frame path keeps the source rate.
          if (!headless && (frameCount++ & 1) != 0) continue;
          if (headless && useScaleBm) {
            if (av_buffersrc_add_frame_flags(filterSrc, frame,
                                             AV_BUFFERSRC_FLAG_KEEP_REF) < 0) {
              continue;
            }
            while (av_buffersink_get_frame(filterSink, filtered) >= 0) {
              if (filtered->width > 0 && filtered->height > 0 &&
                  filtered->data[0]) {
                const QImage view(
                    filtered->data[0], filtered->width, filtered->height,
                    filtered->linesize[0], QImage::Format_RGB888);
                if (!view.isNull() && frameCallback)
                  frameCallback(view.copy());
              }
              av_frame_unref(filtered);
            }
            continue;
          }
          sws_scale(sws, frame->data, frame->linesize, 0, codec->height, dst,
                    dstLine);
          if (headless) {
            QImage image(width, height, QImage::Format_RGB32);
            if (image.isNull()) continue;
            const int rowBytes = width * 4;
            for (int y = 0; y < height; ++y) {
              memcpy(image.scanLine(y), dst[0] + y * dstLine[0],
                     static_cast<size_t>(rowBytes));
            }
            if (frameCallback) frameCallback(image);
            continue;
          }
          unsigned int bytes[3] = {0, 0, 0};
          if (rgb) {
            bytes[0] = static_cast<unsigned int>(dstLine[0] * height);
          } else {
            bytes[0] = static_cast<unsigned int>(dstLine[0] * height);
            bytes[1] = static_cast<unsigned int>(dstLine[1] * height / 2);
            bytes[2] = static_cast<unsigned int>(dstLine[2] * height / 2);
          }
          const int idx = presentIndex & 1;
          bm_device_mem_t *mem = presenters[idx].memories();
          const unsigned int *planeBytes = presenters[idx].planeBytes();
          const int planes = presenters[idx].planeCount();
          for (int i = 0; i < planes; ++i) {
            const unsigned int n = bytes[i] < planeBytes[i] ? bytes[i]
                                                             : planeBytes[i];
            if (bm_memcpy_s2d_partial(handle, mem[i], dst[i], n) != BM_SUCCESS) {
              fail(QStringLiteral("bm_memcpy_s2d_partial failed"));
              break;
            }
          }
          if (!running) break;
          QString perr;
          if (!presenters[idx].present(images[idx], &perr)) {
            fail(perr);
            break;
          }
          presentIndex ^= 1;
        }
      }
      av_packet_unref(pkt);
    }

  cleanup:
    for (int i = 0; i < 2; ++i) {
      if (!imageCreated[i]) continue;
      // The device memory is owned by its presenter, not by bm_image; detach
      // before destroying so the image never outlives the DRM buffer.
      bm_image_detach(images[i]);
      bm_image_destroy(&images[i]);
    }
    if (dst[0]) av_freep(&dst[0]);
    av_frame_free(&filtered);
    if (filterGraph) avfilter_graph_free(&filterGraph);
    if (sws) sws_freeContext(sws);
    if (codec) avcodec_free_context(&codec);
    if (fmt) avformat_close_input(&fmt);
    av_frame_free(&frame);
    av_packet_free(&pkt);
    // Destroy both images above before closing either presenter: close()
    // releases the BMCV memory and the DRM framebuffer that the images are
    // attached to.  The headless path never opened them.
    if (!headless) {
      presenters[0].close();
      presenters[1].close();
    }
    running = false;
  }
};

BmcvVideoSource::BmcvVideoSource() : m_impl(new Impl()) {}
BmcvVideoSource::~BmcvVideoSource() { stop(); }

bool BmcvVideoSource::available() { return true; }

bool BmcvVideoSource::start(const QString &rtspUrl, int x, int y, int w,
                            int h, QString *error) {
  stop();
  m_impl->error.clear();
  m_impl->headless = false;
  m_impl->frameCallback = nullptr;
  w &= ~7;
  h &= ~1;
  if (w < 8 || h < 2) {
    if (error)
      *error = QStringLiteral(
          "video size must be at least 8x2 with a multiple-of-8 width");
    return false;
  }
  if (rtspUrl.trimmed().isEmpty()) {
    if (error) *error = QStringLiteral("RTSP URL is empty");
    return false;
  }
  if (bm_dev_request(&m_impl->handle, 0) != BM_SUCCESS) {
    if (error) *error = QStringLiteral("bm_dev_request failed");
    return false;
  }
  if (!m_impl->presenters[0].init(x, y, w, h, m_impl->handle, error) ||
      !m_impl->presenters[1].init(x, y, w, h, m_impl->handle, error)) {
    qWarning() << "BmcvVideoSource: presenter init failed:"
               << (error ? *error : QString());
    m_impl->presenters[0].close();
    m_impl->presenters[1].close();
    bm_dev_free(m_impl->handle);
    m_impl->handle = nullptr;
    return false;
  }

  // The presenter clamps the requested rectangle to the active CRTC mode.
  // Use its final size for sws_scale/bm_image_create so the source stride and
  // the DRM row pitch always agree.  Both presenters must also land on the
  // same overlay plane, otherwise alternating framebuffers would be split
  // across two planes and the picture could flicker or freeze.
  const int actualWidth = m_impl->presenters[0].width();
  const int actualHeight = m_impl->presenters[0].height();
  if (actualWidth < 8 || actualHeight < 2 ||
      m_impl->presenters[1].width() != actualWidth ||
      m_impl->presenters[1].height() != actualHeight ||
      m_impl->presenters[1].planeId() != m_impl->presenters[0].planeId() ||
      m_impl->presenters[1].crtcId() != m_impl->presenters[0].crtcId()) {
    if (error)
      *error = QStringLiteral(
          "double-buffer presenters did not select one common plane/CRTC");
    qWarning() << "BmcvVideoSource:" << (error ? *error : QString());
    m_impl->presenters[0].close();
    m_impl->presenters[1].close();
    bm_dev_free(m_impl->handle);
    m_impl->handle = nullptr;
    return false;
  }
  m_impl->width = actualWidth;
  m_impl->height = actualHeight;
  m_impl->running = true;
  m_impl->worker = std::thread([this, rtspUrl]() { m_impl->loop(rtspUrl); });
  return true;
}

bool BmcvVideoSource::startFrames(const QString &rtspUrl, int width, int height,
                                  FrameCallback callback, QString *error) {
  stop();
  m_impl->error.clear();
  m_impl->headless = true;
  m_impl->frameCallback = std::move(callback);
  width &= ~1;
  height &= ~1;
  if (width < 2 || height < 2) {
    if (error) *error = QStringLiteral("frame size must be positive even pixels");
    return false;
  }
  if (rtspUrl.trimmed().isEmpty()) {
    if (error) *error = QStringLiteral("RTSP URL is empty");
    return false;
  }
  if (bm_dev_request(&m_impl->handle, 0) != BM_SUCCESS) {
    if (error) *error = QStringLiteral("bm_dev_request failed");
    return false;
  }
  m_impl->width = width;
  m_impl->height = height;
  m_impl->running = true;
  m_impl->worker = std::thread([this, rtspUrl]() { m_impl->loop(rtspUrl); });
  return true;
}

void BmcvVideoSource::stop() {
  if (!m_impl) return;
  m_impl->running = false;
  if (m_impl->worker.joinable()) m_impl->worker.join();
  if (m_impl->handle) {
    bm_dev_free(m_impl->handle);
    m_impl->handle = nullptr;
  }
}

bool BmcvVideoSource::isRunning() const { return m_impl->running.load(); }

QString BmcvVideoSource::lastError() const {
  std::lock_guard<std::mutex> lock(m_impl->errMutex);
  return m_impl->error;
}

#else  // !PT_WITH_BMCV

struct BmcvVideoSource::Impl {
  std::atomic<bool> running{false};
  QString error;
};

BmcvVideoSource::BmcvVideoSource() : m_impl(new Impl()) {}
BmcvVideoSource::~BmcvVideoSource() = default;

bool BmcvVideoSource::available() { return false; }

bool BmcvVideoSource::startFrames(const QString &, int, int, FrameCallback,
                                  QString *error) {
  if (error)
    *error = QStringLiteral(
        "built without PT_WITH_BMCV; rebuild with -DPT_WITH_BMCV=ON");
  m_impl->error = error ? *error : QStringLiteral("BMCV disabled");
  return false;
}

bool BmcvVideoSource::start(const QString &, int, int, int, int,
                            QString *error) {
  if (error)
    *error = QStringLiteral(
        "built without PT_WITH_BMCV; rebuild with -DPT_WITH_BMCV=ON");
  m_impl->error = error ? *error : QStringLiteral("BMCV disabled");
  return false;
}

void BmcvVideoSource::stop() { m_impl->running = false; }
bool BmcvVideoSource::isRunning() const { return m_impl->running.load(); }
QString BmcvVideoSource::lastError() const { return m_impl->error; }

#endif  // PT_WITH_BMCV
