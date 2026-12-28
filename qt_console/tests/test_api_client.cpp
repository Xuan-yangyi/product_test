#include <QtTest>

#include <QEventLoop>
#include <QFile>
#include <QTcpServer>
#include <QTcpSocket>
#include <QTemporaryDir>
#include <QTimer>

#include "api_client.h"

// Minimal one-request HTTP server used to verify the client's method, headers
// and body without touching the real backend.
class FakeHttpServer : public QObject {
 public:
  FakeHttpServer() {
    connect(&m_server, &QTcpServer::newConnection, this, [this]() {
      QTcpSocket *socket = m_server.nextPendingConnection();
      auto *buffer = new QByteArray();
      connect(socket, &QTcpSocket::readyRead, this,
              [this, socket, buffer]() {
                buffer->append(socket->readAll());
                const int headerEnd = buffer->indexOf("\r\n\r\n");
                if (headerEnd < 0) return;
                const QByteArray headers = buffer->left(headerEnd);
                int contentLength = 0;
                const QList<QByteArray> lines = headers.split('\n');
                for (const QByteArray &line : lines) {
                  if (line.toLower().startsWith("content-length:"))
                    contentLength = line.mid(15).trimmed().toInt();
                }
                if (buffer->size() < headerEnd + 4 + contentLength) return;

                const QList<QByteArray> first =
                    lines.value(0).trimmed().split(' ');
                method = first.value(0);
                path = first.value(1);
                for (const QByteArray &line : lines) {
                  if (line.toLower().startsWith("content-type:"))
                    contentType = line.mid(13).trimmed();
                }
                body = buffer->mid(headerEnd + 4);

                QByteArray response =
                    "HTTP/1.1 " + QByteArray::number(status) + " OK\r\n";
                response += "Content-Type: application/json\r\n";
                response += "Content-Length: " +
                            QByteArray::number(responseBody.size()) + "\r\n";
                response += "Connection: close\r\n\r\n";
                response += responseBody;
                socket->write(response);
                socket->flush();
                socket->disconnectFromHost();
              });
      connect(socket, &QTcpSocket::disconnected, socket,
              &QObject::deleteLater);
      connect(socket, &QTcpSocket::disconnected, this,
              [buffer]() { delete buffer; });
    });
  }

  bool start() { return m_server.listen(QHostAddress::LocalHost, 0); }
  quint16 port() const { return m_server.serverPort(); }

  QByteArray method;
  QByteArray path;
  QByteArray contentType;
  QByteArray body;
  int status = 200;
  QByteArray responseBody = "{\"ok\":true}";

 private:
  QTcpServer m_server;
};

class TestApiClient : public QObject {
  Q_OBJECT

 private slots:
  void putSendsJson() {
    FakeHttpServer server;
    QVERIFY(server.start());
    ApiClient api(QStringLiteral("http://127.0.0.1:%1/api/v1/")
                      .arg(server.port()));

    QEventLoop loop;
    bool ok = false;
    QString error;
    api.put(QStringLiteral("config/profiles/x/dts"),
            {{QStringLiteral("dts_type"), QStringLiteral("a")}},
            [&](const QJsonDocument &, bool success, const QString &err) {
              ok = success;
              error = err;
              loop.quit();
            });
    QTimer::singleShot(3000, &loop, &QEventLoop::quit);
    loop.exec();

    QVERIFY2(ok, qPrintable(error));
    QCOMPARE(server.method, QByteArray("PUT"));
    QCOMPARE(server.path,
             QByteArray("/api/v1/config/profiles/x/dts"));
    QVERIFY(server.contentType.startsWith("application/json"));
    QVERIFY(server.body.contains("\"dts_type\":\"a\""));
  }

  void deleteAllowsEmptyBody() {
    FakeHttpServer server;
    QVERIFY(server.start());
    server.status = 204;
    server.responseBody.clear();
    ApiClient api(QStringLiteral("http://127.0.0.1:%1/api/v1/")
                      .arg(server.port()));

    QEventLoop loop;
    bool ok = false;
    QString error;
    api.del(QStringLiteral("config/profiles/x"),
            [&](const QJsonDocument &, bool success, const QString &err) {
              ok = success;
              error = err;
              loop.quit();
            });
    QTimer::singleShot(3000, &loop, &QEventLoop::quit);
    loop.exec();

    QVERIFY2(ok, qPrintable(error));
    QCOMPARE(server.method, QByteArray("DELETE"));
    QCOMPARE(server.path, QByteArray("/api/v1/config/profiles/x"));
  }

  void multipartUpload() {
    QTemporaryDir dir;
    QVERIFY(dir.isValid());
    const QString filePath = dir.filePath(QStringLiteral("sample.csv"));
    QFile file(filePath);
    QVERIFY(file.open(QIODevice::WriteOnly));
    file.write("sn0,sn1\n1,2\n");
    file.close();

    FakeHttpServer server;
    QVERIFY(server.start());
    server.responseBody = "{\"imported\":2}";
    ApiClient api(QStringLiteral("http://127.0.0.1:%1/api/v1/")
                      .arg(server.port()));

    QEventLoop loop;
    bool ok = false;
    QString error;
    api.postMultipart(QStringLiteral("oem/import/sn"),
                      {{QStringLiteral("kind"), QStringLiteral("sn")}},
                      QStringLiteral("file"), filePath,
                      [&](const QJsonDocument &, bool success,
                          const QString &err) {
                        ok = success;
                        error = err;
                        loop.quit();
                      });
    QTimer::singleShot(3000, &loop, &QEventLoop::quit);
    loop.exec();

    QVERIFY2(ok, qPrintable(error));
    QCOMPARE(server.method, QByteArray("POST"));
    QVERIFY(server.contentType.startsWith("multipart/form-data"));
    QVERIFY(server.body.contains("name=\"file\""));
    QVERIFY(server.body.contains("filename=\"sample.csv\""));
  }

  void httpErrorSurfacesServerDetail() {
    FakeHttpServer server;
    QVERIFY(server.start());
    server.status = 409;
    server.responseBody =
        "{\"detail\":\"任务已完成计划轮次（1/1），不能再恢复\"}";
    ApiClient api(QStringLiteral("http://127.0.0.1:%1/api/v1/")
                      .arg(server.port()));

    QEventLoop loop;
    bool ok = true;
    QString error;
    QJsonDocument doc;
    api.post(QStringLiteral("interface/loop/tasks/t1/resume"), QJsonObject(),
             [&](const QJsonDocument &d, bool success, const QString &err) {
               doc = d;
               ok = success;
               error = err;
               loop.quit();
             });
    QTimer::singleShot(3000, &loop, &QEventLoop::quit);
    loop.exec();

    QVERIFY(!ok);
    QVERIFY2(!error.contains(QStringLiteral("Error transferring")),
             qPrintable(error));
    QVERIFY2(error.startsWith(QStringLiteral("HTTP 409:")), qPrintable(error));
    QCOMPARE(doc.object().value(QStringLiteral("detail")).toString(),
             QStringLiteral("任务已完成计划轮次（1/1），不能再恢复"));
  }

  void downloadWritesFile() {
    FakeHttpServer server;
    QVERIFY(server.start());
    server.responseBody = "id,sn\n1,ABC\n";
    ApiClient api(QStringLiteral("http://127.0.0.1:%1/api/v1/")
                      .arg(server.port()));

    QTemporaryDir dir;
    QVERIFY(dir.isValid());
    const QString localPath = dir.filePath(QStringLiteral("export.csv"));

    QEventLoop loop;
    bool ok = false;
    QString error;
    api.download(QStringLiteral("results/export/csv"), localPath,
                 [&](bool success, const QString &err) {
                   ok = success;
                   error = err;
                   loop.quit();
                 });
    QTimer::singleShot(3000, &loop, &QEventLoop::quit);
    loop.exec();

    QVERIFY2(ok, qPrintable(error));
    QFile file(localPath);
    QVERIFY(file.open(QIODevice::ReadOnly));
    QCOMPARE(file.readAll(), QByteArray("id,sn\n1,ABC\n"));
  }
};

QTEST_GUILESS_MAIN(TestApiClient)
#include "test_api_client.moc"
