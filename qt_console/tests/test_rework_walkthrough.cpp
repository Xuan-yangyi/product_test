#include <QtTest>

#include <QApplication>
#include <QComboBox>
#include <QDialog>
#include <QDir>
#include <QElapsedTimer>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLabel>
#include <QLineEdit>
#include <QPushButton>
#include <QTableWidget>
#include <QTcpServer>
#include <QTcpSocket>
#include <QTimer>

#include "api_client.h"
#include "pages/idh_page.h"
#include "pages/interface_page.h"
#include "ui/theme.h"

// 返工 native 走查 mock 后端：只读返回 4 组组合 + 32 位码的数据，
// 记录创建接口循环的请求体用于断言。
class WalkBackend : public QObject {
  Q_OBJECT

 public:
  explicit WalkBackend(QObject *parent = nullptr) : QObject(parent) {
    if (!m_server.listen(QHostAddress::LocalHost, 0))
      qFatal("mock server listen failed");
    connect(&m_server, &QTcpServer::newConnection, this,
            &WalkBackend::onNewConnection);
  }

  QString baseUrl() const {
    return QStringLiteral("http://127.0.0.1:%1/api/v1/").arg(m_server.serverPort());
  }

  QJsonObject orderData;
  QJsonObject taskDetail;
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
    if (query >= 0) path = path.left(query);
    if (path.startsWith("/api/v1/")) path = path.mid(8);

    QJsonObject reply = handle(method, path, body.left(contentLength));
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

  QJsonObject handle(const QByteArray &method, const QByteArray &path,
                     const QByteArray &body) {
    const QString p = QString::fromUtf8(path);
    const QString taskId = taskDetail.value(QStringLiteral("id")).toString();
    if (method == "POST" && p == QStringLiteral("idh/work-order"))
      return QJsonObject{{QStringLiteral("code"), 0},
                         {QStringLiteral("data"), orderData}};
    if (method == "POST" && p == QStringLiteral("idh/import"))
      return QJsonObject{{QStringLiteral("code"), 0},
                         {QStringLiteral("data"),
                          QJsonObject{{QStringLiteral("inserted"), 1},
                                      {QStringLiteral("skipped"), 0}}}};
    if (method == "POST" && p == QStringLiteral("idh/task"))
      return QJsonObject{
          {QStringLiteral("code"), 0},
          {QStringLiteral("data"),
           QJsonObject{{QStringLiteral("wo_no"),
                        orderData.value(QStringLiteral("wo_no"))},
                       {QStringLiteral("test_options"), QJsonObject()}}}};
    if (method == "POST" && p == QStringLiteral("interface/loop/tasks/batch")) {
      batchBodies.append(QJsonDocument::fromJson(body).object());
      return QJsonObject{
          {QStringLiteral("code"), 0},
          {QStringLiteral("data"),
           QJsonObject{{QStringLiteral("items"),
                        QJsonArray{QJsonObject{{QStringLiteral("id"), taskId}}}},
                       {QStringLiteral("errors"), QJsonArray()}}}};
    }
    if (method == "GET") {
      if (p == QStringLiteral("production/stations"))
        return QJsonObject{
            {QStringLiteral("stations"),
             QJsonArray{QJsonObject{{QStringLiteral("no"), 1},
                                    {QStringLiteral("name"), QStringLiteral("工位1")},
                                    {QStringLiteral("ip"), QStringLiteral("192.168.1.10")},
                                    {QStringLiteral("enabled"), true}}}}};
      if (p == QStringLiteral("production/config")) {
        const QString model =
            orderData.value(QStringLiteral("product_model")).toString();
        const QString profile = model == QStringLiteral("SM13")
                                    ? QStringLiteral("SM13 S64-N3-83-10")
                                    : QStringLiteral("SE13 S64-A0-A3-10");
        return QJsonObject{
            {QStringLiteral("test"),
             QJsonObject{{QStringLiteral("profile"), profile},
                         {QStringLiteral("test_type"),
                          model == QStringLiteral("SM13")
                              ? QStringLiteral("sm13_interface_test")
                              : QStringLiteral("se13_interface_test")}}},
            {QStringLiteral("firmware"), QJsonObject{{QStringLiteral("file"), ""}}}};
      }
      if (p == QStringLiteral("config/profiles"))
        return QJsonObject{
            {QStringLiteral("profiles"),
             QJsonArray{QJsonObject{{QStringLiteral("name"), QStringLiteral("SE13 S64-A0-A3-10")}},
                        QJsonObject{{QStringLiteral("name"), QStringLiteral("SM13 S64-N3-83-10")}}}}};
      if (p == QStringLiteral("idh/work-orders"))
        return QJsonObject{{QStringLiteral("items"), QJsonArray()}};
      if (p == QStringLiteral("interface/loop/tasks"))
        return QJsonObject{{QStringLiteral("items"),
                            QJsonArray{taskDetail}}};
      if (p == QStringLiteral("interface/loop/tasks/") + taskId)
        return taskDetail;
      if (p == QStringLiteral("production/tftp/status"))
        return QJsonObject{{QStringLiteral("stations"), QJsonArray()}};
      if (p == QStringLiteral("test-types"))
        return QJsonObject{{QStringLiteral("types"), QJsonArray()}};
      if (p.startsWith(QStringLiteral("test-types/")))
        return QJsonObject{{QStringLiteral("cases"), QJsonArray()}};
      if (p.startsWith(QStringLiteral("tests/")))
        return QJsonObject{{QStringLiteral("test_id"), p.mid(6)},
                           {QStringLiteral("status"), QStringLiteral("completed")},
                           {QStringLiteral("current_step_name"), QStringLiteral("完成")},
                           {QStringLiteral("device_ip"), QStringLiteral("192.168.1.10")},
                           {QStringLiteral("steps"), QJsonArray()}};
    }
    return QJsonObject{{QStringLiteral("code"), 0},
                       {QStringLiteral("items"), QJsonArray()}};
  }

  QTcpServer m_server;
};

class TestReworkWalkthrough : public QObject {
  Q_OBJECT

 private:
  struct Combo {
    const char *key;
    const char *model;
    const char *identity;
    const char *flash;
    bool relabel;
  };

  static QJsonObject orderFor(const Combo &c, const QString &code) {
    const bool se13 = qstrcmp(c.model, "SE13") == 0;
    const QString oldSn = se13 ? QStringLiteral("HQDZTE0BFABBF0101")
                               : QStringLiteral("HQDZTM0BFABBB0101");
    const QString newSn = se13 ? QStringLiteral("HQDZTE0BFABBF0201")
                               : QStringLiteral("HQDZTM0BFABBB0201");
    const QString sn0 = se13 ? QString() : QStringLiteral("HQDZTM0BFABBB0101");
    return QJsonObject{
        {QStringLiteral("order_type"), QStringLiteral("rework")},
        {QStringLiteral("wo_no"), QStringLiteral("WO-20261227-RW-WALK")},
        {QStringLiteral("wo_id"), QStringLiteral("wo-rw-walk")},
        {QStringLiteral("test_code"), code},
        {QStringLiteral("rework_of_test_code"), QStringLiteral("AATEKHP8")},
        {QStringLiteral("product_model"), QString::fromLatin1(c.model)},
        {QStringLiteral("allow_retest"), true},
        {QStringLiteral("sn_required"), !se13},
        {QStringLiteral("sn_count"), 1},
        {QStringLiteral("sn_total"), 1},
        {QStringLiteral("ready"), true},
        {QStringLiteral("blocked_count"), 0},
        {QStringLiteral("inherited_from_wo_no"),
         QStringLiteral("HQSN20261226001-ZB")},
        {QStringLiteral("origin_wo_nos"),
         QJsonArray{QStringLiteral("HQSN20261226001-ZB")}},
        {QStringLiteral("oem_config"),
         QJsonObject{{QStringLiteral("product"), QString::fromLatin1(c.model)},
                     {QStringLiteral("chip"), QStringLiteral("CV84X6")}}},
        {QStringLiteral("items"),
         QJsonArray{QJsonObject{
             {QStringLiteral("sn"), sn0},
             {QStringLiteral("device_sn"), se13 ? oldSn : QString()},
             {QStringLiteral("new_device_sn"), newSn},
             {QStringLiteral("source_wo_no"), QStringLiteral("HQSN20261226001-ZB")},
             {QStringLiteral("source_status"), QStringLiteral("passed")},
             {QStringLiteral("identity_policy"),
              QString::fromLatin1(c.identity)},
             {QStringLiteral("claim_identity"),
              qstrcmp(c.identity, "reburn") == 0 ? newSn : oldSn},
             {QStringLiteral("status"), QStringLiteral("ready")},
             {QStringLiteral("reason"), QString()}}}}};
  }

  static QJsonObject taskFor(const Combo &c, const QString &code) {
    const bool se13 = qstrcmp(c.model, "SE13") == 0;
    const QString oldSn = se13 ? QStringLiteral("HQDZTE0BFABBF0101")
                               : QStringLiteral("HQDZTM0BFABBB0101");
    const QString newSn = se13 ? QStringLiteral("HQDZTE0BFABBF0201")
                               : QStringLiteral("HQDZTM0BFABBB0201");
    const QString message =
        c.relabel
            ? QStringLiteral("达到计划轮次 1；请重贴标签（新 DEVICE_SN=%1）").arg(newSn)
            : QStringLiteral("达到计划轮次 1");
    return QJsonObject{
        {QStringLiteral("id"), QStringLiteral("walk-") + QString::fromLatin1(c.key)},
        {QStringLiteral("name"), se13 ? QStringLiteral("工位1-SE13")
                                      : QStringLiteral("工位2-SM13")},
        {QStringLiteral("station_no"), se13 ? QStringLiteral("1")
                                            : QStringLiteral("2")},
        {QStringLiteral("station_ip"), QStringLiteral("192.168.1.10")},
        {QStringLiteral("test_code"), code},
        {QStringLiteral("wo_no"), QStringLiteral("WO-20261227-RW-WALK")},
        {QStringLiteral("profile"), se13 ? QStringLiteral("SE13 S64-A0-A3-10")
                                         : QStringLiteral("SM13 S64-N3-83-10")},
        {QStringLiteral("test_type"), se13 ? QStringLiteral("se13_interface_test")
                                           : QStringLiteral("sm13_interface_test")},
        {QStringLiteral("product_model"), QString::fromLatin1(c.model)},
        {QStringLiteral("status"), QStringLiteral("stopped")},
        {QStringLiteral("hidden"), 0},
        {QStringLiteral("current_cycle"), 1},
        {QStringLiteral("current_device_sn"), newSn},
        {QStringLiteral("last_passed_sn"), newSn},
        {QStringLiteral("current_test_id"), QString()},
        {QStringLiteral("current_step"), QStringLiteral("done")},
        {QStringLiteral("message"), message},
        {QStringLiteral("total_pass"), 1},
        {QStringLiteral("total_fail"), 0},
        {QStringLiteral("consecutive_failures"), 0},
        {QStringLiteral("last_result"), QStringLiteral("pass")},
        {QStringLiteral("last_error"), QString()},
        {QStringLiteral("created_at"), QStringLiteral("2026-12-27 20:00:00")},
        {QStringLiteral("updated_at"), QStringLiteral("2026-12-27 20:01:00")},
        {QStringLiteral("started_at"), QStringLiteral("2026-12-27 20:00:00")},
        {QStringLiteral("finished_at"), QStringLiteral("2026-12-27 20:01:00")},
        {QStringLiteral("order_type"), QStringLiteral("rework")},
        {QStringLiteral("identity_policy"), QString::fromLatin1(c.identity)},
        {QStringLiteral("flash_policy"), QString::fromLatin1(c.flash)},
        {QStringLiteral("relabel_required"), c.relabel ? 1 : 0},
        {QStringLiteral("claim_key"), newSn},
        {QStringLiteral("current_ref_sn"), oldSn},
        {QStringLiteral("version_warning"),
         qstrcmp(c.flash, "no_flash") == 0
             ? QStringLiteral("固件版本告警（no_flash 不刷机，板端版本与目标不一致）: uboot: 期望 A，实际 B")
             : QString()},
        {QStringLiteral("runs"),
         QJsonArray{QJsonObject{
             {QStringLiteral("id"), 1},
             {QStringLiteral("task_id"), QStringLiteral("walk-") + QString::fromLatin1(c.key)},
             {QStringLiteral("cycle"), 1},
             {QStringLiteral("device_sn"), newSn},
             {QStringLiteral("test_id"), QStringLiteral("t-") + QString::fromLatin1(c.key)},
             {QStringLiteral("passed"), 1},
             {QStringLiteral("fail_items"), QStringLiteral("[]")},
             {QStringLiteral("error"), QString()},
             {QStringLiteral("started_at"), QStringLiteral("2026-12-27 20:00:10")},
             {QStringLiteral("finished_at"), QStringLiteral("2026-12-27 20:01:00")}}}}};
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

  static QWidget *visibleDialog(const QString &titlePart) {
    for (QWidget *w : QApplication::topLevelWidgets()) {
      if (w->isVisible() && w->isWindow() &&
          w->windowTitle().contains(titlePart))
        return w;
    }
    return nullptr;
  }

  struct AutoPilot {
    IdhPage *page = nullptr;
    Combo combo{};
    QString shotDir;
    bool typeHandled = false;
    bool stationHandled = false;
    bool confirmHandled = false;
    QString hintText;
    QString confirmText;

    void tick() {
      QWidget *modal = nullptr;
      for (QWidget *w : QApplication::topLevelWidgets()) {
        if (!w->isVisible() || !w->isWindow()) continue;
        const QString t = w->windowTitle();
        if (t.contains(QStringLiteral("选择")) ||
            t.contains(QStringLiteral("确认创建返工任务"))) {
          modal = w;
          break;
        }
      }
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
      if (title.contains(QStringLiteral("确认创建返工任务"))) {
        if (confirmHandled) return;
        confirmHandled = true;
        confirmText = modal->windowTitle();
        for (QLabel *l : modal->findChildren<QLabel *>())
          if (!l->text().isEmpty()) confirmText += QLatin1Char('\n') + l->text();
        if (!shotDir.isEmpty()) {
          QDir().mkpath(shotDir);
          modal->grab().save(
              shotDir + QStringLiteral("/confirm-dialog-") +
              QString::fromLatin1(combo.key) + QStringLiteral(".png"));
        }
        for (QPushButton *b : modal->findChildren<QPushButton *>()) {
          if (b->text().contains(QStringLiteral("确认创建"))) {
            b->click();
            break;
          }
        }
        return;
      }
      if (title.contains(QStringLiteral("选择接口循环测试工位"))) {
        if (stationHandled) return;
        stationHandled = true;
        auto *identity = page->findChild<QComboBox *>("identityPolicyCombo");
        auto *flash = page->findChild<QComboBox *>("flashPolicyCombo");
        QVERIFY2(identity && flash, "返工策略控件缺失");
        const QString identityValue = QString::fromLatin1(combo.identity);
        const QString flashValue = QString::fromLatin1(combo.flash);
        if (flashValue == QStringLiteral("flash")) {
          flash->setCurrentIndex(flash->findData(flashValue));
          identity->setCurrentIndex(identity->findData(identityValue));
        } else {
          identity->setCurrentIndex(identity->findData(identityValue));
          flash->setCurrentIndex(flash->findData(flashValue));
        }
        if (auto *hint = page->findChild<QLabel *>("reworkHintLabel"))
          hintText = hint->text();
        if (!shotDir.isEmpty()) {
          QDir().mkpath(shotDir);
          const QString key = QString::fromLatin1(combo.key);
          page->grab().save(
              shotDir + QStringLiteral("/idh-order-") + key + QStringLiteral(".png"));
          modal->grab().save(
              shotDir + QStringLiteral("/idh-station-dialog-") + key +
              QStringLiteral(".png"));
        }
        if (QPushButton *b = buttonWithText(modal, QStringLiteral("创建任务")))
          b->click();
      }
    }
  };

  static QTableWidget *loopTable(QWidget *page) {
    for (QTableWidget *table : page->findChildren<QTableWidget *>()) {
      if (table->columnCount() == 11) return table;
    }
    return nullptr;
  }

 private slots:
  void initTestCase() { Theme::apply(*qApp); }

  void fourCombinationsWalkthrough() {
    const Combo combos[] = {
        {"se13-keep-no_flash", "SE13", "keep", "no_flash", false},
        {"se13-reburn-no_flash", "SE13", "reburn", "no_flash", true},
        {"sm13-keep-flash", "SM13", "keep", "flash", false},
        {"sm13-reburn-flash", "SM13", "reburn", "flash", false},
    };
    const QString shotDir = qEnvironmentVariable(
        "PT_REWORK_SHOT_DIR",
        QStringLiteral("/media/cvitek2/martin.xuan/edge_sdk/product_test/product_test/reports/rework-qt-candidate-20261227/shots"));
    QDir().mkpath(shotDir);

    for (const Combo &combo : combos) {
      const QString key = QString::fromLatin1(combo.key);
      WalkBackend backend;
      ApiClient api(backend.baseUrl());
      IdhPage page(&api);
      page.resize(1500, 1200);
      page.show();
      page.activate();
      QTest::qWait(200);

      const QString code = QStringLiteral("AATEKHP8RW-") +
                           QString::fromLatin1(combo.key).toUpper().left(4);
      // 用合法的无连字符返工码
      QString safeCode = QStringLiteral("AATEKHP8RW");
      if (qstrcmp(combo.model, "SE13") == 0)
        safeCode += qstrcmp(combo.identity, "reburn") == 0
                        ? QStringLiteral("4")
                        : (qstrcmp(combo.flash, "no_flash") == 0
                               ? QStringLiteral("1")
                               : QStringLiteral("2"));
      else
        safeCode += qstrcmp(combo.identity, "reburn") == 0
                        ? QStringLiteral("3")
                        : QStringLiteral("2");
      backend.orderData = orderFor(combo, safeCode);
      backend.taskDetail = taskFor(combo, safeCode);

      AutoPilot pilot;
      pilot.page = &page;
      pilot.combo = combo;
      pilot.shotDir = shotDir;
      QTimer timer;
      timer.setInterval(30);
      connect(&timer, &QTimer::timeout, &timer, [&pilot]() { pilot.tick(); });
      timer.start();

      const int before = backend.batchBodies.size();
      auto *input = page.findChild<QLineEdit *>("idhCodeInput");
      QVERIFY(input);
      input->setText(safeCode);
      QPushButton *fetch = buttonWithText(&page, QStringLiteral("获取工单"));
      QVERIFY(fetch);
      fetch->click();
      QTRY_VERIFY_WITH_TIMEOUT(backend.batchBodies.size() > before, 8000);
      QVERIFY2(pilot.stationHandled, "未处理工位弹窗");
      QVERIFY2(pilot.confirmHandled, "未处理确认弹窗");
      QVERIFY2(pilot.confirmText.contains(safeCode), qPrintable(pilot.confirmText));
      timer.stop();

      const QJsonObject body = backend.batchBodies.last().toObject();
      QCOMPARE(body.value(QStringLiteral("order_type")).toString(),
               QStringLiteral("rework"));
      QCOMPARE(body.value(QStringLiteral("identity_policy")).toString(),
               QString::fromLatin1(combo.identity));
      QCOMPARE(body.value(QStringLiteral("flash_policy")).toString(),
               QString::fromLatin1(combo.flash));
      QCOMPARE(body.value(QStringLiteral("test_code")).toString(), safeCode);
      if (qstrcmp(combo.flash, "no_flash") == 0)
        QVERIFY2(pilot.hintText.contains(QStringLiteral("不更新固件")),
                 qPrintable(pilot.hintText));
      QVERIFY2(pilot.hintText.contains(
                   qstrcmp(combo.identity, "reburn") == 0
                       ? QStringLiteral("重贴标签")
                       : QStringLiteral("保号")),
               qPrintable(pilot.hintText));

      // 接口测试页任务详情截图
      InterfacePage ipage(&api);
      ipage.resize(1500, 1000);
      ipage.show();
      ipage.activate();
      QTableWidget *table = nullptr;
      QTRY_VERIFY_WITH_TIMEOUT(
          (table = loopTable(&ipage)) != nullptr && table->rowCount() >= 1,
          8000);
      QWidget *ops = table->cellWidget(0, 10);
      QVERIFY(ops);
      QPushButton *detailBtn = nullptr;
      for (QPushButton *b : ops->findChildren<QPushButton *>()) {
        if (b->text().contains(QStringLiteral("详情"))) detailBtn = b;
      }
      QVERIFY(detailBtn);
      detailBtn->click();
      QWidget *detail = nullptr;
      QElapsedTimer et;
      et.start();
      while (et.elapsed() < 5000 && !detail) {
        QTest::qWait(30);
        detail = visibleDialog(QStringLiteral("接口循环任务详情"));
      }
      QVERIFY2(detail, "任务详情弹窗未打开");
      const QString taskId = backend.taskDetail.value(QStringLiteral("id")).toString();
      QString text;
      et.restart();
      while (et.elapsed() < 5000) {
        text.clear();
        for (QLabel *l : detail->findChildren<QLabel *>())
          if (!l->text().isEmpty()) text += l->text() + QLatin1Char('\n');
        if (text.contains(taskId) && text.contains(QStringLiteral("order_type")))
          break;
        QTest::qWait(30);
      }
      QVERIFY2(text.contains(QStringLiteral("order_type")), qPrintable(text));
      QVERIFY2(text.contains(QStringLiteral("identity_policy=<b>") +
                             QString::fromLatin1(combo.identity) +
                             QStringLiteral("</b>")),
               qPrintable(text));
      QVERIFY2(text.contains(QStringLiteral("flash_policy=<b>") +
                             QString::fromLatin1(combo.flash) +
                             QStringLiteral("</b>")),
               qPrintable(text));
      if (combo.relabel) {
        QVERIFY2(text.contains(QStringLiteral("relabel_required=<b>1</b>")),
                 qPrintable(text));
        QVERIFY2(text.contains(QStringLiteral("请重贴标签（新 DEVICE_SN=")),
                 qPrintable(text));
      } else {
        QVERIFY2(text.contains(QStringLiteral("relabel_required=<b>0</b>")),
                 qPrintable(text));
        QVERIFY2(!text.contains(QStringLiteral("请重贴标签")),
                 qPrintable(text));
      }
      detail->grab().save(shotDir + QStringLiteral("/task-detail-") + key +
                          QStringLiteral(".png"));
      detail->close();
      ipage.close();
      page.close();
      QTest::qWait(100);
    }
  }

  void code32Walkthrough() {
    const QString code = QStringLiteral("AATEKHP8RW1234567890123456789012");
    QCOMPARE(code.size(), 32);
    WalkBackend backend;
    ApiClient api(backend.baseUrl());
    IdhPage page(&api);
    page.resize(1500, 1200);
    page.show();
    page.activate();
    QTest::qWait(200);
    auto *input = page.findChild<QLineEdit *>("idhCodeInput");
    QVERIFY(input);
    QCOMPARE(input->maxLength(), 32);
    Combo combo{"32char", "SE13", "keep", "no_flash", false};
    backend.orderData = orderFor(combo, code);
    backend.taskDetail = taskFor(combo, code);
    const QString shotDir = qEnvironmentVariable(
        "PT_REWORK_SHOT_DIR",
        QStringLiteral("/media/cvitek2/martin.xuan/edge_sdk/product_test/product_test/reports/rework-qt-candidate-20261227/shots"));
    QDir().mkpath(shotDir);

    AutoPilot pilot;
    pilot.page = &page;
    pilot.combo = combo;
    pilot.shotDir = shotDir;
    QTimer timer;
    timer.setInterval(30);
    connect(&timer, &QTimer::timeout, &timer, [&pilot]() { pilot.tick(); });
    timer.start();
    const int before = backend.batchBodies.size();
    input->setText(code);
    QCOMPARE(input->text().size(), 32);
    QVERIFY(buttonWithText(&page, QStringLiteral("获取工单")));
    buttonWithText(&page, QStringLiteral("获取工单"))->click();
    QTRY_VERIFY_WITH_TIMEOUT(backend.batchBodies.size() > before, 8000);
    QVERIFY2(pilot.confirmHandled, "32 位返工码未处理确认弹窗");
    QVERIFY2(pilot.confirmText.contains(code), qPrintable(pilot.confirmText));
    timer.stop();
    const QJsonObject body = backend.batchBodies.last().toObject();
    QCOMPARE(body.value(QStringLiteral("test_code")).toString(), code);
    QCOMPARE(body.value(QStringLiteral("order_type")).toString(),
             QStringLiteral("rework"));
  }
  void readyFalseWalkthrough() {
    const QString shotDir = qEnvironmentVariable(
        "PT_REWORK_SHOT_DIR",
        QStringLiteral("/media/cvitek2/martin.xuan/edge_sdk/product_test/product_test/reports/rework-qt-candidate-20261227/shots"));
    QDir().mkpath(shotDir);
    WalkBackend backend;
    ApiClient api(backend.baseUrl());
    IdhPage page(&api);
    page.resize(1500, 1200);
    page.show();
    page.activate();
    QTest::qWait(200);
    Combo combo{"se13-ready-false", "SE13", "keep", "no_flash", false};
    const QString code = QStringLiteral("AATEKHP8RW5");
    QJsonObject order = orderFor(combo, code);
    order.insert(QStringLiteral("ready"), false);
    order.insert(QStringLiteral("reason"),
                 QStringLiteral("rework_sn_not_assigned"));
    order.insert(QStringLiteral("sn_total"), 0);
    order.insert(QStringLiteral("sn_count"), 0);
    order.insert(QStringLiteral("blocked_count"), 0);
    order.insert(QStringLiteral("items"), QJsonArray());
    order.insert(QStringLiteral("sn_list"), QJsonArray());
    backend.orderData = order;
    backend.taskDetail = taskFor(combo, code);
    auto *input = page.findChild<QLineEdit *>("idhCodeInput");
    QVERIFY(input);
    input->setText(code);
    QPushButton *fetch = buttonWithText(&page, QStringLiteral("获取工单"));
    QVERIFY(fetch);
    fetch->click();
    QTest::qWait(500);
    auto *readyLabel = page.findChild<QLabel *>("reworkReadyLabel");
    QVERIFY(readyLabel);
    QVERIFY2(readyLabel->text().contains(QStringLiteral("ready=false")),
             qPrintable(readyLabel->text()));
    QVERIFY2(readyLabel->text().contains(QStringLiteral("rework_sn_not_assigned")),
             qPrintable(readyLabel->text()));
    page.grab().save(shotDir + QStringLiteral("/idh-order-ready-false.png"));
  }
};

QTEST_MAIN(TestReworkWalkthrough)
#include "test_rework_walkthrough.moc"
