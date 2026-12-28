#include <QtTest>

#include <QApplication>
#include <QComboBox>
#include <QDir>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLabel>
#include <QLineEdit>
#include <QPushButton>
#include <QTableWidget>
#include <QTcpServer>
#include <QTcpSocket>

#include "api_client.h"
#include "pages/result_detail_page.h"
#include "pages/results_page.h"
#include "ui/theme.h"

// G4 走查：结果页/详情返工追溯字段（test_code / wo_no / device_sn / ref_sn）
// 与产测码/工单号/Device SN 筛选。只连本机 mock 后端，不连现场平台。
class ResultsMockBackend : public QObject {
  Q_OBJECT

 public:
  explicit ResultsMockBackend(QObject *parent = nullptr) : QObject(parent) {
    if (!m_server.listen(QHostAddress::LocalHost, 0))
      qFatal("mock server listen failed");
    connect(&m_server, &QTcpServer::newConnection, this,
            &ResultsMockBackend::onNewConnection);
  }

  QString baseUrl() const {
    return QStringLiteral("http://127.0.0.1:%1/api/v1/").arg(m_server.serverPort());
  }

  QStringList queries;

 private:
  void onNewConnection() {
    while (QTcpSocket *socket = m_server.nextPendingConnection()) {
      connect(socket, &QTcpSocket::readyRead, this,
              [this, socket]() { onReadyRead(socket); });
      connect(socket, &QTcpSocket::disconnected, socket,
              &QObject::deleteLater);
    }
  }

  void onReadyRead(QTcpSocket *socket) {
    QByteArray raw = socket->property("buffer").toByteArray();
    raw += socket->readAll();
    socket->setProperty("buffer", raw);
    const int headerEnd = raw.indexOf("\r\n\r\n");
    if (headerEnd < 0) return;
    const QByteArray header = raw.left(headerEnd);
    int contentLength = 0;
    for (const QByteArray &line : header.split('\n')) {
      if (line.trimmed().toLower().startsWith("content-length:"))
        contentLength = line.trimmed().mid(15).trimmed().toInt();
    }
    const QByteArray body = raw.mid(headerEnd + 4);
    if (body.size() < contentLength) return;
    socket->setProperty("buffer", QByteArray());
    const QList<QByteArray> parts = header.split(' ');
    const QByteArray method = parts.value(0);
    QByteArray path = parts.value(1);
    if (path.startsWith("/api/v1/")) path = path.mid(8);

    QJsonObject reply = handle(method, QString::fromUtf8(path));
    const QByteArray payload =
        QJsonDocument(reply).toJson(QJsonDocument::Compact);
    QByteArray response;
    response += "HTTP/1.1 200 OK\r\n";
    response += "Content-Type: application/json\r\n";
    response += "Content-Length: " + QByteArray::number(payload.size()) + "\r\n";
    response += "Connection: close\r\n\r\n";
    response += payload;
    socket->write(response);
    socket->flush();
    socket->disconnectFromHost();
  }

  QJsonObject handle(const QByteArray &method, const QString &rawPath) {
    if (!rawPath.startsWith(QStringLiteral("results/statistics")) &&
        rawPath.startsWith(QStringLiteral("results")) &&
        !rawPath.contains(QStringLiteral("/logs")) &&
        !rawPath.contains(QStringLiteral("/syslog")) &&
        rawPath.contains('?'))
      queries << rawPath;
    int q = rawPath.indexOf('?');
    const QString path = q >= 0 ? rawPath.left(q) : rawPath;
    if (path == QStringLiteral("test-types"))
      return QJsonObject{{QStringLiteral("types"), QJsonArray()}};
    if (path.startsWith(QStringLiteral("result-batches")))
      return QJsonObject{{QStringLiteral("batches"), QJsonArray()}};
    if (path == QStringLiteral("results/statistics"))
      return QJsonObject{{QStringLiteral("total"), 1},
                         {QStringLiteral("completed"), 1},
                         {QStringLiteral("failed"), 0},
                         {QStringLiteral("pass_rate"), 100.0}};
    if (path == QStringLiteral("results")) {
      QJsonObject item{
          {QStringLiteral("test_id"), QStringLiteral("t-rw-results-1")},
          {QStringLiteral("test_type"), QStringLiteral("se13_interface_test")},
          {QStringLiteral("product_model"), QStringLiteral("SE13")},
          {QStringLiteral("serial_number"), QStringLiteral("HQDZTE0BFABBF0201")},
          {QStringLiteral("test_code"), QStringLiteral("AATEKHP8RW1")},
          {QStringLiteral("wo_no"), QStringLiteral("WO-20261227-RW04")},
          {QStringLiteral("device_sn"), QStringLiteral("HQDZTE0BFABBF0201")},
          {QStringLiteral("batch"), QString()},
          {QStringLiteral("status"), QStringLiteral("completed")},
          {QStringLiteral("passed"), 1},
          {QStringLiteral("failed"), 0},
          {QStringLiteral("duration_seconds"), 12.0},
          {QStringLiteral("created_at"), QStringLiteral("2026-12-27 21:00:00")},
          {QStringLiteral("params"),
           QJsonObject{{QStringLiteral("ref_sn"), QStringLiteral("HQDZTE0BFABBF0200")},
                       {QStringLiteral("claim_key"), QStringLiteral("HQDZTE0BFABBF0201")},
                       {QStringLiteral("device_sn"), QStringLiteral("HQDZTE0BFABBF0201")}}}};
      return QJsonObject{{QStringLiteral("total"), 1},
                         {QStringLiteral("page"), 1},
                         {QStringLiteral("page_size"), 20},
                         {QStringLiteral("items"), QJsonArray{item}}};
    }
    if (path == QStringLiteral("results/t-rw-results-1")) {
      return QJsonObject{
          {QStringLiteral("test_id"), QStringLiteral("t-rw-results-1")},
          {QStringLiteral("test_type"), QStringLiteral("se13_interface_test")},
          {QStringLiteral("product_model"), QStringLiteral("SE13")},
          {QStringLiteral("serial_number"), QStringLiteral("HQDZTE0BFABBF0201")},
          {QStringLiteral("test_code"), QStringLiteral("AATEKHP8RW1")},
          {QStringLiteral("wo_no"), QStringLiteral("WO-20261227-RW04")},
          {QStringLiteral("device_sn"), QStringLiteral("HQDZTE0BFABBF0201")},
          {QStringLiteral("params"),
           QJsonObject{{QStringLiteral("ref_sn"), QStringLiteral("HQDZTE0BFABBF0200")},
                       {QStringLiteral("claim_key"), QStringLiteral("HQDZTE0BFABBF0201")}}},
          {QStringLiteral("status"), QStringLiteral("completed")},
          {QStringLiteral("passed"), 2},
          {QStringLiteral("failed"), 0},
          {QStringLiteral("skipped"), 1},
          {QStringLiteral("duration_seconds"), 12.0},
          {QStringLiteral("stop_reason"), QStringLiteral("aborted")},
          {QStringLiteral("created_at"), QStringLiteral("2026-12-27 21:00:00")},
          {QStringLiteral("finished_at"), QStringLiteral("2026-12-27 21:00:12")},
          {QStringLiteral("steps"),
           QJsonArray{
               QJsonObject{{QStringLiteral("step_index"), 1},
                           {QStringLiteral("step_label"), QStringLiteral("芯片检查")},
                           {QStringLiteral("step_name"), QStringLiteral("chip_check")},
                           {QStringLiteral("result"), QStringLiteral("pass")},
                           {QStringLiteral("message"), QStringLiteral("ok")}},
               QJsonObject{{QStringLiteral("step_index"), 2},
                           {QStringLiteral("step_label"), QStringLiteral("HDMI检查")},
                           {QStringLiteral("step_name"), QStringLiteral("hdmi_check")},
                           {QStringLiteral("result"), QStringLiteral("skip")},
                           {QStringLiteral("message"), QStringLiteral("未接显示器")}}}}};
    }
    if (path == QStringLiteral("results/t-rw-results-1/logs") ||
        path == QStringLiteral("results/t-rw-results-1/syslog"))
      return QJsonObject{{QStringLiteral("lines"), QJsonArray()}};
    return QJsonObject{{QStringLiteral("code"), 0},
                       {QStringLiteral("items"), QJsonArray()}};
  }

  QTcpServer m_server;
};

class TestReworkResultsUi : public QObject {
  Q_OBJECT

 private slots:
  void initTestCase() { Theme::apply(*qApp); }

  void resultsFiltersAndColumns() {
    ResultsMockBackend backend;
    ApiClient api(backend.baseUrl());
    ResultsPage page(&api);
    page.resize(1600, 1000);
    page.show();
    page.activate();

    QTableWidget *table = nullptr;
    QTRY_VERIFY_WITH_TIMEOUT(
        (table = [&]() -> QTableWidget * {
          for (QTableWidget *t : page.findChildren<QTableWidget *>())
            if (t->columnCount() == 14) return t;
          return nullptr;
        }()) != nullptr &&
            table->rowCount() >= 1,
        6000);

    QVERIFY2(table->item(0, 5) &&
                 table->item(0, 5)->text() == QStringLiteral("AATEKHP8RW1"),
             "结果页应有产测码列");
    QVERIFY2(table->item(0, 6) &&
                 table->item(0, 6)->text() == QStringLiteral("WO-20261227-RW04"),
             "结果页应有工单号列");
    QVERIFY2(table->item(0, 7) &&
                 table->item(0, 7)->text() == QStringLiteral("HQDZTE0BFABBF0201"),
             "结果页应有 Device SN 列");

    auto *testCodeEdit = page.findChild<QLineEdit *>("resultsTestCodeFilter");
    auto *woNoEdit = page.findChild<QLineEdit *>("resultsWoNoFilter");
    auto *deviceSnEdit = page.findChild<QLineEdit *>("resultsDeviceSnFilter");
    QVERIFY(testCodeEdit && woNoEdit && deviceSnEdit);
    testCodeEdit->setText(QStringLiteral("AATEKHP8RW1"));
    woNoEdit->setText(QStringLiteral("WO-20261227-RW04"));
    deviceSnEdit->setText(QStringLiteral("HQDZTE0BFABBF0201"));
    QPushButton *query = nullptr;
    for (QPushButton *b : page.findChildren<QPushButton *>())
      if (b->text().contains(QStringLiteral("查询"))) query = b;
    QVERIFY(query);
    const int before = backend.queries.size();
    query->click();
    QTRY_VERIFY_WITH_TIMEOUT(backend.queries.size() > before, 5000);
    const QString last = backend.queries.last();
    QVERIFY2(last.contains(QStringLiteral("test_code=AATEKHP8RW1")),
             qPrintable(last));
    QVERIFY2(last.contains(QStringLiteral("wo_no=WO-20261227-RW04")),
             qPrintable(last));
    QVERIFY2(last.contains(QStringLiteral("device_sn=HQDZTE0BFABBF0201")),
             qPrintable(last));

    const QString shotDir = qEnvironmentVariable(
        "PT_REWORK_SHOT_DIR", QStringLiteral("/tmp/rework-qt-shots"));
    QDir().mkpath(shotDir);
    page.grab().save(shotDir + QStringLiteral("/results-rework-trace.png"));
  }

  void resultDetailReworkTrace() {
    ResultsMockBackend backend;
    ApiClient api(backend.baseUrl());
    ResultDetailPage page(&api);
    page.resize(1400, 1000);
    page.setParams(QJsonObject{{QStringLiteral("id"),
                                QStringLiteral("t-rw-results-1")}});
    page.show();
    page.activate();

    auto pageText = [&page]() {
      QStringList parts;
      for (QLabel *l : page.findChildren<QLabel *>())
        if (!l->text().isEmpty()) parts << l->text();
      return parts.join(QLatin1Char('\n'));
    };
    QTRY_VERIFY_WITH_TIMEOUT(
        pageText().contains(QStringLiteral("AATEKHP8RW1")) &&
            pageText().contains(QStringLiteral("t-rw-results-1")),
        6000);
    const QString text = pageText();
    QVERIFY2(text.contains(QStringLiteral("WO-20261227-RW04")),
             qPrintable(text));
    QVERIFY2(text.contains(QStringLiteral("HQDZTE0BFABBF0201")),
             qPrintable(text));
    QVERIFY2(text.contains(QStringLiteral("HQDZTE0BFABBF0200")),
             qPrintable(text));
    QVERIFY2(text.contains(QStringLiteral("人工停止")), qPrintable(text));
    QVERIFY2(text.contains(QStringLiteral("本次测试有 1 项跳过")),
             qPrintable(text));

    const QString shotDir = qEnvironmentVariable(
        "PT_REWORK_SHOT_DIR", QStringLiteral("/tmp/rework-qt-shots"));
    QDir().mkpath(shotDir);
    page.grab().save(shotDir +
                     QStringLiteral("/result-detail-rework-trace.png"));
  }
};

QTEST_MAIN(TestReworkResultsUi)
#include "test_rework_results_ui.moc"
