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
#include <QMessageBox>
#include <QPushButton>
#include <QTableWidget>
#include <QTcpServer>
#include <QTimer>
#include <QTcpSocket>

#include "api_client.h"
#include "pages/idh_page.h"
#include "ui/rework_relabel.h"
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
  QJsonObject historyDetailData;
  QJsonArray batchBodies;
  bool jobs404 = false;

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
    int httpStatus = reply.value(QStringLiteral("__http_status")).toInt(200);
    reply.remove(QStringLiteral("__http_status"));
    const QByteArray payload =
        QJsonDocument(reply).toJson(QJsonDocument::Compact);
    QByteArray response;
    response += "HTTP/1.1 " + QByteArray::number(httpStatus) + " " +
                (httpStatus == 200 ? "OK" : "Not Found") + "\r\n";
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
    if (method == "POST" && p == QStringLiteral("firmware/jobs")) {
      if (jobs404) {
        return QJsonObject{{QStringLiteral("__http_status"), 404},
                           {QStringLiteral("detail"),
                            QStringLiteral("Not Found")}};
      }
      return QJsonObject{{QStringLiteral("code"), 0},
                         {QStringLiteral("data"),
                          QJsonObject{{QStringLiteral("job_id"), QString()},
                                      {QStringLiteral("ready"), true}}}};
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
      if (p.startsWith(QStringLiteral("idh/work-orders/")))
        return QJsonObject{{QStringLiteral("code"), 0},
                           {QStringLiteral("data"), historyDetailData}};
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
        {QStringLiteral("sn_total"), 1},
        {QStringLiteral("ready"), true},
        {QStringLiteral("blocked_count"), 0},
        {QStringLiteral("inherited_from_wo_no"),
         QStringLiteral("HQSN20261226001-ZB")},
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
              QStringLiteral("HQSN20261226001-ZB")},
             {QStringLiteral("source_status"), QStringLiteral("passed")},
             {QStringLiteral("identity_policy"), QStringLiteral("reburn")},
             {QStringLiteral("claim_identity"),
              QStringLiteral("HQDZTE0BFABBF0281")},
             {QStringLiteral("status"), QStringLiteral("ready")},
             {QStringLiteral("reason"), QString("")}}}}};
  }

  static QJsonObject pendingReworkOrder() {
    QJsonObject order = reworkOrder();
    order.insert(QStringLiteral("ready"), false);
    order.insert(QStringLiteral("reason"),
                 QStringLiteral("rework_sn_not_assigned"));
    order.insert(QStringLiteral("sn_total"), 0);
    order.insert(QStringLiteral("sn_count"), 0);
    order.insert(QStringLiteral("items"), QJsonArray());
    order.insert(QStringLiteral("sn_list"), QJsonArray());
    return order;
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

  // 自动点击模态弹窗：type dialog -> 接口测试（循环）；station dialog -> 可选设置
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
    bool hintHasNoFlash = false;
    // 测试类型弹窗：只保留接口测试（循环）+ 老化测试；无生产测试入口
    bool typeEntryChecked = false;
    bool typeHasOnlyTwoEntries = false;
    bool typeHasNoProductionEntry = false;
    bool typeInterfaceDescHasLoop = false;
    bool typeHasAgingEntry = true;
    bool typeReworkShowsAging = false;
    QString identityValue;
    QString flashValue;
    QString shotDir;
    bool confirmShown = false;
    QString confirmText;
    bool confirmAccepted = true;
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
      // 返工确认弹窗（工位选择之后、真正创建前）
      for (QWidget *w : QApplication::topLevelWidgets()) {
        if (!w->isVisible() || !w->isWindow()) continue;
        if (!w->windowTitle().contains(QStringLiteral("确认创建返工任务")))
          continue;
        if (confirmShown) return;
        confirmShown = true;
        if (auto *box = qobject_cast<QMessageBox *>(w))
          confirmText = box->text() + QLatin1Char('\n') + box->informativeText();
        else
          confirmText = w->windowTitle();
        if (confirmAccepted) {
          for (QPushButton *b : w->findChildren<QPushButton *>()) {
            if (b->text().contains(QStringLiteral("确认创建")) ||
                b->text().contains(QStringLiteral("OK"))) {
              b->click();
              return;
            }
          }
          if (auto *box = qobject_cast<QMessageBox *>(w)) box->accept();
        } else {
          if (auto *box = qobject_cast<QMessageBox *>(w)) box->reject();
        }
        return;
      }
      QWidget *modal = visibleDialog(QStringLiteral("选择"));
      if (!modal) return;
      const QString title = modal->windowTitle();
      if (title.contains(QStringLiteral("选择测试类型"))) {
        if (typeHandled) return;
        typeHandled = true;
        QList<QPushButton *> entries;
        for (QPushButton *candidate : modal->findChildren<QPushButton *>()) {
          if (candidate->text().contains(QStringLiteral("取消"))) continue;
          entries.append(candidate);
        }
        bool hasProduction = false;
        bool hasInterface = false;
        bool hasAging = false;
        bool interfaceDescLoop = false;
        for (QPushButton *btn : entries) {
          const QString text = btn->text();
          if (text.startsWith(QStringLiteral("生产测试"))) hasProduction = true;
          if (text.startsWith(QStringLiteral("接口测试"))) {
            hasInterface = true;
            interfaceDescLoop = text.contains(QStringLiteral("循环"));
          }
          if (text.startsWith(QStringLiteral("老化测试"))) hasAging = true;
        }
        if (rework) {
          // 返工单：不显示老化入口
          typeReworkShowsAging = hasAging;
        } else {
          typeEntryChecked = true;
          typeHasOnlyTwoEntries = entries.size() == 2;
          typeHasNoProductionEntry = !hasProduction;
          typeInterfaceDescHasLoop = interfaceDescLoop;
          typeHasAgingEntry = hasAging;
        }
        if (!shotDir.isEmpty()) {
          QDir().mkpath(shotDir);
          modal->grab().save(
              shotDir +
              (rework ? QStringLiteral("/idh-rework-type-dialog.png")
                      : QStringLiteral("/idh-type-dialog.png")));
        }
        QPushButton *b = buttonWithText(modal, QStringLiteral("接口测试"));
        if (b) b->click();
        return;
      }
      if (title.contains(QStringLiteral("选择接口测试（循环）工位"))) {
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
          if (hint) {
            hintHasRelabel = hint->text().contains(QStringLiteral("重贴标签"));
            hintHasNoFlash =
                hint->text().contains(QStringLiteral("不更新固件")) &&
                hint->text().contains(QStringLiteral("按板端现有版本测试"));
          }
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
    if (rework) {
      // 返工单：获取工单后不再弹“选择测试类型”，直接进工位选择；创建前有确认弹窗
      QTRY_VERIFY_WITH_TIMEOUT(backend->batchBodies.size() > before, 8000);
      QVERIFY2(!pilot.typeHandled, "返工单不应再弹测试类型对话框");
      QVERIFY2(!pilot.typeReworkShowsAging, "返工单不应显示老化测试入口");
      QVERIFY2(pilot.stationHandled, "未弹出/处理工位对话框");
      QVERIFY2(pilot.confirmShown, "返工单创建前应弹出确认弹窗");
    } else {
      QTRY_VERIFY_WITH_TIMEOUT(backend->batchBodies.size() > before, 8000);
      QVERIFY2(pilot.typeHandled, "未弹出/处理测试类型对话框");
      QVERIFY2(pilot.stationHandled, "未弹出/处理工位对话框");
      QVERIFY2(pilot.typeEntryChecked, "未校验测试类型弹窗入口");
      QVERIFY2(pilot.typeHasOnlyTwoEntries,
               "测试类型弹窗应只保留接口测试（循环）+ 老化测试两项");
      QVERIFY2(pilot.typeHasNoProductionEntry,
               "测试类型弹窗不应再出现生产测试入口");
      QVERIFY2(pilot.typeInterfaceDescHasLoop,
               "接口测试按钮描述应保留「循环」字样避免误解");
      QVERIFY2(pilot.typeHasAgingEntry, "测试类型弹窗应保留老化测试入口");
    }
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
      QVERIFY2(pilot.hintHasNoFlash,
               "no_flash 提示应说明不更新固件、按板端现有版本测试");
      // 确认弹窗内容：产测码 / 工单号 / SN 数 / 身份 / 固件 / 新 DEVICE_SN
      QVERIFY2(pilot.confirmText.contains(QStringLiteral("AATEKHP8RW1")),
               qPrintable(pilot.confirmText));
      QVERIFY2(pilot.confirmText.contains(QStringLiteral("HQSN20261227001-RW")),
               qPrintable(pilot.confirmText));
      QVERIFY2(pilot.confirmText.contains(QStringLiteral("reburn")),
               qPrintable(pilot.confirmText));
      QVERIFY2(pilot.confirmText.contains(QStringLiteral("no_flash")),
               qPrintable(pilot.confirmText));
      QVERIFY2(pilot.confirmText.contains(QStringLiteral("HQDZTE0BFABBF0281")),
               qPrintable(pilot.confirmText));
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
    QVERIFY(input->placeholderText().contains(QStringLiteral("4–32")));
    QVERIFY(input->placeholderText().contains(QStringLiteral("AATEKHP8RW1")));

    const QString shotDir = qEnvironmentVariable(
        "PT_REWORK_SHOT_DIR", QStringLiteral("/tmp/rework-qt-shots"));

    // 1) 非返工单：隐藏返工批次控件，提交字段不变
    backend.orderData = productionOrder();
    runFlow(&page, input, &backend, QStringLiteral("AATEKHP8"), false,
            shotDir);

    // 2) 返工单：显示身份/固件两个批次选项并提交 identity_policy/flash_policy
    backend.orderData = reworkOrder();
    runFlow(&page, input, &backend, QStringLiteral("AATEKHP8RW1"), true,
            shotDir);
  }

  void legacyFirmwarePrepareFallbackVisible() {
    MockBackend backend;
    backend.jobs404 = true;
    ApiClient api(backend.baseUrl());
    IdhPage page(&api);
    page.resize(1500, 1200);
    page.show();
    page.activate();
    QTest::qWait(200);

    QLineEdit *input = page.findChild<QLineEdit *>("idhCodeInput");
    QVERIFY(input);
    backend.orderData = productionOrder();
    backend.orderData.insert(
        QStringLiteral("firmware"),
        QJsonObject{{QStringLiteral("mode"), QStringLiteral("no_flash")}});
    input->setText(QStringLiteral("AATEKHP8"));

    QTimer closer;
    closer.setInterval(30);
    connect(&closer, &QTimer::timeout, &closer, [&]() {
      for (QWidget *w : QApplication::topLevelWidgets()) {
        if (w->isVisible() && w->isWindow()) {
          if (auto *d = qobject_cast<QDialog *>(w)) d->reject();
        }
      }
    });
    closer.start();

    QPushButton *fetch =
        buttonWithText(static_cast<QWidget *>(&page), QStringLiteral("获取工单"));
    QVERIFY(fetch);
    fetch->click();
    QTest::qWait(500);
    closer.stop();

    auto *note = page.findChild<QLabel *>("fwPrepareNote");
    QVERIFY(note);
    QVERIFY2(note->isVisible(), "404 回退必须显示旧流程提示，不能静默");
    QVERIFY2(note->text().contains(QStringLiteral("旧流程（job 未启用）")),
             qPrintable(note->text()));
  }

  void reworkReadyFalseBlocksCreate() {
    MockBackend backend;
    ApiClient api(backend.baseUrl());
    IdhPage page(&api);
    page.resize(1500, 1200);
    page.show();
    page.activate();
    QTest::qWait(200);

    QLineEdit *input = page.findChild<QLineEdit *>("idhCodeInput");
    QVERIFY(input);
    backend.orderData = pendingReworkOrder();
    const int before = backend.batchBodies.size();
    input->setText(QStringLiteral("AATEKHP8RW9"));
    QPushButton *fetch = buttonWithText(static_cast<QWidget *>(&page), QStringLiteral("获取工单"));
    QVERIFY(fetch);
    fetch->click();
    QTest::qWait(400);

    // 未就绪：不弹工位/确认弹窗、不创建任务；就绪条显示 reason；按钮禁用
    QCOMPARE(backend.batchBodies.size(), before);
    auto *readyLabel = page.findChild<QLabel *>("reworkReadyLabel");
    QVERIFY(readyLabel);
    QVERIFY2(readyLabel->text().contains(QStringLiteral("ready=false")),
             qPrintable(readyLabel->text()));
    QVERIFY2(readyLabel->text().contains(QStringLiteral("rework_sn_not_assigned")),
             qPrintable(readyLabel->text()));
    QVERIFY2(readyLabel->text().contains(QStringLiteral("blocked_count=0")),
             qPrintable(readyLabel->text()));
    QVERIFY2(readyLabel->text().contains(QStringLiteral("sn_total=0")),
             qPrintable(readyLabel->text()));
    auto *typeButton = buttonWithText(static_cast<QWidget *>(&page), QStringLiteral("选择测试类型"));
    QVERIFY(typeButton);
    QVERIFY2(!typeButton->isEnabled(), "ready=false 时应禁用「选择测试类型」");
  }

  void reworkSnTableAndPolicyWarning() {
    MockBackend backend;
    ApiClient api(backend.baseUrl());
    IdhPage page(&api);
    page.resize(1500, 1200);
    page.show();
    page.activate();
    QTest::qWait(200);

    QLineEdit *input = page.findChild<QLineEdit *>("idhCodeInput");
    QVERIFY(input);
    backend.orderData = reworkOrder();
    input->setText(QStringLiteral("AATEKHP8RW1"));
    QPushButton *fetch = buttonWithText(static_cast<QWidget *>(&page), QStringLiteral("获取工单"));
    QVERIFY(fetch);
    // 只需加载工单，不进入工位弹窗：用定时器关闭弹窗
    QTimer closer;
    closer.setInterval(30);
    connect(&closer, &QTimer::timeout, &closer, [&]() {
      for (QWidget *w : QApplication::topLevelWidgets()) {
        if (w->isVisible() && w->isWindow() &&
            w->windowTitle().contains(QStringLiteral("选择接口测试（循环）工位"))) {
          if (auto *d = qobject_cast<QDialog *>(w)) d->reject();
        }
      }
    });
    closer.start();
    fetch->click();
    QTRY_VERIFY_WITH_TIMEOUT(
        page.findChild<QWidget *>("reworkCard")->isVisible(), 5000);
    QTest::qWait(200);
    closer.stop();

    // G2 返工 SN 表 9 列：新 DEVICE_SN / 来源单 / source_status /
    // identity_policy / claim_identity / 状态·原因
    QTableWidget *snTable = nullptr;
    for (QTableWidget *t : page.findChildren<QTableWidget *>()) {
      if (t->objectName() == QStringLiteral("reworkSnTable")) snTable = t;
    }
    QVERIFY(snTable);
    QCOMPARE(snTable->columnCount(), 9);
    QVERIFY(snTable->item(0, 3) &&
            snTable->item(0, 3)->text() == QStringLiteral("HQDZTE0BFABBF0281"));
    QVERIFY(snTable->item(0, 4) &&
            snTable->item(0, 4)->text() == QStringLiteral("HQSN20261226001-ZB"));
    QVERIFY(snTable->item(0, 5) &&
            snTable->item(0, 5)->text() == QStringLiteral("passed"));
    QVERIFY(snTable->item(0, 6) &&
            snTable->item(0, 6)->text() == QStringLiteral("reburn"));
    QVERIFY(snTable->item(0, 7) &&
            snTable->item(0, 7)->text() == QStringLiteral("HQDZTE0BFABBF0281"));
    QVERIFY(snTable->item(0, 8) &&
            snTable->item(0, 8)->text().contains(QStringLiteral("ready")));

    // 就绪条 + 继承自
    auto *readyLabel = page.findChild<QLabel *>("reworkReadyLabel");
    QVERIFY(readyLabel);
    QVERIFY2(readyLabel->text().contains(QStringLiteral("ready=true")),
             qPrintable(readyLabel->text()));
    QVERIFY2(readyLabel->text().contains(QStringLiteral("继承自：HQSN20261226001-ZB")),
             qPrintable(readyLabel->text()));

    // 策略与清单 identity_policy 不一致：黄色警告，不自动改
    auto *identity = page.findChild<QComboBox *>("identityPolicyCombo");
    QVERIFY(identity);
    identity->setCurrentIndex(identity->findData(QStringLiteral("keep")));
    auto *warn = page.findChild<QLabel *>("reworkPolicyWarnLabel");
    QVERIFY(warn);
    QVERIFY2(warn->isVisible(), "策略不一致应显示黄色警告");
    QVERIFY2(warn->text().contains(QStringLiteral("不一致")),
             qPrintable(warn->text()));
    QCOMPARE(identity->currentData().toString(), QStringLiteral("keep"));

    // B2：返工禁用「回填结果」并提示自动回填
    QPushButton *fill = nullptr;
    for (QPushButton *b : page.findChildren<QPushButton *>()) {
      if (b->text() == QStringLiteral("回填结果")) fill = b;
    }
    QVERIFY(fill);
    QVERIFY2(!fill->isEnabled(), "返工单应禁用「回填结果」");
    QVERIFY2(fill->toolTip().contains(QStringLiteral("自动回填")),
             qPrintable(fill->toolTip()));
  }

  void reworkConfirmCancelNoCreate() {
    MockBackend backend;
    ApiClient api(backend.baseUrl());
    IdhPage page(&api);
    page.resize(1500, 1200);
    page.show();
    page.activate();
    QTest::qWait(200);
    backend.orderData = reworkOrder();
    QLineEdit *input = page.findChild<QLineEdit *>("idhCodeInput");
    QVERIFY(input);
    input->setText(QStringLiteral("AATEKHP8RW1"));

    AutoPilot pilot;
    pilot.page = &page;
    pilot.rework = true;
    pilot.confirmAccepted = false;
    QTimer timer;
    timer.setInterval(30);
    connect(&timer, &QTimer::timeout, &timer, [&pilot]() { pilot.tick(); });
    timer.start();
    const int before = backend.batchBodies.size();
    QPushButton *fetch = buttonWithText(static_cast<QWidget *>(&page), QStringLiteral("获取工单"));
    QVERIFY(fetch);
    fetch->click();
    QTRY_VERIFY_WITH_TIMEOUT(pilot.confirmShown, 8000);
    QTest::qWait(400);
    timer.stop();
    QCOMPARE(backend.batchBodies.size(), before);
  }

  void historyDetailShowsB1ReworkFields() {
    MockBackend backend;
    backend.orderData = reworkOrder();
    backend.historyDetailData = QJsonObject{
        {QStringLiteral("test_code"), QStringLiteral("AATEKHP8RW1")},
        {QStringLiteral("wo_no"), QStringLiteral("HQSN20261227001-RW")},
        {QStringLiteral("product_model"), QStringLiteral("SE13")},
        {QStringLiteral("sn_count"), 1},
        {QStringLiteral("updated_at"), QStringLiteral("2026-12-28 01:00:00")},
        {QStringLiteral("order"),
         QJsonObject{{QStringLiteral("order_type"), QStringLiteral("rework")},
                     {QStringLiteral("rework_of_test_code"),
                      QStringLiteral("AATEKHP8")}}},
        {QStringLiteral("items"),
         QJsonArray{QJsonObject{
             {QStringLiteral("sn"), QString("")},
             {QStringLiteral("device_sn"),
              QStringLiteral("HQDZTE0BFABBF0181")},
             {QStringLiteral("new_device_sn"),
              QStringLiteral("HQDZTE0BFABBF0281")},
             {QStringLiteral("claim_identity"),
              QStringLiteral("HQDZTE0BFABBF0281")},
             {QStringLiteral("interface"),
              QJsonObject{{QStringLiteral("state"), QStringLiteral("PASS")},
                          {QStringLiteral("test_id"),
                           QStringLiteral("t-rw-b1-result")},
                          {QStringLiteral("time"),
                           QStringLiteral("2026-12-28 01:00:00")}}}}}}};
    ApiClient api(backend.baseUrl());
    IdhPage page(&api);
    page.resize(1500, 1200);
    page.show();
    page.activate();
    QTest::qWait(200);
    QLineEdit *input = page.findChild<QLineEdit *>("idhCodeInput");
    QVERIFY(input);
    input->setText(QStringLiteral("AATEKHP8RW1"));

    // 用定时器关闭工位弹窗，并处理历史结果弹窗
    QTimer closer;
    closer.setInterval(30);
    bool historyChecked = false;
    QString historyText;
    connect(&closer, &QTimer::timeout, &closer, [&]() {
      for (QWidget *w : QApplication::topLevelWidgets()) {
        if (!w->isVisible() || !w->isWindow()) continue;
        if (w->windowTitle().contains(QStringLiteral("选择接口测试（循环）工位"))) {
          if (auto *d = qobject_cast<QDialog *>(w)) d->reject();
          continue;
        }
        if (w->windowTitle().contains(QStringLiteral("工单测试结果"))) {
          QTableWidget *t = w->findChild<QTableWidget *>("historyResultTable");
          if (t && t->rowCount() > 0 && t->columnCount() == 7 &&
              t->item(0, 4) && !t->item(0, 4)->text().isEmpty()) {
            historyChecked = true;
            historyText.clear();
            for (int c = 0; c < t->columnCount(); ++c) {
              if (t->item(0, c)) historyText += t->item(0, c)->text() + QLatin1Char('|');
            }
            const QString shotDir = qEnvironmentVariable(
                "PT_REWORK_SHOT_DIR", QStringLiteral("/tmp/rework-qt-shots"));
            QDir().mkpath(shotDir);
            w->grab().save(shotDir +
                           QStringLiteral("/history-detail-rework-b1.png"));
            if (auto *d = qobject_cast<QDialog *>(w)) d->accept();
            return;
          }
        }
      }
    });
    closer.start();
    QPushButton *fetch = buttonWithText(static_cast<QWidget *>(&page), QStringLiteral("获取工单"));
    QVERIFY(fetch);
    fetch->click();
    QTRY_VERIFY_WITH_TIMEOUT(
        page.findChild<QWidget *>("reworkCard")->isVisible(), 5000);
    QTest::qWait(100);
    QPushButton *history = buttonWithText(static_cast<QWidget *>(&page), QStringLiteral("历史结果"));
    QVERIFY(history);
    history->click();
    QTRY_VERIFY_WITH_TIMEOUT(historyChecked, 5000);
    closer.stop();
    QVERIFY2(historyText.contains(QStringLiteral("HQDZTE0BFABBF0281")),
             qPrintable(historyText));
    QVERIFY2(historyText.contains(QStringLiteral("PASS")), qPrintable(historyText));
  }

  void reworkTypeDialogOnlyInterfaceLoop() {
    MockBackend backend;
    ApiClient api(backend.baseUrl());
    IdhPage page(&api);
    page.resize(1500, 1200);
    page.show();
    page.activate();
    QTest::qWait(200);
    backend.orderData = reworkOrder();
    QLineEdit *input = page.findChild<QLineEdit *>("idhCodeInput");
    QVERIFY(input);
    input->setText(QStringLiteral("AATEKHP8RW1"));

    const QString shotDir = qEnvironmentVariable(
        "PT_REWORK_SHOT_DIR", QStringLiteral("/tmp/rework-qt-shots"));
    bool typeChecked = false;
    bool hasInterface = false;
    bool descHasLoop = false;
    bool hasAging = false;
    QString hintText;
    QTimer timer;
    timer.setInterval(30);
    connect(&timer, &QTimer::timeout, &timer, [&]() {
      for (QWidget *w : QApplication::topLevelWidgets()) {
        if (!w->isVisible() || !w->isWindow()) continue;
        const QString title = w->windowTitle();
        if (title.contains(QStringLiteral("选择接口测试（循环）工位"))) {
          if (auto *d = qobject_cast<QDialog *>(w)) d->reject();
          continue;
        }
        if (title.contains(QStringLiteral("选择测试类型")) && !typeChecked) {
          typeChecked = true;
          for (QPushButton *b : w->findChildren<QPushButton *>()) {
            const QString text = b->text();
            if (text.contains(QStringLiteral("取消"))) continue;
            if (text.startsWith(QStringLiteral("接口测试"))) {
              hasInterface = true;
              descHasLoop = text.contains(QStringLiteral("循环"));
            }
            if (text.startsWith(QStringLiteral("老化测试"))) hasAging = true;
          }
          for (QLabel *l : w->findChildren<QLabel *>()) {
            if (l->text().contains(QStringLiteral("返工单")))
              hintText = l->text();
          }
          if (!shotDir.isEmpty()) {
            QDir().mkpath(shotDir);
            w->grab().save(shotDir + "/idh-type-dialog-rework.png");
          }
          if (auto *d = qobject_cast<QDialog *>(w)) d->reject();
        }
      }
    });
    timer.start();
    QPushButton *fetch = buttonWithText(static_cast<QWidget *>(&page), QStringLiteral("获取工单"));
    QVERIFY(fetch);
    fetch->click();
    QTRY_VERIFY_WITH_TIMEOUT(
        page.findChild<QWidget *>("reworkCard")->isVisible(), 5000);
    QTest::qWait(150);
    QPushButton *typeButton =
        buttonWithText(static_cast<QWidget *>(&page), QStringLiteral("选择测试类型"));
    QVERIFY(typeButton);
    QVERIFY2(typeButton->isEnabled(), "ready=true 返工单应允许打开选择测试类型");
    typeButton->click();
    QTRY_VERIFY_WITH_TIMEOUT(typeChecked, 5000);
    timer.stop();
    QVERIFY2(hasInterface, "返工单测试类型弹窗应显示「接口测试（循环）」");
    QVERIFY2(descHasLoop, "接口测试描述应保留「循环」字样");
    QVERIFY2(!hasAging, "返工单测试类型弹窗不应显示老化测试入口");
    QVERIFY2(hintText.contains(QStringLiteral("仅支持「接口测试（循环）」")),
             qPrintable(hintText));
  }

  void relabelFieldPreference() {
    const QJsonObject fromItems = QJsonObject{
        {QStringLiteral("order_type"), QStringLiteral("rework")},
        {QStringLiteral("identity_policy"), QStringLiteral("reburn")},
        {QStringLiteral("relabel_required"), 1},
        {QStringLiteral("current_device_sn"),
         QStringLiteral("HQDZTE0BFABBF0181")},
        {QStringLiteral("items"),
         QJsonArray{
             QJsonObject{{QStringLiteral("device_sn"),
                          QStringLiteral("HQDZTE0BFABBF0181")},
                         {QStringLiteral("new_device_sn"),
                          QStringLiteral("HQDZTE0BFABBF0281")}},
             QJsonObject{{QStringLiteral("device_sn"),
                          QStringLiteral("HQDZTE0BFABBF0182")},
                         {QStringLiteral("new_device_sn"),
                          QStringLiteral("HQDZTE0BFABBF0282")}}}}};
    QVERIFY(ReworkRelabel::required(fromItems));
    QCOMPARE(ReworkRelabel::newDeviceSn(fromItems),
             QStringLiteral("HQDZTE0BFABBF0281"));

    // 任务行直接带 new_device_sn 时优先于 relabel_device_sn 回退
    const QJsonObject direct = QJsonObject{
        {QStringLiteral("order_type"), QStringLiteral("rework")},
        {QStringLiteral("identity_policy"), QStringLiteral("reburn")},
        {QStringLiteral("relabel_required"), true},
        {QStringLiteral("new_device_sn"), QStringLiteral("NEWDIRECT")},
        {QStringLiteral("relabel_device_sn"), QStringLiteral("OLDCOMPAT")}};
    QCOMPARE(ReworkRelabel::newDeviceSn(direct),
             QStringLiteral("NEWDIRECT"));

    // 无 items 时回退 relabel_device_sn（仅兼容旧数据）
    const QJsonObject fallback = QJsonObject{
        {QStringLiteral("order_type"), QStringLiteral("rework")},
        {QStringLiteral("relabel_required"), QStringLiteral("1")},
        {QStringLiteral("relabel_device_sn"), QStringLiteral("OLDCOMPAT")}};
    QVERIFY(ReworkRelabel::required(fallback));
    QCOMPARE(ReworkRelabel::newDeviceSn(fallback),
             QStringLiteral("OLDCOMPAT"));

    // 非返工任务 relabel_required 缺省/0 -> 不需要重贴
    QVERIFY(!ReworkRelabel::required(QJsonObject{
        {QStringLiteral("order_type"), QStringLiteral("production")}}));
    QVERIFY(!ReworkRelabel::required(QJsonObject{
        {QStringLiteral("relabel_required"), 0}}));
  }
};

QTEST_MAIN(TestReworkUi)
#include "test_rework_ui.moc"
