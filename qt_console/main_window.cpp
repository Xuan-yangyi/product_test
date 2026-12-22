#include "main_window.h"

#include "api_client.h"
#include "drm_video.h"
#include "video/bmcv_video_source.h"

#include <QAbstractItemView>
#include <QApplication>
#include <QBrush>
#include <QColor>
#include <QComboBox>
#include <QDialog>
#include <QDialogButtonBox>
#include <QFont>
#include <QFormLayout>
#include <QHeaderView>
#include <QHBoxLayout>
#include <QInputDialog>
#include <QJsonDocument>
#include <QLabel>
#include <QLineEdit>
#include <QMessageBox>
#include <QPainter>
#include <QPlainTextEdit>
#include <QPointer>
#include <QPushButton>
#include <QScrollBar>
#include <QSignalBlocker>
#include <QSpinBox>
#include <QSplitter>
#include <QTabWidget>
#include <QTableWidget>
#include <QTimer>
#include <QVBoxLayout>

namespace {
QString statusText(const QString &s) {
  if (s == "running") return QStringLiteral("运行中");
  if (s == "pausing") return QStringLiteral("暂停中");
  if (s == "paused") return QStringLiteral("已暂停");
  if (s == "failed") return QStringLiteral("失败");
  if (s == "stopped") return QStringLiteral("已停止");
  if (s == "done") return QStringLiteral("已完成");
  return s;
}

QString resultText(const QString &r) {
  if (r == "pass") return QStringLiteral("PASS");
  if (r == "fail") return QStringLiteral("FAIL");
  if (r == "skip") return QStringLiteral("SKIP");
  return r;
}
}  // namespace

MainWindow::MainWindow(const QString &apiBase, QWidget *parent)
    : QMainWindow(parent),
      m_api(new ApiClient(apiBase, this)),
      m_video(new DrmVideoPlane()),
      m_camera(new BmcvVideoSource()) {
  buildUi();

  m_taskTimer = new QTimer(this);
  m_taskTimer->setInterval(3000);
  connect(m_taskTimer, &QTimer::timeout, this, &MainWindow::refreshTasks);
  m_taskTimer->start();

  m_detailTimer = new QTimer(this);
  m_detailTimer->setInterval(2000);
  connect(m_detailTimer, &QTimer::timeout, this, &MainWindow::refreshDetail);
  m_detailTimer->start();

  m_interactTimer = new QTimer(this);
  m_interactTimer->setInterval(2000);
  connect(m_interactTimer, &QTimer::timeout, this,
          &MainWindow::pollInteractions);
  m_interactTimer->start();

  m_healthTimer = new QTimer(this);
  m_healthTimer->setInterval(10000);
  connect(m_healthTimer, &QTimer::timeout, this, &MainWindow::refreshHealth);
  m_healthTimer->start();

  m_cameraTimer = new QTimer(this);
  m_cameraTimer->setInterval(500);
  connect(m_cameraTimer, &QTimer::timeout, this, &MainWindow::pollCameraState);

  refreshTasks();
  refreshHealth();
}

MainWindow::~MainWindow() {
  if (m_camera) m_camera->stop();
  delete m_camera;
  delete m_video;
}

void MainWindow::buildUi() {
  setWindowTitle(QStringLiteral("Product Test 原生控制台"));
  resize(1600, 900);

  auto *central = new QWidget(this);
  auto *root = new QVBoxLayout(central);
  root->setContentsMargins(12, 10, 12, 10);
  root->setSpacing(8);

  auto *header = new QHBoxLayout();
  auto *title = new QLabel(QStringLiteral("生产测试 · 原生 Qt 控制台"), central);
  QFont titleFont = title->font();
  titleFont.setPointSize(18);
  titleFont.setBold(true);
  title->setFont(titleFont);
  m_status = new QLabel(QStringLiteral("就绪"), central);
  m_status->setStyleSheet(QStringLiteral("color:#909399;"));
  m_health = new QLabel(QStringLiteral("后端 ..."), central);
  m_health->setStyleSheet(QStringLiteral("color:#909399;"));
  header->addWidget(title);
  header->addSpacing(16);
  header->addWidget(m_status);
  header->addSpacing(12);
  header->addWidget(m_health);
  header->addStretch();

  auto *btnRefresh = new QPushButton(QStringLiteral("刷新"), central);
  auto *btnCreate = new QPushButton(QStringLiteral("新建任务"), central);
  btnCreate->setDefault(true);
  auto *btnVideo = new QPushButton(QStringLiteral("视频层测试"), central);
  auto *btnCamera = new QPushButton(QStringLiteral("相机预览"), central);
  btnCamera->setObjectName(QStringLiteral("btnCamera"));
  header->addWidget(btnRefresh);
  header->addWidget(btnCreate);
  header->addWidget(btnVideo);
  header->addWidget(btnCamera);
  root->addLayout(header);

  auto *split = new QSplitter(Qt::Horizontal, central);
  root->addWidget(split, 1);

  // ------------------------------------------------ task list (left)
  auto *left = new QWidget(split);
  auto *leftLayout = new QVBoxLayout(left);
  leftLayout->setContentsMargins(0, 0, 0, 0);
  m_tasks = new QTableWidget(left);
  m_tasks->setColumnCount(7);
  m_tasks->setHorizontalHeaderLabels(
      {QStringLiteral("状态"), QStringLiteral("工位"), QStringLiteral("任务"),
       QStringLiteral("当前 SN"), QStringLiteral("当前步骤"),
       QStringLiteral("轮次"), QStringLiteral("PASS/FAIL")});
  m_tasks->setSelectionBehavior(QAbstractItemView::SelectRows);
  m_tasks->setSelectionMode(QAbstractItemView::SingleSelection);
  m_tasks->setEditTriggers(QAbstractItemView::NoEditTriggers);
  m_tasks->verticalHeader()->setVisible(false);
  m_tasks->horizontalHeader()->setStretchLastSection(true);
  m_tasks->horizontalHeader()->setSectionResizeMode(0, QHeaderView::ResizeToContents);
  m_tasks->horizontalHeader()->setSectionResizeMode(1, QHeaderView::ResizeToContents);
  m_tasks->horizontalHeader()->setSectionResizeMode(2, QHeaderView::Stretch);
  m_tasks->horizontalHeader()->setSectionResizeMode(3, QHeaderView::ResizeToContents);
  m_tasks->horizontalHeader()->setSectionResizeMode(4, QHeaderView::ResizeToContents);
  m_tasks->horizontalHeader()->setSectionResizeMode(5, QHeaderView::ResizeToContents);
  leftLayout->addWidget(m_tasks, 1);

  auto *taskButtons = new QHBoxLayout();
  auto *btnPause = new QPushButton(QStringLiteral("暂停"), left);
  auto *btnResume = new QPushButton(QStringLiteral("恢复"), left);
  auto *btnCancel = new QPushButton(QStringLiteral("取消任务"), left);
  btnPause->setObjectName("btnPause");
  btnResume->setObjectName("btnResume");
  btnCancel->setObjectName("btnCancel");
  taskButtons->addWidget(btnPause);
  taskButtons->addWidget(btnResume);
  taskButtons->addWidget(btnCancel);
  taskButtons->addStretch();
  leftLayout->addLayout(taskButtons);

  // ------------------------------------------------ detail (right)
  auto *right = new QWidget(split);
  auto *rightLayout = new QVBoxLayout(right);
  rightLayout->setContentsMargins(0, 0, 0, 0);
  m_headline = new QLabel(QStringLiteral("未选择任务"), right);
  QFont hf = m_headline->font();
  hf.setPointSize(14);
  hf.setBold(true);
  m_headline->setFont(hf);
  m_detailLine = new QLabel(QStringLiteral("-"), right);
  m_detailLine->setWordWrap(true);
  m_detailLine->setStyleSheet(QStringLiteral("color:#606266;"));
  rightLayout->addWidget(m_headline);
  rightLayout->addWidget(m_detailLine);

  auto *tabs = new QTabWidget(right);
  m_cases = new QTableWidget(tabs);
  m_cases->setColumnCount(5);
  m_cases->setHorizontalHeaderLabels(
      {QStringLiteral("#"), QStringLiteral("用例"), QStringLiteral("内部名"),
       QStringLiteral("结果"), QStringLiteral("详情")});
  m_cases->setSelectionBehavior(QAbstractItemView::SelectRows);
  m_cases->setEditTriggers(QAbstractItemView::NoEditTriggers);
  m_cases->verticalHeader()->setVisible(false);
  m_cases->horizontalHeader()->setStretchLastSection(true);
  m_cases->horizontalHeader()->setSectionResizeMode(0, QHeaderView::ResizeToContents);
  m_cases->horizontalHeader()->setSectionResizeMode(1, QHeaderView::ResizeToContents);
  m_cases->horizontalHeader()->setSectionResizeMode(2, QHeaderView::ResizeToContents);
  m_cases->horizontalHeader()->setSectionResizeMode(3, QHeaderView::ResizeToContents);
  tabs->addTab(m_cases, QStringLiteral("测试用例"));

  m_runs = new QTableWidget(tabs);
  m_runs->setColumnCount(6);
  m_runs->setHorizontalHeaderLabels(
      {QStringLiteral("轮次"), QStringLiteral("SN"), QStringLiteral("MAC"),
       QStringLiteral("结果"), QStringLiteral("时间"), QStringLiteral("错误")});
  m_runs->setSelectionBehavior(QAbstractItemView::SelectRows);
  m_runs->setEditTriggers(QAbstractItemView::NoEditTriggers);
  m_runs->verticalHeader()->setVisible(false);
  m_runs->horizontalHeader()->setStretchLastSection(true);
  tabs->addTab(m_runs, QStringLiteral("已完成设备"));

  m_log = new QPlainTextEdit(tabs);
  m_log->setReadOnly(true);
  m_log->setMaximumBlockCount(5000);
  tabs->addTab(m_log, QStringLiteral("日志"));
  rightLayout->addWidget(tabs, 1);

  m_videoHost = new QLabel(QStringLiteral("DRM/BMCV 视频层\n（点击“视频层测试”）"), right);
  m_videoHost->setAlignment(Qt::AlignCenter);
  m_videoHost->setMinimumSize(320, 180);
  m_videoHost->setStyleSheet(
      QStringLiteral("background:#101010;color:#888;border:1px solid #303030;"));
  rightLayout->addWidget(m_videoHost);

  split->addWidget(left);
  split->addWidget(right);
  split->setStretchFactor(0, 0);
  split->setStretchFactor(1, 1);
  split->setSizes({620, 980});

  setCentralWidget(central);

  connect(btnRefresh, &QPushButton::clicked, this, &MainWindow::refreshTasks);
  connect(btnCreate, &QPushButton::clicked, this, &MainWindow::openCreateTask);
  connect(btnVideo, &QPushButton::clicked, this, &MainWindow::testVideoOverlay);
  connect(btnCamera, &QPushButton::clicked, this, &MainWindow::toggleCameraPreview);
  connect(btnPause, &QPushButton::clicked, this, &MainWindow::pauseSelected);
  connect(btnResume, &QPushButton::clicked, this, &MainWindow::resumeSelected);
  connect(btnCancel, &QPushButton::clicked, this, &MainWindow::cancelSelected);
  connect(m_tasks, &QTableWidget::itemSelectionChanged, this,
          &MainWindow::onTaskSelectionChanged);
  updateButtons();
}

void MainWindow::setStatusMessage(const QString &text, bool error) {
  m_status->setText(text);
  m_status->setStyleSheet(error ? QStringLiteral("color:#f56c6c;")
                                : QStringLiteral("color:#909399;"));
}

void MainWindow::refreshHealth() {
  // ApiClient resolves "../health" against the ".../api/v1/" base to /api/health.
  m_api->get(QStringLiteral("../health"),
             [this](const QJsonDocument &doc, bool ok, const QString &) {
               if (!ok) {
                 m_health->setText(QStringLiteral("后端离线"));
                 m_health->setStyleSheet(QStringLiteral("color:#f56c6c;"));
                 return;
               }
               const QJsonObject health = doc.object();
               const QString status =
                   health.value(QStringLiteral("status")).toString();
               const QString version =
                   health.value(QStringLiteral("version")).toString();
               QString text = QStringLiteral("后端");
               if (!version.isEmpty())
                 text += QStringLiteral(" v%1").arg(version);
               if (!status.isEmpty())
                 text += QStringLiteral(" · %1").arg(status);
               m_health->setText(text);
               m_health->setStyleSheet(status == QStringLiteral("ok")
                                           ? QStringLiteral("color:#67c23a;")
                                           : QStringLiteral("color:#e6a23c;"));
             });
}

void MainWindow::refreshTasks() {
  m_api->get(QStringLiteral("production/loop/tasks"),
             [this](const QJsonDocument &doc, bool ok, const QString &error) {
               if (!ok) {
                 setStatusMessage(QStringLiteral("任务列表失败: %1").arg(error), true);
                 return;
               }
               applyTasks(doc.object().value(QStringLiteral("items")).toArray());
             });
}

void MainWindow::applyTasks(const QJsonArray &items) {
  m_taskItems = items;
  const QSignalBlocker blocker(m_tasks);
  const QString keep = m_selectedTaskId;
  m_tasks->setRowCount(items.size());
  int selectRow = -1;
  for (int row = 0; row < items.size(); ++row) {
    const QJsonObject t = items.at(row).toObject();
    const QString id = t.value(QStringLiteral("id")).toString();
    if (id == keep) selectRow = row;
    const QString result =
        QStringLiteral("%1/%2")
            .arg(t.value(QStringLiteral("test_passed")).toInt())
            .arg(t.value(QStringLiteral("test_failed")).toInt());
    const QStringList fields = {
        statusText(t.value(QStringLiteral("status")).toString()),
        t.value(QStringLiteral("name")).toString(),
        t.value(QStringLiteral("station_ip")).toString(),
        t.value(QStringLiteral("current_sn")).toString(),
        t.value(QStringLiteral("test_step")).toString().isEmpty()
            ? t.value(QStringLiteral("current_step")).toString()
            : t.value(QStringLiteral("test_step")).toString(),
        QString::number(t.value(QStringLiteral("current_cycle")).toInt()),
        result,
    };
    for (int col = 0; col < fields.size(); ++col) {
      auto *item = new QTableWidgetItem(fields.at(col));
      if (col == 0) item->setData(Qt::UserRole, id);
      m_tasks->setItem(row, col, item);
    }
  }
  if (selectRow < 0 && !items.isEmpty()) selectRow = 0;
  if (selectRow >= 0) {
    m_tasks->selectRow(selectRow);
    m_selectedTaskId =
        m_tasks->item(selectRow, 0)->data(Qt::UserRole).toString();
  } else {
    m_selectedTaskId.clear();
  }
  updateButtons();
  refreshDetail();
}

void MainWindow::onTaskSelectionChanged() {
  const QString id = selectedTaskId();
  if (id == m_selectedTaskId) return;
  m_selectedTaskId = id;
  m_currentTestId.clear();
  m_staleTestId.clear();
  m_currentTask = QJsonObject();
  m_cases->setRowCount(0);
  m_runs->setRowCount(0);
  m_log->clear();
  updateButtons();
  refreshDetail();
}

QString MainWindow::taskIdAt(int row) const {
  if (row < 0 || row >= m_tasks->rowCount()) return QString();
  auto *item = m_tasks->item(row, 0);
  return item ? item->data(Qt::UserRole).toString() : QString();
}

QString MainWindow::selectedTaskId() const {
  const int row = m_tasks->currentRow();
  const QString id = taskIdAt(row);
  return id.isEmpty() ? m_selectedTaskId : id;
}

void MainWindow::refreshDetail() {
  if (m_selectedTaskId.isEmpty()) return;
  const QString id = m_selectedTaskId;
  m_api->get(QStringLiteral("production/loop/tasks/") + id,
             [this, id](const QJsonDocument &doc, bool ok, const QString &error) {
               if (id != m_selectedTaskId) return;
               if (!ok) {
                 setStatusMessage(QStringLiteral("任务详情失败: %1").arg(error), true);
                 return;
               }
               applyTask(doc.object());
             });

  m_api->get(QStringLiteral("production/loop/tasks/") + id +
                 QStringLiteral("/runs?page=1&page_size=500"),
             [this, id](const QJsonDocument &doc, bool ok, const QString &) {
               if (id != m_selectedTaskId || !ok) return;
               applyRuns(doc.object().value(QStringLiteral("items")).toArray());
             });
}

void MainWindow::applyTask(const QJsonObject &task) {
  m_currentTask = task;
  const QString id = task.value(QStringLiteral("id")).toString();
  if (!id.isEmpty() && id != m_selectedTaskId) return;

  const QString name = task.value(QStringLiteral("name")).toString();
  const QString status = statusText(task.value(QStringLiteral("status")).toString());
  m_headline->setText(QStringLiteral("%1  [%2]").arg(name, status));

  const QString testId = task.value(QStringLiteral("current_test_id")).toString();
  if (testId != m_currentTestId) {
    // A new test run started (or the previous one ended): drop stale case rows.
    m_currentTestId = testId;
    m_cases->setRowCount(0);
  }
  const QString detail =
      QStringLiteral("工位: %1    轮次: %2    SN: %3    MAC: %4\n"
                     "当前步骤: %5    用例: %6    测试进度: %7\n"
                     "消息: %8\n错误: %9")
          .arg(task.value(QStringLiteral("station_ip")).toString())
          .arg(task.value(QStringLiteral("current_cycle")).toInt())
          .arg(task.value(QStringLiteral("current_sn")).toString())
          .arg(task.value(QStringLiteral("current_mac")).toString())
          .arg(task.value(QStringLiteral("current_step")).toString())
          .arg(QStringLiteral("%1/%2")
                   .arg(task.value(QStringLiteral("test_passed")).toInt())
                   .arg(task.value(QStringLiteral("test_failed")).toInt()))
          .arg(task.value(QStringLiteral("test_step")).toString())
          .arg(task.value(QStringLiteral("message")).toString())
          .arg(task.value(QStringLiteral("last_error")).toString());
  m_detailLine->setText(detail);

  QStringList logLines;
  const QJsonArray logs = task.value(QStringLiteral("logs")).toArray();
  for (const QJsonValue &v : logs) logLines << v.toString();
  m_log->setPlainText(logLines.join(QLatin1Char('\n')));
  m_log->verticalScrollBar()->setValue(m_log->verticalScrollBar()->maximum());
  updateButtons();

  if (!testId.isEmpty() && testId != m_staleTestId) {
    m_api->getWithStatus(
        QStringLiteral("tests/") + testId,
        [this, testId](const QJsonDocument &doc, bool ok,
                       const QString &error, int httpStatus) {
          if (testId != m_currentTestId) return;
          if (httpStatus == 404) {
            // Old loop tasks keep a current_test_id whose in-memory test is
            // gone after a backend restart. Drop the detail quietly instead of
            // showing a permanent "测试详情失败" error.
            m_staleTestId = testId;
            m_currentTestId.clear();
            m_cases->setRowCount(0);
            if (m_status->text().startsWith(QStringLiteral("测试详情失败")))
              setStatusMessage(QStringLiteral("就绪"));
            return;
          }
          if (!ok) {
            setStatusMessage(QStringLiteral("测试详情失败: %1").arg(error), true);
            return;
          }
          applyTest(doc.object());
        });
  }
}

void MainWindow::applyTest(const QJsonObject &test) {
  const QJsonArray steps = test.value(QStringLiteral("steps")).toArray();
  m_cases->setRowCount(steps.size());
  for (int i = 0; i < steps.size(); ++i) {
    const QJsonObject step = steps.at(i).toObject();
    const QStringList cols = {
        QString::number(step.value(QStringLiteral("step_index")).toInt()),
        step.value(QStringLiteral("step_label")).toString().isEmpty()
            ? step.value(QStringLiteral("step_name")).toString()
            : step.value(QStringLiteral("step_label")).toString(),
        step.value(QStringLiteral("step_name")).toString(),
        resultText(step.value(QStringLiteral("result")).toString()),
        step.value(QStringLiteral("message")).toString(),
    };
    for (int c = 0; c < cols.size(); ++c) {
      auto *item = new QTableWidgetItem(cols.at(c));
      if (c == 3) {
        const QString r = step.value(QStringLiteral("result")).toString();
        item->setForeground(r == "pass" ? QColor("#67c23a")
                             : r == "fail" ? QColor("#f56c6c")
                                           : QColor("#909399"));
      }
      m_cases->setItem(i, c, item);
    }
  }
}

void MainWindow::applyRuns(const QJsonArray &items) {
  m_runs->setRowCount(items.size());
  for (int i = 0; i < items.size(); ++i) {
    const QJsonObject run = items.at(i).toObject();
    const QStringList cols = {
        QString::number(run.value(QStringLiteral("cycle")).toInt()),
        run.value(QStringLiteral("sn0")).toString(),
        run.value(QStringLiteral("mac0")).toString(),
        run.value(QStringLiteral("result")).toString(),
        run.value(QStringLiteral("finished_at")).toString(),
        run.value(QStringLiteral("error")).toString(),
    };
    for (int c = 0; c < cols.size(); ++c)
      m_runs->setItem(i, c, new QTableWidgetItem(cols.at(c)));
  }
}

void MainWindow::updateButtons() {
  const QString status = m_currentTask.value(QStringLiteral("status")).toString();
  auto *pause = findChild<QPushButton *>(QStringLiteral("btnPause"));
  auto *resume = findChild<QPushButton *>(QStringLiteral("btnResume"));
  auto *cancel = findChild<QPushButton *>(QStringLiteral("btnCancel"));
  if (!pause || !resume || !cancel) return;
  const bool has = !m_selectedTaskId.isEmpty();
  pause->setEnabled(has && (status == "running" || status == "pausing"));
  resume->setEnabled(has && (status == "paused" || status == "pausing"));
  cancel->setEnabled(has && status != "stopped" && status != "failed");
}

void MainWindow::openCreateTask() {
  QDialog dlg(this);
  dlg.setWindowTitle(QStringLiteral("新建工位循环任务"));
  auto *form = new QFormLayout(&dlg);

  auto *name = new QLineEdit(QStringLiteral("SM13-工位-01"), &dlg);
  auto *ip = new QLineEdit(QStringLiteral("192.168.150.4"), &dlg);

  const QString defaultFirmware = QStringLiteral("tftp");
  const QString defaultProfile = QStringLiteral("SM13 S64-N3-83-10");
  auto *firmware = new QComboBox(&dlg);
  firmware->setEditable(true);
  firmware->addItem(defaultFirmware);
  auto *profile = new QComboBox(&dlg);
  profile->setEditable(true);
  profile->addItem(defaultProfile);

  // Populate from the same REST API as the web UI. The requests run while the
  // modal dialog's event loop is active; QPointer guards against the dialog
  // being closed before a reply arrives.
  QPointer<QComboBox> firmwareBox(firmware);
  m_api->get(QStringLiteral("production/firmware"),
             [firmwareBox, defaultFirmware](const QJsonDocument &doc, bool ok,
                                            const QString &) {
               if (!ok || !firmwareBox) return;
               const QJsonArray items =
                   doc.object().value(QStringLiteral("items")).toArray();
               QStringList names;
               QString defaultName;
               for (const QJsonValue &v : items) {
                 const QJsonObject item = v.toObject();
                 const QString n =
                     item.value(QStringLiteral("name")).toString().trimmed();
                 if (n.isEmpty()) continue;
                 names << n;
                 if (item.value(QStringLiteral("default")).toBool())
                   defaultName = n;
               }
               if (names.isEmpty()) return;
               // Keep a value the operator already typed manually.
               const QString current = firmwareBox->currentText().trimmed();
               if (!current.isEmpty() && current != defaultFirmware) return;
               QSignalBlocker blocker(firmwareBox.data());
               firmwareBox->clear();
               firmwareBox->addItems(names);
               int idx = names.indexOf(defaultName);
               if (idx < 0) idx = names.indexOf(defaultFirmware);
               if (idx < 0) idx = 0;
               firmwareBox->setCurrentIndex(idx);
             });

  QPointer<QComboBox> profileBox(profile);
  m_api->get(QStringLiteral("config/profiles"),
             [profileBox, defaultProfile](const QJsonDocument &doc, bool ok,
                                          const QString &) {
               if (!ok || !profileBox) return;
               const QJsonArray items =
                   doc.object().value(QStringLiteral("profiles")).toArray();
               QStringList names;
               for (const QJsonValue &v : items) {
                 const QString n =
                     v.toObject().value(QStringLiteral("name")).toString().trimmed();
                 if (!n.isEmpty()) names << n;
               }
               if (names.isEmpty()) return;
               const QString current = profileBox->currentText().trimmed();
               if (!current.isEmpty() && current != defaultProfile) return;
               QSignalBlocker blocker(profileBox.data());
               profileBox->clear();
               profileBox->addItems(names);
               int idx = names.indexOf(defaultProfile);
               if (idx < 0) idx = 0;
               profileBox->setCurrentIndex(idx);
             });

  auto *dts = new QLineEdit(QStringLiteral("cv84x6_sm13v1_32G"), &dlg);
  auto *restore = new QLineEdit(QStringLiteral("cv84x6_sm13v1_32G"), &dlg);
  auto *productType = new QLineEdit(QStringLiteral("0x16"), &dlg);
  auto *moduleType = new QLineEdit(QStringLiteral("S64-N3-83-10"), &dlg);
  auto *maxCycles = new QSpinBox(&dlg);
  maxCycles->setRange(0, 100000);
  maxCycles->setValue(0);
  auto *maxFailures = new QSpinBox(&dlg);
  maxFailures->setRange(1, 100);
  maxFailures->setValue(3);

  form->addRow(QStringLiteral("工位名称"), name);
  form->addRow(QStringLiteral("工位 IP"), ip);
  form->addRow(QStringLiteral("固件"), firmware);
  form->addRow(QStringLiteral("Profile"), profile);
  form->addRow(QStringLiteral("DTS_TYPE"), dts);
  form->addRow(QStringLiteral("恢复 DTS"), restore);
  form->addRow(QStringLiteral("Product Type"), productType);
  form->addRow(QStringLiteral("Module Type"), moduleType);
  form->addRow(QStringLiteral("最大轮次"), maxCycles);
  form->addRow(QStringLiteral("连续失败停机"), maxFailures);

  auto *buttons = new QDialogButtonBox(QDialogButtonBox::Ok | QDialogButtonBox::Cancel, &dlg);
  form->addRow(buttons);
  connect(buttons, &QDialogButtonBox::accepted, &dlg, &QDialog::accept);
  connect(buttons, &QDialogButtonBox::rejected, &dlg, &QDialog::reject);
  if (dlg.exec() != QDialog::Accepted) return;

  const QString taskName = name->text().trimmed();
  const QString deviceIp = ip->text().trimmed();
  const QString firmwareText = firmware->currentText().trimmed();
  const QString profileText = profile->currentText().trimmed();

  QStringList missing;
  if (taskName.isEmpty()) missing << QStringLiteral("工位名称");
  if (deviceIp.isEmpty()) missing << QStringLiteral("工位 IP");
  if (firmwareText.isEmpty()) missing << QStringLiteral("固件");
  if (profileText.isEmpty()) missing << QStringLiteral("Profile");
  if (!missing.isEmpty()) {
    QMessageBox::warning(
        this, QStringLiteral("参数不完整"),
        QStringLiteral("请填写以下必填项：\n%1").arg(missing.join(QStringLiteral("、"))));
    return;
  }

  QJsonObject body;
  body[QStringLiteral("line")] = QStringLiteral("SM13");
  body[QStringLiteral("name")] = taskName;
  body[QStringLiteral("device_ip")] = deviceIp;
  body[QStringLiteral("station_ip")] = deviceIp;
  body[QStringLiteral("firmware")] = firmwareText;
  body[QStringLiteral("profile")] = profileText;
  body[QStringLiteral("dts_type")] = dts->text().trimmed();
  body[QStringLiteral("restore_dts")] = restore->text().trimmed();
  body[QStringLiteral("product_type")] = productType->text().trimmed();
  body[QStringLiteral("module_type")] = moduleType->text().trimmed();
  body[QStringLiteral("product")] = QStringLiteral("SM13");
  body[QStringLiteral("chip")] = QStringLiteral("CV84X6");
  body[QStringLiteral("hw_version")] = QStringLiteral("V1");
  body[QStringLiteral("test_type")] = QStringLiteral("sm13_interface_test");
  body[QStringLiteral("max_cycles")] = maxCycles->value();
  body[QStringLiteral("max_consecutive_failures")] = maxFailures->value();
  body[QStringLiteral("wait_down_timeout")] = 600;

  m_api->post(QStringLiteral("production/loop/tasks"), body,
              [this](const QJsonDocument &, bool ok, const QString &error) {
                if (!ok) {
                  QMessageBox::warning(this, QStringLiteral("创建失败"), error);
                  return;
                }
                setStatusMessage(QStringLiteral("任务已创建"));
                refreshTasks();
              });
}

void MainWindow::pauseSelected() {
  if (m_selectedTaskId.isEmpty()) return;
  m_api->post(QStringLiteral("production/loop/tasks/") + m_selectedTaskId +
                  QStringLiteral("/pause"),
              QJsonObject(), [this](const QJsonDocument &, bool ok, const QString &e) {
                setStatusMessage(ok ? QStringLiteral("已请求暂停")
                                    : QStringLiteral("暂停失败: %1").arg(e), !ok);
                refreshTasks();
              });
}

void MainWindow::resumeSelected() {
  if (m_selectedTaskId.isEmpty()) return;
  m_api->post(QStringLiteral("production/loop/tasks/") + m_selectedTaskId +
                  QStringLiteral("/resume"),
              QJsonObject(), [this](const QJsonDocument &, bool ok, const QString &e) {
                setStatusMessage(ok ? QStringLiteral("已请求恢复")
                                    : QStringLiteral("恢复失败: %1").arg(e), !ok);
                refreshTasks();
              });
}

void MainWindow::cancelSelected() {
  if (m_selectedTaskId.isEmpty()) return;
  if (QMessageBox::question(this, QStringLiteral("取消任务"),
                            QStringLiteral("确定取消当前任务？")) !=
      QMessageBox::Yes)
    return;
  m_api->post(QStringLiteral("production/loop/tasks/") + m_selectedTaskId +
                  QStringLiteral("/cancel"),
              QJsonObject(), [this](const QJsonDocument &, bool ok, const QString &e) {
                setStatusMessage(ok ? QStringLiteral("任务已取消")
                                    : QStringLiteral("取消失败: %1").arg(e), !ok);
                refreshTasks();
              });
}

QJsonObject MainWindow::findTaskByTestId(const QString &testId) const {
  if (testId.isEmpty()) return {};
  for (const QJsonValue &v : m_taskItems) {
    const QJsonObject t = v.toObject();
    if (t.value(QStringLiteral("current_test_id")).toString() == testId) return t;
  }
  return {};
}

void MainWindow::pollInteractions() {
  if (m_interactionBusy) return;
  m_api->get(QStringLiteral("tests/interactions/pending"),
             [this](const QJsonDocument &doc, bool ok, const QString &) {
               if (!ok) return;
               const QJsonArray items =
                   doc.object().value(QStringLiteral("interactions")).toArray();
               if (items.isEmpty()) return;
               const QJsonObject it = items.first().toObject();
               const QString testId = it.value(QStringLiteral("test_id")).toString();
               const QJsonObject task = findTaskByTestId(testId);
               const QString prefix =
                   task.isEmpty()
                       ? QString()
                       : QStringLiteral("工位 %1：")
                             .arg(task.value(QStringLiteral("name")).toString());
               const QString message =
                   prefix + it.value(QStringLiteral("message")).toString();
               const bool isInput =
                   it.value(QStringLiteral("dialog_type")).toString() ==
                   QStringLiteral("input");

               QString action;
               QString value;
               m_interactionBusy = true;
               if (isInput) {
                 bool accepted = false;
                 value = QInputDialog::getText(this, QStringLiteral("人工输入"),
                                               message, QLineEdit::Normal,
                                               QString(), &accepted);
                 action = accepted ? QStringLiteral("input")
                                   : QStringLiteral("cancel");
               } else {
                 QMessageBox box(this);
                 box.setWindowTitle(QStringLiteral("人工确认"));
                 box.setText(message);
                 auto *okBtn = box.addButton(QStringLiteral("确认（正常）"),
                                             QMessageBox::AcceptRole);
                 auto *cancelBtn = box.addButton(QStringLiteral("取消（异常）"),
                                                 QMessageBox::RejectRole);
                 auto *skipBtn = box.addButton(QStringLiteral("跳过"),
                                               QMessageBox::DestructiveRole);
                 box.exec();
                 if (box.clickedButton() == okBtn)
                   action = QStringLiteral("confirm");
                 else if (box.clickedButton() == skipBtn)
                   action = QStringLiteral("skip");
                 else
                   action = QStringLiteral("cancel");
                 (void)cancelBtn;
               }

               QJsonObject body;
               body[QStringLiteral("action")] = action;
               if (isInput) body[QStringLiteral("value")] = value;
               m_api->post(QStringLiteral("tests/") + testId +
                               QStringLiteral("/interact"),
                           body,
                           [this](const QJsonDocument &, bool ok, const QString &e) {
                             m_interactionBusy = false;
                             if (!ok)
                               setStatusMessage(
                                   QStringLiteral("人工确认失败: %1").arg(e), true);
                           });
             });
}

void MainWindow::testVideoOverlay() {
  if (m_camera && m_camera->isRunning()) m_camera->stop();
  if (auto *btn = findChild<QPushButton *>(QStringLiteral("btnCamera")))
    btn->setText(QStringLiteral("相机预览"));
  QString error;
  const QPoint pos = m_videoHost->mapToGlobal(QPoint(0, 0));
  const QSize size = m_videoHost->size();
  if (!m_video->ready() &&
      !m_video->init(pos.x(), pos.y(), size.width(), size.height(), &error)) {
    QMessageBox::warning(this, QStringLiteral("DRM 视频层"),
                         QStringLiteral("初始化失败：%1").arg(error));
    return;
  }

  QImage image(size, QImage::Format_ARGB32);
  image.fill(QColor("#101010"));
  QPainter p(&image);
  p.setPen(Qt::white);
  QFont f = p.font();
  f.setPointSize(20);
  p.setFont(f);
  p.drawText(image.rect(), Qt::AlignCenter,
             QStringLiteral("DRM overlay test\n%1x%2").arg(size.width()).arg(size.height()));
  p.end();

  if (!m_video->showImage(image, &error)) {
    QMessageBox::warning(this, QStringLiteral("DRM 视频层"),
                         QStringLiteral("显示失败：%1").arg(error));
    return;
  }
  setStatusMessage(QStringLiteral("DRM overlay 已显示测试图"));
}

void MainWindow::toggleCameraPreview() {
  auto *btn = findChild<QPushButton *>(QStringLiteral("btnCamera"));
  if (m_camera && m_camera->isRunning()) {
    m_camera->stop();
    if (m_cameraTimer) m_cameraTimer->stop();
    if (btn) btn->setText(QStringLiteral("相机预览"));
    setStatusMessage(QStringLiteral("相机预览已停止"));
    return;
  }
  if (!BmcvVideoSource::available()) {
    QMessageBox::warning(
        this, QStringLiteral("相机预览"),
        QStringLiteral("当前二进制未启用 BMCV。\n请用 -DPT_WITH_BMCV=ON "
                       "和 libsophon/ffmpeg 头文件、库重新构建。"));
    return;
  }

  bool accepted = false;
  const QString defaultUrl =
      qEnvironmentVariable("PT_CAMERA_RTSP",
                           QStringLiteral("rtsp://192.168.150.10:554/stream1"));
  const QString url = QInputDialog::getText(
      this, QStringLiteral("相机预览"), QStringLiteral("RTSP 地址"),
      QLineEdit::Normal, defaultUrl, &accepted);
  if (!accepted || url.trimmed().isEmpty()) return;

  // A camera preview uses the DRM overlay plane; hide the test pattern first.
  m_video->hide();
  const QPoint pos = m_videoHost->mapToGlobal(QPoint(0, 0));
  const QSize size = m_videoHost->size();
  // DRM/YUV420 requires even dimensions; swscale also aligns BGRA rows to
  // 32 bytes, so keep the width a multiple of 8 to avoid a pitch mismatch.
  int videoW = size.width() & ~7;
  int videoH = size.height() & ~1;
  if (videoW < 8 || videoH < 2) {
    videoW = 1280;
    videoH = 720;
  }
  QString error;
  if (!m_camera->start(url.trimmed(), pos.x(), pos.y(), videoW, videoH,
                       &error)) {
    qWarning() << "MainWindow: camera start failed:" << error;
    setStatusMessage(QStringLiteral("相机预览启动失败"), true);
    QMessageBox::warning(this, QStringLiteral("相机预览"),
                         QStringLiteral("启动失败：%1").arg(error));
    return;
  }
  if (btn) btn->setText(QStringLiteral("停止相机"));
  if (m_cameraTimer) m_cameraTimer->start();
  setStatusMessage(QStringLiteral("相机预览中"));
}

void MainWindow::pollCameraState() {
  if (!m_camera) return;
  if (m_camera->isRunning()) return;
  if (m_cameraTimer) m_cameraTimer->stop();
  if (auto *btn = findChild<QPushButton *>(QStringLiteral("btnCamera")))
    btn->setText(QStringLiteral("相机预览"));
  const QString err = m_camera->lastError();
  qWarning() << "MainWindow: camera preview stopped:" << err;
  setStatusMessage(QStringLiteral("相机预览失败"), true);
  QMessageBox::warning(
      this, QStringLiteral("相机预览"),
      err.isEmpty() ? QStringLiteral("视频线程已退出") : err);
}
