#include "pages/product_model_page.h"

#include "api_client.h"
#include "ui/theme.h"
#include "ui/widgets.h"

#include <QCheckBox>
#include <QComboBox>
#include <QFormLayout>
#include <QHBoxLayout>
#include <QJsonArray>
#include <QJsonDocument>
#include <QLabel>
#include <QLineEdit>
#include <QPushButton>
#include <QRegularExpression>
#include <QScrollArea>
#include <QSignalBlocker>
#include <QSpinBox>
#include <QUrl>
#include <QVBoxLayout>

namespace {

void clearLayout(QLayout *layout) {
  if (!layout) return;
  while (QLayoutItem *item = layout->takeAt(0)) {
    if (QWidget *widget = item->widget()) {
      widget->deleteLater();
    } else if (QLayout *child = item->layout()) {
      clearLayout(child);
      delete child;
    }
    delete item;
  }
}

QString productLineOf(const QString &name) {
  const QString trimmed = name.trimmed();
  const int index = trimmed.indexOf(QLatin1Char('_'));
  const QString prefix =
      index > 0 ? trimmed.left(index) : trimmed;
  return prefix.isEmpty() ? QStringLiteral("-") : prefix.toUpper();
}

}  // namespace

ProductModelPage::ProductModelPage(ApiClient *api, QWidget *parent)
    : PageWidget(api, parent) {
  auto *root = new QVBoxLayout(this);
  root->setContentsMargins(Theme::ContentPadding, Theme::ContentPadding,
                           Theme::ContentPadding, Theme::ContentPadding);
  root->setSpacing(16);

  auto *topRow = new QHBoxLayout();
  topRow->setSpacing(12);
  auto *back = new QPushButton(QStringLiteral("← 返回"), this);
  auto *header = new PageHeader(QStringLiteral("新建产品型号"), this);
  header->setSubtitle(
      QStringLiteral("选择已有测试用例模板，快速创建新产品型号"));
  topRow->addWidget(back);
  topRow->addWidget(header, 1);
  root->addLayout(topRow);

  auto *scroll = new QScrollArea(this);
  scroll->setWidgetResizable(true);
  scroll->setFrameShape(QFrame::NoFrame);
  scroll->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
  auto *container = new QWidget(scroll);
  auto *content = new QVBoxLayout(container);
  content->setContentsMargins(0, 0, 0, 0);
  content->setSpacing(16);
  scroll->setWidget(container);
  root->addWidget(scroll, 1);

  m_state = new QLabel(QStringLiteral("正在加载模板…"), container);
  m_state->setObjectName(QStringLiteral("muted"));
  content->addWidget(m_state);

  // ---------------- 基本信息 ----------------
  auto *infoCard = new Card(QStringLiteral("基本信息"), container);
  auto *form = new QFormLayout();
  form->setHorizontalSpacing(18);
  form->setVerticalSpacing(10);
  form->setLabelAlignment(Qt::AlignRight | Qt::AlignVCenter);

  auto *nameBox = new QWidget(infoCard);
  auto *nameLayout = new QVBoxLayout(nameBox);
  nameLayout->setContentsMargins(0, 0, 0, 0);
  nameLayout->setSpacing(3);
  m_productName = new QLineEdit(nameBox);
  m_productName->setPlaceholderText(QStringLiteral("如 SE10"));
  m_productName->setMaxLength(20);
  auto *nameTip = mutedLabel(QStringLiteral("仅支持字母、数字、下划线"),
                             nameBox);
  nameLayout->addWidget(m_productName);
  nameLayout->addWidget(nameTip);
  form->addRow(mutedLabel(QStringLiteral("产品名称")), nameBox);

  m_displayLabel = new QLineEdit(infoCard);
  m_displayLabel->setPlaceholderText(QStringLiteral("如 SE10接口测试"));
  m_displayLabel->setMaxLength(50);
  form->addRow(mutedLabel(QStringLiteral("显示标签")), m_displayLabel);

  m_preview = new QLabel(QStringLiteral("型号：- · 产品线：-"), infoCard);
  m_preview->setObjectName(QStringLiteral("muted"));
  form->addRow(mutedLabel(QStringLiteral("产品线 / 型号")), m_preview);

  m_copyType = new QComboBox(infoCard);
  m_copyType->addItem(QStringLiteral("不复制（手动配置）"), QString());
  form->addRow(mutedLabel(QStringLiteral("从现有测试类型复制")), m_copyType);

  auto *formHost = new QWidget(infoCard);
  formHost->setLayout(form);
  infoCard->addWidget(formHost);
  content->addWidget(infoCard);

  // ---------------- 测试类型选择 ----------------
  auto *typeCard = new Card(QStringLiteral("选择测试类型"), container);
  typeCard->addWidget(
      mutedLabel(QStringLiteral("选择要创建的测试类型（可多选）"), typeCard));
  auto *typeHost = new QWidget(typeCard);
  m_typeSelectLayout = new QVBoxLayout(typeHost);
  m_typeSelectLayout->setContentsMargins(0, 0, 0, 0);
  m_typeSelectLayout->setSpacing(6);
  typeHost->setLayout(m_typeSelectLayout);
  typeCard->addWidget(typeHost);
  content->addWidget(typeCard);

  // ---------------- 每个测试类型的用例配置 ----------------
  m_sectionsLayout = new QVBoxLayout();
  m_sectionsLayout->setContentsMargins(0, 0, 0, 0);
  m_sectionsLayout->setSpacing(16);
  content->addLayout(m_sectionsLayout);

  // ---------------- 提交 ----------------
  auto *actions = new QHBoxLayout();
  actions->addStretch(1);
  auto *cancel = new QPushButton(QStringLiteral("取消"), container);
  m_submit = new QPushButton(QStringLiteral("创建产品型号"), container);
  m_submit->setObjectName(QStringLiteral("primary"));
  actions->addWidget(m_submit);
  actions->addWidget(cancel);
  actions->addStretch(1);
  auto *actionsHost = new QWidget(container);
  actionsHost->setLayout(actions);
  content->addWidget(actionsHost);
  content->addStretch(1);

  connect(back, &QPushButton::clicked, this, [this]() {
    emit navigate(Route::Devices, QJsonObject());
  });
  connect(cancel, &QPushButton::clicked, this, [this]() {
    emit navigate(Route::Devices, QJsonObject());
  });
  connect(m_productName, &QLineEdit::textChanged, this,
          [this]() { updatePreview(); });
  connect(m_submit, &QPushButton::clicked, this, [this]() { submit(); });
  connect(m_copyType, QOverload<int>::of(&QComboBox::currentIndexChanged),
          this, [this](int index) { copyExistingType(index); });
}

void ProductModelPage::activate() {
  loadTemplates();
  loadTestTypes();
  updatePreview();
}

void ProductModelPage::deactivate() {}

void ProductModelPage::loadTemplates() {
  if (m_templatesLoaded) return;
  m_state->setText(QStringLiteral("正在加载模板…"));
  api()->get(QStringLiteral("product-models/templates"),
             [this](const QJsonDocument &doc, bool ok, const QString &error) {
               if (!ok || !doc.isObject()) {
                 m_state->setText(
                     QStringLiteral("加载模板失败：%1").arg(error));
                 emit statusMessage(
                     QStringLiteral("产品型号模板加载失败：%1").arg(error),
                     true);
                 return;
               }
               const QJsonObject root = doc.object();
               m_caseNames.clear();
               for (const QJsonValue &value :
                    root.value(QStringLiteral("test_case_names")).toArray())
                 m_caseNames << value.toString();
               m_scriptTemplates.clear();
               const QJsonObject templates =
                   root.value(QStringLiteral("script_cmd_templates"))
                       .toObject();
               for (auto it = templates.constBegin();
                    it != templates.constEnd(); ++it) {
                 const QJsonObject value = it.value().toObject();
                 ScriptTemplate tpl;
                 tpl.exec = value.value(QStringLiteral("exec_cmd")).toString();
                 tpl.pass = value.value(QStringLiteral("pass_flag")).toString();
                 tpl.fail = value.value(QStringLiteral("fail_flag")).toString();
                 tpl.timeout =
                     value.value(QStringLiteral("case_timeout")).toInt(120);
                 m_scriptTemplates.insert(it.key().toLower(), tpl);
               }
               buildSections(
                   root.value(QStringLiteral("test_type_suffixes")).toArray());
               m_templatesLoaded = true;
               m_state->setText(
                   QStringLiteral("模板加载完成：%1 个测试用例可选")
                       .arg(m_caseNames.size()));
             });
}

void ProductModelPage::loadTestTypes() {
  if (m_typesLoaded) return;
  api()->get(QStringLiteral("test-types"),
             [this](const QJsonDocument &doc, bool ok, const QString &) {
               if (!ok || !doc.isObject()) return;
               m_typesLoaded = true;
               const QString current = m_copyType->currentData().toString();
               const QSignalBlocker blocker(m_copyType);
               m_copyType->clear();
               m_copyType->addItem(QStringLiteral("不复制（手动配置）"),
                                   QString());
               for (const QJsonValue &value :
                    doc.object().value(QStringLiteral("types")).toArray()) {
                 const QJsonObject type = value.toObject();
                 const QString key =
                     type.value(QStringLiteral("type")).toString();
                 if (key.isEmpty()) continue;
                 QString label =
                     type.value(QStringLiteral("label")).toString();
                 if (label.isEmpty()) label = key;
                 m_copyType->addItem(
                     QStringLiteral("%1（%2）").arg(label, key), key);
               }
               const int index = m_copyType->findData(current);
               m_copyType->setCurrentIndex(index >= 0 ? index : 0);
             });
}

void ProductModelPage::buildSections(const QJsonArray &suffixes) {
  m_sections.clear();
  clearLayout(m_typeSelectLayout);
  clearLayout(m_sectionsLayout);

  struct SuffixInfo {
    QString key;
    QString label;
  };
  QList<SuffixInfo> infos;
  for (const QJsonValue &value : suffixes) {
    const QJsonObject suffix = value.toObject();
    const QString key = suffix.value(QStringLiteral("key")).toString();
    if (key.isEmpty()) continue;
    infos.append({key, suffix.value(QStringLiteral("label")).toString()});
  }
  if (infos.isEmpty()) {
    infos.append({QStringLiteral("interface_test"), QStringLiteral("接口测试")});
    infos.append({QStringLiteral("aging_test"), QStringLiteral("老化测试")});
    infos.append({QStringLiteral("mac_check"), QStringLiteral("MAC地址校验")});
  }

  QWidget *typeParent = m_typeSelectLayout->parentWidget();
  QWidget *sectionParent = m_sectionsLayout->parentWidget();
  for (const SuffixInfo &info : infos) {
    SuffixSection section;
    section.key = info.key;
    section.label = info.label;

    section.enabled = new QCheckBox(
        QStringLiteral("%1（%2）")
            .arg(info.label.isEmpty() ? info.key : info.label, info.key),
        typeParent);
    m_typeSelectLayout->addWidget(section.enabled);

    section.card = new Card(QString(), sectionParent ? sectionParent : this);
    section.card->hide();
    m_sectionsLayout->addWidget(section.card);

    auto *head = new QHBoxLayout();
    section.all = new QCheckBox(QStringLiteral("全选"), section.card);
    section.count = mutedLabel(QStringLiteral("0 / 0 个启用"), section.card);
    head->addWidget(section.all);
    head->addWidget(section.count);
    head->addStretch(1);
    auto *headHost = new QWidget(section.card);
    headHost->setLayout(head);
    section.card->addWidget(headHost);

    for (const QString &caseName : m_caseNames) {
      auto *rowHost = new QWidget(section.card);
      auto *rowLayout = new QVBoxLayout(rowHost);
      rowLayout->setContentsMargins(0, 2, 0, 2);
      rowLayout->setSpacing(4);

      CaseWidgets widgets;
      widgets.check = new QCheckBox(caseName, rowHost);
      rowLayout->addWidget(widgets.check);

      widgets.cmdRow = new QWidget(rowHost);
      auto *cmdLayout = new QHBoxLayout(widgets.cmdRow);
      cmdLayout->setContentsMargins(24, 0, 0, 0);
      cmdLayout->setSpacing(6);
      widgets.exec = new QLineEdit(widgets.cmdRow);
      widgets.exec->setPlaceholderText(QStringLiteral("执行命令"));
      widgets.pass = new QLineEdit(widgets.cmdRow);
      widgets.pass->setPlaceholderText(QStringLiteral("通过标志"));
      widgets.fail = new QLineEdit(widgets.cmdRow);
      widgets.fail->setPlaceholderText(QStringLiteral("失败标志"));
      widgets.timeout = new QSpinBox(widgets.cmdRow);
      widgets.timeout->setRange(1, 3600);
      widgets.timeout->setValue(120);
      cmdLayout->addWidget(widgets.exec, 3);
      cmdLayout->addWidget(widgets.pass, 2);
      cmdLayout->addWidget(widgets.fail, 2);
      cmdLayout->addWidget(widgets.timeout, 1);
      cmdLayout->addWidget(mutedLabel(QStringLiteral("秒"), widgets.cmdRow));
      widgets.cmdRow->hide();
      rowLayout->addWidget(widgets.cmdRow);
      section.card->addWidget(rowHost);
      section.cases.insert(caseName, widgets);
    }

    const QString key = section.key;
    m_sections.insert(key, section);

    SuffixSection *stored = &m_sections[key];
    connect(stored->enabled, &QCheckBox::toggled, this, [this, key]() {
      updateSectionState(key);
    });
    connect(stored->all, &QCheckBox::toggled, this, [this, key](bool checked) {
      setAllCases(key, checked);
    });
    for (auto it = stored->cases.begin(); it != stored->cases.end(); ++it) {
      const QString caseName = it.key();
      connect(it->check, &QCheckBox::toggled, this,
              [this, key, caseName](bool checked) {
                auto sectionIt = m_sections.find(key);
                if (sectionIt == m_sections.end()) return;
                auto caseIt = sectionIt->cases.find(caseName);
                if (caseIt == sectionIt->cases.end()) return;
                if (checked && !caseIt->prefilled) {
                  applyTemplate(&caseIt.value(), caseName);
                  caseIt->prefilled = true;
                }
                updateSectionState(key);
              });
    }
  }
  updatePreview();
  for (auto it = m_sections.constBegin(); it != m_sections.constEnd(); ++it)
    updateSectionState(it.key());
}

void ProductModelPage::applyTemplate(CaseWidgets *widgets,
                                     const QString &caseName) {
  if (!widgets) return;
  auto it = m_scriptTemplates.find(caseName.toLower());
  if (it == m_scriptTemplates.end()) {
    widgets->exec->setText(QString());
    widgets->pass->setText(QString());
    widgets->fail->setText(QString());
    widgets->timeout->setValue(120);
    return;
  }
  widgets->exec->setText(it->exec);
  widgets->pass->setText(it->pass);
  widgets->fail->setText(it->fail);
  widgets->timeout->setValue(it->timeout > 0 ? it->timeout : 120);
}

void ProductModelPage::updateSectionState(const QString &key) {
  auto it = m_sections.find(key);
  if (it == m_sections.end()) return;
  const bool enabled = it->enabled->isChecked();
  it->card->setVisible(enabled);

  int checkedCount = 0;
  for (auto caseIt = it->cases.begin(); caseIt != it->cases.end(); ++caseIt) {
    const bool checked = caseIt->check->isChecked();
    if (checked) ++checkedCount;
    caseIt->cmdRow->setVisible(checked);
  }
  it->count->setText(QStringLiteral("%1 / %2 个启用")
                         .arg(checkedCount)
                         .arg(m_caseNames.size()));
  const QSignalBlocker blocker(it->all);
  it->all->setChecked(!m_caseNames.isEmpty() &&
                      checkedCount == m_caseNames.size());
}

void ProductModelPage::setAllCases(const QString &key, bool checked) {
  auto it = m_sections.find(key);
  if (it == m_sections.end()) return;
  for (auto caseIt = it->cases.begin(); caseIt != it->cases.end(); ++caseIt) {
    const QSignalBlocker blocker(caseIt->check);
    if (checked) {
      if (!caseIt->prefilled) {
        applyTemplate(&caseIt.value(), caseIt.key());
        caseIt->prefilled = true;
      }
      caseIt->check->setChecked(true);
    } else {
      caseIt->check->setChecked(false);
    }
  }
  updateSectionState(key);
}

void ProductModelPage::updatePreview() {
  const QString name = m_productName->text().trimmed();
  m_preview->setText(QStringLiteral("型号：%1 · 产品线：%2")
                         .arg(name.isEmpty() ? QStringLiteral("-") : name)
                         .arg(name.isEmpty() ? QStringLiteral("-")
                                             : productLineOf(name)));
  for (auto it = m_sections.begin(); it != m_sections.end(); ++it) {
    const QString typeKey =
        QStringLiteral("%1_%2")
            .arg(name.isEmpty() ? QStringLiteral("?") : name.toLower(),
                 it.key());
    it->card->setTitle(
        QStringLiteral("配置测试用例 — %1%2")
            .arg(typeKey,
                 it->label.isEmpty() ? QString()
                                     : QStringLiteral("（%1）").arg(it->label)));
  }
}

void ProductModelPage::copyExistingType(int index) {
  if (index <= 0) return;
  const QString typeKey = m_copyType->itemData(index).toString();
  if (typeKey.isEmpty()) return;

  QString suffixKey;
  for (auto it = m_sections.constBegin(); it != m_sections.constEnd(); ++it) {
    if (typeKey == it.key() ||
        typeKey.endsWith(QStringLiteral("_") + it.key())) {
      suffixKey = it.key();
      break;
    }
  }
  if (suffixKey.isEmpty()) {
    emit statusMessage(
        QStringLiteral("未找到与 %1 匹配的测试类型后缀").arg(typeKey), true);
    return;
  }

  auto sectionIt = m_sections.find(suffixKey);
  if (sectionIt == m_sections.end()) return;
  sectionIt->enabled->setChecked(true);
  setAllCases(suffixKey, false);

  const QString encoded = QString::fromUtf8(QUrl::toPercentEncoding(typeKey));
  api()->get(QStringLiteral("test-types/") + encoded + QStringLiteral("/cases"),
             [this, suffixKey](const QJsonDocument &doc, bool ok,
                               const QString &error) {
               auto it = m_sections.find(suffixKey);
               if (it == m_sections.end()) return;
               if (!ok || !doc.isObject()) {
                 emit statusMessage(
                     QStringLiteral("读取测试类型用例失败：%1").arg(error),
                     true);
                 return;
               }
               int enabled = 0;
               for (const QJsonValue &value :
                    doc.object().value(QStringLiteral("cases")).toArray()) {
                 const QJsonObject item = value.toObject();
                 if (!item.value(QStringLiteral("enabled")).toBool()) continue;
                 const QString name =
                     item.value(QStringLiteral("name")).toString();
                 auto caseIt = it->cases.find(name);
                 if (caseIt == it->cases.end()) continue;
                 const QSignalBlocker blocker(caseIt->check);
                 applyTemplate(&caseIt.value(), name);
                 caseIt->prefilled = true;
                 caseIt->check->setChecked(true);
                 ++enabled;
               }
               updateSectionState(suffixKey);
               emit statusMessage(
                   QStringLiteral("已复制 %1 个启用用例到 %2")
                       .arg(enabled)
                       .arg(suffixKey),
                   false);
             });
}

void ProductModelPage::submit() {
  if (m_busy) return;
  const QString name = m_productName->text().trimmed();
  const QString display = m_displayLabel->text().trimmed();

  if (name.isEmpty()) {
    emit statusMessage(QStringLiteral("请输入产品名称"), true);
    return;
  }
  static const QRegularExpression pattern(
      QStringLiteral("^[A-Za-z0-9_]+$"));
  if (!pattern.match(name).hasMatch()) {
    emit statusMessage(QStringLiteral("产品名称仅支持字母、数字、下划线"),
                       true);
    return;
  }
  if (display.isEmpty()) {
    emit statusMessage(QStringLiteral("请输入显示标签"), true);
    return;
  }

  QJsonArray testTypes;
  for (auto it = m_sections.constBegin(); it != m_sections.constEnd(); ++it) {
    if (!it->enabled->isChecked()) continue;

    QJsonArray cases;
    for (auto caseIt = it->cases.constBegin(); caseIt != it->cases.constEnd();
         ++caseIt) {
      if (!caseIt->check->isChecked()) continue;
      const QString exec = caseIt->exec->text().trimmed();
      const QString pass = caseIt->pass->text().trimmed();
      const QString fail = caseIt->fail->text().trimmed();
      if (exec.isEmpty() || pass.isEmpty() || fail.isEmpty()) {
        emit statusMessage(
            QStringLiteral("测试用例 %1 的脚本命令不完整").arg(caseIt.key()),
            true);
        return;
      }
      QJsonObject cmd;
      cmd.insert(QStringLiteral("exec_cmd"), exec);
      cmd.insert(QStringLiteral("pass_flag"), pass);
      cmd.insert(QStringLiteral("fail_flag"), fail);
      cmd.insert(QStringLiteral("case_timeout"), caseIt->timeout->value());

      QJsonObject item;
      item.insert(QStringLiteral("name"), caseIt.key());
      item.insert(QStringLiteral("enabled"), true);
      item.insert(QStringLiteral("script_cmd"), cmd);
      cases.append(item);
    }
    if (cases.isEmpty()) {
      emit statusMessage(
          QStringLiteral("测试类型 %1 至少需要一个启用的测试用例")
              .arg(it.key()),
          true);
      return;
    }

    QJsonObject type;
    type.insert(QStringLiteral("type_key"),
                QStringLiteral("%1_%2").arg(name.toLower(), it.key()));
    type.insert(QStringLiteral("label"),
                QStringLiteral("%1 %2")
                    .arg(name,
                         it->label.isEmpty() ? it->key : it->label));
    type.insert(QStringLiteral("category"),
                it.key() == QStringLiteral("mac_check")
                    ? QStringLiteral("other")
                    : QStringLiteral("test"));
    type.insert(QStringLiteral("test_cases"), cases);
    testTypes.append(type);
  }

  if (testTypes.isEmpty()) {
    emit statusMessage(QStringLiteral("请至少选择一个测试类型"), true);
    return;
  }

  QJsonObject body;
  body.insert(QStringLiteral("product_name"), name);
  body.insert(QStringLiteral("display_label"), display);
  body.insert(QStringLiteral("test_types"), testTypes);

  m_busy = true;
  m_submit->setEnabled(false);
  m_state->setText(QStringLiteral("正在创建产品型号…"));
  api()->post(QStringLiteral("product-models"), body,
              [this](const QJsonDocument &doc, bool ok,
                     const QString &error) {
                m_busy = false;
                m_submit->setEnabled(true);
                if (!ok) {
                  m_state->setText(
                      QStringLiteral("创建失败：%1").arg(error));
                  emit statusMessage(
                      QStringLiteral("创建产品型号失败：%1").arg(error), true);
                  return;
                }
                QString message;
                if (doc.isObject())
                  message =
                      doc.object().value(QStringLiteral("message")).toString();
                if (message.isEmpty()) message = QStringLiteral("创建成功");
                m_state->setText(message);
                emit statusMessage(message, false);
                emit navigate(Route::Devices, QJsonObject());
              });
}
