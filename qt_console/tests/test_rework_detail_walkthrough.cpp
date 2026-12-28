#include <QtTest>

#include <QApplication>
#include <QDialog>
#include <QDir>
#include <QFile>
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

// 只读走查用：用真任务详情 JSON（fixtures/rework_task_detail_real.json，
// 取自 Round 2 平台任务 0c3865e46060 的 GET /interface/loop/tasks/{id} 响应）
// 驱动 InterfacePage 的任务详情弹窗，不连接也不修改现场平台。
// 注意：rework_task_detail_real.json 是 Q-01 修复（9f5c86b，SM13 reburn
// 不再置 relabel_required=1）之前的历史样本，仅用于验证详情展示逻辑，
// 不代表修复后 SM13 的期望值；详见 fixtures/README.md。
class DetailMockBackend : public QObject {
  Q_OBJECT

 public:
  explicit DetailMockBackend(const QJsonObject &reworkTask,
                             const QJsonObject &productionTask,
                             QObject *parent = nullptr)
      : QObject(parent),
        m_reworkTask(reworkTask),
        m_productionTask(productionTask) {
    if (!m_server.listen(QHostAddress::LocalHost, 0))
      qFatal("mock server listen failed");
    connect(&m_server, &QTcpServer::newConnection, this,
            &DetailMockBackend::onNewConnection);
  }

  QString baseUrl() const {
    return QStringLiteral("http://127.0.0.1:%1/api/v1/").arg(m_server.serverPort());
  }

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
                     const QByteArray &) {
    const QString p = QString::fromUtf8(path);
    const QString reworkId =
        m_reworkTask.value(QStringLiteral("id")).toString();
    const QString prodId =
        m_productionTask.value(QStringLiteral("id")).toString();
    if (method == "GET" && p == QStringLiteral("interface/loop/tasks")) {
      return QJsonObject{
          {QStringLiteral("items"),
           QJsonArray{m_reworkTask, m_productionTask}}};
    }
    if (method == "GET" &&
        p == QStringLiteral("interface/loop/tasks/") + reworkId) {
      return m_reworkTask;
    }
    if (method == "GET" &&
        p == QStringLiteral("interface/loop/tasks/") + prodId) {
      return m_productionTask;
    }
    if (method == "GET" && p == QStringLiteral("production/tftp/status"))
      return QJsonObject{{QStringLiteral("stations"), QJsonArray()}};
    if (method == "GET" && p == QStringLiteral("config/profiles"))
      return QJsonObject{{QStringLiteral("profiles"), QJsonArray()}};
    if (method == "GET" && p.startsWith(QStringLiteral("tests/")))
      return QJsonObject{{QStringLiteral("test_id"),
                          m_reworkTask.value(QStringLiteral("current_test_id"))},
                         {QStringLiteral("status"), QStringLiteral("completed")},
                         {QStringLiteral("steps"), QJsonArray()}};
    if (method == "GET" && p == QStringLiteral("test-types"))
      return QJsonObject{{QStringLiteral("types"), QJsonArray()}};
    if (method == "GET" && p.startsWith(QStringLiteral("test-types/")))
      return QJsonObject{{QStringLiteral("cases"), QJsonArray()}};
    return QJsonObject{{QStringLiteral("code"), 0}};
  }

  QTcpServer m_server;
  QJsonObject m_reworkTask;
  QJsonObject m_productionTask;
};

class TestReworkDetailWalkthrough : public QObject {
  Q_OBJECT

 private:
  static QJsonObject loadFixture(const QString &name) {
    const QString path = qEnvironmentVariable(
        "PT_REWORK_FIXTURE_DIR", QStringLiteral(PT_REWORK_FIXTURE_DIR));
    QFile file(path + QLatin1Char('/') + name);
    if (!file.open(QIODevice::ReadOnly)) return QJsonObject();
    return QJsonDocument::fromJson(file.readAll()).object();
  }

  static QTableWidget *loopTable(QWidget *page) {
    for (QTableWidget *table : page->findChildren<QTableWidget *>()) {
      // 工位/状态/当前SN/上次通过/轮次/步骤/最近结果/返工/重贴标签/任务/操作
      if (table->columnCount() == 11) return table;
    }
    return nullptr;
  }

  static bool clickDetailForRow(QWidget *page, int row) {
    QTableWidget *table = loopTable(page);
    if (!table || row >= table->rowCount()) return false;
    QWidget *ops = table->cellWidget(row, 10);
    if (!ops) return false;
    for (QPushButton *button : ops->findChildren<QPushButton *>()) {
      if (button->text().contains(QStringLiteral("详情"))) {
        button->click();
        return true;
      }
    }
    return false;
  }

  static QDialog *waitDialog(const QString &titlePart, int timeoutMs = 5000) {
    QElapsedTimer timer;
    timer.start();
    while (timer.elapsed() < timeoutMs) {
      QTest::qWait(30);
      for (QWidget *w : QApplication::topLevelWidgets()) {
        if (w->isVisible() && qobject_cast<QDialog *>(w) &&
            w->windowTitle().contains(titlePart))
          return qobject_cast<QDialog *>(w);
      }
    }
    return nullptr;
  }

  static QString dialogText(QWidget *dialog) {
    QStringList parts;
    for (QLabel *label : dialog->findChildren<QLabel *>()) {
      if (!label->text().isEmpty()) parts << label->text();
    }
    return parts.join(QLatin1Char('\n'));
  }

 private slots:
  void initTestCase() { Theme::apply(*qApp); }

  void realTaskDetailWalkthrough() {
    const QJsonObject reworkTask = loadFixture(
        QStringLiteral("rework_task_detail_real.json"));
    const QJsonObject prodTask = loadFixture(
        QStringLiteral("production_task_detail_real.json"));
    QVERIFY2(!reworkTask.isEmpty(), "缺少真任务详情 fixture");
    QVERIFY2(!prodTask.isEmpty(), "缺少生产任务详情 fixture");

    DetailMockBackend backend(reworkTask, prodTask);
    ApiClient api(backend.baseUrl());
    InterfacePage page(&api);
    page.resize(1500, 1000);
    page.show();
    page.activate();

    QTableWidget *table = nullptr;
    QTRY_VERIFY_WITH_TIMEOUT(
        (table = loopTable(&page)) != nullptr && table->rowCount() >= 2, 8000);

    const QString shotDir = qEnvironmentVariable(
        "PT_REWORK_SHOT_DIR", QStringLiteral("/tmp/rework-qt-shots"));
    QDir().mkpath(shotDir);

    // G5：任务列表返工标识 + relabel 状态列
    QVERIFY2(table->item(0, 7) &&
                 table->item(0, 7)->text().contains(QStringLiteral("返工")),
             "返工任务列表应有返工标识");
    QVERIFY2(table->item(0, 8) &&
                 table->item(0, 8)->text().contains(QStringLiteral("需要")),
             "relabel_required=1 列表应显示需要重贴");
    QVERIFY2(table->item(1, 7) && table->item(1, 7)->text() == QStringLiteral("-"),
             "生产任务不应显示返工标识");
    // 多余：版本告警在列表 step 列可见（包含“固件版本告警”提示）
    QVERIFY2(table->item(0, 5) &&
                 table->item(0, 5)->text().contains(QStringLiteral("固件版本告警")),
             "列表应渲染 version_warning");

    // 1) 真实返工任务详情（order_type=rework、reburn、no_flash、relabel_required=1）
    QVERIFY(clickDetailForRow(&page, 0));
    QDialog *detail = waitDialog(QStringLiteral("接口循环任务详情"));
    QVERIFY2(detail, "返工任务详情弹窗未打开");
    const QString reworkId =
        reworkTask.value(QStringLiteral("id")).toString();
    QTRY_VERIFY_WITH_TIMEOUT(
        detail->windowTitle().contains(reworkId) &&
            dialogText(detail).contains(QStringLiteral("请重贴标签")), 5000);
    const QString reworkText = dialogText(detail);
    QVERIFY2(reworkText.contains(QStringLiteral("order_type")),
             qPrintable(reworkText));
    QVERIFY2(reworkText.contains(QStringLiteral("rework")), qPrintable(reworkText));
    QVERIFY2(reworkText.contains(QStringLiteral("identity_policy")),
             qPrintable(reworkText));
    QVERIFY2(reworkText.contains(QStringLiteral("reburn")), qPrintable(reworkText));
    QVERIFY2(reworkText.contains(QStringLiteral("flash_policy")),
             qPrintable(reworkText));
    QVERIFY2(reworkText.contains(QStringLiteral("no_flash")), qPrintable(reworkText));
    QVERIFY2(reworkText.contains(QStringLiteral("relabel_required")),
             qPrintable(reworkText));
    QVERIFY2(reworkText.contains(QStringLiteral("请重贴标签（新 DEVICE_SN=HQDZTM0BFABBG9038）")),
             qPrintable(reworkText));
    // G3：任务详情渲染 version_warning（告警色 label）
    QVERIFY2(reworkText.contains(QStringLiteral("固件版本告警")),
             qPrintable(reworkText));
    QVERIFY2(reworkText.contains(QStringLiteral("version_warning")),
             qPrintable(reworkText));
    QVERIFY2(reworkText.contains(QStringLiteral("claim_key")),
             qPrintable(reworkText));
    detail->grab().save(shotDir +
                        QStringLiteral("/task-detail-rework-real-json.png"));
    detail->close();
    for (QWidget *w : QApplication::topLevelWidgets()) {
      if (w->isVisible() && w->windowTitle().contains(QStringLiteral("请重贴标签")))
        w->close();
    }
    QTest::qWait(100);

    // 2) 同批真生产任务详情：不显示返工字段
    QVERIFY(clickDetailForRow(&page, 1));
    QDialog *prodDetail = nullptr;
    QTRY_VERIFY_WITH_TIMEOUT(
        (prodDetail = waitDialog(QStringLiteral("接口循环任务详情"))) != nullptr,
        5000);
    const QString prodId = prodTask.value(QStringLiteral("id")).toString();
    QTRY_VERIFY_WITH_TIMEOUT(prodDetail->windowTitle().contains(prodId), 3000);
    const QString prodText = dialogText(prodDetail);
    QVERIFY2(!prodText.contains(QStringLiteral("order_type=<b>rework</b>")),
             qPrintable(prodText));
    QVERIFY2(!prodText.contains(QStringLiteral("请重贴标签")), qPrintable(prodText));
    prodDetail->grab().save(shotDir +
                            QStringLiteral("/task-detail-production-real-json.png"));
    prodDetail->close();
  }

  // Q-01 修复后的新样本（Round 4A：SM13 reburn + flash，relabel_required=0）：
  // 任务 48cb42547ba8 取自 2026-12-27 19:20 的 18100 平台只读响应；
  // 该任务由平台隔离实例 + mock IDH 驱动（生产 IDH 18021 仍为旧镜像），
  // 仅验证 Qt 详情展示，不代表真 IDH 返回。
  void sm13ReburnPostQ01Walkthrough() {
    const QJsonObject fixedTask = loadFixture(
        QStringLiteral("rework_sm13_reburn_detail_fixed.json"));
    const QJsonObject prodTask = loadFixture(
        QStringLiteral("production_task_detail_real.json"));
    QVERIFY2(!fixedTask.isEmpty(), "缺少 Q-01 修复后 SM13 reburn fixture");
    QCOMPARE(fixedTask.value(QStringLiteral("relabel_required")).toInt(-1), 0);

    DetailMockBackend backend(fixedTask, prodTask);
    ApiClient api(backend.baseUrl());
    InterfacePage page(&api);
    page.resize(1500, 1000);
    page.show();
    page.activate();

    QTableWidget *table = nullptr;
    QTRY_VERIFY_WITH_TIMEOUT(
        (table = loopTable(&page)) != nullptr && table->rowCount() >= 2, 8000);
    QVERIFY(clickDetailForRow(&page, 0));
    QDialog *detail = waitDialog(QStringLiteral("接口循环任务详情"));
    QVERIFY2(detail, "修复后 SM13 返工任务详情弹窗未打开");
    const QString taskId = fixedTask.value(QStringLiteral("id")).toString();
    QTRY_VERIFY_WITH_TIMEOUT(detail->windowTitle().contains(taskId), 5000);
    QTRY_VERIFY_WITH_TIMEOUT(
        dialogText(detail).contains(QStringLiteral("relabel_required")), 5000);
    const QString text = dialogText(detail);
    // Q-01 裁决：SM13 标签=SN0，reburn 不重贴标签
    QVERIFY2(text.contains(QStringLiteral("relabel_required=<b>0</b>")),
             qPrintable(text));
    QVERIFY2(text.contains(QStringLiteral("重贴标签：不需要")), qPrintable(text));
    QVERIFY2(!text.contains(QStringLiteral("请重贴标签")), qPrintable(text));
    QVERIFY2(text.contains(QStringLiteral("flash_policy=<b>flash</b>")),
             qPrintable(text));
    const QString shotDir = qEnvironmentVariable(
        "PT_REWORK_SHOT_DIR", QStringLiteral("/tmp/rework-qt-shots"));
    QDir().mkpath(shotDir);
    detail->grab().save(
        shotDir + QStringLiteral("/task-detail-sm13-reburn-relabel0.png"));
    detail->close();
  }

  // Q-01 修复后的 SE13 reburn + no_flash 真样本（B-03，独占实例 8096）：
  // 任务 19aa0968c1e8 的 GET /api/v1/interface/loop/tasks/{id} 原始响应，
  // relabel_required=1（SE13 标签=DEVICE_SN，reburn 必须重贴）。
  void se13ReburnPostQ01Walkthrough() {
    const QJsonObject fixedTask = loadFixture(
        QStringLiteral("rework_se13_reburn_detail_fixed.json"));
    const QJsonObject prodTask = loadFixture(
        QStringLiteral("production_task_detail_real.json"));
    QVERIFY2(!fixedTask.isEmpty(), "缺少 Q-01 修复后 SE13 reburn fixture");
    QCOMPARE(fixedTask.value(QStringLiteral("relabel_required")).toInt(-1), 1);

    DetailMockBackend backend(fixedTask, prodTask);
    ApiClient api(backend.baseUrl());
    InterfacePage page(&api);
    page.resize(1500, 1000);
    page.show();
    page.activate();

    QTableWidget *table = nullptr;
    QTRY_VERIFY_WITH_TIMEOUT(
        (table = loopTable(&page)) != nullptr && table->rowCount() >= 2, 8000);
    // relabel_required=1 的已完成任务：列表中直接提示“请重贴标签（新 DEVICE_SN=…）”
    bool promptFound = false;
    for (QWidget *w : QApplication::topLevelWidgets()) {
      if (w->isVisible() && w->windowTitle().contains(QStringLiteral("请重贴标签"))) {
        for (QLabel *ml : w->findChildren<QLabel *>()) {
          if (ml->text().contains(
                  QStringLiteral("请重贴标签（新 DEVICE_SN=HQDZTE0BFABBF0201）")))
            promptFound = true;
        }
        w->close();
      }
    }
    QVERIFY2(promptFound, "relabel_required=1 完成任务应弹出重贴标签提示");
    QVERIFY(clickDetailForRow(&page, 0));
    QDialog *detail = waitDialog(QStringLiteral("接口循环任务详情"));
    QVERIFY2(detail, "修复后 SE13 返工任务详情弹窗未打开");
    const QString taskId = fixedTask.value(QStringLiteral("id")).toString();
    QTRY_VERIFY_WITH_TIMEOUT(
        detail->windowTitle().contains(taskId) &&
            dialogText(detail).contains(QStringLiteral("请重贴标签")), 5000);
    const QString text = dialogText(detail);
    QVERIFY2(text.contains(QStringLiteral("order_type=<b>rework</b>")),
             qPrintable(text));
    QVERIFY2(text.contains(QStringLiteral("identity_policy=<b>reburn</b>")),
             qPrintable(text));
    QVERIFY2(text.contains(QStringLiteral("flash_policy=<b>no_flash</b>")),
             qPrintable(text));
    QVERIFY2(text.contains(QStringLiteral("relabel_required=<b>1</b>")),
             qPrintable(text));
    QVERIFY2(text.contains(QStringLiteral("重贴标签：")), qPrintable(text));
    QVERIFY2(text.contains(QStringLiteral("请重贴标签（新 DEVICE_SN=HQDZTE0BFABBF0201）")),
             qPrintable(text));
    const QString shotDir = qEnvironmentVariable(
        "PT_REWORK_SHOT_DIR", QStringLiteral("/tmp/rework-qt-shots"));
    QDir().mkpath(shotDir);
    detail->grab().save(
        shotDir + QStringLiteral("/task-detail-se13-reburn-relabel1.png"));
    detail->close();
  }
};

QTEST_MAIN(TestReworkDetailWalkthrough)
#include "test_rework_detail_walkthrough.moc"
