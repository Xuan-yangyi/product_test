#include <QtTest>

#include <QApplication>
#include <QEventLoop>
#include <QInputDialog>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLabel>
#include <QPushButton>
#include <QTableWidget>
#include <QTcpServer>
#include <QTcpSocket>
#include <QTimer>

#include "api_client.h"
#include "pages/interface_page.h"
#include "ui/theme.h"

namespace {

class LoopMockBackend : public QObject {
  Q_OBJECT

 public:
  explicit LoopMockBackend(QJsonObject task, QObject *parent = nullptr)
      : QObject(parent), m_task(std::move(task)) {
    if (!m_server.listen(QHostAddress::LocalHost, 0))
      qFatal("mock server listen failed");
    connect(&m_server, &QTcpServer::newConnection, this,
            &LoopMockBackend::onNewConnection);
  }

  QString baseUrl() const {
    return QStringLiteral("http://127.0.0.1:%1/api/v1/")
        .arg(m_server.serverPort());
  }

  void setTask(const QJsonObject &task) { m_task = task; }
  void setResumeResponse(int status, const QString &body) {
    m_resumeStatus = status;
    m_resumeBody = body;
  }
  void reset() {
    m_resumeRequests.clear();
    m_resumeStatus = 200;
    m_resumeBody.clear();
  }

  QVector<QJsonObject> m_resumeRequests;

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
      const QByteArray trimmed = line.trimmed();
      if (trimmed.toLower().startsWith("content-length:"))
        contentLength = trimmed.mid(15).trimmed().toInt();
    }
    const QByteArray body = raw.mid(headerEnd + 4);
    if (body.size() < contentLength) return;
    socket->setProperty("buffer", QByteArray());
    const QList<QByteArray> parts = header.split(' ');
    const QByteArray method = parts.value(0);
    QByteArray path = parts.value(1);
    const int query = path.indexOf('?');
    if (query >= 0) path = path.left(query);
    if (path.startsWith("/api/v1/")) path = path.mid(8);

    const QString p = QString::fromUtf8(path);
    const QByteArray requestBody = body.left(contentLength);
    int status = 200;
    QJsonObject reply;
    if (method == "GET" && p == QStringLiteral("interface/loop/tasks")) {
      reply = QJsonObject{{QStringLiteral("items"),
                           QJsonArray{m_task}}};
    } else if (method == "POST" && p.startsWith(
                   QStringLiteral("interface/loop/tasks/")) &&
               p.endsWith(QStringLiteral("/resume"))) {
      m_resumeRequests.append(
          QJsonDocument::fromJson(requestBody).object());
      if (m_resumeStatus != 200) {
        status = m_resumeStatus;
        QByteArray payload = m_resumeBody.toUtf8();
        QByteArray response =
            "HTTP/1.1 " + QByteArray::number(status) + " Conflict\r\n";
        response += "Content-Type: application/json\r\n";
        response += "Content-Length: " + QByteArray::number(payload.size()) +
                    "\r\n";
        response += "Connection: close\r\n\r\n";
        response += payload;
        socket->write(response);
        socket->flush();
        socket->disconnectFromHost();
        return;
      }
      reply = QJsonObject{{QStringLiteral("code"), 0},
                          {QStringLiteral("data"), m_task}};
    } else if (method == "GET" &&
               p == QStringLiteral("production/tftp/status")) {
      reply = QJsonObject{{QStringLiteral("stations"), QJsonArray()}};
    } else if (method == "GET" && p == QStringLiteral("test-types")) {
      reply = QJsonObject{{QStringLiteral("types"), QJsonArray()}};
    } else if (method == "GET" &&
               p.startsWith(QStringLiteral("test-types/"))) {
      reply = QJsonObject{{QStringLiteral("cases"), QJsonArray()}};
    } else if (method == "GET" &&
               p == QStringLiteral("config/profiles")) {
      reply = QJsonObject{{QStringLiteral("profiles"), QJsonArray()}};
    } else {
      reply = QJsonObject{{QStringLiteral("code"), 0}};
    }
    const QByteArray payload =
        QJsonDocument(reply).toJson(QJsonDocument::Compact);
    QByteArray response;
    response += "HTTP/1.1 200 OK\r\n";
    response += "Content-Type: application/json\r\n";
    response += "Content-Length: " + QByteArray::number(payload.size()) +
                "\r\n";
    response += "Connection: close\r\n\r\n";
    response += payload;
    socket->write(response);
    socket->flush();
    socket->disconnectFromHost();
  }

  QTcpServer m_server;
  QJsonObject m_task;
  int m_resumeStatus = 200;
  QString m_resumeBody;
};

QJsonObject makeTask(const QString &id, int maxCycles, int currentCycle,
                     const QString &step) {
  return QJsonObject{
      {QStringLiteral("id"), id},
      {QStringLiteral("name"), QStringLiteral("工位2-SM13")},
      {QStringLiteral("station_no"), QStringLiteral("2")},
      {QStringLiteral("station_ip"), QStringLiteral("192.168.1.10")},
      {QStringLiteral("status"), QStringLiteral("stopped")},
      {QStringLiteral("current_cycle"), currentCycle},
      {QStringLiteral("max_cycles"), maxCycles},
      {QStringLiteral("current_step"), step},
      {QStringLiteral("last_result"), QStringLiteral("pass")},
      {QStringLiteral("current_device_sn"),
       QStringLiteral("HQDZTM0BFABBG9038")},
      {QStringLiteral("message"), QStringLiteral("达到计划轮次 1")}};
}

QTableWidget *loopTable(QWidget *page) {
  for (QTableWidget *table : page->findChildren<QTableWidget *>()) {
    if (table->columnCount() == 11) return table;
  }
  return nullptr;
}

QPushButton *rowButton(QWidget *page, int row, const QString &text) {
  QTableWidget *table = loopTable(page);
  if (!table || row >= table->rowCount()) return nullptr;
  QWidget *ops = table->cellWidget(row, 10);
  if (!ops) return nullptr;
  for (QPushButton *button : ops->findChildren<QPushButton *>()) {
    if (button->text() == text) return button;
  }
  return nullptr;
}

}  // namespace

class TestInterfaceResume : public QObject {
  Q_OBJECT

 private slots:
  void initTestCase() { Theme::apply(*qApp); }

  void budgetExhaustedResumePromptsForNewMaxCycles() {
    LoopMockBackend backend(makeTask(QStringLiteral("t1"), 1, 1,
                                     QStringLiteral("done")));
    ApiClient api(backend.baseUrl());
    InterfacePage page(&api);
    page.resize(1500, 1000);
    page.show();
    page.activate();
    QTRY_VERIFY_WITH_TIMEOUT(loopTable(&page) &&
                                 loopTable(&page)->rowCount() >= 1,
                             8000);
    QPushButton *resume = rowButton(&page, 0, QStringLiteral("恢复"));
    QVERIFY(resume);

    QTimer::singleShot(100, []() {
      for (QWidget *w : QApplication::topLevelWidgets()) {
        auto *dialog = qobject_cast<QInputDialog *>(w);
        if (dialog && dialog->isVisible()) {
          dialog->setIntValue(5);
          dialog->accept();
          return;
        }
      }
    });
    resume->click();
    QTRY_VERIFY_WITH_TIMEOUT(backend.m_resumeRequests.size() == 1, 5000);
    QCOMPARE(backend.m_resumeRequests.first().value(
                 QStringLiteral("max_cycles")).toInt(),
             5);
  }

  void resumeErrorShowsBackendDetail() {
    LoopMockBackend backend(makeTask(QStringLiteral("t2"), 0, 1,
                                     QStringLiteral("stopped")));
    backend.setResumeResponse(
        409, QStringLiteral(
                 "{\"detail\":\"任务已完成计划轮次（1/1），不能再恢复\"}"));
    ApiClient api(backend.baseUrl());
    InterfacePage page(&api);
    page.resize(1500, 1000);
    page.show();
    page.activate();
    QTRY_VERIFY_WITH_TIMEOUT(loopTable(&page) &&
                                 loopTable(&page)->rowCount() >= 1,
                             8000);
    QPushButton *resume = rowButton(&page, 0, QStringLiteral("恢复"));
    QVERIFY(resume);
    resume->click();
    QTRY_VERIFY_WITH_TIMEOUT(backend.m_resumeRequests.size() == 1, 5000);
    bool found = false;
    QTRY_VERIFY_WITH_TIMEOUT(
        ([&]() {
          for (QLabel *label : page.findChildren<QLabel *>()) {
            const QString text = label->text();
            if (text.contains(QStringLiteral("恢复失败")) &&
                text.contains(QStringLiteral("任务已完成计划轮次")) &&
                !text.contains(QStringLiteral("Error transferring"))) {
              found = true;
              return true;
            }
          }
          return false;
        })(),
        5000);
    QVERIFY(found);
  }
};

QTEST_MAIN(TestInterfaceResume)
#include "test_interface_resume.moc"
