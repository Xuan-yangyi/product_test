#include <QtTest>

#include <QCoreApplication>
#include <QFile>
#include <QProcess>
#include <QTemporaryDir>

#include <csignal>
#include <cstring>
#include <sys/resource.h>
#include <unistd.h>

#include "ui/crash_guard.h"

namespace {

int runCrashChild(int sig) {
  CrashGuard::install();
  CrashGuard::setPage(QStringLiteral("interface-test"));
  CrashGuard::recordAction(QStringLiteral("click pause"));
  CrashGuard::recordAction(QStringLiteral("click stop"));
  struct rlimit rl {0, 0};
  setrlimit(RLIMIT_CORE, &rl);
  ::raise(sig);
  ::_exit(42);
}

}  // namespace

class TestCrashGuard : public QObject {
  Q_OBJECT

 private slots:
  void writesContextThenReraises_data() {
    QTest::addColumn<int>("sig");
    QTest::addColumn<QString>("name");
    QTest::newRow("SIGSEGV") << static_cast<int>(SIGSEGV) << QStringLiteral("SIGSEGV");
    QTest::newRow("SIGBUS") << static_cast<int>(SIGBUS) << QStringLiteral("SIGBUS");
  }

  void writesContextThenReraises() {
    QFETCH(int, sig);
    QFETCH(QString, name);
    QTemporaryDir dir;
    QVERIFY(dir.isValid());
    const QString logPath = dir.filePath(QStringLiteral("console-crash.log"));
    QProcess proc;
    QProcessEnvironment env = QProcessEnvironment::systemEnvironment();
    env.insert(QStringLiteral("PT_CONSOLE_CRASH_LOG"), logPath);
    proc.setProcessEnvironment(env);
    proc.setProgram(QCoreApplication::applicationFilePath());
    proc.setArguments({QStringLiteral("--crash-child"), QString::number(sig)});
    proc.start();
    QVERIFY(proc.waitForFinished(5000));
    // 处理器写完后重新 raise 原信号，进程应按信号终止（便于 systemd 重启/落 core）。
    QCOMPARE(proc.exitStatus(), QProcess::CrashExit);
    QFile file(logPath);
    QVERIFY2(file.open(QIODevice::ReadOnly), qPrintable(logPath));
    const QString text = QString::fromUtf8(file.readAll());
    QVERIFY2(text.contains(name), qPrintable(text));
    QVERIFY2(text.contains(QStringLiteral("page: interface-test")),
             qPrintable(text));
    QVERIFY2(text.contains(QStringLiteral("click pause")), qPrintable(text));
    QVERIFY2(text.contains(QStringLiteral("click stop")), qPrintable(text));
    // 最近操作应按时间顺序 (oldest -> newest) 写出。
    QVERIFY(text.indexOf(QStringLiteral("click pause")) <
            text.indexOf(QStringLiteral("click stop")));
  }
};

int main(int argc, char **argv) {
  if (argc >= 3 && std::strcmp(argv[1], "--crash-child") == 0)
    return runCrashChild(QString::fromLatin1(argv[2]).toInt());
  QCoreApplication app(argc, argv);
  TestCrashGuard tc;
  return QTest::qExec(&tc, argc, argv);
}

#include "test_crash_guard.moc"
