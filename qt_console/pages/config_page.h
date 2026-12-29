#pragma once

#include <QHash>
#include <QJsonArray>
#include <QJsonObject>
#include <QString>

#include "pages/page_widget.h"

class Card;
class DataTable;
class EmptyState;
class StatusTag;
class QCheckBox;
class QComboBox;
class QDoubleSpinBox;
class QGridLayout;
class QLabel;
class QLineEdit;
class QListWidget;
class QPlainTextEdit;
class QProgressBar;
class QPushButton;
class QSpinBox;
class QTimer;
class QStackedWidget;
class QTabWidget;
class FirmwarePage;
class QDialog;
class QWidget;

// Native port of frontend/src/views/ConfigManageView.vue.
//
// Right-hand tabs:
//   0 配置详情 (DTS / OEMconfig.ini / test options)
//   1 AI 配置  (frontend/src/components/AiConfigPanel.vue)
//   2 网络配置 (eth0 static address)
//   3 存储配置 (data root / retention)
class ConfigPage : public PageWidget {
  Q_OBJECT

 public:
  explicit ConfigPage(ApiClient *api, QWidget *parent = nullptr);
  void activate() override;
  void deactivate() override;
  void onProductLineChanged(ProductLine line) override;
  void showOtaDialog();

 private:
  void buildUi();
  QWidget *buildDetailTab();
  QWidget *buildAiTab();
  QWidget *buildNetworkTab();
  QWidget *buildStorageTab();
  QWidget *buildStationTab();
  QWidget *buildOtaTab();
  void refresh();
  void loadStations();
  void saveStations();
  void addStationRow();
  void removeStationRow();
  void loadIdhPlatform();
  void saveIdhPlatform();
  void loadOta();
  void refreshOtaStatus();
  void updateOtaUi(const QJsonObject &status);
  void saveOtaConfig();
  void checkOta();
  void startOta();

  // ---- profiles ----
  void loadProfiles(const QString &selectAfter = QString());
  void selectProfile(const QString &name);
  void fillProfileDetail();
  void showDetailEmpty();
  void createProfile();
  void deleteProfile();
  void saveDts();
  void replaceOem();
  void saveTestOptions();
  void loadDtsOptions();
  void loadTestCaseDefs(const QString &testType, int seq,
                        const QJsonObject &savedOptions);
  void rebuildTestOptions(const QJsonObject &savedOptions);
  void clearTestOptions(const QString &hint);
  void updateTestSummary();
  bool profileExists(const QString &name) const;
  QString defaultProfileForLine() const;

  // ---- AI ----
  void loadAiConfig();
  void saveAiConfig();
  void testAiConfig();
  void reloadAiConfig();

  // ---- network ----
  void loadNetwork();
  void saveNetwork();

  // ---- storage ----
  void loadStorage();
  void saveStorage();

  void showStatus(const QString &text, bool error);
  void switchTab(int index);

  // State
  ProductLine m_line = ProductLine::SM13;
  QString m_selectedName;
  QJsonObject m_selectedProfile;
  QJsonArray m_profiles;
  QJsonArray m_testCaseDefs;  // [{name, label}]
  QHash<QString, QCheckBox *> m_testChecks;
  int m_detailSeq = 0;
  bool m_suppressSelection = false;
  bool m_aiHasKey = false;
  int m_networkDelay = 3;

  // Header / left column
  QListWidget *m_profileList = nullptr;
  QStackedWidget *m_profileStack = nullptr;
  QWidget *m_profileEmpty = nullptr;
  QLabel *m_profileStatus = nullptr;
  Card *m_leftCard = nullptr;

  // Right column
  Card *m_rightCard = nullptr;
  QLabel *m_detailTitle = nullptr;
  StatusTag *m_moduleTag = nullptr;
  QPushButton *m_deleteBtn = nullptr;
  QTabWidget *m_tabs = nullptr;
  FirmwarePage *m_firmwareTab = nullptr;
  QWidget *m_otaWidget = nullptr;
  DataTable *m_stationTable = nullptr;
  QJsonArray m_serialPorts;  // /serial/ports 缓存，添加工位行时填下拉
  QLineEdit *m_idhBaseUrl = nullptr;
  QCheckBox *m_idhEnabled = nullptr;
  QCheckBox *m_idhAutoFill = nullptr;
  QLineEdit *m_otaManifest = nullptr;
  QCheckBox *m_otaAutoCheck = nullptr;
  QDoubleSpinBox *m_otaInterval = nullptr;
  QLabel *m_otaCurrent = nullptr;
  QLabel *m_otaNotes = nullptr;
  QLabel *m_otaState = nullptr;
  QLabel *m_otaMessage = nullptr;
  QProgressBar *m_otaProgress = nullptr;
  QPushButton *m_otaSave = nullptr;
  QPushButton *m_otaCheck = nullptr;
  QPushButton *m_otaStart = nullptr;
  QTimer *m_otaTimer = nullptr;
  QString m_otaCurrentVersion;
  QString m_otaLatestVersion;
  QString m_otaActiveSummary;

  // Detail tab
  QStackedWidget *m_detailStack = nullptr;
  QLabel *m_detailLoading = nullptr;
  QWidget *m_detailContent = nullptr;
  QLabel *m_infoName = nullptr;
  QLabel *m_infoModel = nullptr;
  QLabel *m_infoLine = nullptr;
  QLabel *m_infoPath = nullptr;
  QLabel *m_infoMeta = nullptr;
  QComboBox *m_dtsCombo = nullptr;
  QPushButton *m_saveDtsBtn = nullptr;
  QPlainTextEdit *m_oemView = nullptr;
  QWidget *m_testHost = nullptr;
  QGridLayout *m_testGrid = nullptr;
  QLabel *m_testSummary = nullptr;
  QPushButton *m_saveOptsBtn = nullptr;

  // AI tab
  QLineEdit *m_aiEndpoint = nullptr;
  QLineEdit *m_aiModel = nullptr;
  QLineEdit *m_aiKey = nullptr;
  QComboBox *m_aiProvider = nullptr;
  QSpinBox *m_aiMaxTokens = nullptr;
  QDoubleSpinBox *m_aiTemperature = nullptr;
  QCheckBox *m_aiAutoComplete = nullptr;
  QCheckBox *m_aiAutoError = nullptr;
  StatusTag *m_aiStatus = nullptr;
  QLabel *m_aiTest = nullptr;
  QPushButton *m_aiSaveBtn = nullptr;
  QPushButton *m_aiTestBtn = nullptr;

  // Network tab
  QLineEdit *m_netAddress = nullptr;
  QLineEdit *m_netMask = nullptr;
  QLineEdit *m_netGateway = nullptr;
  QLineEdit *m_netDns = nullptr;
  QLabel *m_netLive = nullptr;
  StatusTag *m_netApplyState = nullptr;
  QLabel *m_netStatus = nullptr;
  QPushButton *m_netSaveBtn = nullptr;

  // Storage tab
  QComboBox *m_storageRoot = nullptr;
  QLabel *m_storageInfo = nullptr;
  QLabel *m_storageDetail = nullptr;
  QLabel *m_storageStatus = nullptr;
  QPushButton *m_storageSaveBtn = nullptr;
};
