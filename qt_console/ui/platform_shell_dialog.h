#pragma once

#include <QDialog>
#include <QProcess>
#include <QString>

class QCheckBox;
class QLabel;
class QPushButton;
class QTermWidget;
class QSocketNotifier;
class ShellAudit;
class ShellProcess;

// 平台终端（SE9 本机 Shell，T1–T6）：
// - QProcess + 真 PTY（openpty/login_tty，等价 forkpty）启动 /bin/bash -i；
// - QTermWidget 深色主题，scrollback 5000；
// - 红色警示横幅 + 状态栏（连接状态 / 退出码）；
// - 输入逐行审计到 <logDir>/<YYYYMMDD>.log，敏感关键字打码，写失败不阻断；
// - Ctrl+C=SIGINT、Ctrl+Shift+C/V、Shift+Insert；≥3 行粘贴确认；关闭二次确认；
// - 可选「以 root 打开」（默认关闭，弹密码后 sudo -i）。
class PlatformShellDialog : public QDialog {
  Q_OBJECT

 public:
  explicit PlatformShellDialog(const QString &operatorName = QString(),
                               const QString &logDir = QString(),
                               const QString &workingDir = QString(),
                               QWidget *parent = nullptr);
  ~PlatformShellDialog() override;

  // 测试/编排用：是否已启动 shell、是否运行中、可见横幅/状态文本。
  bool isShellRunning() const;
  QString statusText() const;
  QString bannerText() const;
  QString auditLogPath() const;
  bool rootMode() const;
  QTermWidget *terminal() const { return m_term; }
  QLabel *statusLabel() const { return m_status; }
  QLabel *bannerLabel() const { return m_banner; }
  QCheckBox *rootCheckBox() const { return m_rootCheck; }

  // 测试用：模拟一次粘贴（走同样的 ≥3 行确认逻辑）；不等于直接写 PTY 的快捷键路径。
  bool pasteText(const QString &text, bool confirmed = false);

  // 测试用：取/设当前审计行缓冲。
  QString pendingInput() const { return m_pendingInput; }

 public slots:
  void startShell();

 protected:
  void closeEvent(QCloseEvent *event) override;
  void reject() override;
  void resizeEvent(QResizeEvent *event) override;
  bool eventFilter(QObject *watched, QEvent *event) override;

 private:
  void stopShell();
  void handleOutput(const char *data, int len);
  void handleInput(const char *data, int len);
  void writePty(const char *data, int len);
  void updatePtySize();
  void setStatus(const QString &text, bool error = false);
  void auditLine(const QString &line);
  void onRootToggled(bool checked);
  void cleanupAskpass();

  QString m_operator;
  QString m_workDir;
  ShellAudit *m_audit = nullptr;
  ShellProcess *m_proc = nullptr;
  QTermWidget *m_term = nullptr;
  QSocketNotifier *m_notifier = nullptr;
  QLabel *m_banner = nullptr;
  QLabel *m_status = nullptr;
  QLabel *m_hint = nullptr;
  QCheckBox *m_rootCheck = nullptr;
  QPushButton *m_restart = nullptr;
  QString m_pendingInput;
  QString m_sudoPassword;   // 仅本次会话内存，不落盘
  QString m_askpassPath;
  bool m_exitReported = false;
};
