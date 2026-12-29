#include <QtTest>

#include <QApplication>
#include <QComboBox>
#include <QDir>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLabel>
#include <QMessageBox>
#include <QPushButton>
#include <QSettings>
#include <QTableWidget>
#include <QTcpServer>
#include <QTcpSocket>
#include <QTimer>

#include "api_client.h"
#include "pages/firmware_page.h"
#include "ui/product_line.h"
#include "ui/theme.h"

namespace {

class FirmwareMockBackend : public QObject {
  Q_OBJECT

 public:
  explicit FirmwareMockBackend(QObject *parent = nullptr) : QObject(parent) {
    if (!m_server.listen(QHostAddress::LocalHost, 0))
      qFatal("mock server listen failed");
    connect(&m_server, &QTcpServer::newConnection, this,
            &FirmwareMockBackend::onNewConnection);
  }
  QString baseUrl() const {
    return QStringLiteral("http://127.0.0.1:%1/api/v1/")
        .arg(m_server.serverPort());
  }

  QJsonObject pool;
  QString boundVersion;
  QStringList deleteRequests;
  int deleteStatus = 200;
  QString deleteBody;
  int stateCalls = 0;

 private:
  void onNewConnection() {
    while (QTcpSocket *socket = m_server.nextPendingConnection()) {
      connect(socket, &QTcpSocket::readyRead, this,
              [this, socket]() { onReadyRead(socket); });
      connect(socket, &QTcpSocket::disconnected, socket,
              &QObject::deleteLater);
    }
  }
  void respond(QTcpSocket *socket, int status, const QByteArray &payload) {
    QByteArray response =
        "HTTP/1.1 " + QByteArray::number(status) + " OK\r\n";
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
    const int query = path.indexOf('?');
    QByteArray queryStr;
    if (query >= 0) {
      queryStr = path.mid(query + 1);
      path = path.left(query);
    }
    if (path.startsWith("/api/v1/")) path = path.mid(8);
    const QString p = QString::fromUtf8(path);

    if (method == "DELETE" && p.startsWith(QStringLiteral("firmware/pool/"))) {
      deleteRequests << (p + QStringLiteral("?") + QString::fromUtf8(queryStr));
      if (deleteStatus != 200) {
        respond(socket, deleteStatus, deleteBody.toUtf8());
        return;
      }
      const QStringList seg = p.split(QLatin1Char('/'));
      const QString version = seg.size() >= 4 ? seg.at(3) : QString();
      pool.remove(version);
      respond(socket, 200,
              QJsonDocument(QJsonObject{
                                {"code", 0},
                                {"data",
                                 QJsonObject{{"line", seg.at(2)},
                                             {"version", version},
                                             {"removed_bytes", 123456},
                                             {"index_removed", 1},
                                             {"shared_lines", QJsonArray()},
                                             {"shared_with", QJsonArray()},
                                             {"note", ""},
                                             {"warnings", QJsonArray()}}}})
                  .toJson(QJsonDocument::Compact));
      return;
    }
    if (method == "GET" && p == QStringLiteral("firmware/feature")) {
      respond(socket, 200,
              QJsonDocument(QJsonObject{{"enabled", true}})
                  .toJson(QJsonDocument::Compact));
      return;
    }
    if (method == "GET" && p == QStringLiteral("firmware/state")) {
      ++stateCalls;
      const QJsonObject cfg{{"version", boundVersion},
                            {"flash_enabled", true}};
      const QJsonObject state{
          {"enabled", true},
          {"config", cfg},
          {"pool", pool},
          {"active_tasks", QJsonArray()},
          {"root", QJsonObject{{"files", 3},
                               {"bytes", 1000},
                               {"applied", QJsonObject{{"version", boundVersion}}}}},
          {"warning", ""}};
      respond(socket, 200,
              QJsonDocument(state).toJson(QJsonDocument::Compact));
      return;
    }
    respond(socket, 200,
            QJsonDocument(QJsonObject{{"code", 0}}).toJson(QJsonDocument::Compact));
  }
  QTcpServer m_server;
};

QJsonObject makePoolItem(const QString &version, double sizeMb, bool applied,
                         const QStringList &sharedLines) {
  QJsonArray shared;
  for (const QString &s : sharedLines) shared.append(s);
  return QJsonObject{
      {"version", version},
      {"filename", version},
      {"size_mb", sizeMb},
      {"bytes", qint64(sizeMb * 1048576)},
      {"applied", applied},
      {"identity", "ok"},
      {"eligible_auto", true},
      {"identity_detail", QJsonObject{{"reasons", QJsonArray()}}},
      {"shared_lines", shared},
      {"shared_with", QJsonArray()}};
}

QWidget *opsWidget(QTableWidget *table, int row) {
  return table ? table->cellWidget(row, 4) : nullptr;
}

QPushButton *opsButton(QTableWidget *table, int row, const QString &text) {
  QWidget *ops = opsWidget(table, row);
  if (!ops) return nullptr;
  for (QPushButton *b : ops->findChildren<QPushButton *>()) {
    if (b->text() == text) return b;
  }
  return nullptr;
}

void answerNextQuestionBox(QMessageBox::StandardButton button) {
  QTimer::singleShot(80, [button]() {
    for (QWidget *w : QApplication::topLevelWidgets()) {
      auto *box = qobject_cast<QMessageBox *>(w);
      if (box && box->isVisible()) {
        if (QAbstractButton *b = box->button(button)) {
          b->click();
          return;
        }
      }
    }
  });
}

}  // namespace

class TestFirmwareDelete : public QObject {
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

  void deleteButtonEnabledRules() {
    FirmwareMockBackend backend;
    backend.boundVersion = QStringLiteral("v-bound");
    backend.pool = QJsonObject{
        {QStringLiteral("v-ok"), makePoolItem("v-ok", 12.5, false, {})},
        {QStringLiteral("v-bound"),
         makePoolItem("v-bound", 10.0, false, {})},
        {QStringLiteral("v-applied"),
         makePoolItem("v-applied", 11.0, true, {})}};
    ApiClient api(backend.baseUrl());
    FirmwarePage page(&api);
    page.resize(1400, 900);
    page.show();
    page.activate();
    QTableWidget *table = page.findChild<QTableWidget *>();
    QVERIFY(table);
    QTRY_VERIFY_WITH_TIMEOUT(table->rowCount() == 3, 5000);

    // find rows by version in column 0
    int okRow = -1, boundRow = -1, appliedRow = -1;
    for (int i = 0; i < table->rowCount(); ++i) {
      const QString v = table->item(i, 0)->data(Qt::UserRole).toString();
      if (v == "v-ok") okRow = i;
      if (v == "v-bound") boundRow = i;
      if (v == "v-applied") appliedRow = i;
    }
    QVERIFY(okRow >= 0 && boundRow >= 0 && appliedRow >= 0);

    QPushButton *okDel = opsButton(table, okRow, QStringLiteral("删除"));
    QPushButton *boundDel = opsButton(table, boundRow, QStringLiteral("删除"));
    QPushButton *appliedDel = opsButton(table, appliedRow, QStringLiteral("删除"));
    QVERIFY(okDel && boundDel && appliedDel);
    QVERIFY(okDel->isEnabled());
    QVERIFY(!boundDel->isEnabled());
    QVERIFY(boundDel->toolTip().contains(QStringLiteral("绑定")));
    QVERIFY(!appliedDel->isEnabled());
    QVERIFY(appliedDel->toolTip().contains(QStringLiteral("apply")));
  }

  void actionButtonsFitColumnAt1920() {
    FirmwareMockBackend backend;
    backend.boundVersion = QStringLiteral("v-other");
    backend.pool = QJsonObject{
        {QStringLiteral("v-ok"), makePoolItem("v-ok", 12.5, false, {})},
        {QStringLiteral("v-other"), makePoolItem("v-other", 10.0, false, {})}};
    ApiClient api(backend.baseUrl());
    FirmwarePage page(&api);
    page.resize(1920, 1080);
    page.show();
    page.activate();
    QTableWidget *table = page.findChild<QTableWidget *>();
    QVERIFY(table);
    QTRY_VERIFY_WITH_TIMEOUT(table->rowCount() == 2, 5000);
    QTRY_VERIFY_WITH_TIMEOUT(table->columnWidth(4) >= 360, 3000);
    int okRow = -1;
    for (int i = 0; i < table->rowCount(); ++i) {
      if (table->item(i, 0)->data(Qt::UserRole).toString() == "v-ok") okRow = i;
    }
    QVERIFY(okRow >= 0);
    QWidget *ops = opsWidget(table, okRow);
    QVERIFY(ops);
    QTRY_VERIFY_WITH_TIMEOUT(ops->width() >= 300, 3000);
    const int colW = table->columnWidth(4);
    for (const QString &text : {QStringLiteral("校验"), QStringLiteral("应用"),
                                QStringLiteral("删除")}) {
      QPushButton *b = opsButton(table, okRow, text);
      QVERIFY2(b, qPrintable(QStringLiteral("missing button ") + text));
      QVERIFY2(b->isVisible(), qPrintable(QStringLiteral("not visible: ") + text));
      const QRect g = b->geometry();
      QVERIFY2(g.width() >= 90, qPrintable(QStringLiteral("narrow: ") + text));
      // 按钮完整落在操作列内（ops 是单元格 widget，宽度=列宽）
      QVERIFY2(g.right() <= colW,
               qPrintable(QStringLiteral("clipped: ") + text + QStringLiteral(" right=%1 colW=%2").arg(g.right()).arg(colW)));
      QVERIFY2(g.right() <= ops->width(),
               qPrintable(QStringLiteral("clipped in ops: ") + text));
    }
    // 删除按钮在最右侧，且右边界距离列边还有余量
    QPushButton *del = opsButton(table, okRow, QStringLiteral("删除"));
    QVERIFY(del);
    QVERIFY(del->mapTo(&page, QPoint(del->width(), 0)).x() <=
            table->mapTo(&page, QPoint(table->columnViewportPosition(4) + colW, 0)).x() + 2);
    const QString shotDir = qEnvironmentVariable("PT_FW_SHOT_DIR");
    if (!shotDir.isEmpty()) {
      QDir().mkpath(shotDir);
      page.grab().save(shotDir + QStringLiteral("/firmware-delete-1920.png"));
    }
  }

  void deleteConfirmedCallsApiAndRefreshes() {
    FirmwareMockBackend backend;
    backend.boundVersion = QStringLiteral("v-other");
    backend.pool = QJsonObject{
        {QStringLiteral("v-ok"), makePoolItem("v-ok", 12.5, false, {})},
        {QStringLiteral("v-other"), makePoolItem("v-other", 10.0, false, {})}};
    ApiClient api(backend.baseUrl());
    FirmwarePage page(&api);
    page.resize(1400, 900);
    page.show();
    page.activate();
    QTableWidget *table = page.findChild<QTableWidget *>();
    QVERIFY(table);
    QTRY_VERIFY_WITH_TIMEOUT(table->rowCount() == 2, 5000);
    int okRow = -1;
    for (int i = 0; i < table->rowCount(); ++i) {
      if (table->item(i, 0)->data(Qt::UserRole).toString() == "v-ok") okRow = i;
    }
    QVERIFY(okRow >= 0);
    QPushButton *del = opsButton(table, okRow, QStringLiteral("删除"));
    QVERIFY(del && del->isEnabled());
    answerNextQuestionBox(QMessageBox::Yes);
    const int beforeCalls = backend.stateCalls;
    QStringList messages;
    connect(&page, &PageWidget::statusMessage, this,
            [&messages](const QString &text, bool) { messages << text; });
    del->click();
    QTRY_VERIFY_WITH_TIMEOUT(backend.deleteRequests.size() == 1, 5000);
    const QString req = backend.deleteRequests.first();
    QVERIFY(req.startsWith(QStringLiteral("firmware/pool/SM13/v-ok?")));
    QVERIFY(req.contains(QStringLiteral("operator=")));
    QVERIFY(req.contains(QStringLiteral("reason=")));
    QTRY_VERIFY_WITH_TIMEOUT(backend.stateCalls > beforeCalls, 5000);
    QTRY_VERIFY_WITH_TIMEOUT(table->rowCount() == 1, 5000);
    QTRY_VERIFY_WITH_TIMEOUT(
        ([&]() {
          for (const QString &m : messages) {
            if (m.contains(QStringLiteral("已删除 v-ok")) &&
                m.contains(QStringLiteral("索引行 1")))
              return true;
          }
          return false;
        })(),
        3000);
  }

  void deleteConfirmShowsVersionSizeAndSharedInfo() {
    FirmwareMockBackend backend;
    backend.boundVersion = QStringLiteral("v-other");
    backend.pool = QJsonObject{
        {QStringLiteral("v-shared"),
         makePoolItem("v-shared", 12.5, false, {QStringLiteral("SE13")})},
        {QStringLiteral("v-other"), makePoolItem("v-other", 10.0, false, {})}};
    ApiClient api(backend.baseUrl());
    FirmwarePage page(&api);
    page.resize(1400, 900);
    page.show();
    page.activate();
    QTableWidget *table = page.findChild<QTableWidget *>();
    QVERIFY(table);
    QTRY_VERIFY_WITH_TIMEOUT(table->rowCount() == 2, 5000);
    int sharedRow = -1;
    for (int i = 0; i < table->rowCount(); ++i) {
      if (table->item(i, 0)->data(Qt::UserRole).toString() == "v-shared")
        sharedRow = i;
    }
    QVERIFY(sharedRow >= 0);
    QPushButton *del = opsButton(table, sharedRow, QStringLiteral("删除"));
    QVERIFY(del && del->isEnabled());
    QString confirmText;
    QTimer *capture = new QTimer(this);
    capture->setInterval(50);
    connect(capture, &QTimer::timeout, this, [&]() {
      for (QWidget *w : QApplication::topLevelWidgets()) {
        auto *box = qobject_cast<QMessageBox *>(w);
        if (box && box->isVisible() &&
            box->windowTitle() == QStringLiteral("确认删除固件包")) {
          confirmText = box->text();
          capture->stop();
          if (QAbstractButton *no = box->button(QMessageBox::No)) no->click();
        }
      }
    });
    capture->start();
    del->click();
    QTRY_VERIFY_WITH_TIMEOUT(!confirmText.isEmpty(), 3000);
    QVERIFY(confirmText.contains(QStringLiteral("v-shared")));
    QVERIFY(confirmText.contains(QStringLiteral("12.5 MB")));
    QVERIFY(confirmText.contains(QStringLiteral("共享信息")));
    QVERIFY(confirmText.contains(QStringLiteral("SE13")));
    QTest::qWait(150);
    QVERIFY(backend.deleteRequests.isEmpty());
  }

  void deleteCancelledDoesNotCallApi() {
    FirmwareMockBackend backend;
    backend.boundVersion = QStringLiteral("v-other");
    backend.pool = QJsonObject{
        {QStringLiteral("v-ok"), makePoolItem("v-ok", 12.5, false, {})},
        {QStringLiteral("v-other"), makePoolItem("v-other", 10.0, false, {})}};
    ApiClient api(backend.baseUrl());
    FirmwarePage page(&api);
    page.resize(1400, 900);
    page.show();
    page.activate();
    QTableWidget *table = page.findChild<QTableWidget *>();
    QVERIFY(table);
    QTRY_VERIFY_WITH_TIMEOUT(table->rowCount() == 2, 5000);
    int okRow = -1;
    for (int i = 0; i < table->rowCount(); ++i) {
      if (table->item(i, 0)->data(Qt::UserRole).toString() == "v-ok") okRow = i;
    }
    QVERIFY(okRow >= 0);
    QPushButton *del = opsButton(table, okRow, QStringLiteral("删除"));
    QVERIFY(del && del->isEnabled());
    answerNextQuestionBox(QMessageBox::No);
    del->click();
    QTest::qWait(250);
    QVERIFY(backend.deleteRequests.isEmpty());
  }

  void deleteConflictShowsBackendDetail() {
    FirmwareMockBackend backend;
    backend.boundVersion = QStringLiteral("v-other");
    backend.pool = QJsonObject{
        {QStringLiteral("v-ok"), makePoolItem("v-ok", 12.5, false, {})},
        {QStringLiteral("v-other"), makePoolItem("v-other", 10.0, false, {})}};
    backend.deleteStatus = 409;
    backend.deleteBody = QStringLiteral(
        "{\"detail\":\"版本 v-ok 正被 SM13 绑定，不能删除（请先解绑/修改配置）\"}");
    ApiClient api(backend.baseUrl());
    FirmwarePage page(&api);
    page.resize(1400, 900);
    page.show();
    page.activate();
    QTableWidget *table = page.findChild<QTableWidget *>();
    QVERIFY(table);
    QTRY_VERIFY_WITH_TIMEOUT(table->rowCount() == 2, 5000);
    int okRow = -1;
    for (int i = 0; i < table->rowCount(); ++i) {
      if (table->item(i, 0)->data(Qt::UserRole).toString() == "v-ok") okRow = i;
    }
    QVERIFY(okRow >= 0);
    QPushButton *del = opsButton(table, okRow, QStringLiteral("删除"));
    QVERIFY(del && del->isEnabled());
    // The confirm box appears first (answer Yes); the error box appears after
    // the DELETE 409 response (capture text/detail and close).
    QString capturedText;
    QString capturedDetail;
    QTimer *capture = new QTimer(this);
    capture->setInterval(50);
    connect(capture, &QTimer::timeout, this, [&]() {
      for (QWidget *w : QApplication::topLevelWidgets()) {
        auto *box = qobject_cast<QMessageBox *>(w);
        if (!box || !box->isVisible()) continue;
        if (box->windowTitle() == QStringLiteral("确认删除固件包")) {
          if (QAbstractButton *yes = box->button(QMessageBox::Yes)) yes->click();
        } else {
          capturedText = box->text();
          capturedDetail = box->detailedText();
          capture->stop();
          box->accept();
        }
        return;
      }
    });
    capture->start();
    del->click();
    QTRY_VERIFY_WITH_TIMEOUT(backend.deleteRequests.size() == 1, 5000);
    QTRY_VERIFY_WITH_TIMEOUT(!capturedText.isEmpty(), 5000);
    QVERIFY(capturedText.contains(QStringLiteral("绑定")));
    QVERIFY(capturedDetail.contains(QStringLiteral("正被 SM13 绑定")));
  }
};

QTEST_MAIN(TestFirmwareDelete)
#include "test_firmware_delete.moc"
