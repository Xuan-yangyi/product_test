#include "ui/image_decode.h"

#include <cstring>

#ifdef PT_WITH_BMCV
extern "C" {
#include <libavcodec/avcodec.h>
#include <libavutil/imgutils.h>
#include <libswscale/swscale.h>
}
#endif

namespace {

#ifdef PT_WITH_BMCV
AVCodecID sniffCodec(const QByteArray &data) {
  const auto byte = [&data](int index) {
    return static_cast<unsigned char>(data.at(index));
  };
  if (data.size() >= 3 && byte(0) == 0xff && byte(1) == 0xd8 &&
      byte(2) == 0xff) {
    return AV_CODEC_ID_MJPEG;
  }
  if (data.size() >= 8 && byte(0) == 0x89 && byte(1) == 0x50 &&
      byte(2) == 0x4e && byte(3) == 0x47) {
    return AV_CODEC_ID_PNG;
  }
  return AV_CODEC_ID_NONE;
}

// Camera previews decode one JPEG per frame, so keep the decoder and the
// scaler alive between calls.  Image decoding always happens on the GUI
// thread; thread_local keeps the cache safe if a page ever moves it.
struct DecodeState {
  ~DecodeState() { reset(); }

  void reset() {
    if (m_sws) sws_freeContext(m_sws);
    m_sws = nullptr;
    m_sw = m_sh = 0;
    m_format = AV_PIX_FMT_NONE;
    if (m_frame) av_frame_free(&m_frame);
    if (m_packet) av_packet_free(&m_packet);
    if (m_context) avcodec_free_context(&m_context);
    m_id = AV_CODEC_ID_NONE;
  }

  bool prepare(AVCodecID id) {
    if (m_context && m_id == id) return true;
    reset();
    const AVCodec *codec = avcodec_find_decoder(id);
    if (!codec) return false;
    m_context = avcodec_alloc_context3(codec);
    if (!m_context) return false;
    if (avcodec_open2(m_context, codec, nullptr) < 0) {
      reset();
      return false;
    }
    m_packet = av_packet_alloc();
    m_frame = av_frame_alloc();
    if (!m_packet || !m_frame) {
      reset();
      return false;
    }
    m_id = id;
    return true;
  }

  AVCodecContext *m_context = nullptr;
  AVPacket *m_packet = nullptr;
  AVFrame *m_frame = nullptr;
  SwsContext *m_sws = nullptr;
  AVCodecID m_id = AV_CODEC_ID_NONE;
  int m_sw = 0;
  int m_sh = 0;
  AVPixelFormat m_format = AV_PIX_FMT_NONE;
};

QImage decodeWithFfmpeg(const QByteArray &data) {
  const AVCodecID codecId = sniffCodec(data);
  if (codecId == AV_CODEC_ID_NONE) return QImage();

  static thread_local DecodeState state;
  if (!state.prepare(codecId)) return QImage();

  // Every buffer is a complete still image; drop any state from the previous
  // frame before feeding the next one.
  avcodec_flush_buffers(state.m_context);
  if (av_new_packet(state.m_packet, data.size()) < 0) return QImage();
  memcpy(state.m_packet->data, data.constData(),
         static_cast<size_t>(data.size()));

  if (avcodec_send_packet(state.m_context, state.m_packet) < 0) {
    av_packet_unref(state.m_packet);
    return QImage();
  }
  const int received = avcodec_receive_frame(state.m_context, state.m_frame);
  av_packet_unref(state.m_packet);
  if (received < 0) return QImage();

  AVFrame *frame = state.m_frame;
  if (frame->width <= 0 || frame->height <= 0) return QImage();

  const AVPixelFormat sourceFormat =
      static_cast<AVPixelFormat>(frame->format);
  if (!state.m_sws || state.m_sw != frame->width ||
      state.m_sh != frame->height || state.m_format != sourceFormat) {
    if (state.m_sws) sws_freeContext(state.m_sws);
    state.m_sws =
        sws_getContext(frame->width, frame->height, sourceFormat,
                       frame->width, frame->height, AV_PIX_FMT_BGRA,
                       SWS_BILINEAR, nullptr, nullptr, nullptr);
    state.m_sw = frame->width;
    state.m_sh = frame->height;
    state.m_format = sourceFormat;
    if (!state.m_sws) return QImage();
  }

  QImage image(frame->width, frame->height, QImage::Format_RGB32);
  if (image.isNull()) return QImage();
  uint8_t *dst[4] = {image.bits(), nullptr, nullptr, nullptr};
  int dstLines[4] = {image.bytesPerLine(), 0, 0, 0};
  sws_scale(state.m_sws, frame->data, frame->linesize, 0, frame->height, dst,
            dstLines);
  return image;
}
#endif

}  // namespace

QImage decodeImageBytes(const QByteArray &data) {
  if (data.isEmpty()) return QImage();
#ifdef PT_WITH_BMCV
  return decodeWithFfmpeg(data);
#else
  return QImage::fromData(data);
#endif
}
