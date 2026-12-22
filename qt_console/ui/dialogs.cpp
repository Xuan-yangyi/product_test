#include "ui/dialogs.h"

#include "api_client.h"
#include "ui/theme.h"
#include "ui/widgets.h"

#include <QComboBox>
#include <QDialogButtonBox>
#include <QFileDialog>
#include <QFormLayout>
#include <QHBoxLayout>
#include <QJsonDocument>
#include <QLabel>
#include <QLineEdit>
#include <QPushButton>
#include <QTimer>
#include <QVBoxLayout>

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
