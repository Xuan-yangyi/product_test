#include "bmcv_video_source.h"

#include <QDebug>
#include <QString>

#include <atomic>
#include <memory>
#include <mutex>
#include <thread>

#ifdef PT_WITH_BMCV

#include "drm_bmcv_presenter.h"

#include <bmlib_runtime.h>
#include <bmcv_api_ext.h>

extern "C" {
#include <libavcodec/avcodec.h>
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
  DrmBmcvPresenter presenter;
  std::atomic<bool> running{false};
  std::thread worker;
  mutable std::mutex errMutex;
  QString error;
  int width = 0;
  int height = 0;
  bm_handle_t handle = nullptr;
  int stream = -1;

  void setError(const QString &e) {
    std::lock_guard<std::mutex> lock(errMutex);
    error = e;
  }

  void loop(const QString &url) {
    AVFormatContext *fmt = nullptr;
    AVCodecContext *codec = nullptr;
    SwsContext *sws = nullptr;
    AVFrame *frame = av_frame_alloc();
    AVPacket *pkt = av_packet_alloc();
    bm_image image{};
    bool imageCreated = false;
    uint8_t *dst[4] = {nullptr, nullptr, nullptr, nullptr};
    int dstLine[4] = {0, 0, 0, 0};

    auto fail = [&](const QString &e) {
      qWarning() << "BmcvVideoSource:" << e;
      setError(e);
      running = false;
    };

    AVDictionary *opts = nullptr;
    av_dict_set(&opts, "rtsp_transport", "tcp", 0);
    av_dict_set(&opts, "stimeout", "5000000", 0);
    int ret = avformat_open_input(&fmt, url.toUtf8().constData(), nullptr, &opts);
    av_dict_free(&opts);
    if (ret < 0) {
      fail(QStringLiteral("open RTSP failed: %1").arg(ffError(ret)));
      goto cleanup;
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

    sws = sws_getContext(codec->width, codec->height, codec->pix_fmt, width,
                         height, AV_PIX_FMT_YUV420P, SWS_BILINEAR, nullptr,
                         nullptr, nullptr);
    if (!sws) {
      fail(QStringLiteral("sws_getContext failed"));
      goto cleanup;
    }
    if (av_image_alloc(dst, dstLine, width, height, AV_PIX_FMT_YUV420P, 32) <
        0) {
      fail(QStringLiteral("av_image_alloc failed"));
      goto cleanup;
    }

    if (bm_image_create(handle, height, width, FORMAT_YUV420P,
                        DATA_TYPE_EXT_1N_BYTE, &image) != BM_SUCCESS) {
      fail(QStringLiteral("bm_image_create failed"));
      goto cleanup;
    }
    imageCreated = true;
    if (!presenter.attach(image)) {
      fail(QStringLiteral("bm_image_attach failed"));
      goto cleanup;
    }

    while (running) {
      ret = av_read_frame(fmt, pkt);
      if (ret < 0) {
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
          sws_scale(sws, frame->data, frame->linesize, 0, codec->height, dst,
                    dstLine);
          const unsigned int bytes[3] = {
              static_cast<unsigned int>(dstLine[0] * height),
              static_cast<unsigned int>(dstLine[1] * height / 2),
              static_cast<unsigned int>(dstLine[2] * height / 2),
          };
          bm_device_mem_t *mem = presenter.memories();
          const unsigned int *planeBytes = presenter.planeBytes();
          for (int i = 0; i < 3; ++i) {
            const unsigned int n = bytes[i] < planeBytes[i] ? bytes[i]
                                                             : planeBytes[i];
            bm_memcpy_s2d_partial(handle, mem[i], dst[i], n);
          }
          QString perr;
          if (!presenter.present(image, &perr)) {
            fail(perr);
            break;
          }
        }
      }
      av_packet_unref(pkt);
    }

  cleanup:
    if (imageCreated) bm_image_destroy(&image);
    if (dst[0]) av_freep(&dst[0]);
    if (sws) sws_freeContext(sws);
    if (codec) avcodec_free_context(&codec);
    if (fmt) avformat_close_input(&fmt);
    av_frame_free(&frame);
    av_packet_free(&pkt);
    presenter.close();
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
  w &= ~1;
  h &= ~1;
  if (w < 2 || h < 2) {
    if (error)
      *error = QStringLiteral("video size must be positive even pixels");
    return false;
  }
  if (rtspUrl.trimmed().isEmpty()) {
    if (error) *error = QStringLiteral("RTSP URL is empty");
    return false;
  }
  if (!m_impl->presenter.init(x, y, w, h, error)) {
    qWarning() << "BmcvVideoSource: presenter init failed:" << (error ? *error : QString());
    return false;
  }
  if (bm_dev_request(&m_impl->handle, 0) != BM_SUCCESS) {
    if (error) *error = QStringLiteral("bm_dev_request failed");
    m_impl->presenter.close();
    return false;
  }
  m_impl->width = w;
  m_impl->height = h;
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
