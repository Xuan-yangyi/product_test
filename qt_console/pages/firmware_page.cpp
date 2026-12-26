#include "pages/firmware_page.h"

#include "api_client.h"
#include "ui/product_line.h"
#include "ui/widgets.h"

#include <QCheckBox>
#include <QComboBox>
#include <QHBoxLayout>
#include <QHeaderView>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLabel>
#include <QLineEdit>
#include <QColor>
#include <QInputDialog>
#include <QMessageBox>
#include <QPushButton>
#include <QTableWidget>
#include <QTableWidgetItem>
#include <QUrl>
#include <QVBoxLayout>

namespace {
QString detailText(const QJsonDocument &doc, const QString &fallback) {
  const QJsonValue detail = doc.object().value(QStringLiteral("detail"));
  if (detail.isString() && !detail.toString().isEmpty())
    return detail.toString();
  return fallback;
}

QTableWidgetItem *cell(const QString &text) {
  auto *item = new QTableWidgetItem(text);
  item->setFlags(item->flags() & ~Qt::ItemIsEditable);
  return item;
}

QString identityColor(const QString &level) {
  if (level == QStringLiteral("ok")) return QStringLiteral("#2e7d32");
  if (level == QStringLiteral("attested")) return QStringLiteral("#b26a00");
  if (level == QStringLiteral("suspect")) return QStringLiteral("#c62828");
  return QStringLiteral("#757575");
}
}  // namespace

FirmwarePage::FirmwarePage(ApiClient *api, QWidget *parent)
    : PageWidget(api, parent) {
  auto *root = new QVBoxLayout(this);
  root->setContentsMargins(16, 16, 16, 16);
  root->setSpacing(10);

  auto *head = new QHBoxLayout();
  auto *title = new QLabel(QStringLiteral("固件升级"), this);
  title->setObjectName(QStringLiteral("pageTitle"));
  head->addWidget(title);
  head->addSpacing(12);
  m_line = new QComboBox(this);
  m_line->addItems({QStringLiteral("SE13"), QStringLiteral("SM13")});
  head->addWidget(m_line);
  m_feature = new QCheckBox(QStringLiteral("功能开关"), this);
  head->addWidget(m_feature);
  m_refresh = new QPushButton(QStringLiteral("刷新"), this);
  head->addWidget(m_refresh);
  head->addStretch(1);
  m_status = new QLabel(this);
  head->addWidget(m_status);
  root->addLayout(head);

  m_table = new QTableWidget(this);
  m_table->setColumnCount(5);
  m_table->setHorizontalHeaderLabels(
      {QStringLiteral("版本"), QStringLiteral("大小"),
       QStringLiteral("身份"), QStringLiteral("原因/共享"),
       QStringLiteral("操作")});
  m_table->verticalHeader()->setVisible(false);
  m_table->horizontalHeader()->setStretchLastSection(true);
  m_table->setSelectionMode(QAbstractItemView::NoSelection);
  root->addWidget(m_table, 1);

  auto *cfg = new QHBoxLayout();
  m_flash = new QCheckBox(QStringLiteral("开启烧录"), this);
  cfg->addWidget(m_flash);
  cfg->addWidget(new QLabel(QStringLiteral("绑定版本"), this));
  m_version = new QComboBox(this);
  m_version->setMinimumWidth(240);
  cfg->addWidget(m_version);
  m_allow = new QCheckBox(QStringLiteral("允许未验证"), this);
  cfg->addWidget(m_allow);
  cfg->addWidget(new QLabel(QStringLiteral("原因"), this));
  m_reason = new QLineEdit(this);
  m_reason->setPlaceholderText(QStringLiteral("attested 必填"));
  cfg->addWidget(m_reason, 1);
  cfg->addWidget(new QLabel(QStringLiteral("操作人"), this));
  m_operator = new QLineEdit(QStringLiteral("operator"), this);
  m_operator->setMaximumWidth(120);
  cfg->addWidget(m_operator);
  m_save = new QPushButton(QStringLiteral("保存配置"), this);
  cfg->addWidget(m_save);
  m_clean = new QPushButton(QStringLiteral("清理根目录"), this);
  cfg->addWidget(m_clean);
  root->addLayout(cfg);

  connect(m_refresh, &QPushButton::clicked, this, [this]() { load(); });
  connect(m_line, QOverload<int>::of(&QComboBox::currentIndexChanged), this,
          [this](int) { load(); });
  connect(m_feature, &QCheckBox::clicked, this, [this](bool on) {
    setBusy(true);
    this->api()->put(QStringLiteral("firmware/feature"),
               QJsonObject{{QStringLiteral("enabled"), on}},
               [this](const QJsonDocument &doc, bool ok, const QString &err) {
                 setBusy(false);
                 showDetail(doc.object(), err, ok);
               });
  });
  connect(m_save, &QPushButton::clicked, this, [this]() { saveConfig(); });
  connect(m_clean, &QPushButton::clicked, this, [this]() { cleanRoot(); });
}

QString FirmwarePage::lineId() const {
  return m_line->currentText();
}

void FirmwarePage::activate() {
  m_active = true;
  const ProductLine line = loadProductLine();
  m_line->setCurrentText(line == ProductLine::SM13 ? QStringLiteral("SM13")
                                                   : QStringLiteral("SE13"));
  loadFeature();
  load();
}

void FirmwarePage::deactivate() { m_active = false; }

void FirmwarePage::onProductLineChanged(ProductLine line) {
  m_line->setCurrentText(line == ProductLine::SM13 ? QStringLiteral("SM13")
                                                   : QStringLiteral("SE13"));
  if (m_active) load();
}

void FirmwarePage::loadFeature() {
  api()->get(QStringLiteral("firmware/feature"),
             [this](const QJsonDocument &doc, bool ok, const QString &) {
               if (ok)
                 m_feature->setChecked(
                     doc.object().value(QStringLiteral("enabled")).toBool());
             });
}

void FirmwarePage::load() {
  setBusy(true);
  m_status->setText(QStringLiteral("读取中…"));
  const QString line = lineId();
  api()->get(QStringLiteral("firmware/state?line=%1").arg(line),
             [this](const QJsonDocument &doc, bool ok, const QString &err) {
               setBusy(false);
               if (!ok) {
                 m_status->setText(err);
                 return;
               }
               renderState(doc.object());
               m_status->setText(QStringLiteral("OK"));
             });
}

void FirmwarePage::renderState(const QJsonObject &state) {
  m_state = state;
  const QJsonObject cfg = state.value(QStringLiteral("config")).toObject();
  m_flash->setChecked(cfg.value(QStringLiteral("flash_enabled")).toBool());
  const QString bound = cfg.value(QStringLiteral("version")).toString();
  const QJsonObject pool = state.value(QStringLiteral("pool")).toObject();
  const QString warning = state.value(QStringLiteral("warning")).toString();
  m_status->setText(warning.isEmpty() ? QStringLiteral("OK") : warning);
  m_status->setStyleSheet(warning.isEmpty()
                              ? QString()
                              : QStringLiteral("color:#b26a00;"));

  m_version->clear();
  m_version->addItem(QString(), QString());
  for (auto it = pool.begin(); it != pool.end(); ++it) {
    const QJsonObject item = it.value().toObject();
    const QString level =
        item.value(QStringLiteral("identity")).toString(QStringLiteral("unknown"));
    m_version->addItem(QStringLiteral("%1 [%2]").arg(it.key(), level), it.key());
    if (it.key() == bound) m_version->setCurrentIndex(m_version->count() - 1);
  }

  m_table->setRowCount(pool.size());
  int row = 0;
  for (auto it = pool.begin(); it != pool.end(); ++it, ++row) {
    const QJsonObject item = it.value().toObject();
    const QString version = it.key();
    const QString level =
        item.value(QStringLiteral("identity")).toString(QStringLiteral("unknown"));
    m_table->setItem(row, 0, cell(version));
    m_table->setItem(row, 1,
                     cell(QStringLiteral("%1 MB")
                              .arg(item.value(QStringLiteral("size_mb")).toDouble(),
                                   0, 'f', 1)));
    auto *tag = cell(level);
    tag->setForeground(QColor(identityColor(level)));
    m_table->setItem(row, 2, tag);
    QStringList why;
    const QJsonArray reasons =
        item.value(QStringLiteral("identity_detail"))
            .toObject()
            .value(QStringLiteral("reasons"))
            .toArray();
    for (const QJsonValue &v : reasons) why << v.toString();
    const QJsonArray shared = item.value(QStringLiteral("shared_lines")).toArray();
    if (!shared.isEmpty()) {
      QStringList sl;
      for (const QJsonValue &v : shared) sl << v.toString();
      why << QStringLiteral("shared_lines=%1").arg(sl.join(QLatin1Char(',')));
    }
    m_table->setItem(row, 3, cell(why.join(QStringLiteral("；"))));

    auto *ops = new QWidget(m_table);
    auto *lay = new QHBoxLayout(ops);
    lay->setContentsMargins(0, 0, 0, 0);
    lay->setSpacing(4);
    auto *dry = new QPushButton(QStringLiteral("校验"), ops);
    auto *att = new QPushButton(QStringLiteral("背书"), ops);
    auto *app = new QPushButton(QStringLiteral("应用"), ops);
    att->setEnabled(level == QStringLiteral("unknown"));
    app->setEnabled(level == QStringLiteral("ok") ||
                    level == QStringLiteral("attested"));
    lay->addWidget(dry);
    lay->addWidget(att);
    lay->addWidget(app);
    m_table->setCellWidget(row, 4, ops);
    connect(dry, &QPushButton::clicked, this, [this, version]() { dryRun(version); });
    connect(att, &QPushButton::clicked, this, [this, version]() { attest(version); });
    connect(app, &QPushButton::clicked, this, [this, version]() { applyVersion(version); });
  }
  m_table->resizeColumnsToContents();
}

void FirmwarePage::showDetail(const QJsonObject &doc, const QString &fallback,
                              bool ok) {
  Q_UNUSED(doc);
  if (!ok) {
    QMessageBox::warning(this, QStringLiteral("固件升级"), fallback);
    return;
  }
  emit statusMessage(QStringLiteral("操作成功"), false);
  load();
}

void FirmwarePage::dryRun(const QString &version) {
  setBusy(true);
  api()->post(QStringLiteral("firmware/apply"),
              QJsonObject{{QStringLiteral("line"), lineId()},
                          {QStringLiteral("version"), version},
                          {QStringLiteral("dry_run"), true}},
              [this](const QJsonDocument &doc, bool ok, const QString &err) {
                setBusy(false);
                if (!ok) {
                  QMessageBox::warning(this, QStringLiteral("校验失败"),
                                       detailText(doc, err));
                  return;
                }
                const QJsonObject d =
                    doc.object().value(QStringLiteral("data")).toObject();
                QMessageBox::information(
                    this, QStringLiteral("校验完成"),
                    QStringLiteral("identity=%1\nmd5_ok=%2\nentries=%3")
                        .arg(d.value(QStringLiteral("identity")).toString())
                        .arg(d.value(QStringLiteral("md5_ok")).toBool() ? "true"
                                                                      : "false")
                        .arg(d.value(QStringLiteral("entries")).toInt()));
                load();
              });
}

void FirmwarePage::attest(const QString &version) {
  bool ok = false;
  const QString reason = QInputDialog::getText(
      this, QStringLiteral("背书未验证固件"),
      QStringLiteral("%1 没有 fw_version.json，确认属于 %2 并填写原因：")
          .arg(version, lineId()),
      QLineEdit::Normal,
      QStringLiteral("官方 open 仓包，无 manifest"), &ok);
  if (!ok || reason.trimmed().isEmpty()) return;
  setBusy(true);
  api()->post(QStringLiteral("firmware/apply"),
              QJsonObject{{QStringLiteral("line"), lineId()},
                          {QStringLiteral("version"), version},
                          {QStringLiteral("dry_run"), true},
                          {QStringLiteral("allow_unverified"), true},
                          {QStringLiteral("reason"), reason.trimmed()},
                          {QStringLiteral("operator"), m_operator->text()}},
              [this](const QJsonDocument &doc, bool okd, const QString &err) {
                setBusy(false);
                if (!okd) {
                  QMessageBox::warning(this, QStringLiteral("背书失败"),
                                       detailText(doc, err));
                  return;
                }
                load();
              });
}

void FirmwarePage::applyVersion(const QString &version) {
  if (QMessageBox::question(
          this, QStringLiteral("确认真实 apply"),
          QStringLiteral("将 %1 应用到 %2 的 TFTP 根目录（保留 oem_* 与压缩包）？")
              .arg(version, lineId())) != QMessageBox::Yes)
    return;
  setBusy(true);
  api()->post(QStringLiteral("firmware/apply"),
              QJsonObject{{QStringLiteral("line"), lineId()},
                          {QStringLiteral("version"), version},
                          {QStringLiteral("dry_run"), false},
                          {QStringLiteral("operator"), m_operator->text()}},
              [this](const QJsonDocument &doc, bool ok, const QString &err) {
                setBusy(false);
                if (!ok) {
                  QMessageBox::warning(this, QStringLiteral("apply 失败"),
                                       detailText(doc, err));
                  return;
                }
                load();
              });
}

void FirmwarePage::saveConfig() {
  setBusy(true);
  const QString version = m_version->currentData().toString();
  api()->put(QStringLiteral("firmware/config"),
             QJsonObject{{QStringLiteral("line"), lineId()},
                         {QStringLiteral("flash_enabled"), m_flash->isChecked()},
                         {QStringLiteral("version"), version},
                         {QStringLiteral("verify_work_order_fw"), true},
                         {QStringLiteral("operator"), m_operator->text()},
                         {QStringLiteral("allow_unverified"), m_allow->isChecked()},
                         {QStringLiteral("reason"), m_reason->text()}},
             [this](const QJsonDocument &doc, bool ok, const QString &err) {
               setBusy(false);
               if (!ok) {
                 QMessageBox::warning(this, QStringLiteral("保存失败"),
                                      detailText(doc, err));
                 return;
               }
               load();
             });
}

void FirmwarePage::cleanRoot() {
  if (QMessageBox::question(
          this, QStringLiteral("确认清理"),
          QStringLiteral("清理 %1 的 TFTP 根（关烧录线会删包，oem_* 永不删除）？")
              .arg(lineId())) != QMessageBox::Yes)
    return;
  setBusy(true);
  api()->post(QStringLiteral("firmware/clean"),
              QJsonObject{{QStringLiteral("line"), lineId()},
                          {QStringLiteral("operator"), m_operator->text()}},
              [this](const QJsonDocument &doc, bool ok, const QString &err) {
                setBusy(false);
                if (!ok) {
                  QMessageBox::warning(this, QStringLiteral("清理失败"),
                                       detailText(doc, err));
                  return;
                }
                load();
              });
}

void FirmwarePage::setBusy(bool busy) {
  m_busy = busy;
  for (QWidget *w : {static_cast<QWidget *>(m_refresh),
                     static_cast<QWidget *>(m_save),
                     static_cast<QWidget *>(m_clean),
                     static_cast<QWidget *>(m_feature)})
    w->setEnabled(!busy);
}
