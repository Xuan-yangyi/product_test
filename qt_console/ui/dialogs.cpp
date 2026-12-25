#include "ui/dialogs.h"

#include "api_client.h"
#include "ui/theme.h"
#include "ui/widgets.h"

#include <QApplication>
#include <QClipboard>
#include <QComboBox>
#include <QCloseEvent>
#include <QDialogButtonBox>
#include <QFileDialog>
#include <QFormLayout>
#include <QHBoxLayout>
#include <QJsonDocument>
#include <QKeyEvent>
#include <QKeySequence>
#include <QLabel>
#include <QLineEdit>
#include <QPlainTextEdit>
#include <QProcess>
#include <QPushButton>
#include <QRegularExpression>
#include <QSpinBox>
#include <QTextCursor>
#include <QTimer>
#include <QVBoxLayout>

#include <functional>

OemPickerDialog::OemPickerDialog(ApiClient *api, const QString &kind,
                                 QWidget *parent)
    : QDialog(parent), m_api(api), m_kind(kind) {
  setWindowTitle(kind == QStringLiteral("sn") ? QStringLiteral("选择 SN")
                                              : QStringLiteral("选择 MAC"));
  resize(760, 520);

  auto *layout = new QVBoxLayout(this);
  layout->setContentsMargins(16, 16, 16, 16);
  layout->setSpacing(10);

  auto *filters = new QHBoxLayout();
  filters->addWidget(new QLabel(QStringLiteral("状态"), this));
  m_status = new QComboBox(this);
  m_status->addItem(QStringLiteral("未使用"), QStringLiteral("unused"));
  m_status->addItem(QStringLiteral("已预留"), QStringLiteral("reserved"));
  m_status->addItem(QStringLiteral("已使用"), QStringLiteral("used"));
  m_status->addItem(QStringLiteral("全部"), QString());
  filters->addWidget(m_status);
  filters->addSpacing(8);
  filters->addWidget(new QLabel(QStringLiteral("批次"), this));
  m_batch = new QLineEdit(this);
  m_batch->setPlaceholderText(QStringLiteral("批次（可选）"));
  filters->addWidget(m_batch);
  auto *refreshButton =
      new QPushButton(QStringLiteral("刷新"), this);
  filters->addWidget(refreshButton);
  filters->addStretch(1);
  layout->addLayout(filters);

  m_hint = new QLabel(this);
  m_hint->setObjectName(QStringLiteral("muted"));
  layout->addWidget(m_hint);

  m_table = new DataTable(this);
  m_table->setHeaders(
      {QStringLiteral("ID"),
       kind == QStringLiteral("sn") ? QStringLiteral("SN0")
                                    : QStringLiteral("MAC0"),
       kind == QStringLiteral("sn") ? QStringLiteral("SN1")
                                    : QStringLiteral("MAC1"),
       QStringLiteral("批次"), QStringLiteral("状态")});
  layout->addWidget(m_table, 1);

  auto *buttons = new QDialogButtonBox(this);
  buttons->addButton(QStringLiteral("取消"), QDialogButtonBox::RejectRole);
  m_ok = buttons->addButton(QStringLiteral("确定"),
                            QDialogButtonBox::AcceptRole);
  m_ok->setObjectName(QStringLiteral("primary"));
  m_ok->setEnabled(false);
  layout->addWidget(buttons);

  connect(buttons, &QDialogButtonBox::rejected, this, &QDialog::reject);
  connect(buttons, &QDialogButtonBox::accepted, this, &QDialog::accept);
  connect(refreshButton, &QPushButton::clicked, this,
          &OemPickerDialog::refresh);
  connect(m_status, QOverload<int>::of(&QComboBox::currentIndexChanged), this,
          [this](int) { refresh(); });
  connect(m_batch, &QLineEdit::returnPressed, this, &OemPickerDialog::refresh);
  connect(m_table, &QTableWidget::itemSelectionChanged, this,
          &OemPickerDialog::updateButtons);

  refresh();
}

void OemPickerDialog::setLine(const QString &line) {
  m_line = line;
  refresh();
}

void OemPickerDialog::refresh() {
  QString path = QStringLiteral("oem/pool/%1?line=%2&page_size=200")
                     .arg(m_kind, m_line);
  const QString status = m_status->currentData().toString();
  if (!status.isEmpty()) path += QStringLiteral("&status=") + status;
  const QString batch = m_batch->text().trimmed();
  if (!batch.isEmpty()) path += QStringLiteral("&batch=") + batch;

  m_hint->setText(QStringLiteral("加载中..."));
  m_api->get(path, [this](const QJsonDocument &doc, bool ok,
                          const QString &error) {
    if (!ok) {
      m_hint->setText(QStringLiteral("加载失败：%1").arg(error));
      return;
    }
    const QJsonObject obj = doc.object();
    m_items = obj.value(QStringLiteral("items")).toArray();
    m_hint->setText(QStringLiteral("共 %1 条")
                        .arg(obj.value(QStringLiteral("total"))
                                 .toVariant()
                                 .toString()));
    fillTable();
  });
}

void OemPickerDialog::fillTable() {
  m_table->setRowCountSafe(m_items.size());
  for (int row = 0; row < m_items.size(); ++row) {
    const QJsonObject item = m_items.at(row).toObject();
    auto *id = new QTableWidgetItem(
        QString::number(item.value(QStringLiteral("id")).toInt()));
    auto *first = new QTableWidgetItem(
        item.value(m_kind + QStringLiteral("0")).toString());
    auto *second = new QTableWidgetItem(
        item.value(m_kind + QStringLiteral("1")).toString());
    auto *batch = new QTableWidgetItem(
        item.value(QStringLiteral("batch")).toString());
    auto *status = new QTableWidgetItem(
        item.value(QStringLiteral("status")).toString());

    const bool used =
        item.value(QStringLiteral("status")).toString() ==
        QStringLiteral("used");
    if (used) {
      for (QTableWidgetItem *cell : {id, first, second, batch, status}) {
        cell->setFlags(cell->flags() & ~Qt::ItemIsSelectable);
        cell->setForeground(QColor(QString::fromLatin1(Theme::Info)));
      }
    }
    m_table->setItem(row, 0, id);
    m_table->setItem(row, 1, first);
    m_table->setItem(row, 2, second);
    m_table->setItem(row, 3, batch);
    m_table->setItem(row, 4, status);
  }
  m_table->resizeColumnsToContents();
  updateButtons();
}

void OemPickerDialog::updateButtons() {
  m_ok->setEnabled(m_table->currentRow() >= 0);
}

QJsonObject OemPickerDialog::selected() const {
  const int row = m_table->currentRow();
  if (row < 0 || row >= m_items.size()) return QJsonObject();
  return m_items.at(row).toObject();
}

InteractDialog::InteractDialog(const QJsonObject &request, QWidget *parent)
    : QDialog(parent) {
  setWindowTitle(QStringLiteral("人工检查确认"));
  setMinimumWidth(460);

  auto *layout = new QVBoxLayout(this);
  layout->setContentsMargins(20, 18, 20, 16);
  layout->setSpacing(12);

  const QString step = request.value(QStringLiteral("step_name")).toString();
  const QString message = request.value(QStringLiteral("message")).toString(
      request.value(QStringLiteral("prompt")).toString());

  if (!step.isEmpty()) {
    auto *stepLabel = new QLabel(QStringLiteral("步骤：%1").arg(step), this);
    stepLabel->setObjectName(QStringLiteral("muted"));
    layout->addWidget(stepLabel);
  }
  auto *text = new QLabel(message, this);
  text->setWordWrap(true);
  text->setStyleSheet(
      QStringLiteral("font-size:15px; color:#e6a23c;"));
  layout->addWidget(text);

  QString dialogType =
      request.value(QStringLiteral("dialog_type")).toString();
  if (dialogType.isEmpty())
    dialogType = request.value(QStringLiteral("action")).toString();
  if (dialogType == QStringLiteral("text") ||
      dialogType == QStringLiteral("input")) {
    m_input = new QLineEdit(this);
    m_input->setPlaceholderText(QStringLiteral("请输入"));
    layout->addWidget(m_input);
    m_valueKey = QStringLiteral("value");
  } else if (dialogType == QStringLiteral("select")) {
    m_select = new QComboBox(this);
    for (const QJsonValue &value :
         request.value(QStringLiteral("options")).toArray()) {
      if (value.isObject()) {
        const QJsonObject option = value.toObject();
        m_select->addItem(option.value(QStringLiteral("label")).toString(),
                          option.value(QStringLiteral("value")).toVariant());
      } else {
        m_select->addItem(value.toString(), value.toVariant());
      }
    }
    layout->addWidget(m_select);
    m_valueKey = QStringLiteral("value");
  }

  auto *buttons = new QHBoxLayout();
  buttons->addStretch(1);
  auto *cancel = new QPushButton(QStringLiteral("取消（异常）"), this);
  cancel->setObjectName(QStringLiteral("danger"));
  auto *skip = new QPushButton(QStringLiteral("跳过"), this);
  auto *confirm = new QPushButton(
      m_input ? QStringLiteral("提交") : QStringLiteral("确认（正常）"), this);
  confirm->setObjectName(QStringLiteral("primary"));
  confirm->setDefault(true);
  buttons->addWidget(cancel);
  buttons->addWidget(skip);
  buttons->addWidget(confirm);
  layout->addLayout(buttons);

  connect(cancel, &QPushButton::clicked, this,
          [this]() { respond(QStringLiteral("cancel")); });
  connect(skip, &QPushButton::clicked, this,
          [this]() { respond(QStringLiteral("skip")); });
  connect(confirm, &QPushButton::clicked, this,
          [this]() { respond(QStringLiteral("confirm")); });
}

void InteractDialog::respond(const QString &action) {
  m_response = QJsonObject{{QStringLiteral("action"), action}};
  if (m_input) {
    m_response.insert(QStringLiteral("value"), m_input->text());
  } else if (m_select) {
    m_response.insert(QStringLiteral("value"),
                      m_select->currentData().toString());
  }
  if (action == QStringLiteral("confirm"))
    accept();
  else
    reject();
}

UploadDialog::UploadDialog(const QString &title,
                           const QStringList &allowedSuffixes, QWidget *parent)
    : QDialog(parent), m_suffixes(allowedSuffixes) {
  setWindowTitle(title);
  setMinimumWidth(520);

  auto *layout = new QVBoxLayout(this);
  layout->setContentsMargins(20, 18, 20, 16);
  layout->setSpacing(12);

  auto *row = new QHBoxLayout();
  m_path = new QLineEdit(this);
  m_path->setPlaceholderText(QStringLiteral("选择要上传的文件"));
  auto *browse = new QPushButton(QStringLiteral("选择文件"), this);
  row->addWidget(m_path, 1);
  row->addWidget(browse);
  layout->addLayout(row);

  auto *buttons = new QDialogButtonBox(this);
  buttons->addButton(QStringLiteral("取消"), QDialogButtonBox::RejectRole);
  m_ok = buttons->addButton(QStringLiteral("确定"),
                            QDialogButtonBox::AcceptRole);
  m_ok->setObjectName(QStringLiteral("primary"));
  m_ok->setEnabled(false);
  layout->addWidget(buttons);

  connect(browse, &QPushButton::clicked, this, &UploadDialog::browse);
  connect(m_path, &QLineEdit::textChanged, this, [this](const QString &text) {
    m_ok->setEnabled(!text.trimmed().isEmpty());
  });
  connect(buttons, &QDialogButtonBox::rejected, this, &QDialog::reject);
  connect(buttons, &QDialogButtonBox::accepted, this, &QDialog::accept);
}

void UploadDialog::browse() {
  QString filter = QStringLiteral("所有文件 (*)");
  if (!m_suffixes.isEmpty()) {
    QStringList patterns;
    for (const QString &suffix : m_suffixes)
      patterns << QStringLiteral("*.%1").arg(suffix);
    filter = QStringLiteral("%1 (%2);;所有文件 (*)")
                 .arg(m_suffixes.join(QStringLiteral("/")).toUpper(),
                      patterns.join(QLatin1Char(' ')));
  }
  const QString file = QFileDialog::getOpenFileName(
      this, windowTitle(), QString(), filter);
  if (!file.isEmpty()) m_path->setText(file);
}

QString UploadDialog::filePath() const { return m_path->text().trimmed(); }

ConfirmDialog::ConfirmDialog(const QString &title, const QString &text,
                             QWidget *parent)
    : QDialog(parent) {
  setWindowTitle(title);
  setMinimumWidth(420);
  auto *layout = new QVBoxLayout(this);
  layout->setContentsMargins(20, 18, 20, 16);
  layout->setSpacing(14);
  auto *label = new QLabel(text, this);
  label->setWordWrap(true);
  layout->addWidget(label);
  auto *buttons = new QDialogButtonBox(this);
  buttons->addButton(QStringLiteral("取消"), QDialogButtonBox::RejectRole);
  auto *ok = buttons->addButton(QStringLiteral("确定"),
                                QDialogButtonBox::AcceptRole);
  ok->setObjectName(QStringLiteral("danger"));
  layout->addWidget(buttons);
  connect(buttons, &QDialogButtonBox::accepted, this, &QDialog::accept);
  connect(buttons, &QDialogButtonBox::rejected, this, &QDialog::reject);
}

bool ConfirmDialog::ask(QWidget *parent, const QString &title,
                        const QString &text) {
  ConfirmDialog dialog(title, text, parent);
  return dialog.exec() == QDialog::Accepted;
}


// ---------------------------------------------------------------------------
// SshExecDialog
// ---------------------------------------------------------------------------
namespace {
struct QuickCmd {
  const char *label;
  const char *command;
};
const QuickCmd kSshQuick[] = {
    {"版本", "bm_version"},
    {"OEM", "cat /factory/OEMconfig.ini"},
    {"老化日志", "tail -n 200 /data/aging.log"},
    {"磁盘", "df -h /data"},
    {"内存", "free -m"},
    {"TOP", "top -bn1 | head -20"},
    {"老化进程", "ps -ef | grep -i aging"},
    {"温度", "sensors"},
};
}  // namespace

SshExecDialog::SshExecDialog(ApiClient *api, const QString &ip,
                             const QString &model, const QString &deviceSn,
                             QWidget *parent)
    : QDialog(parent), m_api(api), m_ip(ip), m_model(model),
      m_deviceSn(deviceSn) {
  setWindowTitle(QStringLiteral("SSH 控制台: %1").arg(ip));
  resize(820, 560);

  auto *layout = new QVBoxLayout(this);
  layout->setContentsMargins(16, 16, 16, 16);
  layout->setSpacing(10);

  auto *head = new QHBoxLayout();
  head->addWidget(new QLabel(
      QStringLiteral("IP：%1    账号：linaro").arg(ip), this));
  if (!model.isEmpty())
    head->addWidget(new QLabel(QStringLiteral("产品：%1").arg(model), this));
  if (!deviceSn.isEmpty())
    head->addWidget(new QLabel(QStringLiteral("DEVICE_SN：%1").arg(deviceSn), this));
  head->addStretch(1);
  m_status = mutedLabel(QString(), this);
  head->addWidget(m_status);
  layout->addLayout(head);

  auto *quick = new QHBoxLayout();
  quick->setSpacing(6);
  for (const QuickCmd &q : kSshQuick) {
    auto *b = new QPushButton(QString::fromUtf8(q.label), this);
    b->setObjectName(QStringLiteral("small"));
    const QString cmd = QString::fromUtf8(q.command);
    connect(b, &QPushButton::clicked, this, [this, cmd]() { run(cmd); });
    quick->addWidget(b);
  }
  quick->addStretch(1);
  layout->addLayout(quick);

  auto *row = new QHBoxLayout();
  m_input = new QLineEdit(this);
  m_input->setPlaceholderText(
      QStringLiteral("输入命令（如 bm_version，≤512 字符）"));
  m_timeout = new QSpinBox(this);
  m_timeout->setRange(1, 60);
  m_timeout->setValue(30);
  m_timeout->setSuffix(QStringLiteral("s"));
  m_run = new QPushButton(QStringLiteral("执行"), this);
  m_run->setObjectName(QStringLiteral("primary"));
  auto *clear = new QPushButton(QStringLiteral("清空输出"), this);
  row->addWidget(m_input, 1);
  row->addWidget(m_timeout);
  row->addWidget(m_run);
  row->addWidget(clear);
  layout->addLayout(row);

  m_output = new QPlainTextEdit(this);
  m_output->setReadOnly(true);
  m_output->setObjectName(QStringLiteral("logView"));
  m_output->setPlaceholderText(QStringLiteral("命令输出会显示在这里"));
  layout->addWidget(m_output, 1);

  auto *buttons = new QDialogButtonBox(this);
  buttons->addButton(QStringLiteral("关闭"), QDialogButtonBox::RejectRole);
  layout->addWidget(buttons);

  connect(buttons, &QDialogButtonBox::rejected, this, &QDialog::reject);
  connect(m_run, &QPushButton::clicked, this, [this]() { run(QString()); });
  connect(m_input, &QLineEdit::returnPressed, this,
          [this]() { run(QString()); });
  connect(clear, &QPushButton::clicked, m_output, &QPlainTextEdit::clear);
}

void SshExecDialog::run(const QString &command) {
  const QString cmd = (command.isEmpty() ? m_input->text() : command).trimmed();
  if (cmd.isEmpty()) {
    m_status->setText(QStringLiteral("请输入命令"));
    return;
  }
  m_input->setText(cmd);
  m_run->setEnabled(false);
  m_status->setText(QStringLiteral("执行中…"));
  QJsonObject body;
  body.insert(QStringLiteral("command"), cmd);
  body.insert(QStringLiteral("timeout"), m_timeout->value());
  const QString ip = m_ip;
  m_api->post(QStringLiteral("devices/%1/exec").arg(ip), body,
              [this, cmd, ip](const QJsonDocument &doc, bool ok,
                              const QString &error) {
                Q_UNUSED(ip);
                m_run->setEnabled(true);
                appendResult(cmd, doc.object(), ok, error);
              });
}

void SshExecDialog::appendResult(const QString &command,
                                 const QJsonObject &doc, bool ok,
                                 const QString &error) {
  QString text;
  if (!ok) {
    const QString msg = error.isEmpty()
                            ? QStringLiteral("执行失败") : error;
    text = QStringLiteral("$ %1\n[错误] %2\n\n").arg(command, msg);
    m_status->setText(msg);
  } else {
    const int code = doc.value(QStringLiteral("exit_code")).toInt();
    const int ms = doc.value(QStringLiteral("duration_ms")).toInt();
    const QString out = doc.value(QStringLiteral("stdout")).toString();
    const QString err = doc.value(QStringLiteral("stderr")).toString();
    text = QStringLiteral("$ %1    （%2ms，退出码 %3）\n")
               .arg(command).arg(ms).arg(code);
    if (!out.isEmpty()) text += out;
    if (!err.isEmpty()) text += QStringLiteral("\n[stderr]\n") + err;
    if (out.isEmpty() && err.isEmpty()) text += QStringLiteral("(无输出)\n");
    text += QStringLiteral("\n");
    m_status->setText(QStringLiteral("完成，退出码 %1").arg(code));
  }
  m_output->moveCursor(QTextCursor::End);
  m_output->insertPlainText(text);
  m_output->moveCursor(QTextCursor::End);
}

// ---------------------------------------------------------------------------
// SshShellDialog：通过本机 sshpass + ssh -tt 打开真实交互式 shell
// ---------------------------------------------------------------------------
namespace {
// 最小终端：大框直接接收键盘输入，原始字节转发给 SSH PTY。
// 远端 ssh -tt 会回显，所以本地保持只读，避免双回显。
class ShellTerminal : public QPlainTextEdit {
 public:
  explicit ShellTerminal(QWidget *parent = nullptr) : QPlainTextEdit(parent) {
    setReadOnly(true);
    setFocusPolicy(Qt::StrongFocus);
    setUndoRedoEnabled(false);
  }
  std::function<void(const QByteArray &)> onInput;

 protected:
  void keyPressEvent(QKeyEvent *event) override {
    if (!onInput) {
      QPlainTextEdit::keyPressEvent(event);
      return;
    }
    QByteArray data;
    const int key = event->key();
    const Qt::KeyboardModifiers mods = event->modifiers();
    if (event->matches(QKeySequence::Paste)) {
      data = QApplication::clipboard()->text().toUtf8();
    } else if (key == Qt::Key_Return || key == Qt::Key_Enter) {
      data = "\r";
    } else if (key == Qt::Key_Backspace) {
      data = "\x7f";
    } else if (key == Qt::Key_Tab) {
      data = "\t";
    } else if (key == Qt::Key_Escape) {
      data = "\x1b";
    } else if (key == Qt::Key_Up) {
      data = "\x1b[A";
    } else if (key == Qt::Key_Down) {
      data = "\x1b[B";
    } else if (key == Qt::Key_Right) {
      data = "\x1b[C";
    } else if (key == Qt::Key_Left) {
      data = "\x1b[D";
    } else if (key == Qt::Key_Home) {
      data = "\x1b[H";
    } else if (key == Qt::Key_End) {
      data = "\x1b[F";
    } else if (key == Qt::Key_Delete) {
      data = "\x1b[3~";
    } else if (key == Qt::Key_PageUp) {
      data = "\x1b[5~";
    } else if (key == Qt::Key_PageDown) {
      data = "\x1b[6~";
    } else if (mods & Qt::ControlModifier) {
      if (key >= Qt::Key_A && key <= Qt::Key_Z)
        data = QByteArray(1, char(key - Qt::Key_A + 1));
    } else {
      const QString text = event->text();
      if (!text.isEmpty())
        data = text.toUtf8();
    }
    if (!data.isEmpty()) {
      onInput(data);
      event->accept();
    } else {
      event->ignore();
    }
  }
};
}  // namespace

SshShellDialog::SshShellDialog(const QString &ip, const QString &model,
                               const QString &deviceSn, QWidget *parent)
    : QDialog(parent), m_ip(ip) {
  setWindowTitle(QStringLiteral("SSH Shell: %1").arg(ip));
  resize(920, 620);

  auto *layout = new QVBoxLayout(this);
  layout->setContentsMargins(12, 12, 12, 12);
  layout->setSpacing(8);

  auto *head = new QHBoxLayout();
  head->addWidget(new QLabel(
      QStringLiteral("IP：%1    账号：linaro").arg(ip), this));
  if (!model.isEmpty())
    head->addWidget(new QLabel(QStringLiteral("产品：%1").arg(model), this));
  if (!deviceSn.isEmpty())
    head->addWidget(new QLabel(QStringLiteral("DEVICE_SN：%1").arg(deviceSn), this));
  head->addStretch(1);
  layout->addLayout(head);

  auto *term = new ShellTerminal(this);
  m_output = term;
  m_output->setMaximumBlockCount(5000);
  m_output->setStyleSheet(QStringLiteral(
      "background:#000000;color:#d8d8d8;font-family:monospace;font-size:12px;"));
  term->onInput = [this](const QByteArray &data) {
    if (m_process && m_process->state() == QProcess::Running)
      m_process->write(data);
  };
  layout->addWidget(m_output, 1);

  auto *bottom = new QHBoxLayout();
  auto *hint = mutedLabel(
      QStringLiteral("点击终端直接输入；Ctrl-C 中断；Ctrl+Shift+V 粘贴"), this);
  bottom->addWidget(hint);
  bottom->addStretch(1);
  auto *close = new QPushButton(QStringLiteral("断开并关闭"), this);
  bottom->addWidget(close);
  layout->addLayout(bottom);

  connect(close, &QPushButton::clicked, this, [this]() { QDialog::close(); });

  startShell();
  QTimer::singleShot(0, m_output, [this]() { m_output->setFocus(); });
}

SshShellDialog::~SshShellDialog() { stopShell(); }

void SshShellDialog::closeEvent(QCloseEvent *event) {
  stopShell();
  QDialog::closeEvent(event);
}

void SshShellDialog::startShell() {
  m_process = new QProcess(this);
  m_process->setProcessChannelMode(QProcess::MergedChannels);
  connect(m_process, &QProcess::readyRead, this,
          [this]() { appendData(m_process->readAll()); });
  connect(m_process, &QProcess::errorOccurred, this,
          [this](QProcess::ProcessError) {
            appendData(QStringLiteral(
                           "\n[shell] 启动失败：%1\n"
                           "（需要本机安装 sshpass：apt install -y sshpass）\n")
                           .arg(m_process ? m_process->errorString() : QString())
                           .toUtf8());
          });
  connect(m_process, QOverload<int, QProcess::ExitStatus>::of(&QProcess::finished),
          this, [this](int code, QProcess::ExitStatus) {
            appendData(QStringLiteral("\n[session closed, exit=%1]\n")
                           .arg(code)
                           .toUtf8());
          });
  connect(m_process, &QProcess::started, this, [this]() {
    appendData(QStringLiteral("[connected: linaro@%1]\n").arg(m_ip).toUtf8());
    m_process->write("\n");
    if (m_output) m_output->setFocus();
  });

  QStringList args;
  args << QStringLiteral("-p") << QStringLiteral("linaro")
       << QStringLiteral("ssh") << QStringLiteral("-tt")
       << QStringLiteral("-o") << QStringLiteral("StrictHostKeyChecking=no")
       << QStringLiteral("-o") << QStringLiteral("UserKnownHostsFile=/dev/null")
       << QStringLiteral("-o") << QStringLiteral("LogLevel=ERROR")
       << (QStringLiteral("linaro@") + m_ip);
  m_process->start(QStringLiteral("sshpass"), args);
}

void SshShellDialog::appendData(const QByteArray &data) {
  QString text = QString::fromUtf8(data);
  static const QRegularExpression ansi(
      QStringLiteral("\\x1B\\[[0-9;?]*[ -/]*[@-~]"));
  static const QRegularExpression osc(
      QStringLiteral("\\x1B\\][^\\x07]*(\\x07|\\x1B\\\\)"));
  text.remove(ansi);
  text.remove(osc);
  if (text.isEmpty()) return;
  QTextCursor cursor(m_output->document());
  cursor.movePosition(QTextCursor::End);
  cursor.insertText(text);
  m_output->setTextCursor(cursor);
}

void SshShellDialog::stopShell() {
  if (!m_process) return;
  if (m_process->state() != QProcess::NotRunning) {
    m_process->write("exit\n");
    m_process->waitForFinished(600);
    if (m_process->state() != QProcess::NotRunning)
      m_process->kill();
  }
  m_process->deleteLater();
  m_process = nullptr;
}
