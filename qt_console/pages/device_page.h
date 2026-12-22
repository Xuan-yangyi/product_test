#pragma once

#include "pages/page_widget.h"

class QLabel;
class QPushButton;
class QJsonArray;
class Card;
class DataTable;
class EmptyState;
class StatusTag;

// 设备管理，对齐 frontend/src/views/DeviceManageView.vue。
class DevicePage : public PageWidget {
  Q_OBJECT

 public:
  explicit DevicePage(ApiClient *api, QWidget *parent = nullptr);
  void activate() override;
  void deactivate() override;

 private:
  void refresh();
  void loadSerials();
  void loadNetwork();
  void loadResourceStatus();
  void loadDeviceInfo(const QString &ip);
  void applySerials(const QJsonArray &devices);
  void applyNetwork(const QJsonArray &devices);

  DataTable *m_serialTable = nullptr;
  DataTable *m_networkTable = nullptr;
  EmptyState *m_serialEmpty = nullptr;
  EmptyState *m_networkEmpty = nullptr;
  QPushButton *m_serialRefresh = nullptr;
  QPushButton *m_networkScan = nullptr;

  QLabel *m_totalPorts = nullptr;
  QLabel *m_portsInUse = nullptr;
  QLabel *m_portsAvailable = nullptr;

  Card *m_infoCard = nullptr;
  QLabel *m_infoIp = nullptr;
  QLabel *m_infoHostname = nullptr;
  QLabel *m_infoType = nullptr;
  QLabel *m_infoHint = nullptr;
  QString m_selectedIp;
};
