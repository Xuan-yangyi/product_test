#pragma once

#include "pages/page_widget.h"

#include <QJsonObject>

class QCheckBox;
class QComboBox;
class QLabel;
class QLineEdit;
class QPushButton;
class QTableWidget;
class QDialog;
class QTimer;
class QWidget;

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
  QString applyBlockedReason(const QString &version) const;
  QString deleteBlockedReason(const QJsonObject &item,
                              const QString &version) const;
  void applyLine(ProductLine line, bool reload);
  void setSupported(bool supported);
  void refreshDetailButton();
  void showPackageDetail();
  void load();
  void loadFeature();
  // 开关「启用固件版本管理」：PUT firmware/feature，成功后就地解锁/收敛页面。
  void setFeatureEnabled(bool on);
  void renderState(const QJsonObject &state);
  void dryRun(const QString &version);
  void attest(const QString &version);
  void applyVersion(const QString &version);
  void deleteVersion(const QString &version);
  void saveConfig();
  void cleanRoot();
  void openUsbImport();
  void openRemoteImport();
  void setBusy(bool busy);
  void showDetail(const QJsonObject &doc, const QString &fallback,
                  bool ok);

  QComboBox *m_line = nullptr;
  bool m_featureEnabled = true;
  QLabel *m_status = nullptr;
  QLabel *m_unsupported = nullptr;
  QLabel *m_hint = nullptr;
  QLabel *m_flashHint = nullptr;
  QCheckBox *m_featureToggle = nullptr;
  QTableWidget *m_table = nullptr;
  QWidget *m_advanced = nullptr;
  QPushButton *m_advancedToggle = nullptr;
  QCheckBox *m_flash = nullptr;
  QComboBox *m_version = nullptr;
  QCheckBox *m_allow = nullptr;
  QLineEdit *m_reason = nullptr;  // 仅用于弹窗内部
  QLineEdit *m_operator = nullptr;
  QCheckBox *m_operatorEdit = nullptr;
  QPushButton *m_refresh = nullptr;
  QPushButton *m_detail = nullptr;
  QPushButton *m_attest = nullptr;
  QPushButton *m_save = nullptr;
  QPushButton *m_clean = nullptr;
  QPushButton *m_usbImport = nullptr;
  QPushButton *m_remoteImport = nullptr;
  QJsonObject m_state;
  ProductLine m_productLine = ProductLine::SM13;
  bool m_supported = true;
  bool m_active = false;
  bool m_busy = false;
};
