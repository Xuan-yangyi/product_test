#pragma once

#include <QByteArray>
#include <QImage>

// Decode JPEG/PNG bytes into a QImage.
//
// On SE9 the Sophon libbmjpeg library (loaded through libbmcv/libavcodec)
// exports the libjpeg62 symbol set.  Those symbols interpose Qt's own
// libqjpeg plugin, which was built against libjpeg8, so the plugin aborts the
// whole process with "Wrong JPEG library version: library is 62, caller
// expects 80" the first time any image is decoded.  Builds with the Sophon
// stack therefore decode through FFmpeg and never call QImage::fromData();
// ordinary host builds keep the Qt plugin path.
QImage decodeImageBytes(const QByteArray &data);
