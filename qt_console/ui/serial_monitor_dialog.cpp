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

  top->addWidget(new QLabel(QStringLiteral("端口"), this));
  top->addWidget(m_port, 1);
  top->addWidget(new QLabel(QStringLiteral("波特率"), this));
  top->addWidget(m_baud);
  top->addWidget(m_toggle);
  top->addWidget(m_clear);
  top->addWidget(m_save);
  root->addLayout(top);

  m_status = new QLabel(QStringLiteral("选择端口后点“开始”"), this);
  m_status->setObjectName(QStringLiteral("muted"));
  m_status->setWordWrap(true);
  root->addWidget(m_status);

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
                   {QStringLiteral("baudrate"),
                    m_baud->currentData().toInt()}};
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
