#pragma once

#include <QDialog>
#include <QString>

class ApiClient;
class QCheckBox;
class QComboBox;
class QLabel;
class QPlainTextEdit;
class QProgressBar;
class QPushButton;
class QTimer;

// 串口监视：实时显示 DUT UART 打印（P1/P2）。
// 端口按 by-id 优先，界面显示 ttyUSBn 别名；会话由本窗口持有，关闭即释放。
// 勾选「监视启动」后由后端按关键字推导启动进度，并对无输出/U-Boot 卡住判失败。
class SerialMonitorDialog : public QDialog {
  Q_OBJECT
 public:
  explicit SerialMonitorDialog(ApiClient *api, QWidget *parent = nullptr);
  ~SerialMonitorDialog() override;

 protected:
  void closeEvent(QCloseEvent *event) override;

 private:
  void loadPorts();
  void startMonitor();
  void stopMonitor();
  void pollTail();
  void appendText(const QString &text);
  void saveLog();
  void applyProgress(const QJsonObject &progress);
  void resetProgress();

  ApiClient *m_api = nullptr;
  QComboBox *m_port = nullptr;
  QComboBox *m_baud = nullptr;
  QPushButton *m_toggle = nullptr;
  QPushButton *m_clear = nullptr;
  QPushButton *m_save = nullptr;
  QCheckBox *m_follow = nullptr;
  QCheckBox *m_watchBoot = nullptr;
  QPlainTextEdit *m_log = nullptr;
  QLabel *m_status = nullptr;
  QProgressBar *m_bootBar = nullptr;
  QLabel *m_bootLabel = nullptr;
  QProgressBar *m_caseBar = nullptr;
  QLabel *m_caseLabel = nullptr;
  QTimer *m_timer = nullptr;

  QString m_session;
  qint64 m_offset = 0;
  bool m_running = false;
};
