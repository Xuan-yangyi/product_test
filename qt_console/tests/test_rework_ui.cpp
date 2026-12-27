#include <QtTest>

#include <QApplication>
#include <QComboBox>
#include <QDir>
#include <QElapsedTimer>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLabel>
#include <QLineEdit>
#include <QPushButton>
#include <QTcpServer>
#include <QTimer>
#include <QTcpSocket>

#include "api_client.h"
#include "pages/idh_page.h"
#include "ui/theme.h"

// 本机 mock 后端：只为 IdhPage 的返工 UI 走查提供最小 JSON 响应，
// 同时记录 POST /interface/loop/tasks/batch 的请求体用于契约断言。
class MockBackend : public QObject {
  Q_OBJECT

 public:
  explicit MockBackend(QObject *parent = nullptr) : QObject(parent) {
    if (!m_server.listen(QHostAddress::LocalHost, 0)) {
      qFatal("mock server listen failed");
    }
    connect(&m_server, &QTcpServer::newConnection, this,
            &MockBackend::onNewConnection);
  }

  quint16 port() const { return m_server.serverPort(); }
  QString baseUrl() const {
    return QStringLiteral("http://127.0.0.1:%1/api/v1/").arg(port());
  }

  QJsonObject orderData;
  QJsonArray batchBodies;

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
      if (trimmed.toLower().startsWith("content-length:")) {
        contentLength = trimmed.mid(15).trimmed().toInt();
      }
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

    QJsonObject reply = handle(method, path, body.left(contentLength));
    const QByteArray payload =
        QJsonDocument(reply).toJson(QJsonDocument::Compact);
    QByteArray response;
    response += "HTTP/1.1 200 OK\r\n";
    response += "Content-Type: application/json\r\n";
    response += "Content-Length: " +
                QByteArray::number(payload.size()) + "\r\n";
    response += "Connection: close\r\n\r\n";
    response += payload;
    socket->write(response);
    socket->flush();
    socket->disconnectFromHost();
  }

  QJsonObject handle(const QByteArray &method, const QByteArray &path,
                     const QByteArray &body) {
    const QString p = QString::fromUtf8(path);
    qInfo() << "mock" << method << p << body.left(200);
    if (method == "POST" && p == QStringLiteral("interface/loop/tasks/batch")) {
      batchBodies.append(QJsonDocument::fromJson(body).object());
      return QJsonObject{
          {QStringLiteral("code"), 0},
          {QStringLiteral("data"),
           QJsonObject{{QStringLiteral("items"),
                        QJsonArray{QJsonObject{{QStringLiteral("id"),
                                                QStringLiteral("t1")}}}},
                       {QStringLiteral("errors"), QJsonArray()}}}};
    }
    if (method == "POST" && p == QStringLiteral("idh/work-order")) {
      return QJsonObject{{QStringLiteral("code"), 0},
                         {QStringLiteral("data"), orderData}};
    }
    if (method == "POST" && p == QStringLiteral("idh/import")) {
      return QJsonObject{{QStringLiteral("code"), 0},
                         {QStringLiteral("data"),
                          QJsonObject{{QStringLiteral("inserted"), 1},
                                      {QStringLiteral("skipped"), 0}}}};
    }
    if (method == "POST" && p == QStringLiteral("idh/task")) {
      return QJsonObject{
          {QStringLiteral("code"), 0},
          {QStringLiteral("data"),
           QJsonObject{{QStringLiteral("wo_no"),
                        orderData.value(QStringLiteral("wo_no"))},
                       {QStringLiteral("test_options"), QJsonObject()}}}};
    }
    if (method == "GET") {
      if (p == QStringLiteral("production/stations")) {
        return QJsonObject{
            {QStringLiteral("stations"),
             QJsonArray{QJsonObject{{QStringLiteral("no"), 1},
                                    {QStringLiteral("name"),
                                     QStringLiteral("工位1")},
                                    {QStringLiteral("ip"),
                                     QStringLiteral("192.168.1.10")},
                                    {QStringLiteral("enabled"), true}}}}};
      }
      if (p == QStringLiteral("production/config")) {
        return QJsonObject{
            {QStringLiteral("test"),
             QJsonObject{{QStringLiteral("profile"),
                          QStringLiteral("SE13 S64-A0-A3-10")},
                         {QStringLiteral("test_type"),
                          QStringLiteral("se13_interface_test")}}},
            {QStringLiteral("firmware"), QJsonObject{{QStringLiteral("file"), ""}}}};
      }
      if (p == QStringLiteral("config/profiles")) {
        return QJsonObject{
            {QStringLiteral("profiles"),
             QJsonArray{QJsonObject{{QStringLiteral("name"),
                                     QStringLiteral("SE13 S64-A0-A3-10")}}}}};
      }
      if (p == QStringLiteral("idh/work-orders"))
        return QJsonObject{{QStringLiteral("items"), QJsonArray()}};
    }
    return QJsonObject{{QStringLiteral("code"), 0},
                       {QStringLiteral("items"), QJsonArray()}};
  }

  QTcpServer m_server;
};

class TestReworkUi : public QObject {
  Q_OBJECT

 private:
  static QJsonObject reworkOrder() {
    return QJsonObject{
        {QStringLiteral("order_type"), QStringLiteral("rework")},
        {QStringLiteral("wo_no"), QStringLiteral("HQSN20261227001-RW")},
        {QStringLiteral("wo_id"), QStringLiteral("wo-rw-se13-1")},
        {QStringLiteral("test_code"), QStringLiteral("AATEKHP8RW1")},
        {QStringLiteral("rework_of_test_code"), QStringLiteral("AATEKHP8")},
        {QStringLiteral("product_model"), QStringLiteral("SE13")},
        {QStringLiteral("allow_retest"), true},
        {QStringLiteral("sn_required"), false},
        {QStringLiteral("sn_count"), 1},
        {QStringLiteral("origin_wo_nos"),
         QJsonArray{QStringLiteral("HQSN20261226001-ZB"),
                    QStringLiteral("HQSN20261226002-ZB")}},
        {QStringLiteral("oem_config"),
         QJsonObject{{QStringLiteral("product"), QStringLiteral("SE13")},
                     {QStringLiteral("chip"), QStringLiteral("CV84X6")}}},
        {QStringLiteral("items"),
         QJsonArray{QJsonObject{
             {QStringLiteral("sn"), ""},
             {QStringLiteral("device_sn"),
              QStringLiteral("HQDZTE0BFABBF0181")},
             {QStringLiteral("new_device_sn"),
              QStringLiteral("HQDZTE0BFABBF0281")},
             {QStringLiteral("source_wo_no"),
              QStringLiteral("HQSN20261226001-ZB")}}}}};
  }

  static QJsonObject productionOrder() {
    return QJsonObject{
        {QStringLiteral("order_type"), QStringLiteral("production")},
        {QStringLiteral("wo_no"), QStringLiteral("HQSN20261226001-ZB")},
        {QStringLiteral("wo_id"), QStringLiteral("wo-prod-1")},
        {QStringLiteral("test_code"), QStringLiteral("AATEKHP8")},
        {QStringLiteral("product_model"), QStringLiteral("SE13")},
        {QStringLiteral("sn_count"), 1},
        {QStringLiteral("oem_config"),
         QJsonObject{{QStringLiteral("product"), QStringLiteral("SE13")},
                     {QStringLiteral("chip"), QStringLiteral("CV84X6")}}},
        {QStringLiteral("items"),
         QJsonArray{QJsonObject{
             {QStringLiteral("sn"), ""},
             {QStringLiteral("device_sn"),
              QStringLiteral("HQDZTE0BFABBF0181")}}}}};
  }

  static QPushButton *buttonWithText(QWidget *root, const QString &text) {
    if (!root) return nullptr;
    QPushButton *found = nullptr;
    for (QPushButton *button : root->findChildren<QPushButton *>()) {
      if (!button->text().contains(text)) continue;
      if (button->isEnabled() && button->isVisible()) return button;
      if (!found) found = button;
    }
    return found;
  }

  // 自动点击模态弹窗：type dialog -> 接口循环测试；station dialog -> 可选设置
  // 返工策略 -> 创建任务。QDialog::exec() 会阻塞在网络回调里，因此必须用
  // 定时器在嵌套事件循环内操作。
  struct AutoPilot {
    IdhPage *page = nullptr;
    bool rework = false;
    bool typeHandled = false;
    bool stationHandled = false;
    bool reworkCardVisible = false;
    bool identityVisible = false;
    bool flashVisible = false;
    bool hintHasRelabel = false;
    QString identityValue;
    QString flashValue;
    QString shotDir;
    QComboBox *identityCombo = nullptr;
    QComboBox *flashCombo = nullptr;

    static QWidget *visibleDialog(const QString &titlePart) {
      for (QWidget *w : QApplication::topLevelWidgets()) {
        if (w->isVisible() && w->isWindow() &&
            w->windowTitle().contains(titlePart))
          return w;
      }
      return nullptr;
    }

    void tick() {
      QWidget *modal = visibleDialog(QStringLiteral("选择"));
      if (!modal) return;
      const QString title = modal->windowTitle();
      if (title.contains(QStringLiteral("选择测试类型"))) {
        if (typeHandled) return;
        QPushButton *b = buttonWithText(modal, QStringLiteral("接口循环测试"));
        if (b) {
          typeHandled = true;
          b->click();
        }
        return;
      }
      if (title.contains(QStringLiteral("选择接口循环测试工位"))) {
        if (stationHandled) return;
        stationHandled = true;
        auto *card = page->findChild<QWidget *>("reworkCard");
        identityCombo = page->findChild<QComboBox *>("identityPolicyCombo");
        flashCombo = page->findChild<QComboBox *>("flashPolicyCombo");
        if (card) reworkCardVisible = card->isVisible();
        if (identityCombo) identityVisible = identityCombo->isVisible();
        if (flashCombo) flashVisible = flashCombo->isVisible();
        if (rework && identityCombo && flashCombo) {
          identityCombo->setCurrentIndex(
              identityCombo->findData(QStringLiteral("reburn")));
          flashCombo->setCurrentIndex(
              flashCombo->findData(QStringLiteral("no_flash")));
          identityValue = identityCombo->currentData().toString();
          flashValue = flashCombo->currentData().toString();
          auto *hint = page->findChild<QLabel *>("reworkHintLabel");
          if (hint) hintHasRelabel = hint->text().contains(QStringLiteral("重贴标签"));
          if (!shotDir.isEmpty()) {
            QDir().mkpath(shotDir);
            page->grab().save(shotDir + "/idh-rework-order.png");
            modal->grab().save(shotDir + "/idh-rework-station-dialog.png");
          }
        }
        QPushButton *b = buttonWithText(modal, QStringLiteral("创建任务"));
        if (b) b->click();
      }
    }
  };

  void runFlow(IdhPage *page, QLineEdit *input, MockBackend *backend,
               const QString &code, bool rework,
               const QString &shotDir = QString()) {
    AutoPilot pilot;
    pilot.page = page;
    pilot.rework = rework;
    pilot.shotDir = shotDir;
    QTimer timer;
    timer.setInterval(30);
    connect(&timer, &QTimer::timeout, &timer, [&pilot]() { pilot.tick(); });
    timer.start();

    const int before = backend->batchBodies.size();
    input->setText(code);
    QPushButton *fetch = buttonWithText(page, QStringLiteral("获取工单"));
    QVERIFY(fetch);
    fetch->click();
    QTRY_VERIFY_WITH_TIMEOUT(backend->batchBodies.size() > before, 8000);
    QVERIFY2(pilot.typeHandled, "未弹出/处理测试类型对话框");
    QVERIFY2(pilot.stationHandled, "未弹出/处理工位对话框");
    timer.stop();

    auto *card = page->findChild<QWidget *>("reworkCard");
    auto *identity = page->findChild<QComboBox *>("identityPolicyCombo");
    auto *flash = page->findChild<QComboBox *>("flashPolicyCombo");
    QVERIFY(card && identity && flash);
    if (rework) {
      QVERIFY2(pilot.reworkCardVisible, "返工单应显示返工策略卡片");
      QVERIFY(pilot.identityVisible && pilot.flashVisible);
      QCOMPARE(identity->count(), 2);
      QCOMPARE(identity->itemData(0).toString(), QStringLiteral("keep"));
      QCOMPARE(identity->itemData(1).toString(), QStringLiteral("reburn"));
      QCOMPARE(flash->count(), 2);
      QCOMPARE(flash->itemData(0).toString(), QStringLiteral("flash"));
      QCOMPARE(flash->itemData(1).toString(), QStringLiteral("no_flash"));
      QCOMPARE(pilot.identityValue, QStringLiteral("reburn"));
      QCOMPARE(pilot.flashValue, QStringLiteral("no_flash"));
      QVERIFY2(pilot.hintHasRelabel, "换号提示应包含「重贴标签」");
      QVERIFY(card->isVisible());
      QVERIFY(identity->isVisible());
      QVERIFY(flash->isVisible());
      const QJsonObject body = backend->batchBodies.last().toObject();
      QCOMPARE(body.value(QStringLiteral("order_type")).toString(),
               QStringLiteral("rework"));
      QCOMPARE(body.value(QStringLiteral("identity_policy")).toString(),
               QStringLiteral("reburn"));
      QCOMPARE(body.value(QStringLiteral("flash_policy")).toString(),
               QStringLiteral("no_flash"));
    } else {
      QVERIFY2(!pilot.reworkCardVisible, "非返工单不应显示返工策略卡片");
      QVERIFY(!pilot.identityVisible && !pilot.flashVisible);
      QVERIFY(!card->isVisible());
      const QJsonObject body = backend->batchBodies.last().toObject();
      QVERIFY(!body.contains(QStringLiteral("order_type")));
      QVERIFY(!body.contains(QStringLiteral("identity_policy")));
      QVERIFY(!body.contains(QStringLiteral("flash_policy")));
    }
  }

 private slots:
  void initTestCase() { Theme::apply(*qApp); }

  void reworkUiFlow() {
    MockBackend backend;
    ApiClient api(backend.baseUrl());
    IdhPage page(&api);
    page.resize(1500, 1200);
    page.show();
    page.activate();
    QTest::qWait(300);

    QLineEdit *input = page.findChild<QLineEdit *>("idhCodeInput");
    QVERIFY(input);
    QCOMPARE(input->maxLength(), 32);
    QVERIFY(input->placeholderText().contains(QStringLiteral("8–12")));
    QVERIFY(input->placeholderText().contains(QStringLiteral("AATEKHP8RW1")));

    const QString shotDir = qEnvironmentVariable(
        "PT_REWORK_SHOT_DIR", QStringLiteral("/tmp/rework-qt-shots"));

    // 1) 非返工单：隐藏返工批次控件，提交字段不变
    backend.orderData = productionOrder();
    runFlow(&page, input, &backend, QStringLiteral("AATEKHP8"), false);

    // 2) 返工单：显示身份/固件两个批次选项并提交 identity_policy/flash_policy
    backend.orderData = reworkOrder();
    runFlow(&page, input, &backend, QStringLiteral("AATEKHP8RW1"), true,
            shotDir);
  }
};

QTEST_MAIN(TestReworkUi)
#include "test_rework_ui.moc"
