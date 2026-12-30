#include <QtTest>

#include <QApplication>
#include <QCheckBox>
#include <QDir>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLabel>
#include <QPlainTextEdit>
#include <QPointer>
#include <QSignalSpy>
#include <QPushButton>
#include <QScrollBar>
#include <QSettings>
#include <QTabBar>
#include <QTabWidget>
#include <QTableWidget>
#include <QTcpServer>
#include <QTcpSocket>
#include <QTimer>

#include "api_client.h"
#include "pages/interface_page.h"
#include "pages/production_page.h"
#include "ui/product_line.h"
#include "ui/theme.h"
#include "ui/widgets.h"

namespace {

class LoopMockBackend : public QObject {
  Q_OBJECT

 public:
  explicit LoopMockBackend(QObject *parent = nullptr) : QObject(parent) {
    if (!m_server.listen(QHostAddress::LocalHost, 0))
      qFatal("mock server listen failed");
    connect(&m_server, &QTcpServer::newConnection, this,
            &LoopMockBackend::onNewConnection);
  }
  QString baseUrl() const {
    return QStringLiteral("http://127.0.0.1:%1/api/v1/")
        .arg(m_server.serverPort());
  }

  QJsonArray loopTasks;
  QJsonArray productionTasks;
  QHash<QString, QString> serialText;
  QHash<QString, QJsonObject> serialProgress;
  QHash<QString, QJsonObject> postResponses;  // path -> {"code":0,"data":...}
  QStringList postPaths;
  int tasksCalls = 0;
  int serialCalls = 0;
  int serialDelayMs = 0;

 private:
  void onNewConnection() {
    while (QTcpSocket *socket = m_server.nextPendingConnection()) {
      connect(socket, &QTcpSocket::readyRead, this,
              [this, socket]() { onReadyRead(socket); });
      connect(socket, &QTcpSocket::disconnected, socket,
              &QObject::deleteLater);
    }
  }
  void respond(QTcpSocket *socket, const QJsonObject &body) {
    const QByteArray payload =
        QJsonDocument(body).toJson(QJsonDocument::Compact);
    QByteArray response = "HTTP/1.1 200 OK\r\n";
    response += "Content-Type: application/json\r\n";
    response += "Content-Length: " + QByteArray::number(payload.size()) + "\r\n";
    response += "Connection: close\r\n\r\n" + payload;
    socket->write(response);
    socket->flush();
    socket->disconnectFromHost();
  }
  void onReadyRead(QTcpSocket *socket) {
    QByteArray raw = socket->property("buffer").toByteArray();
    raw += socket->readAll();
    socket->setProperty("buffer", raw);
    const int headerEnd = raw.indexOf("\r\n\r\n");
    if (headerEnd < 0) return;
    const QByteArray header = raw.left(headerEnd);
    const QList<QByteArray> parts = header.split(' ');
    const QByteArray method = parts.value(0);
    QByteArray path = parts.value(1);
    QByteArray queryStr;
    const int query = path.indexOf('?');
    if (query >= 0) {
      queryStr = path.mid(query + 1);
      path = path.left(query);
    }
    if (path.startsWith("/api/v1/")) path = path.mid(8);
    const QString p = QString::fromUtf8(path);
    const QHash<QString, QString> q = parseQuery(queryStr);
    QJsonObject reply;
    int delayMs = 0;
    if (p == QStringLiteral("interface/loop/tasks")) {
      ++tasksCalls;
      reply = QJsonObject{{QStringLiteral("items"), loopTasks}};
    } else if (p == QStringLiteral("serial/tail")) {
      ++serialCalls;
      delayMs = serialDelayMs;
      const QString session = q.value(QStringLiteral("session"));
      const qint64 offset = q.value(QStringLiteral("offset")).toLongLong();
      const QString full = serialText.value(session);
      const QString chunk = offset >= full.size() ? QString() : full.mid(offset);
      reply = QJsonObject{
          {QStringLiteral("data"),
           QJsonObject{
               {QStringLiteral("data"), chunk},
               {QStringLiteral("next"), static_cast<double>(full.size())},
               {QStringLiteral("closed"), false},
               {QStringLiteral("error"), QString()},
               {QStringLiteral("progress"),
                serialProgress.value(session)}}}};
    } else if (p == QStringLiteral("production/tftp/status")) {
      reply = QJsonObject{{QStringLiteral("stations"), QJsonArray()}};
    } else if (p == QStringLiteral("production/loop/tasks")) {
      reply = QJsonObject{{QStringLiteral("items"), productionTasks}};
    } else if (p == QStringLiteral("test-types")) {
      reply = QJsonObject{{QStringLiteral("types"), QJsonArray()}};
    } else if (p.startsWith(QStringLiteral("test-types/"))) {
      reply = QJsonObject{{QStringLiteral("cases"), QJsonArray()}};
    } else if (p == QStringLiteral("config/profiles")) {
      reply = QJsonObject{{QStringLiteral("profiles"), QJsonArray()}};
    } else if (p == QStringLiteral("production/config")) {
      reply = QJsonObject{{QStringLiteral("serial"),
                           QJsonObject{{QStringLiteral("soc"), ""},
                                       {QStringLiteral("mcu"), ""}}}};
    } else if (method == "POST") {
      postPaths << p;
      reply = postResponses.value(p, QJsonObject{{QStringLiteral("code"), 0}});
      // 若某路径有默认响应，按 data.id 或 data.status 更新内存任务列表，
      // 方便验证“请求返回后 UI 立即原地更新”而不用等 3s 轮询。
      const QJsonObject data = reply.value(QStringLiteral("data")).toObject();
      if (!data.isEmpty() && !data.value(QStringLiteral("id")).toString().isEmpty()) {
        for (int i = 0; i < loopTasks.size(); ++i) {
          if (loopTasks.at(i).toObject().value(QStringLiteral("id")).toString() ==
              data.value(QStringLiteral("id")).toString()) {
            loopTasks.replace(i, data);
          }
        }
        for (int i = 0; i < productionTasks.size(); ++i) {
          if (productionTasks.at(i).toObject().value(QStringLiteral("id")).toString() ==
              data.value(QStringLiteral("id")).toString()) {
            productionTasks.replace(i, data);
          }
        }
      }
    } else {
      reply = QJsonObject{{QStringLiteral("code"), 0}};
    }
    if (delayMs > 0) {
      QPointer<QTcpSocket> guard(socket);
      QTimer::singleShot(delayMs, this, [this, guard, reply]() {
        if (guard) respond(guard.data(), reply);
      });
    } else {
      respond(socket, reply);
    }
  }
  static QHash<QString, QString> parseQuery(const QByteArray &queryStr) {
    QHash<QString, QString> out;
    for (const QByteArray &pair : queryStr.split('&')) {
      const int eq = pair.indexOf('=');
      if (eq <= 0) continue;
      out.insert(QString::fromUtf8(pair.left(eq)),
                 QString::fromUtf8(pair.mid(eq + 1)));
    }
    return out;
  }

  QTcpServer m_server;
};

QJsonObject makeLoopTask(const QString &id, const QString &name,
                         const QString &status) {
  return QJsonObject{
      {QStringLiteral("id"), id},
      {QStringLiteral("name"), name},
      {QStringLiteral("station_no"), QStringLiteral("1")},
      {QStringLiteral("station_ip"), QStringLiteral("192.168.66.11")},
      {QStringLiteral("status"), status},
      {QStringLiteral("current_cycle"), 1},
      {QStringLiteral("current_step"), QStringLiteral("device_ready")},
      {QStringLiteral("current_device_sn"),
       QStringLiteral("HQDZTM0BFABBG9038")},
      {QStringLiteral("last_result"), QStringLiteral("")},
      {QStringLiteral("message"), QStringLiteral("")}};
}

QJsonObject makeProgress(const QString &stage, const QString &label,
                         int percent, bool complete, int testDone = 0,
                         int testTotal = 0) {
  return QJsonObject{
      {QStringLiteral("stage"), stage},
      {QStringLiteral("stage_label"), label},
      {QStringLiteral("percent"), percent},
      {QStringLiteral("boot_complete"), complete},
      {QStringLiteral("status"), QStringLiteral("ok")},
      {QStringLiteral("hint"), QString()},
      {QStringLiteral("test"),
       QJsonObject{{QStringLiteral("done"), testDone},
                   {QStringLiteral("total"), testTotal},
                   {QStringLiteral("current"), QString()},
                   {QStringLiteral("failed"), QString()}}}};
}

QTableWidget *findTable(QWidget *page, int columns) {
  for (QTableWidget *t : page->findChildren<QTableWidget *>()) {
    if (t->columnCount() == columns) return t;
  }
  return nullptr;
}

QList<QPushButton *> buttonsOf(QWidget *ops) {
  return ops ? ops->findChildren<QPushButton *>() : QList<QPushButton *>();
}

QTableWidgetItem *headerItem(QTableWidget *table, int col) {
  return table ? table->horizontalHeaderItem(col) : nullptr;
}

void verifyNoHorizontalScrollAt1920(QTableWidget *table, int opsCol) {
  QVERIFY(table);
  QTRY_VERIFY_WITH_TIMEOUT(table->isVisible(), 3000);
  QCoreApplication::processEvents();
  QTRY_VERIFY_WITH_TIMEOUT(table->horizontalScrollBar()->maximum() == 0, 3000);
  const int right = table->columnViewportPosition(opsCol) +
                    table->columnWidth(opsCol);
  QVERIFY2(right <= table->viewport()->width(),
           qPrintable(QStringLiteral("ops column clipped: %1 > %2")
                          .arg(right)
                          .arg(table->viewport()->width())));
  const int colW = table->columnWidth(opsCol);
  for (int row = 0; row < table->rowCount(); ++row) {
    QWidget *ops = table->cellWidget(row, opsCol);
    if (!ops) continue;
    for (QPushButton *b : buttonsOf(ops)) {
      QVERIFY2(b->geometry().right() <= colW,
               qPrintable(QStringLiteral("button %1 clipped: %2 > %3")
                              .arg(b->text())
                              .arg(b->geometry().right())
                              .arg(colW)));
    }
  }
}

}  // namespace

class TestLoopLayout : public QObject {
  Q_OBJECT

 private slots:
  void initTestCase() {
    Theme::apply(*qApp);
    QSettings settings(QStringLiteral("product-test"),
                       QStringLiteral("qt-console"));
    settings.setValue(QStringLiteral("ui/product_line"),
                      productLineKey(ProductLine::SM13));
    settings.sync();
  }

  void interfaceLoopLayoutAndProgress() {
    LoopMockBackend backend;
    QJsonObject t1 = makeLoopTask(QStringLiteral("t1"), QStringLiteral("工位1-SM13"),
                                  QStringLiteral("running"));
    t1.insert(QStringLiteral("serial_session"), QStringLiteral("ser-1"));
    QJsonObject t2 = makeLoopTask(QStringLiteral("t2"), QStringLiteral("工位2-SM13"),
                                  QStringLiteral("running"));
    t2.insert(QStringLiteral("serial_session"), QStringLiteral("ser-2"));
    QJsonObject t3 = makeLoopTask(QStringLiteral("t3"), QStringLiteral("工位3-SM13"),
                                  QStringLiteral("stopped"));
    t3.insert(QStringLiteral("serial_tail"), QStringLiteral("tail-line-3\n"));
    t3.insert(QStringLiteral("current_step"), QStringLiteral("done"));
    QJsonObject t4 = makeLoopTask(QStringLiteral("t4"), QStringLiteral("工位4-SM13"),
                                  QStringLiteral("running"));
    backend.loopTasks = QJsonArray{t1, t2, t3, t4};
    backend.serialText.insert(QStringLiteral("ser-1"),
                              QStringLiteral("LOG-ONE\n"));
    backend.serialText.insert(QStringLiteral("ser-2"),
                              QStringLiteral("LOG-TWO\n"));
    backend.serialProgress.insert(
        QStringLiteral("ser-1"),
        makeProgress(QStringLiteral("booted"), QStringLiteral("启动完成"), 100,
                     true));
    backend.serialProgress.insert(
        QStringLiteral("ser-2"),
        makeProgress(QStringLiteral("userspace"), QStringLiteral("用户态"), 80,
                     false));

    ApiClient api(backend.baseUrl());
    InterfacePage page(&api);
    page.resize(1920, 1080);
    page.show();
    page.activate();
    QTableWidget *table = findTable(&page, 11);
    QVERIFY(table);
    QTRY_VERIFY_WITH_TIMEOUT(table->rowCount() == 4, 5000);
    QTRY_VERIFY_WITH_TIMEOUT(backend.tasksCalls >= 1, 3000);

    // 11 列，不再单独占「启动进度/用例进度」列
    QCOMPARE(table->columnCount(), 11);
    QCOMPARE(headerItem(table, 1)->text(), QStringLiteral("状态"));
    for (int c = 0; c < table->columnCount(); ++c) {
      const QString h = headerItem(table, c)->text();
      QVERIFY2(h != QStringLiteral("启动进度") && h != QStringLiteral("用例进度"),
               qPrintable(h));
    }
    QVERIFY(table->isColumnHidden(9));  // 任务 id 列
    QCOMPARE(table->columnWidth(0), 120);
    QCOMPARE(table->columnWidth(1), 190);
    QCOMPARE(table->columnWidth(2), 125);
    QCOMPARE(table->columnWidth(3), 115);
    QCOMPARE(table->columnWidth(4), 40);
    QCOMPARE(table->columnWidth(6), 110);
    QCOMPARE(table->columnWidth(7), 80);
    QCOMPARE(table->columnWidth(8), 90);
    QCOMPARE(table->columnWidth(10), 170);
    QVERIFY(table->columnWidth(5) > 100);  // 当前步骤/说明 Stretch

    // 状态列两行：第一行状态标签（有颜色），第二行启动/测试进度
    auto cellProgress = [&](int row) -> QString {
      QWidget *host = table->cellWidget(row, 1);
      if (!host) return QString();
      for (ElidedLabel *l : host->findChildren<ElidedLabel *>()) {
        if (l->objectName() == QStringLiteral("loopProgressLabel"))
          return l->fullText();
      }
      return QString();
    };
    QTRY_VERIFY_WITH_TIMEOUT(
        cellProgress(0) == QStringLiteral("启动完成"), 5000);
    QTRY_VERIFY_WITH_TIMEOUT(
        cellProgress(1) == QStringLiteral("启动中，等待 sophon login"), 5000);

    verifyNoHorizontalScrollAt1920(table, 10);

    // 串口 log QTabWidget：每个工位一个 tab，标题带状态，可横向滚动
    QTabWidget *tabs = page.findChild<QTabWidget *>(QStringLiteral("serialTabs"));
    QVERIFY(tabs);
    QCOMPARE(tabs->count(), 4);
    QVERIFY(tabs->tabBar()->usesScrollButtons());
    QVERIFY(!tabs->tabBar()->expanding());
    QVERIFY2(tabs->tabText(0).contains(QStringLiteral("工位1-SM13")) &&
                 tabs->tabText(0).contains(QStringLiteral("运行中")),
             qPrintable(tabs->tabText(0)));
    QVERIFY2(tabs->tabText(2).contains(QStringLiteral("已停止")),
             qPrintable(tabs->tabText(2)));
    QVERIFY2(tabs->tabText(3).contains(QStringLiteral("未绑定串口")),
             qPrintable(tabs->tabText(3)));

    // 停掉的工位保留最后一段 log 并标已结束
    QWidget *stoppedPage = tabs->widget(2);
    QPlainTextEdit *stoppedLog = stoppedPage->findChild<QPlainTextEdit *>();
    QVERIFY(stoppedLog);
    QVERIFY(stoppedLog->toPlainText().contains(QStringLiteral("tail-line-3")));
    QVERIFY(tabs->tabToolTip(2).contains(QStringLiteral("未绑定")) ||
            tabs->tabText(2).contains(QStringLiteral("已结束")));

    // 未绑定工位有提示文案，不空白
    QWidget *unboundPage = tabs->widget(3);
    QPlainTextEdit *unboundLog = unboundPage->findChild<QPlainTextEdit *>();
    QVERIFY(unboundLog);
    QVERIFY(unboundLog->placeholderText().contains(QStringLiteral("未绑定串口")));

    // 表格选行 -> 切到对应 tab；反向也联动
    table->selectRow(1);
    QTRY_VERIFY_WITH_TIMEOUT(tabs->currentIndex() == 1, 2000);
    tabs->setCurrentIndex(0);
    QTRY_VERIFY_WITH_TIMEOUT(table->currentRow() == 0, 2000);

    // 后台轮询所有工位 session，非当前 tab 也要收到 log
    QPlainTextEdit *log0 = tabs->widget(0)->findChild<QPlainTextEdit *>();
    QPlainTextEdit *log1 = tabs->widget(1)->findChild<QPlainTextEdit *>();
    QVERIFY(log0 && log1);
    QTRY_VERIFY_WITH_TIMEOUT(
        log0->toPlainText().contains(QStringLiteral("LOG-ONE")), 5000);
    QTRY_VERIFY_WITH_TIMEOUT(
        log1->toPlainText().contains(QStringLiteral("LOG-TWO")), 5000);

    // 每个 tab 独立跟随开关
    QCheckBox *follow0 = tabs->widget(0)->findChild<QCheckBox *>();
    QCheckBox *follow1 = tabs->widget(1)->findChild<QCheckBox *>();
    QVERIFY(follow0 && follow1);
    QCOMPARE(follow0->isChecked(), true);
    follow0->setChecked(false);
    QCOMPARE(follow1->isChecked(), true);

    const QString shotDir = qEnvironmentVariable("PT_LOOP_SHOT_DIR");
    if (!shotDir.isEmpty()) {
      QDir().mkpath(shotDir);
      page.grab().save(shotDir + QStringLiteral("/interface-loop-1920.png"));
    }

    // 任务停止：保留最后一段 log 并标已结束；删除：移除 tab
    QJsonObject t1Stopped = t1;
    t1Stopped.insert(QStringLiteral("status"), QStringLiteral("stopped"));
    t1Stopped.insert(QStringLiteral("serial_session"), QString());
    t1Stopped.insert(QStringLiteral("serial_tail"),
                     QStringLiteral("LOG-ONE-END\n"));
    backend.loopTasks = QJsonArray{t1Stopped, t2, t3, t4};
    QPushButton *refresh = nullptr;
    for (QPushButton *b : page.findChildren<QPushButton *>()) {
      if (b->text() == QStringLiteral("刷新")) {
        refresh = b;
        break;
      }
    }
    QVERIFY(refresh);
    refresh->click();
    QTRY_VERIFY_WITH_TIMEOUT(
        tabs->count() == 4 &&
            tabs->tabText(0).contains(QStringLiteral("已结束")),
        5000);
    QPlainTextEdit *log0Ended = tabs->widget(0)->findChild<QPlainTextEdit *>();
    QVERIFY(log0Ended);
    QVERIFY(log0Ended->toPlainText().contains(QStringLiteral("LOG-ONE-END")));

    // 删除任务 -> 移除 tab
    backend.loopTasks = QJsonArray{t1Stopped, t3, t4};
    refresh->click();
    QTRY_VERIFY_WITH_TIMEOUT(tabs->count() == 3, 5000);
  }

  void interfaceLoopTestProgressText() {
    LoopMockBackend backend;
    QJsonObject t = makeLoopTask(QStringLiteral("t-test"), QStringLiteral("工位1-SM13"),
                                 QStringLiteral("running"));
    t.insert(QStringLiteral("current_step"),
             QStringLiteral("上传测试文件（12/19）"));
    backend.loopTasks = QJsonArray{t};
    ApiClient api(backend.baseUrl());
    InterfacePage page(&api);
    page.resize(1920, 1080);
    page.show();
    page.activate();
    QTableWidget *table = findTable(&page, 11);
    QVERIFY(table);
    QTRY_VERIFY_WITH_TIMEOUT(table->rowCount() == 1, 5000);
    QWidget *host = table->cellWidget(0, 1);
    QVERIFY(host);
    ElidedLabel *progress = nullptr;
    for (ElidedLabel *l : host->findChildren<ElidedLabel *>()) {
      if (l->objectName() == QStringLiteral("loopProgressLabel")) progress = l;
    }
    QVERIFY(progress);
    QTRY_VERIFY_WITH_TIMEOUT(
        progress->fullText() == QStringLiteral("接口测试 12/19"), 3000);
  }

  void productionTaskTableLayoutAt1920() {
    LoopMockBackend backend;
    backend.productionTasks = QJsonArray{
        QJsonObject{
            {QStringLiteral("id"), QStringLiteral("p1")},
            {QStringLiteral("name"), QStringLiteral("工位1")},
            {QStringLiteral("station_ip"), QStringLiteral("192.168.66.11")},
            {QStringLiteral("status"), QStringLiteral("running")},
            {QStringLiteral("current_step"), QStringLiteral("upgrading")},
            {QStringLiteral("current_cycle"), 2},
            {QStringLiteral("current_sn"), QStringLiteral("HQDZTM0BFABBG9038")},
            {QStringLiteral("current_mac"), QStringLiteral("AA:BB:CC:DD:EE:FF")},
            {QStringLiteral("tftp_done"), 3},
            {QStringLiteral("tftp_total"), 10},
            {QStringLiteral("total_pass"), 2},
            {QStringLiteral("total_fail"), 0},
            {QStringLiteral("message"), QStringLiteral("TFTP 升级固件：3/10 个文件")}},
        QJsonObject{
            {QStringLiteral("id"), QStringLiteral("p2")},
            {QStringLiteral("name"), QStringLiteral("工位2")},
            {QStringLiteral("station_ip"), QStringLiteral("192.168.66.12")},
            {QStringLiteral("status"), QStringLiteral("running")},
            {QStringLiteral("current_step"), QStringLiteral("testing")},
            {QStringLiteral("current_cycle"), 1},
            {QStringLiteral("current_sn"), QStringLiteral("HQDZTM0BFABBG9039")},
            {QStringLiteral("current_mac"), QStringLiteral("AA:BB:CC:DD:EE:00")},
            {QStringLiteral("test_step"), QStringLiteral("上传测试文件")},
            {QStringLiteral("total_pass"), 0},
            {QStringLiteral("total_fail"), 0},
            {QStringLiteral("message"), QStringLiteral("接口测试中")}},
        QJsonObject{
            {QStringLiteral("id"), QStringLiteral("p3")},
            {QStringLiteral("name"), QStringLiteral("工位3")},
            {QStringLiteral("station_ip"), QStringLiteral("192.168.66.13")},
            {QStringLiteral("status"), QStringLiteral("paused")},
            {QStringLiteral("current_step"), QStringLiteral("paused")},
            {QStringLiteral("current_cycle"), 3},
            {QStringLiteral("prefetched_pending"), 1},
            {QStringLiteral("current_sn"), QStringLiteral("-")},
            {QStringLiteral("current_mac"), QStringLiteral("-")},
            {QStringLiteral("total_pass"), 1},
            {QStringLiteral("total_fail"), 1},
            {QStringLiteral("message"), QStringLiteral("已暂停")}}};

    ApiClient api(backend.baseUrl());
    ProductionPage page(&api);
    page.resize(1920, 1080);
    page.show();
    page.activate();
    QTableWidget *table = findTable(&page, 9);
    QVERIFY(table);
    QTRY_VERIFY_WITH_TIMEOUT(table->rowCount() == 3, 5000);

    QCOMPARE(table->columnCount(), 9);
    for (int c = 0; c < table->columnCount(); ++c) {
      QVERIFY2(headerItem(table, c)->text() != QStringLiteral("测试进度"),
               "standalone progress column should be removed");
    }
    QCOMPARE(table->columnWidth(0), 120);
    QCOMPARE(table->columnWidth(1), 110);
    QCOMPARE(table->columnWidth(2), 190);
    QCOMPARE(table->columnWidth(3), 40);
    QCOMPARE(table->columnWidth(4), 105);
    QCOMPARE(table->columnWidth(5), 105);
    QCOMPARE(table->columnWidth(7), 60);
    QCOMPARE(table->columnWidth(8), 170);
    QVERIFY(table->columnWidth(6) > 100);  // 当前步骤 Stretch

    auto cellProgress = [&](int row) -> QString {
      QWidget *host = table->cellWidget(row, 2);
      if (!host) return QString();
      for (ElidedLabel *l : host->findChildren<ElidedLabel *>()) {
        if (l->objectName() == QStringLiteral("taskProgressLabel"))
          return l->fullText();
      }
      return QString();
    };
    QCOMPARE(cellProgress(0), QStringLiteral("TFTP 升级 3/10 个文件"));
    QCOMPARE(cellProgress(1), QStringLiteral("接口测试：上传测试文件"));
    QCOMPARE(cellProgress(2), QStringLiteral("—"));

    verifyNoHorizontalScrollAt1920(table, 8);

    const QString shotDir = qEnvironmentVariable("PT_LOOP_SHOT_DIR");
    if (!shotDir.isEmpty()) {
      QDir().mkpath(shotDir);
      page.grab().save(shotDir + QStringLiteral("/production-loop-1920.png"));
    }
  }

  void interfaceStatusSecondLineNoDuplicate() {
    LoopMockBackend backend;
    auto with = [](QJsonObject t, const QString &status, const QString &step,
                   const QString &msg, const QString &session = QString(),
                   const QString &bound = QString()) {
      t.insert(QStringLiteral("status"), status);
      t.insert(QStringLiteral("current_step"), step);
      t.insert(QStringLiteral("message"), msg);
      if (!session.isEmpty())
        t.insert(QStringLiteral("serial_session"), session);
      if (!bound.isEmpty())
        t.insert(QStringLiteral("serial_bound"), bound);
      return t;
    };
    QJsonObject t1 = with(makeLoopTask(QStringLiteral("t1"), QStringLiteral("工位1"),
                                       QStringLiteral("running")),
                          QStringLiteral("running"), QStringLiteral("waiting_plug"),
                          QStringLiteral("等待新板 SSH · 等待新设备上电/SSH 连接..."),
                          QString(), QStringLiteral("ttyUSB0"));
    QJsonObject t2 = with(makeLoopTask(QStringLiteral("t2"), QStringLiteral("工位2"),
                                       QStringLiteral("running")),
                          QStringLiteral("running"), QStringLiteral("waiting_plug"),
                          QStringLiteral("等待新板 SSH"));
    QJsonObject t3 = with(makeLoopTask(QStringLiteral("t3"), QStringLiteral("工位3"),
                                       QStringLiteral("paused")),
                          QStringLiteral("paused"), QStringLiteral("paused"),
                          QStringLiteral("设备不可用 (VTSN261223000...)"));
    t3.insert(QStringLiteral("last_result"), QStringLiteral("fail"));
    QJsonObject t4 = with(makeLoopTask(QStringLiteral("t4"), QStringLiteral("工位4"),
                                       QStringLiteral("paused")),
                          QStringLiteral("paused"), QStringLiteral("waiting_retry"),
                          QStringLiteral("等待重试（当前 SN）"));
    t4.insert(QStringLiteral("last_result"), QStringLiteral("fail"));
    QJsonObject t5 = with(makeLoopTask(QStringLiteral("t5"), QStringLiteral("工位5"),
                                       QStringLiteral("running")),
                          QStringLiteral("running"), QStringLiteral("waiting_plug"),
                          QString(), QStringLiteral("s5"));
    QJsonObject t6 = with(makeLoopTask(QStringLiteral("t6"), QStringLiteral("工位6"),
                                       QStringLiteral("running")),
                          QStringLiteral("running"), QStringLiteral("waiting_plug"),
                          QString(), QStringLiteral("s6"));
    QJsonObject t7 = with(makeLoopTask(QStringLiteral("t7"), QStringLiteral("工位7"),
                                       QStringLiteral("running")),
                          QStringLiteral("running"), QStringLiteral("waiting_plug"),
                          QString(), QStringLiteral("s7"));
    QJsonObject t8 = with(makeLoopTask(QStringLiteral("t8"), QStringLiteral("工位8"),
                                       QStringLiteral("running")),
                          QStringLiteral("running"), QStringLiteral("waiting_plug"),
                          QString(), QStringLiteral("s8"));
    QJsonObject t9 = with(makeLoopTask(QStringLiteral("t9"), QStringLiteral("工位9"),
                                       QStringLiteral("running")),
                          QStringLiteral("running"), QStringLiteral("testing"),
                          QString(), QStringLiteral("s9"));
    QJsonObject t10 = with(makeLoopTask(QStringLiteral("t10"), QStringLiteral("工位10"),
                                        QStringLiteral("running")),
                           QStringLiteral("running"),
                           QStringLiteral("上传测试文件（12/19）"), QString());
    backend.loopTasks = QJsonArray{t1, t2, t3, t4, t5, t6, t7, t8, t9, t10};
    backend.serialProgress.insert(
        QStringLiteral("s5"),
        makeProgress(QStringLiteral("waiting"), QStringLiteral("等待上电"), 5, false));
    backend.serialProgress.insert(
        QStringLiteral("s6"),
        makeProgress(QStringLiteral("uboot"), QStringLiteral("U-Boot"), 25, false));
    backend.serialProgress.insert(
        QStringLiteral("s7"),
        makeProgress(QStringLiteral("kernel"), QStringLiteral("内核"), 55, false));
    backend.serialProgress.insert(
        QStringLiteral("s8"),
        makeProgress(QStringLiteral("booted"), QStringLiteral("启动完成"), 100, true));
    backend.serialProgress.insert(
        QStringLiteral("s9"),
        makeProgress(QStringLiteral("test"), QStringLiteral("测试"), 100, true, 3, 12));

    ApiClient api(backend.baseUrl());
    InterfacePage page(&api);
    page.resize(1920, 1080);
    page.show();
    page.activate();
    QTableWidget *table = findTable(&page, 11);
    QVERIFY(table);
    QTRY_VERIFY_WITH_TIMEOUT(table->rowCount() == 10, 5000);
    auto progressText = [&](int row) -> QString {
      QWidget *host = table->cellWidget(row, 1);
      if (!host) return QString();
      for (ElidedLabel *l : host->findChildren<ElidedLabel *>()) {
        if (l->objectName() == QStringLiteral("loopProgressLabel"))
          return l->fullText();
      }
      return QString();
    };
    QTRY_VERIFY_WITH_TIMEOUT(progressText(4) == QStringLiteral("启动中，等待上电"),
                             5000);
    QCOMPARE(progressText(0), QStringLiteral("串口未开启"));
    QVERIFY(!progressText(0).contains(QStringLiteral("等待新板 SSH")));
    QCOMPARE(progressText(1), QStringLiteral("—"));
    QVERIFY(!progressText(1).contains(QStringLiteral("等待新板 SSH")));
    QCOMPARE(progressText(2), QStringLiteral("—"));
    QVERIFY(!progressText(2).contains(QStringLiteral("设备不可用")));
    QCOMPARE(progressText(3), QStringLiteral("等待重试（当前 SN）"));
    QTRY_VERIFY_WITH_TIMEOUT(progressText(5) == QStringLiteral("启动中，U-Boot 25%"),
                             5000);
    QTRY_VERIFY_WITH_TIMEOUT(progressText(6) == QStringLiteral("启动中，内核 55%"),
                             5000);
    QTRY_VERIFY_WITH_TIMEOUT(progressText(7) == QStringLiteral("启动完成"), 5000);
    QTRY_VERIFY_WITH_TIMEOUT(progressText(8) == QStringLiteral("接口测试 3/12"),
                             5000);
    QCOMPARE(progressText(9), QStringLiteral("接口测试 12/19"));
  }

  void interfaceInPlaceUpdateAndTabStable() {
    LoopMockBackend backend;
    QJsonObject t1 = makeLoopTask(QStringLiteral("t1"), QStringLiteral("工位1-SM13"),
                                  QStringLiteral("running"));
    t1.insert(QStringLiteral("serial_session"), QStringLiteral("ser-1"));
    QJsonObject t2 = makeLoopTask(QStringLiteral("t2"), QStringLiteral("工位2-SM13"),
                                  QStringLiteral("running"));
    t2.insert(QStringLiteral("serial_session"), QStringLiteral("ser-2"));
    backend.loopTasks = QJsonArray{t1, t2};
    backend.serialText.insert(QStringLiteral("ser-1"), QStringLiteral("LOG-A\n"));
    backend.serialText.insert(QStringLiteral("ser-2"), QStringLiteral("LOG-B\n"));
    backend.serialProgress.insert(
        QStringLiteral("ser-1"),
        makeProgress(QStringLiteral("uboot"), QStringLiteral("U-Boot"), 25, false));

    ApiClient api(backend.baseUrl());
    InterfacePage page(&api);
    page.resize(1920, 1080);
    page.show();
    page.activate();
    QTableWidget *table = findTable(&page, 11);
    QTabWidget *tabs = page.findChild<QTabWidget *>(QStringLiteral("serialTabs"));
    QVERIFY(table && tabs);
    QTRY_VERIFY_WITH_TIMEOUT(table->rowCount() == 2 && tabs->count() == 2, 5000);
    QTRY_VERIFY_WITH_TIMEOUT(
        tabs->widget(0)->findChild<QPlainTextEdit *>()->toPlainText().contains(
            QStringLiteral("LOG-A")),
        5000);
    QWidget *statusHost0 = table->cellWidget(0, 1);
    QWidget *ops0 = table->cellWidget(0, 10);
    QWidget *tabPage0 = tabs->widget(0);
    QPlainTextEdit *log0 = tabs->widget(0)->findChild<QPlainTextEdit *>();
    QVERIFY(statusHost0 && ops0 && tabPage0 && log0);
    QSignalSpy tabSpy(tabs, &QTabWidget::currentChanged);

    // 3s 刷新：同 id/同顺序，仅任务字段/串口进度变化，应原地更新，不重排行/重建 tab。
    t1.insert(QStringLiteral("message"), QStringLiteral("更新后的说明"));
    t1.insert(QStringLiteral("current_cycle"), 7);
    backend.loopTasks = QJsonArray{t1, t2};
    backend.serialProgress.insert(
        QStringLiteral("ser-1"),
        makeProgress(QStringLiteral("kernel"), QStringLiteral("内核"), 55, false));
    backend.serialText.insert(QStringLiteral("ser-1"),
                              QStringLiteral("LOG-A\nLOG-A2\n"));
    QPushButton *refresh = nullptr;
    for (QPushButton *b : page.findChildren<QPushButton *>()) {
      if (b->text() == QStringLiteral("刷新")) {
        refresh = b;
        break;
      }
    }
    QVERIFY(refresh);
    refresh->click();
    QTRY_VERIFY_WITH_TIMEOUT(
        [&]() {
          QWidget *host = table->cellWidget(0, 1);
          if (!host) return false;
          for (ElidedLabel *l : host->findChildren<ElidedLabel *>()) {
            if (l->objectName() == QStringLiteral("loopProgressLabel") &&
                l->fullText() == QStringLiteral("启动中，内核 55%"))
              return true;
          }
          return false;
        }(),
        5000);
    QTRY_VERIFY_WITH_TIMEOUT(
        log0->toPlainText().contains(QStringLiteral("LOG-A2")), 5000);
    QCOMPARE(table->cellWidget(0, 1), statusHost0);
    QCOMPARE(table->cellWidget(0, 10), ops0);
    QCOMPARE(tabs->widget(0), tabPage0);
    QCOMPARE(tabs->widget(0)->findChild<QPlainTextEdit *>(), log0);
    QCOMPARE(tabSpy.count(), 0);
    QTRY_VERIFY_WITH_TIMEOUT(
        table->item(0, 5)->text().contains(QStringLiteral("更新后的说明")), 3000);
    QCOMPARE(table->item(0, 4)->text(), QStringLiteral("7"));

    // 删除任务：移除对应 tab，保留剩余 tab 页面控件不重建。
    backend.loopTasks = QJsonArray{t1};
    refresh->click();
    QTRY_VERIFY_WITH_TIMEOUT(tabs->count() == 1 && table->rowCount() == 1, 5000);
    QCOMPARE(tabs->widget(0), tabPage0);
  }

  void interfaceClickImmediateFeedback() {
    LoopMockBackend backend;
    QJsonObject t1 = makeLoopTask(QStringLiteral("t1"), QStringLiteral("工位1-SM13"),
                                  QStringLiteral("running"));
    backend.loopTasks = QJsonArray{t1};
    QJsonObject paused = t1;
    paused.insert(QStringLiteral("status"), QStringLiteral("paused"));
    paused.insert(QStringLiteral("current_step"), QStringLiteral("paused"));
    paused.insert(QStringLiteral("message"), QStringLiteral("已暂停"));
    backend.postResponses.insert(
        QStringLiteral("interface/loop/tasks/t1/pause"),
        QJsonObject{{QStringLiteral("code"), 0},
                    {QStringLiteral("data"), paused}});
    QJsonObject resumed = t1;
    resumed.insert(QStringLiteral("status"), QStringLiteral("running"));
    resumed.insert(QStringLiteral("current_step"), QStringLiteral("waiting_plug"));
    resumed.insert(QStringLiteral("message"), QStringLiteral("已恢复"));
    backend.postResponses.insert(
        QStringLiteral("interface/loop/tasks/t1/resume"),
        QJsonObject{{QStringLiteral("code"), 0},
                    {QStringLiteral("data"), resumed}});

    ApiClient api(backend.baseUrl());
    InterfacePage page(&api);
    page.resize(1920, 1080);
    page.show();
    page.activate();
    QTableWidget *table = findTable(&page, 11);
    QVERIFY(table);
    QTRY_VERIFY_WITH_TIMEOUT(table->rowCount() == 1, 5000);
    const int tasksCallsBefore = backend.tasksCalls;
    QWidget *statusHost = table->cellWidget(0, 1);
    QVERIFY(statusHost);

    auto button = [&](const QString &text) -> QPushButton * {
      QWidget *ops = table->cellWidget(0, 10);
      if (!ops) return nullptr;
      for (QPushButton *b : ops->findChildren<QPushButton *>())
        if (b->text() == text) return b;
      return nullptr;
    };
    auto tagText = [&]() -> QString {
      QWidget *host = table->cellWidget(0, 1);
      if (!host) return QString();
      StatusTag *tag = host->findChild<StatusTag *>();
      return tag ? tag->text() : QString();
    };
    QPushButton *pause = button(QStringLiteral("暂停"));
    QVERIFY(pause);
    pause->click();
    // 请求尚未返回时，按钮应立刻禁用并显示“暂停中…”。
    QCOMPARE(pause->text(), QStringLiteral("暂停中…"));
    QCOMPARE(pause->isEnabled(), false);
    // 请求返回 data 后立即原地更新状态/按钮，不等 3s 轮询。
    QTRY_VERIFY_WITH_TIMEOUT(tagText() == QStringLiteral("已暂停"), 1500);
    QCOMPARE(table->cellWidget(0, 1), statusHost);
    QCOMPARE(backend.tasksCalls, tasksCallsBefore);
    QPushButton *resume = button(QStringLiteral("恢复"));
    QVERIFY(resume);
    resume->click();
    QCOMPARE(resume->text(), QStringLiteral("恢复中…"));
    QCOMPARE(resume->isEnabled(), false);
    QTRY_VERIFY_WITH_TIMEOUT(tagText() == QStringLiteral("运行中"), 1500);
    QCOMPARE(table->cellWidget(0, 1), statusHost);
    QVERIFY(button(QStringLiteral("暂停")));
  }

  void productionClickImmediateFeedback() {
    LoopMockBackend backend;
    backend.productionTasks = QJsonArray{QJsonObject{
        {QStringLiteral("id"), QStringLiteral("p1")},
        {QStringLiteral("name"), QStringLiteral("工位1")},
        {QStringLiteral("station_ip"), QStringLiteral("192.168.66.11")},
        {QStringLiteral("status"), QStringLiteral("running")},
        {QStringLiteral("current_step"), QStringLiteral("upgrading")},
        {QStringLiteral("current_cycle"), 2},
        {QStringLiteral("current_sn"), QStringLiteral("SN1")},
        {QStringLiteral("current_mac"), QStringLiteral("AA:BB:CC:DD:EE:FF")},
        {QStringLiteral("total_pass"), 0},
        {QStringLiteral("total_fail"), 0}}};
    QJsonObject paused = backend.productionTasks.at(0).toObject();
    paused.insert(QStringLiteral("status"), QStringLiteral("pausing"));
    paused.insert(QStringLiteral("message"), QStringLiteral("正在暂停接口测试…"));
    backend.postResponses.insert(
        QStringLiteral("production/loop/tasks/p1/pause"),
        QJsonObject{{QStringLiteral("code"), 0},
                    {QStringLiteral("data"), paused}});
    QJsonObject resumed = backend.productionTasks.at(0).toObject();
    resumed.insert(QStringLiteral("status"), QStringLiteral("running"));
    resumed.insert(QStringLiteral("message"), QStringLiteral("已恢复"));
    backend.postResponses.insert(
        QStringLiteral("production/loop/tasks/p1/resume"),
        QJsonObject{{QStringLiteral("code"), 0},
                    {QStringLiteral("data"), resumed}});

    ApiClient api(backend.baseUrl());
    ProductionPage page(&api);
    page.resize(1920, 1080);
    page.show();
    page.activate();
    QTableWidget *table = findTable(&page, 9);
    QVERIFY(table);
    QTRY_VERIFY_WITH_TIMEOUT(table->rowCount() == 1, 5000);
    QWidget *statusHost = table->cellWidget(0, 2);
    QVERIFY(statusHost);
    auto opsButton = [&](const QString &text) -> QPushButton * {
      QWidget *ops = table->cellWidget(0, 8);
      if (!ops) return nullptr;
      for (QPushButton *b : ops->findChildren<QPushButton *>())
        if (b->text() == text) return b;
      return nullptr;
    };
    auto tagText = [&]() -> QString {
      StatusTag *tag = statusHost->findChild<StatusTag *>();
      return tag ? tag->text() : QString();
    };
    QPushButton *pause = opsButton(QStringLiteral("暂停"));
    QVERIFY(pause);
    pause->click();
    QCOMPARE(pause->text(), QStringLiteral("暂停中…"));
    QCOMPARE(pause->isEnabled(), false);
    QTRY_VERIFY_WITH_TIMEOUT(tagText() == QStringLiteral("暂停中"), 1500);
    QCOMPARE(table->cellWidget(0, 2), statusHost);
    QPushButton *resume = opsButton(QStringLiteral("恢复"));
    QVERIFY(resume);
    resume->click();
    QCOMPARE(resume->text(), QStringLiteral("恢复中…"));
    QCOMPARE(resume->isEnabled(), false);
    QTRY_VERIFY_WITH_TIMEOUT(tagText() == QStringLiteral("运行中"), 1500);
    QCOMPARE(table->cellWidget(0, 2), statusHost);
  }

  void pageDestroyWithPendingSerialResponse() {
    LoopMockBackend backend;
    QJsonObject t1 = makeLoopTask(QStringLiteral("t1"), QStringLiteral("工位1-SM13"),
                                  QStringLiteral("running"));
    t1.insert(QStringLiteral("serial_session"), QStringLiteral("ser-1"));
    backend.loopTasks = QJsonArray{t1};
    backend.serialText.insert(QStringLiteral("ser-1"), QStringLiteral("X\n"));
    backend.serialDelayMs = 800;
    ApiClient api(backend.baseUrl());
    auto *page = new InterfacePage(&api);
    page->resize(1500, 900);
    page->show();
    page->activate();
    QTableWidget *table = findTable(page, 11);
    QVERIFY(table);
    QTRY_VERIFY_WITH_TIMEOUT(table->rowCount() == 1, 5000);
    // 等 1s 定时器发出 serial/tail 请求，并在 800ms 延迟响应返回前销毁页面。
    QTRY_VERIFY_WITH_TIMEOUT(backend.serialCalls >= 1, 5000);
    delete page;
    // 延迟响应此时返回；回调上下文为已销毁页面，应被 Qt 自动断开，不得访问悬空对象。
    QTest::qWait(1200);
  }
};

QTEST_MAIN(TestLoopLayout)
#include "test_loop_layout.moc"
