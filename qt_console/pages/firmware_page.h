#pragma once

#include "pages/page_widget.h"

#include <QJsonObject>

class QCheckBox;
class QComboBox;
class QLabel;
class QLineEdit;
class QPushButton;
class QTableWidget;

// 固件升级页（对齐 web /firmware）：
// 池列表（identity 徽标/原因/已应用）、校验/背书/应用、烧录配置、清理。
class FirmwarePage : public PageWidget {
  Q_OBJECT

 public:
  explicit FirmwarePage(ApiClient *api, QWidget *parent = nullptr);
  void activate() override;
  void deactivate() override;
  void onProductLineChanged(ProductLine line) override;

 private:
  QString lineId() const;
  void load();
  void loadFeature();
  void renderState(const QJsonObject &state);
  void dryRun(const QString &version);
  void attest(const QString &version);
  void applyVersion(const QString &version);
  void saveConfig();
  void cleanRoot();
  void setBusy(bool busy);
  void showDetail(const QJsonObject &doc, const QString &fallback,
                  bool ok);

  QComboBox *m_line = nullptr;
  QCheckBox *m_feature = nullptr;
  QLabel *m_status = nullptr;
  QTableWidget *m_table = nullptr;
  QCheckBox *m_flash = nullptr;
  QComboBox *m_version = nullptr;
  QCheckBox *m_allow = nullptr;
  QLineEdit *m_reason = nullptr;
  QLineEdit *m_operator = nullptr;
  QPushButton *m_refresh = nullptr;
  QPushButton *m_save = nullptr;
  QPushButton *m_clean = nullptr;
  QJsonObject m_state;
  bool m_active = false;
  bool m_busy = false;
};
