#pragma once

#include <QCheckBox>
#include <QHash>
#include <QJsonArray>
#include <QJsonObject>
#include <QPlainTextEdit>
#include <QPointer>
#include <QSet>
#include <QStringList>
#include <QVector>

#include "ui/widgets.h"

#include <functional>

#include "pages/page_widget.h"

class Card;
class DataTable;
class EmptyState;
class QComboBox;
class QGridLayout;
class QLabel;
class QLineEdit;
class QProgressBar;
class QPushButton;
class QResizeEvent;
class QTabWidget;
class QTimer;
class QVBoxLayout;

// 接口测试 page, mirroring frontend/src/views/InterfaceTestView.vue on top of
// the REST API used by the Vue console.
class InterfacePage : public PageWidget {
  Q_OBJECT

 public:
  explicit InterfacePage(ApiClient *api, QWidget *parent = nullptr);

  void activate() override;
  void deactivate() override;
  void setParams(const QJsonObject &params) override;
  void onProductLineChanged(ProductLine line) override;

 protected:
  void resizeEvent(QResizeEvent *event) override;

 private:
  using ScanDone =
      std::function<void(const QVector<QJsonObject> &, const QString &)>;

  void buildUi();
  void attachActions();
  void buildLoopCard(QVBoxLayout *layout);
  void loadLoopTasks(QPushButton *button = nullptr);
  void applyLoopTasks(const QJsonArray &items);
  void rebuildLoopTable(const QJsonArray &items);
  void updateLoopRow(int row, const QJsonObject &task);
  void ensureLoopRowWidgets(int row);
  void rebuildLoopRowOps(int row, const QJsonObject &task);
  void applyLoopTaskUpdate(const QJsonObject &task);
  void loadTftpProgress();
  void loopAction(const QString &action, QPushButton *button = nullptr,
                  const QString &taskId = QString());
  void loopDelete();
  void loopDefective();
  void loopForceRelease();
  void showLoopTest();
  QString selectedLoopId() const;
  int loopRowById(const QString &id) const;
  bool selectLoopTask(const QString &id);
  void maybePromptRelabel(const QJsonArray &items);

  bool isCv84x6() const;
  ProductLine currentLineFromDisk() const;
  QString productModelOf(ProductLine line) const;
  static bool parseIp(const QString &text, quint32 *value);
  static QString ipToString(quint32 value);

  void loadTestTypes();
  void loadTestCases();
  void loadProfiles();
  void loadProfileDts(const QString &name);
  void updateDtsUi();
  void openDtsDialog();

  void applyDhcpRange(bool dhcp);
  void updateAutoHint();
  void scanIpRange();
  void beginScan(quint32 first, quint32 last, bool light, ScanDone done);
  void scanNextBatch();

  void rebuildDeviceTable();
  void rebuildCaseChecks();
  void updateCaseCardVisibility();
  void updateCaseTitle();
  QJsonObject selectedTestOptions() const;
  bool hasEnabledTestCases() const;
  QStringList checkedIps() const;
  void toggleSelectAll();
  void setAllCases(bool enabled);
  void pollInteractions();
  void showNextInteraction();

  void startManualTests();
  void startAutoTests();
  void openOemBurnDialog();
  void stopAllTests(bool confirm = false);
  void startNextTest();
  void beginTest(const QString &ip);
  void pollCurrentTest();
  void pollTestLogs();
  void finishCurrentTest(const QString &status);
  void scheduleAutoTick(int milliseconds);
  void autoTick();
  void resetTestedRecords();
  void updateButtons();

  void setProgress(int percent, const QString &text);
  void appendLog(const QString &line);

  ProductLine m_line = ProductLine::SM13;
  bool m_active = false;

  QVBoxLayout *m_rootLayout = nullptr;
  QLabel *m_dtsLabel = nullptr;
  QPushButton *m_dtsButton = nullptr;

  QCheckBox *m_dhcp = nullptr;
  QLineEdit *m_startIp = nullptr;
  QLineEdit *m_endIp = nullptr;
  QPushButton *m_scanButton = nullptr;
  QLabel *m_scanHint = nullptr;

  QComboBox *m_profileCombo = nullptr;
  QComboBox *m_testTypeCombo = nullptr;
  QPushButton *m_resetButton = nullptr;
  QPushButton *m_autoStartButton = nullptr;
  QPushButton *m_autoStopButton = nullptr;
  QLabel *m_autoState = nullptr;
  QLabel *m_autoRange = nullptr;

  Card *m_loopCard = nullptr;
  DataTable *m_loopTable = nullptr;
  QLabel *m_loopHint = nullptr;
  QPushButton *m_loopRefresh = nullptr;
  QTimer *m_loopTimer = nullptr;
  QVector<QJsonObject> m_loopTasks;

  // 工位串口：状态列第二行显示启动/测试进度 + 下方按工位分 tab 的 log 面板（P3）
  struct LoopRowUi {
    QString taskId;
    QString serial;
    QPointer<QWidget> statusHost;
    QPointer<StatusTag> statusTag;
    QPointer<ElidedLabel> progressLabel;
    QPointer<QWidget> opsHost;
    QString opsKey;
  };
  struct SerialTabState {
    QString taskId;
    QString session;
    QString tailShown;
    bool ended = false;
    QPointer<QWidget> page;
    QPointer<QPlainTextEdit> log;
    QPointer<QCheckBox> follow;
    QString lastColor;
  };
  QVector<LoopRowUi> m_loopRows;
  QStringList m_loopRowIds;
  QTimer *m_serialTimer = nullptr;
  QTimer *m_serialFlushTimer = nullptr;
  QTabWidget *m_serialTabs = nullptr;
  QHash<QString, SerialTabState> m_serialTabsMap;
  QStringList m_serialTabOrder;
  bool m_syncingSerialSelection = false;
  QSet<QString> m_serialInFlight;
  QHash<QString, qint64> m_serialOffsets;
  QHash<QString, QJsonObject> m_serialProgress;  // 表格重建后立刻回填，避免闪回 0%
  QHash<QString, QString> m_serialPending;       // 合并追加：按 session 暂存，限频写入
  void pollSerial();
  void flushSerialPending();
  void syncSerialTabs(const QJsonArray &items);
  void selectSerialTabForTask(const QString &taskId);
  void updateLoopRowProgress(int row);
  int loopRowForSession(const QString &session) const;
  QString m_pendingLoopSelect;
  QSet<QString> m_relabelPrompted;

  Card *m_deviceCard = nullptr;
  DataTable *m_deviceTable = nullptr;
  EmptyState *m_deviceEmpty = nullptr;
  QPushButton *m_selectAllButton = nullptr;

  Card *m_casesCard = nullptr;
  QWidget *m_casesHost = nullptr;
  QGridLayout *m_casesGrid = nullptr;
  QLabel *m_casesState = nullptr;
  QCheckBox *m_writeOem = nullptr;
  QPushButton *m_oemButton = nullptr;
  QPushButton *m_startButton = nullptr;
  QPushButton *m_stopButton = nullptr;

  QProgressBar *m_progress = nullptr;
  QLabel *m_progressLabel = nullptr;
  QPlainTextEdit *m_log = nullptr;
  QTimer *m_pollTimer = nullptr;
  QTimer *m_autoTimer = nullptr;
  QTimer *m_interactTimer = nullptr;

  QVector<QJsonObject> m_devices;
  QVector<QJsonObject> m_cases;
  QVector<QCheckBox *> m_caseChecks;
  QSet<QString> m_tested;
  QStringList m_queue;

  QString m_currentTestId;
  QString m_currentIp;
  QString m_testType;
  QString m_productModel;
  QString m_profileName;
  QString m_currentDts;
  QLineEdit *m_woNoEdit = nullptr;
  QLineEdit *m_testCodeEdit = nullptr;
  QString m_lastLoggedStatus;
  QString m_deviceMessage = QStringLiteral("尚未扫描设备");
  // 实时日志增量拉取的游标：after_seq 之后的行才会追加，避免重复/漏行
  qint64 m_logSeq = 0;
  // 当前正在执行的脚本名（后端 current_step_name），只在变化时打一行日志
  QString m_runningStep;

  int m_loggedSteps = 0;
  int m_scanSession = 0;
  int m_progressPercent = 0;
  int m_scanNext = 0;
  int m_scanLast = 0;
  bool m_scanLight = false;
  bool m_scanning = false;
  bool m_autoMode = false;
  bool m_autoBusy = false;
  bool m_running = false;
  bool m_stopRequested = false;
  bool m_applyingCases = false;
  bool m_rebuildingDevices = false;
  bool m_interactBusy = false;
  bool m_interactDialogOpen = false;

  QVector<QJsonObject> m_interactQueue;
  QSet<QString> m_handledInteractions;

  QVector<QJsonObject> m_scanResults;
  ScanDone m_scanDone;
};
