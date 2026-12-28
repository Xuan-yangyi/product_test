#include "ui/platform_shell_dialog.h"

#include "ui/shell_audit.h"
#include "ui/theme.h"

#include <QApplication>
#include <QCheckBox>
#include <QClipboard>
#include <QCloseEvent>
#include <QDir>
#include <QFile>
#include <QHBoxLayout>
#include <QInputDialog>
#include <QKeyEvent>
#include <QLabel>
#include <QLineEdit>
#include <QMessageBox>
#include <QMetaObject>
#include <QMouseEvent>
#include <QNetworkInterface>
#include <QProcessEnvironment>
#include <QPushButton>
#include <QSignalBlocker>
#include <QSocketNotifier>
#include <QStandardPaths>
#include <QTextCodec>
#include <QTimer>
#include <QVBoxLayout>

#include <pty.h>
#include <sys/ioctl.h>
#include <termios.h>
#include <unistd.h>
#include <utmp.h>

#include <functional>
#include <qtermwidget.h>
namespace {

QString detectLocalIp() {
  for (const QNetworkInterface &iface : QNetworkInterface::allInterfaces()) {
    if (iface.flags().testFlag(QNetworkInterface::IsLoopBack)) continue;
    if (!iface.flags().testFlag(QNetworkInterface::IsUp)) continue;
    for (const QNetworkAddressEntry &entry : iface.addressEntries()) {
      if (entry.ip().protocol() == QAbstractSocket::IPv4Protocol)
        return entry.ip().toString();
    }
  }
  return QStringLiteral("127.0.0.1");
}

QString currentUser() {
  const QString user = qEnvironmentVariable("USER");
  return user.isEmpty() ? QStringLiteral("linaro") : user;
}

int countPasteLines(const QString &text) {
  int lines = 0;
  for (const QString &line : text.split(QLatin1Char('\n'))) {
    if (!line.trimmed().isEmpty()) ++lines;
  }
  return lines;
}

QObject *findSession(QTermWidget *term) {
  if (!term) return nullptr;
  for (QObject *child : term->children()) {
    if (QByteArray(child->metaObject()->className()).contains("Session"))
      return child;
  }
  return nullptr;
}

// 复用 B1（feature/shell-terminal）终端层做法：
// 选中即复制（EGLFS 没有 PRIMARY selection，鼠标释放时写入应用内剪贴板）。
class ShellTerm : public QTermWidget {
 public:
  explicit ShellTerm(QWidget *parent) : QTermWidget(0, parent) {}

 protected:
  void mouseReleaseEvent(QMouseEvent *event) override {
    QTermWidget::mouseReleaseEvent(event);
    if (!selectedText().isEmpty()) copyClipboard();
  }
};

}  // namespace

// QProcess 子类：在 fork 出来的子进程里把 stdin/stdout/stderr 接到 PTY slave，
// 等价于 forkpty（openpty + login_tty）。父进程持有 master fd 做读写。
class ShellProcess : public QProcess {
 public:
  explicit ShellProcess(QObject *parent = nullptr) : QProcess(parent) {}

  bool openPty(int cols, int rows) {
    struct winsize ws {};
    ws.ws_row = static_cast<unsigned short>(qMax(5, rows));
    ws.ws_col = static_cast<unsigned short>(qMax(20, cols));
    if (openpty(&m_master, &m_slave, nullptr, nullptr, &ws) != 0) return false;
    return true;
  }

  void closeParentSlave() {
    if (m_slave >= 0) {
      ::close(m_slave);
      m_slave = -1;
    }
  }

  void closePty() {
    closeParentSlave();
    if (m_master >= 0) {
      ::close(m_master);
      m_master = -1;
    }
  }

  void resizePty(int cols, int rows) {
    if (m_master < 0) return;
    struct winsize ws {};
    ws.ws_row = static_cast<unsigned short>(qMax(5, rows));
    ws.ws_col = static_cast<unsigned short>(qMax(20, cols));
    ioctl(m_master, TIOCSWINSZ, &ws);
  }

  int masterFd() const { return m_master; }

 protected:
  void setupChildProcess() override {
    // 子进程：关闭 master，把 slave 接到 0/1/2 并 setsid（login_tty）。
    if (m_master >= 0) ::close(m_master);
    if (m_slave >= 0) login_tty(m_slave);
  }

 private:
  int m_master = -1;
  int m_slave = -1;
};

PlatformShellDialog::PlatformShellDialog(const QString &operatorName,
                                         const QString &logDir,
                                         const QString &workingDir,
                                         QWidget *parent)
    : QDialog(parent),
      m_operator(operatorName.isEmpty() ? currentUser() : operatorName),
      m_workDir(workingDir.isEmpty() ? QStringLiteral("/data/product_test")
                                     : workingDir),
      m_audit(new ShellAudit(logDir)) {
  setWindowTitle(
      QStringLiteral("平台终端 - %1（%2）").arg(detectLocalIp(), m_operator));
  resize(1100, 720);
  setWindowFlags(windowFlags() | Qt::Window);
  setStyleSheet(QStringLiteral("QDialog { background-color:%1; color:%2; }")
                    .arg(QString::fromLatin1(Theme::BgPrimary),
                         QString::fromLatin1(Theme::TextPrimary)));

  auto *root = new QVBoxLayout(this);
  root->setContentsMargins(10, 10, 10, 10);
  root->setSpacing(8);

  auto *head = new QHBoxLayout();
  auto *title = new QLabel(
      QStringLiteral("平台终端（本机 Shell）  IP：%1  用户：%2  目录：%3")
          .arg(detectLocalIp(), m_operator, m_workDir),
      this);
  head->addWidget(title, 1);
  m_rootCheck = new QCheckBox(QStringLiteral("以 root 打开（sudo -i）"), this);
  m_rootCheck->setObjectName(QStringLiteral("rootCheck"));
  m_rootCheck->setChecked(false);
  head->addWidget(m_rootCheck);
  m_restart = new QPushButton(QStringLiteral("重开终端"), this);
  head->addWidget(m_restart);
  root->addLayout(head);

  m_banner = new QLabel(
      QStringLiteral("⚠ 调试/售后专用：此终端直接操作平台本机（%1），所有输入会写入审计日志"
                     "（敏感关键字自动打码）；误操作可能影响平台数据，请谨慎执行。")
          .arg(m_workDir),
      this);
  m_banner->setObjectName(QStringLiteral("warningBanner"));
  m_banner->setWordWrap(true);
  m_banner->setStyleSheet(QStringLiteral(
      "background-color:#7a1f1f; color:#ffffff; border:1px solid #f56c6c;"
      "border-radius:4px; padding:8px; font-weight:bold;"));
  root->addWidget(m_banner);

  m_status = new QLabel(QStringLiteral("未连接"), this);
  m_status->setObjectName(QStringLiteral("statusLabel"));
  m_status->setWordWrap(true);
  root->addWidget(m_status);

  m_term = new ShellTerm(this);
  m_term->setHistorySize(5000);
  m_term->setColorScheme(QStringLiteral("WhiteOnBlack"));
  QFont font(QStringLiteral("Noto Sans Mono CJK SC"));
  font.setStyleHint(QFont::Monospace);
  font.setPointSize(11);
  m_term->setTerminalFont(font);
  QTextCodec *utf8 = QTextCodec::codecForName("UTF-8");
  if (utf8) m_term->setTextCodec(utf8);
  m_term->setConfirmMultilinePaste(false);
  m_term->installEventFilter(this);
  if (m_term->focusProxy()) m_term->focusProxy()->installEventFilter(this);
  root->addWidget(m_term, 1);
  m_term->startTerminalTeletype();
  // QApplication::notify 是唯一能稳定看到 QTermWidget 内部按键的入口
  // （focusProxy 的按键在部分平台/离屏模式下不先经过上层 eventFilter）。
  qApp->installEventFilter(this);

  // 键盘/粘贴输入经 sendData 写出到 PTY；同时做行级审计。
  connect(m_term, &QTermWidget::sendData, this,
          [this](const char *data, int len) { handleInput(data, len); });

  // 快捷键：Ctrl+C 不拦截，保持 SIGINT；复制/粘贴用带修饰键组合。
  // 按键统一在 eventFilter 里拦截（QTermWidget 内部 TerminalDisplay 不经过
  // QShortcut 的快捷键分发，尤其在离屏/无窗口管理器环境下）。

  m_hint = new QLabel(
      QStringLiteral("Ctrl+C=SIGINT；Ctrl+Shift+C 复制，Ctrl+Shift+V / Shift+Insert 粘贴"
                     "（≥3 行先确认）；关闭窗口会二次确认。审计：%1")
          .arg(m_audit->logPathForDate()),
      this);
  m_hint->setWordWrap(true);
  m_hint->setStyleSheet(QStringLiteral("color:%1;").arg(
      QString::fromLatin1(Theme::TextSecondary)));
  root->addWidget(m_hint);

  auto *bottom = new QHBoxLayout();
  bottom->addStretch(1);
  auto *close = new QPushButton(QStringLiteral("关闭终端"), this);
  bottom->addWidget(close);
  root->addLayout(bottom);
  connect(close, &QPushButton::clicked, this, &QDialog::close);
  connect(m_restart, &QPushButton::clicked, this, &PlatformShellDialog::startShell);
  connect(m_rootCheck, &QCheckBox::toggled, this,
          [this](bool checked) { onRootToggled(checked); });

  QTimer::singleShot(0, this, &PlatformShellDialog::startShell);
}

PlatformShellDialog::~PlatformShellDialog() {
  if (qApp) qApp->removeEventFilter(this);
  stopShell();
  cleanupAskpass();
  delete m_audit;
  m_audit = nullptr;
}

bool PlatformShellDialog::isShellRunning() const {
  return m_proc && m_proc->state() != QProcess::NotRunning;
}

QString PlatformShellDialog::statusText() const {
  return m_status ? m_status->text() : QString();
}

QString PlatformShellDialog::bannerText() const {
  return m_banner ? m_banner->text() : QString();
}

QString PlatformShellDialog::auditLogPath() const {
  return m_audit ? m_audit->logPathForDate() : QString();
}

bool PlatformShellDialog::rootMode() const {
  return m_rootCheck && m_rootCheck->isChecked();
}

void PlatformShellDialog::cleanupAskpass() {
  if (!m_askpassPath.isEmpty()) {
    QFile::remove(m_askpassPath);
    m_askpassPath.clear();
  }
}

void PlatformShellDialog::setStatus(const QString &text, bool error) {
  if (!m_status) return;
  m_status->setText(text);
  m_status->setStyleSheet(
      error ? QStringLiteral("color:%1;").arg(QString::fromLatin1(Theme::Danger))
            : QStringLiteral("color:%1;").arg(QString::fromLatin1(Theme::Success)));
}

void PlatformShellDialog::onRootToggled(bool checked) {
  if (checked) {
    bool ok = false;
    const QString pwd = QInputDialog::getText(
        this, QStringLiteral("以 root 打开"),
        QStringLiteral("输入 sudo 密码（仅本次会话内存使用，不落盘）："),
        QLineEdit::Password, QString(), &ok);
    if (!ok || pwd.isEmpty()) {
      const QSignalBlocker blocker(m_rootCheck);
      m_rootCheck->setChecked(false);
      m_sudoPassword.clear();
      return;
    }
    m_sudoPassword = pwd;
  } else {
    m_sudoPassword.clear();
  }
  if (isShellRunning()) startShell();
}

bool PlatformShellDialog::pasteText(const QString &text, bool confirmed) {
  if (text.isEmpty()) return false;
  const int lines = countPasteLines(text);
  if (lines >= 3 && !confirmed) {
    const QMessageBox::StandardButton answer = QMessageBox::question(
        this, QStringLiteral("粘贴确认"),
        QStringLiteral("将粘贴 %1 行命令，可能立即执行，继续？").arg(lines),
        QMessageBox::Yes | QMessageBox::No, QMessageBox::No);
    if (answer != QMessageBox::Yes) return false;
  }
  if (!isShellRunning()) return false;
  QString normalized = text;
  normalized.replace(QStringLiteral("\r\n"), QStringLiteral("\n"));
  normalized.replace(QLatin1Char('\n'), QLatin1Char('\r'));
  const QByteArray bytes = normalized.toUtf8();
  handleInput(bytes.constData(), bytes.size());
  return true;
}

void PlatformShellDialog::startShell() {
  stopShell();
  cleanupAskpass();

  bool asRoot = rootMode();
  if (asRoot && m_sudoPassword.isEmpty()) {
    bool ok = false;
    const QString pwd = QInputDialog::getText(
        this, QStringLiteral("以 root 打开"),
        QStringLiteral("输入 sudo 密码（仅本次会话内存使用，不落盘）："),
        QLineEdit::Password, QString(), &ok);
    if (!ok || pwd.isEmpty()) {
      asRoot = false;
      const QSignalBlocker blocker(m_rootCheck);
      m_rootCheck->setChecked(false);
    } else {
      m_sudoPassword = pwd;
    }
  }

  QString program = QStringLiteral("/bin/bash");
  QStringList args {QStringLiteral("-i")};
  QProcessEnvironment env = QProcessEnvironment::systemEnvironment();
  env.insert(QStringLiteral("TERM"), QStringLiteral("xterm-256color"));
  env.insert(QStringLiteral("LANG"), QStringLiteral("C.UTF-8"));
  if (asRoot) {
    // sudo -i + askpass：密码只经子进程环境传给一次性脚本，不进 argv/不落盘。
    m_askpassPath =
        QDir::tempPath() + QStringLiteral("/pt-platform-shell-askpass-%1.sh")
                               .arg(QCoreApplication::applicationPid());
    QFile f(m_askpassPath);
    if (f.open(QIODevice::WriteOnly | QIODevice::Truncate)) {
      f.write("#!/bin/sh\nprintf '%s\\n' \"$PT_SHELL_PASSWORD\"\n");
      f.close();
      QFile::setPermissions(m_askpassPath, QFile::ReadOwner | QFile::WriteOwner |
                                                QFile::ExeOwner);
      env.insert(QStringLiteral("SUDO_ASKPASS"), m_askpassPath);
      env.insert(QStringLiteral("PT_SHELL_PASSWORD"), m_sudoPassword);
    } else {
      setStatus(QStringLiteral("启动失败：无法创建 askpass 辅助脚本"), true);
      return;
    }
    program = QStandardPaths::findExecutable(QStringLiteral("sudo"));
    if (program.isEmpty()) program = QStringLiteral("/usr/bin/sudo");
    args = QStringList {QStringLiteral("-A"), QStringLiteral("-i")};
  }

  m_proc = new ShellProcess(this);
  const int cols = m_term ? qMax(20, m_term->screenColumnsCount()) : 100;
  const int rows = m_term ? qMax(5, m_term->screenLinesCount()) : 30;
  if (!m_proc->openPty(cols, rows)) {
    setStatus(QStringLiteral("启动失败：无法创建 PTY（openpty）"), true);
    m_proc->deleteLater();
    m_proc = nullptr;
    cleanupAskpass();
    return;
  }
  m_proc->setProgram(program);
  m_proc->setArguments(args);
  m_proc->setProcessEnvironment(env);
  bool dirMissing = false;
  if (QDir(m_workDir).exists()) {
    m_proc->setWorkingDirectory(m_workDir);
  } else {
    dirMissing = true;
    setStatus(QStringLiteral("目录不存在，使用当前目录：%1（期望 %2）")
                  .arg(QDir::currentPath(), m_workDir),
              true);
  }

  connect(m_proc,
          QOverload<int, QProcess::ExitStatus>::of(&QProcess::finished), this,
          [this](int exitCode, QProcess::ExitStatus status) {
            if (m_exitReported) return;
            m_exitReported = true;
            if (m_audit) {
              ShellAudit::Entry e;
              e.command = QStringLiteral("## 终端退出（exit=%1）").arg(exitCode);
              e.root = rootMode();
              e.operatorName = m_operator;
              m_audit->writeLine(e);
            }
            if (status == QProcess::NormalExit)
              setStatus(QStringLiteral("已退出（退出码 %1）").arg(exitCode));
            else
              setStatus(QStringLiteral("已退出（异常终止）"), true);
            cleanupAskpass();
          });
  connect(m_proc, &QProcess::errorOccurred, this,
          [this](QProcess::ProcessError err) {
            if (err == QProcess::FailedToStart)
              setStatus(QStringLiteral("启动失败：%1")
                            .arg(m_proc ? m_proc->errorString() : QString()),
                        true);
          });

  m_exitReported = false;
  m_pendingInput.clear();
  if (m_term) {
    m_term->setSelectionStart(-1, -1);
    m_term->setSelectionEnd(-1, -1);
    m_term->clear();
  }
  m_proc->start();
  if (!m_proc->waitForStarted(3000)) {
    setStatus(QStringLiteral("启动失败：%1").arg(m_proc->errorString()), true);
    m_proc->disconnect(this);
    m_proc->closePty();
    m_proc->deleteLater();
    m_proc = nullptr;
    cleanupAskpass();
    return;
  }
  // 父进程关掉 slave 端，仅保留 master。
  m_proc->closeParentSlave();
  const int master = m_proc->masterFd();
  if (master < 0) {
    setStatus(QStringLiteral("启动失败：PTY master 无效"), true);
    stopShell();
    cleanupAskpass();
    return;
  }
  m_notifier = new QSocketNotifier(master, QSocketNotifier::Read, this);
  connect(m_notifier, &QSocketNotifier::activated, this, [this](int) {
    if (!m_proc || m_proc->masterFd() < 0) return;
    char buf[8192];
    const ssize_t n = ::read(m_proc->masterFd(), buf, sizeof(buf));
    if (n > 0) handleOutput(buf, static_cast<int>(n));
  });

  if (!dirMissing) {
    setStatus(QStringLiteral("已连接%1：%2 %3（用户 %4，目录 %5）")
                  .arg(asRoot ? QStringLiteral("（root）") : QString(), program,
                       args.join(QLatin1Char(' ')),
                       asRoot ? QStringLiteral("root") : m_operator, m_workDir));
  }
  if (m_term) m_term->setFocus();
  updatePtySize();
}

void PlatformShellDialog::stopShell() {
  if (m_notifier) {
    m_notifier->disconnect(this);
    m_notifier->deleteLater();
    m_notifier = nullptr;
  }
  if (m_proc) {
    m_proc->disconnect(this);
    if (m_proc->state() != QProcess::NotRunning) {
      m_proc->terminate();
      if (!m_proc->waitForFinished(300)) m_proc->kill();
      m_proc->waitForFinished(300);
    }
    m_proc->closePty();
    m_proc->deleteLater();
    m_proc = nullptr;
  }
}

void PlatformShellDialog::writePty(const char *data, int len) {
  if (!data || len <= 0 || !m_proc || m_proc->masterFd() < 0) return;
  const char *p = data;
  int remaining = len;
  while (remaining > 0) {
    const ssize_t n =
        ::write(m_proc->masterFd(), p, static_cast<size_t>(remaining));
    if (n <= 0) break;
    p += n;
    remaining -= static_cast<int>(n);
  }
}

void PlatformShellDialog::handleOutput(const char *data, int len) {
  if (!m_term || !data || len <= 0) return;
  QObject *session = findSession(m_term);
  if (session) {
    QMetaObject::invokeMethod(session, "onReceiveBlock", Qt::DirectConnection,
                              Q_ARG(const char *, data), Q_ARG(int, len));
  }
}

void PlatformShellDialog::handleInput(const char *data, int len) {
  if (!data || len <= 0) return;
  // 先写 PTY（实时交互），再做行级审计（不影响终端）。
  writePty(data, len);

  const QString text = QString::fromUtf8(data, len);
  for (int i = 0; i < text.size(); ++i) {
    const QChar ch = text.at(i);
    const ushort u = ch.unicode();
    if (u == 0x1b) {
      // 跳过 CSI/SS3 序列（方向键/功能键/括号粘贴标记等）
      if (i + 1 < text.size() && (text.at(i + 1) == QLatin1Char('[') ||
                                  text.at(i + 1) == QLatin1Char('O'))) {
        i += 2;
        while (i < text.size()) {
          const ushort c = text.at(i).unicode();
          if (c >= 0x40 && c <= 0x7e) break;
          ++i;
        }
      } else {
        ++i;
      }
      continue;
    }
    if (u == '\r' || u == '\n') {
      auditLine(m_pendingInput);
      m_pendingInput.clear();
    } else if (u == 0x08 || u == 0x7f) {
      if (!m_pendingInput.isEmpty()) m_pendingInput.chop(1);
    } else if (u == 0x03 || u == 0x04 || u == 0x15) {
      // Ctrl+C / Ctrl+D / Ctrl+U：丢弃当前未完成行（不审计）
      m_pendingInput.clear();
    } else if (u >= 0x20) {
      m_pendingInput.append(ch);
    }
  }
}

void PlatformShellDialog::auditLine(const QString &line) {
  const QString cmd = line.trimmed();
  if (cmd.isEmpty() || !m_audit) return;
  ShellAudit::Entry entry;
  entry.command = cmd;
  entry.root = rootMode();
  entry.operatorName = m_operator;
  m_audit->writeLine(entry);  // 写失败仅 stderr 提示，不阻断终端
}

void PlatformShellDialog::updatePtySize() {
  if (!m_proc || !m_term || m_proc->masterFd() < 0) return;
  const int cols = qMax(20, m_term->screenColumnsCount());
  const int rows = qMax(5, m_term->screenLinesCount());
  m_proc->resizePty(cols, rows);
}

void PlatformShellDialog::resizeEvent(QResizeEvent *event) {
  QDialog::resizeEvent(event);
  updatePtySize();
}

bool PlatformShellDialog::eventFilter(QObject *watched, QEvent *event) {
  if (watched == m_term && event->type() == QEvent::Resize) {
    // QTermWidget 先更新行列数，事件循环下一拍再同步 PTY 窗口大小。
    QTimer::singleShot(0, this, [this]() { updatePtySize(); });
    return false;
  }
  const bool terminalWidget =
      watched == m_term || (m_term && watched == m_term->focusProxy());
  if (terminalWidget && event->type() == QEvent::KeyPress) {
    auto *ke = static_cast<QKeyEvent *>(event);
    const Qt::KeyboardModifiers mods =
        ke->modifiers() & (Qt::ControlModifier | Qt::ShiftModifier);
    if (mods == (Qt::ControlModifier | Qt::ShiftModifier) &&
        ke->key() == Qt::Key_C) {
      if (m_term) m_term->copyClipboard();
      return true;
    }
    if ((mods == (Qt::ControlModifier | Qt::ShiftModifier) &&
         ke->key() == Qt::Key_V) ||
        (mods == Qt::ShiftModifier && ke->key() == Qt::Key_Insert)) {
      const QString text = QApplication::clipboard()->text();
      if (!text.isEmpty()) pasteText(text, false);
      return true;
    }
    // Ctrl+C 不拦截，交给 QTermWidget 发出 \x03=SIGINT。
  }
  return QDialog::eventFilter(watched, event);
}

void PlatformShellDialog::closeEvent(QCloseEvent *event) {
  if (isShellRunning()) {
    const QMessageBox::StandardButton answer = QMessageBox::question(
        this, QStringLiteral("确认关闭"),
        QStringLiteral("平台终端仍在运行，关闭会结束当前 shell 会话。确定关闭？"),
        QMessageBox::Yes | QMessageBox::No, QMessageBox::No);
    if (answer != QMessageBox::Yes) {
      event->ignore();
      return;
    }
  }
  stopShell();
  event->accept();
}

void PlatformShellDialog::reject() {
  if (isShellRunning()) {
    const QMessageBox::StandardButton answer = QMessageBox::question(
        this, QStringLiteral("确认关闭"),
        QStringLiteral("平台终端仍在运行，关闭会结束当前 shell 会话。确定关闭？"),
        QMessageBox::Yes | QMessageBox::No, QMessageBox::No);
    if (answer != QMessageBox::Yes) return;
  }
  stopShell();
  QDialog::reject();
}
