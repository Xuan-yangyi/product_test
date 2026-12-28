#include <QtTest>

#include <QApplication>
#include <QDir>
#include <QLabel>
#include <QPushButton>
#include <QTimer>
#include <QVBoxLayout>
#include <QWidget>

#include "ui/theme.h"
#include "ui/widgets.h"

namespace {
const char *kShotDir = "/tmp/hf7-b1-shots";
}

class TestActionFeedback : public QObject {
  Q_OBJECT

 private:
  static QLabel *findToast(QWidget *host, const QString &needle) {
    for (QLabel *label : host->findChildren<QLabel *>()) {
      if (label->text().contains(needle)) return label;
    }
    return nullptr;
  }

  static void shot(QWidget *host, const QString &name) {
    QDir().mkpath(QString::fromLatin1(kShotDir));
    host->grab().save(QStringLiteral("%1/%2.png")
                          .arg(QString::fromLatin1(kShotDir), name));
  }

  static QWidget *makeHost(QPushButton **button, const QString &text) {
    auto *host = new QWidget;
    host->resize(420, 150);
    auto *layout = new QVBoxLayout(host);
    layout->setContentsMargins(24, 24, 24, 24);
    *button = new QPushButton(text, host);
    (*button)->setMinimumHeight(40);
    layout->addWidget(*button);
    layout->addStretch(1);
    host->show();
    return host;
  }

 private slots:
  void initTestCase() { Theme::apply(*qApp); }

  void successShowsBusyThenToastAndIsNotReentrant() {
    QPushButton *button = nullptr;
    QWidget *host = makeHost(&button, QStringLiteral("成功示例"));
    int requests = 0;
    auto request = [&requests](ActionDone done) {
      ++requests;
      QTimer::singleShot(250, [done]() { done(true, QString()); });
    };
    runAction(button, QStringLiteral("处理中…"), QStringLiteral("已保存"), host,
              request);
    // 第二次点击在 busy 期间，必须被吞掉。
    runAction(button, QStringLiteral("处理中…"), QStringLiteral("已保存"), host,
              request);
    QCOMPARE(requests, 1);
    QCOMPARE(button->isEnabled(), false);
    QCOMPARE(button->text(), QStringLiteral("处理中…"));
    shot(host, QStringLiteral("01_success_busy"));
    QTest::qWait(450);
    QCOMPARE(button->isEnabled(), true);
    QCOMPARE(button->text(), QStringLiteral("成功示例"));
    QVERIFY(findToast(host, QStringLiteral("已保存")));
    shot(host, QStringLiteral("02_success_toast"));
    host->deleteLater();
  }

  void businessFailureShowsBusinessToast() {
    QPushButton *button = nullptr;
    QWidget *host = makeHost(&button, QStringLiteral("失败示例"));
    runAction(button, QStringLiteral("处理中…"), QString(),
              host, [](ActionDone done) {
                done(false, QStringLiteral("HTTP 400: {\"detail\":\"mock\"}"));
              });
    QTest::qWait(150);
    QVERIFY(findToast(host, QStringLiteral("业务错误")));
    shot(host, QStringLiteral("03_business_error"));
    QCOMPARE(button->isEnabled(), true);
    QCOMPARE(button->text(), QStringLiteral("失败示例"));
    host->deleteLater();
  }

  void networkFailureShowsNetworkToast() {
    QPushButton *button = nullptr;
    QWidget *host = makeHost(&button, QStringLiteral("失败示例"));
    runAction(button, QStringLiteral("处理中…"), QString(),
              host, [](ActionDone done) {
                done(false, QStringLiteral("Connection refused"));
              });
    QTest::qWait(150);
    QVERIFY(findToast(host, QStringLiteral("网络错误")));
    shot(host, QStringLiteral("04_network_error"));
    host->deleteLater();
  }

  void timeoutRestoresButtonAndShowsToast() {
    QPushButton *button = nullptr;
    QWidget *host = makeHost(&button, QStringLiteral("超时示例"));
    runAction(button, QStringLiteral("处理中…"), QString(), host,
              [](ActionDone) { /* 故意不调用 done */ },
              QStringLiteral("超时失败"), 120);
    QCOMPARE(button->isEnabled(), false);
    QCOMPARE(button->text(), QStringLiteral("处理中…"));
    QTest::qWait(260);
    QCOMPARE(button->isEnabled(), true);
    QCOMPARE(button->text(), QStringLiteral("超时示例"));
    QVERIFY(findToast(host, QStringLiteral("请求超时")));
    shot(host, QStringLiteral("05_timeout"));
    host->deleteLater();
  }

  void longTaskDisablesWatchdogAndKeepsBusyUntilDone() {
    QPushButton *button = nullptr;
    QWidget *host = makeHost(&button, QStringLiteral("长任务示例"));
    runAction(button, QStringLiteral("处理中…"), QStringLiteral("长任务完成"),
              host,
              [](ActionDone done) {
                QTimer::singleShot(260, [done]() { done(true, QString()); });
              },
              QStringLiteral("长任务失败"), 0);  // 0 = 不设 30s 看门狗
    QTest::qWait(120);
    QCOMPARE(button->isEnabled(), false);
    QCOMPARE(button->text(), QStringLiteral("处理中…"));
    QVERIFY(!findToast(host, QStringLiteral("请求超时")));
    shot(host, QStringLiteral("06_long_task_busy"));
    QTest::qWait(220);
    QCOMPARE(button->isEnabled(), true);
    QCOMPARE(button->text(), QStringLiteral("长任务示例"));
    QVERIFY(findToast(host, QStringLiteral("长任务完成")));
    host->deleteLater();
  }
};

QTEST_MAIN(TestActionFeedback)
#include "test_action_feedback.moc"
