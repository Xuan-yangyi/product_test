#pragma once

#include <QString>

#include <memory>

// Native camera/video source for the product-test console.
//
// With PT_WITH_BMCV=ON this class owns:
//   FFmpeg RTSP decode -> YUV420 conversion -> bm_image attached to a DRM
//   overlay buffer -> drmModeSetPlane
//
// With PT_WITH_BMCV=OFF (default) start() returns false and the console still
// builds/runs without any libsophon/FFmpeg headers.
class BmcvVideoSource {
 public:
  BmcvVideoSource();
  ~BmcvVideoSource();

  BmcvVideoSource(const BmcvVideoSource &) = delete;
  BmcvVideoSource &operator=(const BmcvVideoSource &) = delete;

  // x/y/w/h are the DRM overlay rectangle in pixels.
  bool start(const QString &rtspUrl, int x, int y, int w, int h,
             QString *error = nullptr);
  void stop();
  bool isRunning() const;
  QString lastError() const;

  // True only when the binary was built with PT_WITH_BMCV=ON.
  static bool available();

 private:
  struct Impl;
  std::unique_ptr<Impl> m_impl;
};
