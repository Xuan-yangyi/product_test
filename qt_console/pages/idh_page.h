#pragma once

#include <QJsonArray>
#include <QJsonObject>
#include <QStringList>
#include <QVector>

#include "pages/page_widget.h"

class ApiClient;
class Card;
class DataTable;
class QCheckBox;
class QComboBox;
class QLabel;
class QLineEdit;
class QPushButton;
class QVBoxLayout;

// 工单任务页，对齐 main IdhWorkOrderView.vue（v2.1.17 产测码驱动版）：
//   产测码 -> 获取工单/自动导入 SN -> 选择测试类型/工位 -> 批量建任务
//   历史工单 -> 查看每个 SN 的生产/接口/老化结果
class IdhPage : public PageWidget {
  Q_OBJECT

 public:
  explicit IdhPage(ApiClient *api, QWidget *parent = nullptr);

  void activate() override;
  void deactivate() override;

 private:
  void buildUi();
  Card *buildCodeCard();
  Card *buildHistoryCard();
  Card *buildOrderCard();
  Card *buildReworkCard();
  void updateReworkUi();
  bool isReworkOrder() const;
  bool isOrderReady() const;
  QString orderReasonText() const;
  void configureSnTable(bool rework);
  bool confirmReworkCreate();
  void repositionReworkCard(bool rework);
  QString identityPolicy() const;
  QString flashPolicy() const;

  void loadStations();
  void loadProdConfig();
  void loadProfiles();
  void loadHistory();
  void fetchOrder();
  void showOrder();
  void clearOrder();

  void openTypeDialog();
  void openStationDialog(const QString &kind);
  void openAgingDiscovery();
  void createAgingFromIps(const QStringList &ips);
  void createTasks();
  void openHistoryDetail(const QString &testCode);
  void loadSavedOrder(const QString &testCode, QPushButton *button = nullptr);
  void loadFwLineConfig();
  void fillResults();
  void askFillResults(int expectedPass, int expectedFail);
  int countLocalFillResults(int *expectedFail) const;
  void copySns();

  QString orderCode() const;
  QString poolLine() const;
  QString inferLine() const;
  QString testTypeFor(const QString &kind) const;
  QString kindLabel(const QString &kind) const;
  QString profileForOrder() const;
  QJsonObject ensureIdhTask();

  void setBusy(bool busy);
  void setHistoryState(const QString &text, bool error = false);
  void setFwPrepareNote(const QString &text, bool error = false);
  void addInfoRow(class QGridLayout *grid, int row, int column,
                  const QString &label, QLabel **valueOut);
  void showError(const QString &text);

  // 产测码
  QLineEdit *m_codeInput = nullptr;
  QPushButton *m_fetchButton = nullptr;
  QLabel *m_codeHint = nullptr;

  // 历史工单
  DataTable *m_historyTable = nullptr;
  QLabel *m_historyState = nullptr;
  QPushButton *m_historyRefresh = nullptr;

  // 工单信息
  Card *m_orderCard = nullptr;
  QLabel *m_infoWo = nullptr;
  QLabel *m_infoCode = nullptr;
  QLabel *m_infoModel = nullptr;
  QLabel *m_infoSnCount = nullptr;
  QLabel *m_infoIdh = nullptr;
  QLabel *m_infoCustomer = nullptr;
  QLabel *m_infoBom = nullptr;
  QLabel *m_infoFirmware = nullptr;
  QLabel *m_infoImport = nullptr;
  QLabel *m_oemConfig = nullptr;
  QLabel *m_fwPrepareNote = nullptr;
  QLabel *m_fillHint = nullptr;
  QLabel *m_snHead = nullptr;
  DataTable *m_snTable = nullptr;
  QPushButton *m_fillButton = nullptr;
  QPushButton *m_historyResultButton = nullptr;
  QPushButton *m_typeButton = nullptr;

  // 返工批次策略（仅 order_type=rework 时显示）
  Card *m_reworkCard = nullptr;
  QLabel *m_reworkReady = nullptr;
  QLabel *m_reworkInfo = nullptr;
  QComboBox *m_identityPolicy = nullptr;
  QComboBox *m_flashPolicy = nullptr;
  QLabel *m_reworkHint = nullptr;
  QLabel *m_reworkWarn = nullptr;
  QVBoxLayout *m_contentLayout = nullptr;
  Card *m_codeCard = nullptr;
  Card *m_historyCard = nullptr;
  bool m_reworkAtTop = false;
  bool m_snTableRework = false;

  // 数据
  QJsonObject m_order;
  QJsonArray m_history;
  QJsonArray m_stations;
  QJsonArray m_profiles;
  QJsonObject m_prodConfig;
  QJsonObject m_fwLineConfig;
  QJsonObject m_importInfo;
  QJsonObject m_createdInfo;
  QString m_testKind;  // production / interface / aging
  QVector<int> m_selectedStations;
  bool m_busy = false;
  int m_agingHours = 24;
};
