#include <QAbstractButton>
#include <QApplication>
#include <QCheckBox>
#include <QClipboard>
#include <QDir>
#include <QFile>
#include <QInputDialog>
#include <QMessageBox>
#include <QTemporaryDir>
#include <QTimer>
#include <QtTest>
#include <qtermwidget.h>

#include "ui/platform_shell_dialog.h"
#include "ui/shell_audit.h"

namespace {
void answerNextMessageBox(QMessageBox::StandardButton button) {
  QTimer::singleShot(80, [button]() {
    for (QWidget *w : QApplication::topLevelWidgets()) {
      auto *mb = qobject_cast<QMessageBox *>(w);
      if (!mb || !mb->isVisible()) continue;
      if (QAbstractButton *b = mb->button(button)) {
        b->click();
        return;
      }
    }
  });
}

QString selectedScreen(QTermWidget *term) {
  if (!term) return QString();
  term->setSelectionStart(0, 0);
  term->setSelectionEnd(term->screenLinesCount() - 1,
                        term->screenColumnsCount() - 1);
  return term->selectedText();
}

QString readFile(const QString &path) {
  QFile f(path);
  if (!f.open(QIODevice::ReadOnly | QIODevice::Text)) return QString();
  return QString::fromUtf8(f.readAll());
}
}  // namespace

class TestPlatformShell : public QObject {
  Q_OBJECT

 private slots:
  void auditRedactAndFormat() {
    QCOMPARE(ShellAudit::redact(QStringLiteral("echo password=abc123")),
             QStringLiteral("echo password=***"));
    const QString bearer =
        ShellAudit::redact(QStringLiteral("curl -H 'Authorization: Bearer tok123' x"));
    QVERIFY(!bearer.contains(QStringLiteral("tok123")));
    QVERIFY(bearer.contains(QStringLiteral("***")));
    QVERIFY(ShellAudit::redact(QStringLiteral("tool --token secret999"))
                .contains(QStringLiteral("--token ***")));
    QVERIFY(ShellAudit::redact(QStringLiteral("export API_KEY=xyz"))
                .contains(QStringLiteral("***")));
    QVERIFY(!ShellAudit::redact(QStringLiteral("ls -l /data")).contains(QStringLiteral("***")));

    ShellAudit::Entry e;
    e.command = QStringLiteral("echo token=abc");
    e.root = true;
    e.operatorName = QStringLiteral("tester");
    const QString line = ShellAudit::formatLine(e, QStringLiteral("2026-12-29 10:00:00"));
    QVERIFY(line.contains(QStringLiteral("\"root\":true")));
    QVERIFY(line.contains(QStringLiteral("\"operator\":\"tester\"")));
    QVERIFY(line.contains(QStringLiteral("token=***")));
    QVERIFY(!line.contains(QStringLiteral("abc")));
  }

  void auditWritesAndFailureDoesNotBlock() {
    QTemporaryDir dir;
    QVERIFY(dir.isValid());
    ShellAudit audit(dir.path() + QStringLiteral("/shell"));
    ShellAudit::Entry e;
    e.command = QStringLiteral("uname -a");
    e.root = false;
    e.operatorName = QStringLiteral("tester");
    QVERIFY(audit.writeLine(e));
    const QString path = audit.logPathForDate();
    QVERIFY(QFile::exists(path));
    QVERIFY(readFile(path).contains(QStringLiteral("uname -a")));

    // 日志目录不可写（放在普通文件下）时返回 false，但不抛异常。
    const QString blocker = dir.path() + QStringLiteral("/blocker");
    QFile f(blocker);
    QVERIFY(f.open(QIODevice::WriteOnly));
    f.write("x");
    f.close();
    ShellAudit bad(blocker + QStringLiteral("/sub"));
    QVERIFY(!bad.writeLine(e));
  }

  void shellStartsInWorkingDirAndAudits() {
    QTemporaryDir logs;
    QTemporaryDir work;
    QVERIFY(logs.isValid() && work.isValid());
    PlatformShellDialog dialog(QStringLiteral("tester"), logs.path(), work.path());
    QVERIFY(!dialog.rootMode());
    QVERIFY(!dialog.rootCheckBox()->isChecked());
    QVERIFY(dialog.bannerText().contains(QStringLiteral("审计")));
    QVERIFY(dialog.bannerText().contains(work.path()));
    QCOMPARE(dialog.terminal()->historyLinesCount() >= 0, true);

    dialog.show();
    QTRY_VERIFY_WITH_TIMEOUT(dialog.isShellRunning(), 5000);
    QVERIFY(dialog.statusText().contains(QStringLiteral("已连接")));
    QTRY_VERIFY_WITH_TIMEOUT(dialog.terminal()->screenColumnsCount() > 20, 3000);

    QWidget *fp = dialog.terminal()->focusProxy();
    if (!fp) fp = dialog.terminal();
    fp->setFocus();
    const QString pwdFile = work.path() + QStringLiteral("/pwd.txt");
    QTest::keyClicks(fp, QStringLiteral("pwd > %1; echo PTMARK").arg(pwdFile));
    QTest::keyClick(fp, Qt::Key_Return);
    QTRY_VERIFY_WITH_TIMEOUT(selectedScreen(dialog.terminal()).contains(
                                 QStringLiteral("PTMARK")),
                             5000);
    QTRY_VERIFY_WITH_TIMEOUT(
        readFile(pwdFile).trimmed() == QDir(work.path()).canonicalPath(), 3000);

    // 审计行落盘（含 operator 与明文/打码命令）。
    QTRY_VERIFY_WITH_TIMEOUT(
        readFile(dialog.auditLogPath()).contains(QStringLiteral("echo PTMARK")), 3000);
    const QString log = readFile(dialog.auditLogPath());
    QVERIFY(log.contains(QStringLiteral("\"operator\":\"tester\"")));
    QVERIFY(log.contains(QStringLiteral("\"root\":false")));

    fp->setFocus();
    QTest::keyClicks(fp, QStringLiteral("echo password=abc123"));
    QTest::keyClick(fp, Qt::Key_Return);
    QTRY_VERIFY_WITH_TIMEOUT(
        readFile(dialog.auditLogPath()).contains(QStringLiteral("password=***")), 3000);
    QVERIFY(!readFile(dialog.auditLogPath()).contains(QStringLiteral("abc123")));
  }

  void resizeSyncsPty() {
    QTemporaryDir logs;
    QTemporaryDir work;
    PlatformShellDialog dialog(QStringLiteral("tester"), logs.path(), work.path());
    dialog.show();
    QTRY_VERIFY_WITH_TIMEOUT(dialog.isShellRunning(), 5000);

    const QString before = work.path() + QStringLiteral("/size1");
    const QString after = work.path() + QStringLiteral("/size2");
    auto run = [&](const QString &cmd) {
      QWidget *fp = dialog.terminal()->focusProxy();
      if (!fp) fp = dialog.terminal();
      fp->setFocus();
      QTest::keyClicks(fp, cmd);
      QTest::keyClick(fp, Qt::Key_Return);
    };
    run(QStringLiteral("stty size > %1").arg(before));
    QTRY_VERIFY_WITH_TIMEOUT(QFile::exists(before) && !readFile(before).trimmed().isEmpty(), 5000);

    dialog.resize(1600, 1000);
    dialog.terminal()->resize(1400, 800);
    QTest::qWait(300);
    run(QStringLiteral("stty size > %1").arg(after));
    QTRY_VERIFY_WITH_TIMEOUT(QFile::exists(after) && !readFile(after).trimmed().isEmpty(), 5000);

    const QStringList a = readFile(before).trimmed().split(QLatin1Char(' '));
    const QStringList b = readFile(after).trimmed().split(QLatin1Char(' '));
    QCOMPARE(a.size(), 2);
    QCOMPARE(b.size(), 2);
    QVERIFY(a != b);
    QCOMPARE(b.at(0).toInt(), dialog.terminal()->screenLinesCount());
    QCOMPARE(b.at(1).toInt(), dialog.terminal()->screenColumnsCount());
  }

  void pasteConfirmationAndShortcuts() {
    QTemporaryDir logs;
    QTemporaryDir work;
    PlatformShellDialog dialog(QStringLiteral("tester"), logs.path(), work.path());
    dialog.show();
    QTRY_VERIFY_WITH_TIMEOUT(dialog.isShellRunning(), 5000);

    // 2 行不弹确认，直接返回 true。
    QVERIFY(dialog.pasteText(QStringLiteral("echo P1\necho P2\n"), false));
    QTRY_VERIFY_WITH_TIMEOUT(
        readFile(dialog.auditLogPath()).contains(QStringLiteral("echo P1")), 3000);

    // ≥3 行未确认：弹窗选 No -> 不发送。
    const QString three = QStringLiteral("echo Q1\necho Q2\necho Q3\n");
    answerNextMessageBox(QMessageBox::No);
    QVERIFY(!dialog.pasteText(three, false));
    QTest::qWait(150);
    QVERIFY(!readFile(dialog.auditLogPath()).contains(QStringLiteral("echo Q1")));

    // ≥3 行弹窗选 Yes -> 发送并审计。
    answerNextMessageBox(QMessageBox::Yes);
    QVERIFY(dialog.pasteText(three, false));
    QTRY_VERIFY_WITH_TIMEOUT(
        readFile(dialog.auditLogPath()).contains(QStringLiteral("echo Q3")), 3000);

    // Shift+Insert / Ctrl+Shift+V 走剪贴板并触发同样的确认逻辑。
    QApplication::clipboard()->setText(QStringLiteral("echo CLIP1\n"));
    QWidget *fp = dialog.terminal()->focusProxy();
    if (!fp) fp = dialog.terminal();
    dialog.activateWindow();
    QTest::qWaitForWindowExposed(&dialog);
    fp->setFocus();
    QTest::keyClick(fp, Qt::Key_Insert, Qt::ShiftModifier);
    QTRY_VERIFY_WITH_TIMEOUT(
        readFile(dialog.auditLogPath()).contains(QStringLiteral("echo CLIP1")), 3000);

    // Ctrl+C 必须透传为 SIGINT：bash 的 INT trap 应打印 GOTINT（不能被快捷键吞掉）。
    fp->setFocus();
    QTest::keyClicks(fp, QStringLiteral("trap 'echo GOTINT' INT; sleep 1"));
    QTest::keyClick(fp, Qt::Key_Return);
    QTest::qWait(150);
    QTest::keyClick(fp, Qt::Key_C, Qt::ControlModifier);
    QTRY_VERIFY_WITH_TIMEOUT(
        selectedScreen(dialog.terminal()).contains(QStringLiteral("GOTINT")), 3000);
  }

  void closeRequiresConfirmation() {
    QTemporaryDir logs;
    QTemporaryDir work;
    PlatformShellDialog dialog(QStringLiteral("tester"), logs.path(), work.path());
    dialog.show();
    QTRY_VERIFY_WITH_TIMEOUT(dialog.isShellRunning(), 5000);

    answerNextMessageBox(QMessageBox::No);
    dialog.close();
    QTest::qWait(200);
    QVERIFY(dialog.isShellRunning());

    answerNextMessageBox(QMessageBox::Yes);
    dialog.close();
    QTRY_VERIFY_WITH_TIMEOUT(!dialog.isShellRunning(), 3000);
  }

  void exitCodeReportedInStatusAndAudit() {
    QTemporaryDir logs;
    QTemporaryDir work;
    PlatformShellDialog dialog(QStringLiteral("tester"), logs.path(), work.path());
    dialog.show();
    QTRY_VERIFY_WITH_TIMEOUT(dialog.isShellRunning(), 5000);

    QWidget *fp = dialog.terminal()->focusProxy();
    if (!fp) fp = dialog.terminal();
    fp->setFocus();
    QTest::keyClicks(fp, QStringLiteral("exit 5"));
    QTest::keyClick(fp, Qt::Key_Return);
    QTRY_VERIFY_WITH_TIMEOUT(dialog.statusText().contains(QStringLiteral("退出码 5")), 5000);
    QTRY_VERIFY_WITH_TIMEOUT(!dialog.isShellRunning(), 3000);
    QTRY_VERIFY_WITH_TIMEOUT(
        readFile(dialog.auditLogPath()).contains(QStringLiteral("终端退出（exit=5）")), 3000);
  }

  void rootModeRequiresPasswordAndDefaultsOff() {
    QTemporaryDir logs;
    QTemporaryDir work;
    PlatformShellDialog dialog(QStringLiteral("tester"), logs.path(), work.path());
    QVERIFY(!dialog.rootMode());
    QVERIFY(!dialog.rootCheckBox()->isChecked());
    dialog.show();
    QTRY_VERIFY_WITH_TIMEOUT(dialog.isShellRunning(), 5000);

    // 勾选 root 会弹密码框；取消则复选框回到未勾选。
    QTimer *rejectTimer = new QTimer(&dialog);
    rejectTimer->setInterval(50);
    QObject::connect(rejectTimer, &QTimer::timeout, [rejectTimer]() {
      bool any = false;
      for (QWidget *w : QApplication::topLevelWidgets()) {
        auto *dlg = qobject_cast<QInputDialog *>(w);
        if (dlg && dlg->isVisible()) {
          any = true;
          dlg->reject();
        }
      }
      if (!any) rejectTimer->stop();
    });
    rejectTimer->start();
    dialog.rootCheckBox()->setChecked(true);
    QTRY_VERIFY_WITH_TIMEOUT(!dialog.rootCheckBox()->isChecked(), 3000);
    QVERIFY(!dialog.rootMode());
    QVERIFY(dialog.isShellRunning());
  }
};

QTEST_MAIN(TestPlatformShell)
#include "test_platform_shell.moc"
