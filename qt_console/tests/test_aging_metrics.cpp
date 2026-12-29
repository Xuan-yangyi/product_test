#include <QtTest>

#include <QApplication>
#include <QCheckBox>
#include <QDialog>
#include <QDir>
#include <QElapsedTimer>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLabel>
#include <QPushButton>
#include <QTcpServer>
#include <QTcpSocket>
#include <QTimer>

#include "api_client.h"
#include "pages/aging_page.h"
#include "ui/charts.h"
#include "ui/theme.h"

namespace {

// Minimal HTTP fixture: serves tests/cluster, tests/cluster/{id}, tests/{id}/metrics
// (or 404) and tests/{id}/temperature (fallback), plus test/{id}/loop-timing.
class AgingMockBackend : public QObject {
  Q_OBJECT

 public:
  AgingMockBackend() {
    if (!m_server.listen(QHostAddress::LocalHost, 0))
      qFatal("mock server listen failed");
    connect(&m_server, &QTcpServer::newConnection, this,
            &AgingMockBackend::onNewConnection);
  }
  QString baseUrl() const {
    return QStringLiteral("http://127.0.0.1:%1/api/v1/")
        .arg(m_server.serverPort());
  }

  bool metrics404 = false;
  bool metricsEmpty = false;
  QJsonObject metricsDoc;
  QJsonObject temperatureDoc;
  QJsonObject clusterDetail;
  QStringList seenPaths;
  int metricsRequests = 0;
  int temperatureRequests = 0;

 private:
  void onNewConnection() {
    while (QTcpSocket *socket = m_server.nextPendingConnection()) {
      connect(socket, &QTcpSocket::readyRead, this,
              [this, socket]() { onReadyRead(socket); });
      connect(socket, &QTcpSocket::disconnected, socket,
              &QObject::deleteLater);
    }
  }

  void respond(QTcpSocket *socket, int status, const QJsonObject &body) {
    const QByteArray payload =
        QJsonDocument(body).toJson(QJsonDocument::Compact);
    QByteArray response = "HTTP/1.1 " + QByteArray::number(status) + " OK\r\n";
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
    const int query = path.indexOf('?');
    if (query >= 0) path = path.left(query);
    if (path.startsWith("/api/v1/")) path = path.mid(8);
    const QString p = QString::fromUtf8(path);
    seenPaths << p;
    if (method != "GET") {
      respond(socket, 200, QJsonObject{{"ok", true}});
      return;
    }
    if (p == QStringLiteral("tests/cluster")) {
      respond(socket, 200,
              QJsonObject{{"clusters",
                           QJsonArray{QJsonObject{
                               {"cluster_id", "c1"}, {"status", "running"}}}}});
      return;
    }
    if (p == QStringLiteral("tests/cluster/c1")) {
      respond(socket, 200, clusterDetail);
      return;
    }
    if (p.endsWith(QStringLiteral("/metrics"))) {
      ++metricsRequests;
      if (metrics404) {
        respond(socket, 404, QJsonObject{{"detail", "Not Found"}});
        return;
      }
      if (metricsEmpty) {
        respond(socket, 200, QJsonObject{{"data", QJsonArray()},
                                         {"summary", QJsonObject()},
                                         {"count", 0}});
        return;
      }
      respond(socket, 200, metricsDoc);
      return;
    }
    if (p.endsWith(QStringLiteral("/temperature"))) {
      ++temperatureRequests;
      respond(socket, 200, temperatureDoc);
      return;
    }
    if (p.endsWith(QStringLiteral("/loop-timing"))) {
      respond(socket, 200,
              QJsonObject{{"aging_loops",
                           QJsonArray{QJsonObject{{"loop", 1},
                                                  {"duration_sec", 12}}}}});
      return;
    }
    respond(socket, 200, QJsonObject{{"code", 0}});
  }

  QTcpServer m_server;
};

QJsonObject makeClusterDetail() {
  return QJsonObject{
      {QStringLiteral("cluster_id"), QStringLiteral("c1")},
      {QStringLiteral("status"), QStringLiteral("running")},
      {QStringLiteral("summary"),
       QJsonObject{{"total", 1}, {"completed", 0}, {"failed", 0}}},
      {QStringLiteral("nodes"),
       QJsonArray{QJsonObject{
           {QStringLiteral("test_id"), QStringLiteral("t1")},
           {QStringLiteral("device_ip"), QStringLiteral("10.0.0.2")},
           {QStringLiteral("status"), QStringLiteral("running")},
           {QStringLiteral("current_temp"), 55.0},
           {QStringLiteral("params"), QJsonObject{{"loop", 1}}}}}}};
}

QJsonObject makeMetricsDoc(int samples) {
  QJsonArray data;
  for (int i = 0; i < samples; ++i) {
    QJsonObject item;
    item["elapsed_s"] = i * 5;
    item["thermal_c"] = QJsonArray{50.0 + (i % 10) * 0.5, 49.0, 47.0};
    item["fan_rpm"] = 2500 + i;
    item["cpu_mhz"] = 2300;
    item["tpu_mhz"] = 1900;
    item["cpu_util"] = 10.0 + (i % 7);
    item["tpu_util"] = 5.0 + (i % 3);
    item["venc_fps"] = 0;
    item["vdec_fps"] = 30;
    item["jpu_fps"] = 559;
    data.append(item);
  }
  return QJsonObject{
      {QStringLiteral("test_id"), QStringLiteral("t1")},
      {QStringLiteral("data"), data},
      {QStringLiteral("count"), samples},
      {QStringLiteral("summary"),
       QJsonObject{
           {QStringLiteral("temp"),
            QJsonObject{{"max", 54.5}, {"avg", 52.2}, {"last", 53.0}}},
           {QStringLiteral("fan"), QJsonObject{{"last", 2509}}},
           {QStringLiteral("cpu_util"), QJsonObject{{"last", 12.0}}},
           {QStringLiteral("tpu_util"), QJsonObject{{"last", 6.0}}}}}};
}

QLabel *labelWithPrefix(QWidget *root, const QString &prefix) {
  for (QLabel *label : root->findChildren<QLabel *>()) {
    if (label->text().startsWith(prefix)) return label;
  }
  return nullptr;
}

}  // namespace

class TestAgingMetrics : public QObject {
  Q_OBJECT

 private slots:
  void initTestCase() { Theme::apply(*qApp); }

  void chartDefaultsAndLegendToggle() {
    AgingMetricsChart chart;
    QVERIFY(chart.isMetricVisible(AgingMetric::Temp));
    QVERIFY(chart.isMetricVisible(AgingMetric::CpuUtil));
    QVERIFY(chart.isMetricVisible(AgingMetric::TpuUtil));
    QVERIFY(!chart.isMetricVisible(AgingMetric::Fan));
    QVERIFY(!chart.isMetricVisible(AgingMetric::JpuFps));
    QCOMPARE(chart.visibleMetrics().size(), 3);

    // legend checkbox click toggles the series
    QCheckBox *fan = chart.legendCheckBox(AgingMetric::Fan);
    QVERIFY(fan);
    QVERIFY(!fan->isChecked());
    fan->click();
    QVERIFY(chart.isMetricVisible(AgingMetric::Fan));
    QVERIFY(fan->isChecked());
    chart.setMetricVisible(AgingMetric::Fan, false);
    QVERIFY(!chart.isMetricVisible(AgingMetric::Fan));
    QVERIFY(!fan->isChecked());
  }

  void chartFormatEmptyAndDownsample() {
    QCOMPARE(AgingMetricsChart::formatMetric(AgingMetric::Temp, 54.2),
             QStringLiteral("54.2 °C"));
    QCOMPARE(AgingMetricsChart::formatMetric(AgingMetric::Fan, 2512),
             QStringLiteral("2512 RPM"));
    QCOMPARE(AgingMetricsChart::formatMetric(AgingMetric::CpuUtil, 12.3),
             QStringLiteral("12.3%"));
    QCOMPARE(AgingMetricsChart::formatMetric(AgingMetric::JpuFps, 559),
             QStringLiteral("559 fps"));
    QCOMPARE(AgingMetricsChart::formatMetric(AgingMetric::TpuUtil,
                                             std::nan("")),
             QStringLiteral("-"));

    QVector<AgingMetricPoint> points;
    for (int i = 0; i < 2500; ++i) {
      AgingMetricPoint p;
      p.timeSec = i * 5;
      p.set(AgingMetric::Temp, 50.0 + i * 0.01);
      points.append(p);
    }
    const QVector<AgingMetricPoint> thin =
        AgingMetricsChart::downsample(points, 1000);
    QVERIFY(thin.size() <= 1000);
    QVERIFY(thin.size() >= 900);
    QCOMPARE(thin.first().timeSec, points.first().timeSec);
    QCOMPARE(thin.last().timeSec, points.last().timeSec);

    AgingMetricsChart chart;
    chart.setPoints(points);
    QVERIFY(chart.points().size() <= 1000);
  }

  void hoverTextShowsAllMetricsWithDash() {
    AgingMetricsChart chart;
    QVector<AgingMetricPoint> points;
    AgingMetricPoint p;
    p.timeSec = 120;
    p.set(AgingMetric::Temp, 54.2);
    p.set(AgingMetric::Fan, 2512);
    p.set(AgingMetric::CpuUtil, 12.3);
    // TPU util / fps intentionally missing -> "-"
    points.append(p);
    chart.setPoints(points);
    const QString text = chart.hoverText(0);
    QVERIFY(text.contains(QStringLiteral("时间：120 s")));
    QVERIFY(text.contains(QStringLiteral("温度：54.2 °C")));
    QVERIFY(text.contains(QStringLiteral("风扇：2512 RPM")));
    QVERIFY(text.contains(QStringLiteral("CPU 利用率：12.3%")));
    QVERIFY(text.contains(QStringLiteral("TPU 利用率：-")));
    QVERIFY(text.contains(QStringLiteral("JPU fps：-")));
    chart.setHoverIndex(0);
    QCOMPARE(chart.hoverIndex(), 0);
  }

  void metricsChartLoadsAndUpdatesNodeCard() {
    AgingMockBackend backend;
    backend.clusterDetail = makeClusterDetail();
    backend.metricsDoc = makeMetricsDoc(5);
    ApiClient api(backend.baseUrl());
    AgingPage page(&api);
    page.resize(1500, 1000);
    page.show();
    page.activate();
    QTRY_VERIFY_WITH_TIMEOUT(backend.seenPaths.contains(
                                 QStringLiteral("tests/cluster/c1")),
                             5000);
    QTRY_VERIFY_WITH_TIMEOUT(
        ([&]() {
          for (QLabel *l : page.findChildren<QLabel *>()) {
            if (l->text().contains(QStringLiteral("温度：55.0 °C")) &&
                l->text().contains(QStringLiteral("风扇：-")) &&
                l->text().contains(QStringLiteral("TPU 利用率：-")))
              return true;
          }
          return false;
        })(),
        5000);

    QPushButton *chartButton = nullptr;
    for (QPushButton *b : page.findChildren<QPushButton *>()) {
      if (b->text() == QStringLiteral("查看曲线")) {
        chartButton = b;
        break;
      }
    }
    QVERIFY(chartButton);
    chartButton->click();
    QTRY_VERIFY_WITH_TIMEOUT(backend.metricsRequests >= 1, 5000);
    QCOMPARE(backend.temperatureRequests, 0);
    AgingMetricsChart *chart =
        page.findChild<AgingMetricsChart *>(QStringLiteral("agingMetricsChart"));
    QVERIFY(chart);
    QTRY_VERIFY_WITH_TIMEOUT(chart->points().size() == 5, 5000);
    QLabel *summary = labelWithPrefix(&page, QStringLiteral("最高 54.5 °C"));
    QVERIFY(summary);
    QVERIFY(summary->text().contains(QStringLiteral("平均 52.2 °C")));
    QVERIFY(summary->text().contains(QStringLiteral("最后 53.0 °C")));
    // node card refreshed from latest metrics sample
    QTRY_VERIFY_WITH_TIMEOUT(
        ([&]() {
          for (QLabel *l : page.findChildren<QLabel *>()) {
            if (l->text().contains(QStringLiteral("风扇：2504 RPM")) &&
                l->text().contains(QStringLiteral("TPU 利用率：6.0%")))
              return true;
          }
          return false;
        })(),
        3000);
    const QString shotDir = qEnvironmentVariable("PT_AGING_SHOT_DIR");
    if (!shotDir.isEmpty()) {
      QDir().mkpath(shotDir);
      page.grab().save(shotDir + QStringLiteral("/aging-page-node-card.png"));
      chart->grab().save(shotDir + QStringLiteral("/aging-metrics-chart.png"));
      if (auto *dlg = page.findChild<QDialog *>())
        dlg->grab().save(shotDir + QStringLiteral("/aging-metrics-dialog.png"));
    }
  }

  void metrics404FallsBackToTemperature() {
    AgingMockBackend backend;
    backend.clusterDetail = makeClusterDetail();
    backend.metrics404 = true;
    backend.temperatureDoc = QJsonObject{
        {QStringLiteral("data"),
         QJsonArray{QJsonObject{{"aging_sec", 0}, {"temp_c", 50.0}},
                    QJsonObject{{"aging_sec", 5}, {"temp_c", 52.0}}}},
        {QStringLiteral("max_temp"), 52.0},
        {QStringLiteral("avg_temp"), 51.0}};
    ApiClient api(backend.baseUrl());
    AgingPage page(&api);
    page.resize(1500, 1000);
    page.show();
    page.activate();
    QTRY_VERIFY_WITH_TIMEOUT(backend.seenPaths.contains(
                                 QStringLiteral("tests/cluster/c1")),
                             5000);
    QPushButton *chartButton = nullptr;
    for (QPushButton *b : page.findChildren<QPushButton *>()) {
      if (b->text() == QStringLiteral("查看曲线")) {
        chartButton = b;
        break;
      }
    }
    QVERIFY(chartButton);
    chartButton->click();
    QTRY_VERIFY_WITH_TIMEOUT(backend.temperatureRequests >= 1, 5000);
    AgingMetricsChart *chart =
        page.findChild<AgingMetricsChart *>(QStringLiteral("agingMetricsChart"));
    QVERIFY(chart);
    QTRY_VERIFY_WITH_TIMEOUT(chart->points().size() == 2, 5000);
    QCOMPARE(chart->points().at(1).value(AgingMetric::Temp), 52.0);
    QLabel *summary = labelWithPrefix(&page, QStringLiteral("最高 52.0 °C"));
    QVERIFY(summary);
    QVERIFY(summary->text().contains(QStringLiteral("旧温度接口")));
  }

  void metricsEmptyFallsBackToTemperature() {
    AgingMockBackend backend;
    backend.clusterDetail = makeClusterDetail();
    backend.metricsEmpty = true;
    backend.temperatureDoc = QJsonObject{
        {QStringLiteral("data"),
         QJsonArray{QJsonObject{{"aging_sec", 0}, {"temp_c", 48.0}}}}};
    ApiClient api(backend.baseUrl());
    AgingPage page(&api);
    page.resize(1500, 1000);
    page.show();
    page.activate();
    QTRY_VERIFY_WITH_TIMEOUT(backend.seenPaths.contains(
                                 QStringLiteral("tests/cluster/c1")),
                             5000);
    QPushButton *chartButton = nullptr;
    for (QPushButton *b : page.findChildren<QPushButton *>()) {
      if (b->text() == QStringLiteral("查看曲线")) {
        chartButton = b;
        break;
      }
    }
    QVERIFY(chartButton);
    chartButton->click();
    QTRY_VERIFY_WITH_TIMEOUT(backend.temperatureRequests >= 1, 5000);
    AgingMetricsChart *chart =
        page.findChild<AgingMetricsChart *>(QStringLiteral("agingMetricsChart"));
    QVERIFY(chart);
    QTRY_VERIFY_WITH_TIMEOUT(chart->points().size() == 1, 5000);
  }
};

QTEST_MAIN(TestAgingMetrics)
#include "test_aging_metrics.moc"
