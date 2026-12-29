#pragma once

#include "pages/page_widget.h"

#include <QJsonArray>
#include <QJsonObject>
#include <QPointer>
#include <QSet>
#include <QStringList>
#include <QVector>

class ApiClient;
class Card;
class DataTable;
class InterfacePage;
class PageHeader;
class QComboBox;
class QFrame;
class QLabel;
class QLineEdit;
class QPlainTextEdit;
class QProgressBar;
class QPushButton;
class QPushButton;
class QDialog;
class ElidedLabel;
class QScrollArea;
class QTimer;
class QVBoxLayout;
class StatusTag;

// 生产测试页：完整对齐 main 主线 ProductionTestView.vue。
//
// 左列“工位准备”表单 + 右列“工位循环任务”表；选中任务后下方三张卡
// （流程状态 / 接口测试进度 / 实时日志）展示任务当前流程详情。
// 没有选中任务时，同样的卡片展示单次生产流程（POST production/flow）。
class ProductionPage : public PageWidget {
  Q_OBJECT

 public:
  explicit ProductionPage(ApiClient *api, QWidget *parent = nullptr);

  void activate() override;
  void deactivate() override;
  void setParams(const QJsonObject &params) override;
  void onProductLineChanged(ProductLine line) override;

 private:
  // ---- UI ----
  void buildUi();
  void toggleManualInterface();
  QWidget *buildPrepareCard();
  QWidget *buildTasksCard();
  QWidget *buildStatusCard();
  QWidget *buildTestCard();
  QWidget *buildLogCard();

  // ---- 初始化数据 ----
  void refresh();
  void loadConfig();
  void loadProfiles();
  void loadFirmware();
  void loadPools();
  void loadRules();
  void applyLineDefaults(ProductLine line, bool clearSelection);
  void applyRulesProductDefaults(ProductLine line, bool force);
  void populateRestoreDts(ProductLine line, bool force);
  void updateLineUi();
  void updateSelectionLabels();
  void updateFirmwareHint();
  void updateFlashHint();

  // ---- 循环任务 ----
  void loadTasks();
  void renderTasks(const QJsonArray &items);
  void rebuildTaskTable(const QJsonArray &items);
  void ensureTaskRowWidgets(int row);
  void updateTaskRow(int row, const QJsonObject &task);
  void rebuildTaskRowOps(int row, const QJsonObject &task);
  void applyTaskResponse(const QJsonObject &task);
  void setTasksState(const QString &text, bool error);
  void openTaskDetail(const QString &taskId);
  void closeTaskDetail();
  void pollTaskDetail();
  void renderTaskDetail();
  void pauseTask(const QString &taskId, QPushButton *button = nullptr);
  void resumeTask(const QString &taskId, QPushButton *button = nullptr);
  void cancelTask(const QString &taskId, QPushButton *button = nullptr);
  void deleteTask(const QString &taskId);
  void markDefective(const QString &taskId);
  void openTaskCreate();

  // ---- 单次流程 ----
  void startFlow();
  void abortFlow();
  void pollFlow();
  void renderFlow();
  void fetchFlowTest(const QString &testId, bool forTask);
  void renderTestProgress();
  void showDoneDialog(const QString &status);

  // ---- 人工交互 ----
  void pollInteractions();
  void showNextInteraction();

  // ---- 选号 ----
  void openSnPicker();
  void openMacPicker();

  // ---- 渲染 ----
  void renderStatusCard();
  void renderStepBoxes(const QJsonObject &flow, const QJsonObject &task);
  void mergeLogLines(const QStringList &incoming);
  void appendLogLines(const QStringList &lines);
  void resetLog(const QString &contextKey);
  void updateLogView(const QString &contextKey, const QStringList &lines);

  // ---- 辅助 ----
  QJsonObject selectedSn() const;
  QJsonObject selectedMac() const;
  QJsonObject findPoolItem(const QJsonArray &items, int id) const;
  QJsonObject buildFlowBody() const;
  void pollTftp();
  void renderTftpOrders(const QJsonArray &orders);
  QString lineKey() const;
  QString currentProfile() const;

  // ---- 控件 ----
  PageHeader *m_header = nullptr;
  InterfacePage *m_interfacePage = nullptr;
  QVBoxLayout *m_productionLayout = nullptr;
  QWidget *m_manualSection = nullptr;
  QScrollArea *m_manualScroll = nullptr;
  QPushButton *m_manualButton = nullptr;
  QPushButton *m_abortButton = nullptr;

  QLabel *m_lineLabel = nullptr;
  QLineEdit *m_testTypeEdit = nullptr;
  QLineEdit *m_ubootIpEdit = nullptr;
  QLineEdit *m_deviceIpEdit = nullptr;
  QLineEdit *m_stationNoEdit = nullptr;
  QLineEdit *m_tftpRootEdit = nullptr;
  QComboBox *m_profileCombo = nullptr;
  QComboBox *m_snCombo = nullptr;
  QComboBox *m_macCombo = nullptr;
  QLabel *m_snDetail = nullptr;
  QLabel *m_macDetail = nullptr;
  QComboBox *m_firmwareCombo = nullptr;
  QLineEdit *m_productTypeEdit = nullptr;
  QLineEdit *m_moduleTypeEdit = nullptr;
  QLineEdit *m_dtsTypeEdit = nullptr;
  QComboBox *m_restoreDtsCombo = nullptr;
  QPushButton *m_startButton = nullptr;
  QPushButton *m_newTaskButton = nullptr;
  QPushButton *m_refreshButton = nullptr;
  QLabel *m_serialTip = nullptr;
  QLabel *m_flashTip = nullptr;

  QWidget *m_prepareCard = nullptr;
  QPushButton *m_prepToggle = nullptr;

  Card *m_tasksCard = nullptr;
  DataTable *m_taskTable = nullptr;
  QLabel *m_tasksState = nullptr;
  QWidget *m_tftpPanel = nullptr;
  QLabel *m_tftpHead = nullptr;
  QVBoxLayout *m_tftpOrdersLayout = nullptr;
  QByteArray m_tftpLastJson;

  Card *m_statusCard = nullptr;
  QLabel *m_statusContext = nullptr;
  StatusTag *m_statusTag = nullptr;
  QPushButton *m_closeDetailButton = nullptr;
  QLabel *m_taskSummary = nullptr;
  QFrame *m_stepBox[6] = {};
  QLabel *m_stepTitle[6] = {};
  QLabel *m_stepDesc[6] = {};
  QLabel *m_progressLine = nullptr;
  QLabel *m_errorLabel = nullptr;
  QLabel *m_md5Label = nullptr;

  Card *m_testCard = nullptr;
  StatusTag *m_testTag = nullptr;
  QProgressBar *m_testBar = nullptr;
  QLabel *m_testStepLabel = nullptr;
  QLabel *m_testIdLabel = nullptr;

  Card *m_logCard = nullptr;
  QPlainTextEdit *m_logView = nullptr;

  // ---- 定时器 ----
  QTimer *m_taskTimer = nullptr;
  QTimer *m_detailTimer = nullptr;
  QTimer *m_flowTimer = nullptr;
  QTimer *m_interactionTimer = nullptr;
  QTimer *m_tftpTimer = nullptr;
  qint64 m_tftpLastGood = 0;

  // ---- 数据 ----
  ProductLine m_line = ProductLine::SM13;
  QJsonObject m_cfg;
  QJsonObject m_rules;
  QJsonArray m_firmwareItems;
  QJsonArray m_poolSn;
  QJsonArray m_poolMac;
  QJsonObject m_pickedSn;
  QJsonObject m_pickedMac;
  QStringList m_profiles;
  QStringList m_restoreDts;

  struct TaskRowUi {
    QString taskId;
    QPointer<QWidget> stationHost;
    QPointer<QLabel> stationName;
    QPointer<QLabel> stationIp;
    QPointer<QWidget> orderHost;
    QPointer<QLabel> woLabel;
    QPointer<QLabel> idhLabel;
    QPointer<QWidget> statusHost;
    QPointer<StatusTag> statusTag;
    QPointer<ElidedLabel> progressLabel;
    QPointer<QWidget> stepHost;
    QPointer<QLabel> stepLabel;
    QPointer<QProgressBar> tftpBar;
    QPointer<QLabel> tftpNum;
    QPointer<QWidget> opsHost;
    QString opsKey;
  };
  QVector<TaskRowUi> m_taskRows;
  QStringList m_taskRowIds;
  QJsonArray m_tasks;
  QJsonObject m_taskDetail;
  QJsonObject m_taskFlow;
  QJsonObject m_detailTest;
  QJsonObject m_flow;
  QJsonObject m_flowTest;

  QString m_detailTaskId;
  QString m_lastFlowStatus;
  QByteArray m_lastTasksJson;
  QString m_logContext;
  QStringList m_logShown;
  bool m_logPlaceholder = false;

  QJsonArray m_interactionQueue;
  QSet<QString> m_handledInteractions;

  bool m_active = false;
  bool m_tasksLoaded = false;
  bool m_poolsLoaded = false;
  bool m_interactionBusy = false;
  bool m_interactionDialogOpen = false;
};
