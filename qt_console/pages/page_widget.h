#pragma once

#include <QJsonObject>
#include <QWidget>

#include "ui/product_line.h"

class ApiClient;

// Routes mirror the main Vue router.  ResultDetail/AiReport/ProductModel are
// reached from the results/device pages and keep the corresponding list page
// as their "back" target.
enum class Route {
  Production,
  Aging,
  InterfaceTest,
  Results,
  ResultDetail,
  Oem,
  SnCapture,
  Camera,
  Idh,
  Config,
  Devices,
  ProductModel,
  AiReport,
  Firmware,
  Software
};

QString routeKey(Route route);

class PageWidget : public QWidget {
  Q_OBJECT

 public:
  explicit PageWidget(ApiClient *api, QWidget *parent = nullptr);

  // Called every time the page becomes the current page; pages refresh their
  // data here and start their polling timers.
  virtual void activate() {}
  // Called when another page is selected; pages stop their polling timers.
  virtual void deactivate() {}
  // Optional route parameters (e.g. result id, ai report id).
  virtual void setParams(const QJsonObject &params) { Q_UNUSED(params) }
  // Called when the operator switches product line in the navigation menu.
  virtual void onProductLineChanged(ProductLine line) { Q_UNUSED(line) }

 signals:
  void statusMessage(const QString &text, bool error);
  void navigate(Route route, const QJsonObject &params);

 protected:
  ApiClient *api() const { return m_api; }

 private:
  ApiClient *m_api = nullptr;
};
