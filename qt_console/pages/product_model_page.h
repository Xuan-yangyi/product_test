#pragma once

#include "pages/page_widget.h"

#include <QMap>
#include <QStringList>

class QCheckBox;
class QComboBox;
class QJsonArray;
class QLabel;
class QLineEdit;
class QPushButton;
class QSpinBox;
class QVBoxLayout;
class Card;
class EmptyState;

// 新建产品型号，对齐 frontend/src/views/ProductModelCreateView.vue。
class ProductModelPage : public PageWidget {
  Q_OBJECT

 public:
  explicit ProductModelPage(ApiClient *api, QWidget *parent = nullptr);
  void activate() override;
  void deactivate() override;

 private:
  struct ScriptTemplate {
    QString exec;
    QString pass;
    QString fail;
    int timeout = 120;
  };

  struct CaseWidgets {
    QCheckBox *check = nullptr;
    QWidget *cmdRow = nullptr;
    QLineEdit *exec = nullptr;
    QLineEdit *pass = nullptr;
    QLineEdit *fail = nullptr;
    QSpinBox *timeout = nullptr;
    bool prefilled = false;
  };

  struct SuffixSection {
    QString key;
    QString label;
    QCheckBox *enabled = nullptr;
    Card *card = nullptr;
    QCheckBox *all = nullptr;
    QLabel *count = nullptr;
    QMap<QString, CaseWidgets> cases;
  };

  void loadTemplates();
  void loadTestTypes();
  void buildSections(const QJsonArray &suffixes);
  void updateSectionState(const QString &key);
  void setAllCases(const QString &key, bool checked);
  void applyTemplate(CaseWidgets *widgets, const QString &caseName);
  void updatePreview();
  void copyExistingType(int index);
  void submit();

  QLineEdit *m_productName = nullptr;
  QLineEdit *m_displayLabel = nullptr;
  QLabel *m_preview = nullptr;
  QComboBox *m_copyType = nullptr;
  QVBoxLayout *m_typeSelectLayout = nullptr;
  QVBoxLayout *m_sectionsLayout = nullptr;
  QLabel *m_state = nullptr;
  QPushButton *m_submit = nullptr;

  QMap<QString, SuffixSection> m_sections;
  QMap<QString, ScriptTemplate> m_scriptTemplates;
  QStringList m_caseNames;
  bool m_templatesLoaded = false;
  bool m_typesLoaded = false;
  bool m_busy = false;
};
