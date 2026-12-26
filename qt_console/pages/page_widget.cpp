#include "pages/page_widget.h"

QString routeKey(Route route) {
  switch (route) {
    case Route::Production:
      return QStringLiteral("production");
    case Route::Aging:
      return QStringLiteral("aging");
    case Route::InterfaceTest:
      return QStringLiteral("interface-test");
    case Route::Results:
      return QStringLiteral("results");
    case Route::ResultDetail:
      return QStringLiteral("result-detail");
    case Route::Oem:
      return QStringLiteral("oem");
    case Route::SnCapture:
      return QStringLiteral("sn-capture");
    case Route::Camera:
      return QStringLiteral("camera");
    case Route::Idh:
      return QStringLiteral("idh");
    case Route::Config:
      return QStringLiteral("config");
    case Route::Devices:
      return QStringLiteral("devices");
    case Route::ProductModel:
      return QStringLiteral("product-model");
    case Route::AiReport:
      return QStringLiteral("ai-report");
    case Route::Firmware:
      return QStringLiteral("firmware");
    case Route::Software:
      return QStringLiteral("software-upgrade");
  }
  return QStringLiteral("production");
}

PageWidget::PageWidget(ApiClient *api, QWidget *parent)
    : QWidget(parent), m_api(api) {}
