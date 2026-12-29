#pragma once

#include <QHash>
#include <QJsonObject>
#include <QStringList>
#include <QVector>

#include <functional>

#include "pages/page_widget.h"

class Card;
class DataTable;
class EmptyState;
class LoopTimingChart;
class QCheckBox;
class QComboBox;
class QDialog;
class QGridLayout;
class QJsonDocument;
class QLabel;
class QLineEdit;
class QProgressBar;
class QPushButton;
class QSpinBox;
class QStackedWidget;
class QTimer;
class QVBoxLayout;
class StatusTag;
class AgingMetricsChart;

// 老化测试 page, mirroring frontend/src/views/ClusterAgingView.vue.
class AgingPage : public PageWidget {
  Q_OBJECT

 public:
  explicit AgingPage(ApiClient *api, QWidget *parent = nullptr);

  void activate() override;
  void deactivate() override;
  void onProductLineChanged(ProductLine line) override;

 private:
  using ScanDone =
      std::function<void(const QVector<QJsonObject> &, const QString &)>;

  struct NodeUi {
    QString testId;
    QString ip;
    StatusTag *status = nullptr;
    QLabel *identity = nullptr;
    QLabel *round = nullptr;
    QLabel *result = nullptr;
    QLabel *temperature = nullptr;
    QLabel *step = nullptr;
    QProgressBar *upload = nullptr;
    QLabel *uploadText = nullptr;
    QLabel *error = nullptr;
    QPushButton *start = nullptr;
    QPushButton *stop = nullptr;
    QPushButton *resume = nullptr;
    QPushButton *chart = nullptr;
    QPushButton *ai = nullptr;
    QPushButton *shell = nullptr;
    QPushButton *ssh = nullptr;
    QPushButton *reage = nullptr;
  };

  struct ClusterUi {
    QString clusterId;
    QString status;
    Card *card = nullptr;
    StatusTag *statusTag = nullptr;
    QLabel *summary = nullptr;
    QPushButton *refresh = nullptr;
    QPushButton *reage = nullptr;
    QPushButton *stop = nullptr;
    QPushButton *resume = nullptr;
    QPushButton *dismiss = nullptr;
    QWidget *nodeHost = nullptr;
    QGridLayout *nodeGrid = nullptr;
    QVector<NodeUi> nodes;
  };

  void buildUi();
  void attachActions();

  bool isCv84x6() const;
  QString productModelOf(ProductLine line) const;
  static bool parseIp(const QString &text, quint32 *value);
  static QString ipToString(quint32 value);
  void updateParamsForLine();

  void scanIpRange();
  void beginScan(quint32 first, quint32 last, bool light, ScanDone done);
  void scanNextBatch();
  void rebuildDeviceTable();
  QStringList checkedIps() const;
  void toggleSelectAll();

  void startCluster();
  void loadExistingClusters();
  void refreshAllClusters();
  void refreshSingleCluster(const QString &clusterId);
  void addClusterCard(const QString &clusterId, const QJsonObject &detail);
  void applyClusterDetail(ClusterUi *cluster, const QJsonObject &detail);
  void removeClusterCard(const QString &clusterId);
  void stopCluster(const QString &clusterId);
  void resumeCluster(const QString &clusterId, QPushButton *button = nullptr);
  void reageCluster(const QString &clusterId, const QStringList &ips);
  void openSshDialog(const QString &ip, const QString &model,
                     const QString &deviceSn);
  void openShellDialog(const QString &ip, const QString &model,
                       const QString &deviceSn);
  void openAgingAiDialog(const QString &testId, const QString &ip);
  void openHistoryDialog();
  void dismissCluster(const QString &clusterId);
  void nodeStart(const QString &testId, QPushButton *button = nullptr);
  void nodeStop(const QString &testId, QPushButton *button = nullptr);
  void updateClusterEmptyState();
  void updateButtons();

  void selectChartNode(const QString &testId, const QString &ip);
  void refreshCharts();
  void applyMetrics(const QJsonDocument &doc);
  void applyTemperature(const QJsonDocument &doc, bool fallback = true);
  void fallbackToTemperature(const QString &testId);
  void applyLoopTiming(const QJsonDocument &doc);
  void refreshNodeMetricLabels(const QString &testId);

  ProductLine m_line = ProductLine::SM13;
  bool m_active = false;

  QLineEdit *m_startIp = nullptr;
  QLineEdit *m_endIp = nullptr;
  QPushButton *m_scanButton = nullptr;
  QLabel *m_scanHint = nullptr;

  Card *m_deviceCard = nullptr;
  DataTable *m_deviceTable = nullptr;
  EmptyState *m_deviceEmpty = nullptr;
  QPushButton *m_selectAllButton = nullptr;

  QSpinBox *m_agingValue = nullptr;
  QComboBox *m_agingUnit = nullptr;
  QSpinBox *m_loop = nullptr;
  QSpinBox *m_reboot = nullptr;
  QCheckBox *m_writeOem = nullptr;
  QPushButton *m_startButton = nullptr;
  QPushButton *m_historyButton = nullptr;
  QLabel *m_paramsHint = nullptr;

  Card *m_clusterCard = nullptr;
  QWidget *m_clusterHost = nullptr;
  QVBoxLayout *m_clusterLayout = nullptr;
  EmptyState *m_clusterEmpty = nullptr;

  Card *m_chartCard = nullptr;
  QDialog *m_chartDialog = nullptr;
  QLabel *m_chartTitle = nullptr;
  QStackedWidget *m_tempStack = nullptr;
  AgingMetricsChart *m_tempChart = nullptr;
  EmptyState *m_tempEmpty = nullptr;
  QLabel *m_tempSummary = nullptr;
  QStackedWidget *m_loopStack = nullptr;
  LoopTimingChart *m_loopChart = nullptr;
  EmptyState *m_loopEmpty = nullptr;
  QLabel *m_loopSummary = nullptr;

  QTimer *m_clusterTimer = nullptr;
  QTimer *m_chartTimer = nullptr;

  QVector<QJsonObject> m_devices;
  QVector<ClusterUi *> m_clusters;
  QHash<QString, ClusterUi *> m_clusterById;

  QString m_deviceMessage = QStringLiteral("尚未扫描设备");
  QString m_clusterMessage = QStringLiteral("暂无集群任务");
  QString m_chartTestId;
  QString m_chartIp;
  QHash<QString, QJsonObject> m_latestMetricSample;

  int m_scanSession = 0;
  int m_scanNext = 0;
  int m_scanLast = 0;
  bool m_scanLight = false;
  bool m_scanning = false;
  bool m_starting = false;

  QVector<QJsonObject> m_scanResults;
  ScanDone m_scanDone;
};
