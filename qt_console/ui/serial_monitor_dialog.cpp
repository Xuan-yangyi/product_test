#include "ui/serial_monitor_dialog.h"

#include "api_client.h"

#include <QCheckBox>
#include <QCloseEvent>
#include <QComboBox>
#include <QDateTime>
#include <QFileDialog>
#include <QHBoxLayout>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLabel>
#include <QMessageBox>
#include <QPlainTextEdit>
#include <QProgressBar>
#include <QPushButton>
#include <QTimer>
#include <QVBoxLayout>
#include <QScrollBar>
#include <QTextCursor>
#include <QJsonValue>
#include <QFile>
#include <QAbstractSlider>

SerialMonitorDialog::SerialMonitorDialog(ApiClient *api, QWidget *parent)
    : QDialog(parent), m_api(api) {
  setWindowTitle(QStringLiteral("串口监视"));
  resize(900, 600);

  auto *root = new QVBoxLayout(this);
  auto *top = new QHBoxLayout();
  top->setSpacing(8);

  m_port = new QComboBox(this);
  m_port->setMinimumWidth(360);
  m_baud = new QComboBox(this);
  for (int b : {115200, 1500000, 921600, 57600, 9600})
    m_baud->addItem(QString::number(b), b);
  m_toggle = new QPushButton(QStringLiteral("开始"), this);
  m_toggle->setObjectName(QStringLiteral("primary"));
  m_clear = new QPushButton(QStringLiteral("清屏"), this);
  m_save = new QPushButton(QStringLiteral("保存 log"), this);
  m_watchBoot = new QCheckBox(QStringLiteral("监视启动"), this);
  m_watchBoot->setToolTip(
      QStringLiteral("勾选后：先点开始，再给 DUT 断电重上电；"
                     "平台按 U-Boot/内核/登录关键字推启动进度，20 秒无输出判失败"));

  top->addWidget(new QLabel(QStringLiteral("端口"), this));
  top->addWidget(m_port, 1);
  top->addWidget(new QLabel(QStringLiteral("波特率"), this));
  top->addWidget(m_baud);
  top->addWidget(m_watchBoot);
  top->addWidget(m_toggle);
  top->addWidget(m_clear);
  top->addWidget(m_save);
  root->addLayout(top);

  m_status = new QLabel(QStringLiteral("选择端口后点“开始”"), this);
  m_status->setObjectName(QStringLiteral("muted"));
  m_status->setWordWrap(true);
  root->addWidget(m_status);

  auto *progressRow = new QVBoxLayout();
  progressRow->setSpacing(4);
  m_bootBar = new QProgressBar(this);
  m_bootBar->setRange(0, 100);
  m_bootBar->setValue(0);
  m_bootBar->setTextVisible(true);
  m_bootBar->setFormat(QStringLiteral("启动 %p%"));
  m_bootLabel = new QLabel(QStringLiteral("等待上电"), this);
  m_bootLabel->setObjectName(QStringLiteral("muted"));
  m_bootLabel->setWordWrap(true);
  auto *bootRow = new QHBoxLayout();
  bootRow->addWidget(m_bootBar, 1);
  bootRow->addWidget(m_bootLabel, 2);
  progressRow->addLayout(bootRow);

  m_caseBar = new QProgressBar(this);
  m_caseBar->setRange(0, 100);
  m_caseBar->setValue(0);
  m_caseBar->setTextVisible(true);
  m_caseBar->setFormat(QStringLiteral("用例 0/0"));
  m_caseLabel = new QLabel(QString(), this);
  m_caseLabel->setObjectName(QStringLiteral("muted"));
  auto *caseRow = new QHBoxLayout();
  caseRow->addWidget(m_caseBar, 1);
  caseRow->addWidget(m_caseLabel, 2);
  progressRow->addLayout(caseRow);
  root->addLayout(progressRow);

  m_log = new QPlainTextEdit(this);
  m_log->setReadOnly(true);
  m_log->setUndoRedoEnabled(false);
  m_log->document()->setMaximumBlockCount(5000);
  m_log->setStyleSheet(
      QStringLiteral("QPlainTextEdit{background:#0f172a;color:#dbe7f5;"
                     "font-family:'DejaVu Sans Mono',monospace;}"));
  root->addWidget(m_log, 1);

  auto *bottom = new QHBoxLayout();
  m_follow = new QCheckBox(QStringLiteral("跟随最新"), this);
  m_follow->setChecked(true);
  bottom->addWidget(m_follow);
  bottom->addStretch(1);
  bottom->addWidget(new QLabel(
      QStringLiteral("提示：向上翻看会自动关闭跟随；Ctrl+Shift+C 复制选中"), this));
  root->addLayout(bottom);

  m_timer = new QTimer(this);
  m_timer->setInterval(200);
  connect(m_timer, &QTimer::timeout, this, &SerialMonitorDialog::pollTail);
  connect(m_toggle, &QPushButton::clicked, this, [this]() {
    if (m_running) stopMonitor(); else startMonitor();
  });
  connect(m_clear, &QPushButton::clicked, m_log, &QPlainTextEdit::clear);
  connect(m_save, &QPushButton::clicked, this, &SerialMonitorDialog::saveLog);
  // 用户向上翻看时不要把他拽回底部。
  connect(m_log->verticalScrollBar(), &QAbstractSlider::valueChanged, this,
          [this](int v) {
            auto *bar = m_log->verticalScrollBar();
            if (v < bar->maximum()) m_follow->setChecked(false);
          });

  loadPorts();
}

SerialMonitorDialog::~SerialMonitorDialog() { stopMonitor(); }

void SerialMonitorDialog::loadPorts() {
  if (!m_api) return;
  m_api->get(QStringLiteral("serial/ports"),
             [this](const QJsonDocument &doc, bool ok, const QString &err) {
               m_port->clear();
               if (!ok) {
                 m_status->setText(QStringLiteral("读取串口列表失败：%1").arg(err));
                 return;
               }
               const QJsonArray ports =
                   doc.object().value(QStringLiteral("ports")).toArray();
               for (const QJsonValue &v : ports) {
                 const QJsonObject p = v.toObject();
                 const QString tty = p.value(QStringLiteral("tty")).toString();
                 const QString desc =
                     p.value(QStringLiteral("description")).toString();
                 const QString byId = p.value(QStringLiteral("by_id")).toString();
                 const bool busy = p.value(QStringLiteral("busy")).toBool();
                 const QString external =
                     p.value(QStringLiteral("external")).toString();
                 QString label = QStringLiteral("%1  %2").arg(tty, desc);
                 if (busy)
                   label += QStringLiteral("  （占用中：%1）")
                                .arg(p.value(QStringLiteral("holder"))
                                         .toString());
                 // 被 minicom 等外部程序读走时，平台这边会读到空——直接写在下拉里
                 if (!external.isEmpty())
                   label += QStringLiteral("  （被 %1 占用）").arg(external);
                 m_port->addItem(label, byId.isEmpty() ? p.value(QStringLiteral("device")).toString() : byId);
                 if (busy)
                   m_port->setItemData(m_port->count() - 1, false, Qt::UserRole - 1);
               }
               if (ports.isEmpty()) {
                 m_status->setText(QStringLiteral(
                     "未发现串口设备：请确认 USB 转串口已插上，且 /dev/serial/by-id 已出现。"));
                 m_toggle->setEnabled(false);
               } else {
                 m_status->setText(QStringLiteral("发现 %1 个串口").arg(ports.size()));
               }
             });
}

void SerialMonitorDialog::startMonitor() {
  if (!m_api || !m_port) return;
  const QString port = m_port->currentData().toString();
  if (port.isEmpty()) {
    m_status->setText(QStringLiteral("请选择端口"));
    return;
  }
  m_toggle->setEnabled(false);
  m_status->setText(QStringLiteral("正在打开 %1 …").arg(port));
  QJsonObject body{{QStringLiteral("port"), port},
                   {QStringLiteral("baudrate"), m_baud->currentData().toInt()},
                   {QStringLiteral("watch_boot"), m_watchBoot->isChecked()}};
  resetProgress();
  m_api->post(QStringLiteral("serial/open"), body,
              [this](const QJsonDocument &doc, bool ok, const QString &err) {
                m_toggle->setEnabled(true);
                if (!ok) {
                  m_status->setText(QStringLiteral("打开失败：%1").arg(err));
                  return;
                }
                const QJsonObject data =
                    doc.object().value(QStringLiteral("data")).toObject();
                m_session = data.value(QStringLiteral("session")).toString();
                if (m_session.isEmpty()) {
                  m_status->setText(QStringLiteral("打开失败：返回缺少 session"));
                  return;
                }
                m_offset = 0;
                m_running = true;
                m_toggle->setText(QStringLiteral("停止"));
                m_status->setText(
                    QStringLiteral("已连接 %1（%2）")
                        .arg(data.value(QStringLiteral("tty")).toString(),
                             data.value(QStringLiteral("baudrate")).toString()));
                m_timer->start();
              });
}

void SerialMonitorDialog::stopMonitor() {
  if (m_timer) m_timer->stop();
  const QString session = m_session;
  m_session.clear();
  m_running = false;
  if (m_toggle) m_toggle->setText(QStringLiteral("开始"));
  if (session.isEmpty() || !m_api) return;
  m_api->post(QStringLiteral("serial/close"),
              QJsonObject{{QStringLiteral("session"), session}},
              [](const QJsonDocument &, bool, const QString &) {});
}

void SerialMonitorDialog::pollTail() {
  if (!m_api || m_session.isEmpty()) return;
  const QString path = QStringLiteral("serial/tail?session=%1&offset=%2")
                           .arg(m_session)
                           .arg(m_offset);
  m_api->get(path, [this](const QJsonDocument &doc, bool ok, const QString &err) {
    if (!ok) {
      m_status->setText(QStringLiteral("读取失败：%1").arg(err));
      return;
    }
    const QJsonObject data =
        doc.object().value(QStringLiteral("data")).toObject();
    const QString text = data.value(QStringLiteral("data")).toString();
    if (!text.isEmpty()) appendText(text);
    m_offset = static_cast<qint64>(data.value(QStringLiteral("next")).toDouble());
    const QJsonValue progress = data.value(QStringLiteral("progress"));
    if (progress.isObject()) applyProgress(progress.toObject());
    if (data.value(QStringLiteral("closed")).toBool()) {
      const QString e = data.value(QStringLiteral("error")).toString();
      m_status->setText(e.isEmpty() ? QStringLiteral("会话已关闭（端口断开或空闲超时）")
                                    : QStringLiteral("会话已关闭：%1").arg(e));
      if (m_timer) m_timer->stop();
      m_running = false;
      if (m_toggle) m_toggle->setText(QStringLiteral("开始"));
    }
  });
}

void SerialMonitorDialog::resetProgress() {
  if (!m_bootBar) return;
  m_bootBar->setValue(0);
  m_bootBar->setStyleSheet(QString());
  m_bootBar->setFormat(QStringLiteral("启动 %p%"));
  m_bootLabel->setText(QStringLiteral("等待上电"));
  m_caseBar->setRange(0, 100);
  m_caseBar->setValue(0);
  m_caseBar->setFormat(QStringLiteral("用例 0/0"));
  m_caseLabel->clear();
}

void SerialMonitorDialog::applyProgress(const QJsonObject &progress) {
  if (!m_bootBar) return;
  const int percent = progress.value(QStringLiteral("percent")).toInt();
  const QString stageLabel =
      progress.value(QStringLiteral("stage_label")).toString();
  const QString status = progress.value(QStringLiteral("status")).toString();
  const QString hint = progress.value(QStringLiteral("hint")).toString();
  const bool failed = status != QStringLiteral("ok") && !status.isEmpty();
  m_bootBar->setValue(percent);
  m_bootBar->setFormat(QStringLiteral("启动 %1%").arg(percent));
  m_bootBar->setStyleSheet(failed
      ? QStringLiteral("QProgressBar::chunk{background:#dc2626;}")
      : QString());
  QString text = stageLabel;
  if (failed) text += QStringLiteral(" · 失败：%1").arg(status);
  if (!hint.isEmpty()) text += QStringLiteral(" — ") + hint;
  m_bootLabel->setText(text);
  // 失败要第一时间让人看到，不用等用户翻 log
  if (failed && m_status)
    m_status->setText(QStringLiteral("启动失败（%1）：%2").arg(status, hint));

  const QJsonObject test = progress.value(QStringLiteral("test")).toObject();
  const int done = test.value(QStringLiteral("done")).toInt();
  const int total = test.value(QStringLiteral("total")).toInt();
  if (total > 0) {
    m_caseBar->setRange(0, total);
    m_caseBar->setValue(qMin(done, total));
    m_caseBar->setFormat(QStringLiteral("用例 %1/%2").arg(done).arg(total));
  }
  const QString current = test.value(QStringLiteral("current")).toString();
  const QString failedCase = test.value(QStringLiteral("failed")).toString();
  if (!failedCase.isEmpty()) {
    m_caseBar->setStyleSheet(QStringLiteral("QProgressBar::chunk{background:#dc2626;}"));
    m_caseLabel->setText(QStringLiteral("失败用例：%1").arg(failedCase));
  } else if (!current.isEmpty()) {
    m_caseLabel->setText(QStringLiteral("当前：%1").arg(current));
  }
}

void SerialMonitorDialog::appendText(const QString &text) {
  m_log->moveCursor(QTextCursor::End);
  m_log->insertPlainText(text);
  if (m_follow->isChecked()) {
    auto *bar = m_log->verticalScrollBar();
    bar->setValue(bar->maximum());
  }
}

void SerialMonitorDialog::saveLog() {
  const QString suggested =
      QStringLiteral("serial-%1.log")
          .arg(QDateTime::currentDateTime().toString(QStringLiteral("yyyyMMdd-HHmmss")));
  const QString path = QFileDialog::getSaveFileName(
      this, QStringLiteral("保存串口日志"), suggested,
      QStringLiteral("Log (*.log *.txt);;All files (*)"));
  if (path.isEmpty()) return;
  QFile f(path);
  if (!f.open(QIODevice::WriteOnly | QIODevice::Text)) {
    QMessageBox::warning(this, QStringLiteral("保存失败"), f.errorString());
    return;
  }
  f.write(m_log->toPlainText().toUtf8());
  f.close();
  m_status->setText(QStringLiteral("已保存到 %1").arg(path));
}

void SerialMonitorDialog::closeEvent(QCloseEvent *event) {
  stopMonitor();
  QDialog::closeEvent(event);
}
