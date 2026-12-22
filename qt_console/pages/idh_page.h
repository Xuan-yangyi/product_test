#pragma once

#include "pages/page_widget.h"

#include <QJsonObject>

class DataTable;
class EmptyState;
class QCheckBox;
class QComboBox;
class QGridLayout;
class QLabel;
class QLineEdit;
class QPushButton;
class QSpinBox;
class StatusTag;

// IDH 工单页（对齐 frontend/src/views/IdhWorkOrderView.vue）：
// 协同平台配置、拉取工单/号段/导入/释放/回填，以及待回传队列。
class IdhPage : public PageWidget {
  Q_OBJECT

 public:
  explicit IdhPage(ApiClient *api, QWidget *parent = nullptr);
  void activate() override;
  void deactivate() override;

 private:
  QWidget *buildConfigCard();
  QWidget *buildOrderCard();
  QWidget *buildOutboxCard();

  void loadConfig();
  void applyConfig(const QJsonObject &config);
  void saveConfig();
  void fetchOrder();
  void previewSegment();
  void importSns();
  void releasePool();
  void fillResults();
  void loadOutbox();
  void retryOutbox();

  void populateOrder(const QJsonObject &order);
  void setSegment(const QJsonObject &data);
  void updateButtonState();

  // 配置
  QLineEdit *m_baseUrl = nullptr;
  QLineEdit *m_woNo = nullptr;
  QLineEdit *m_testCode = nullptr;
  QComboBox *m_line = nullptr;
  QCheckBox *m_autoFill = nullptr;
  QCheckBox *m_partitionEnabled = nullptr;
  QCheckBox *m_autoRelease = nullptr;
  QCheckBox *m_enabled = nullptr;
  QSpinBox *m_index = nullptr;
  QSpinBox *m_total = nullptr;
  QSpinBox *m_segmentSize = nullptr;
  QPushButton *m_save = nullptr;
  bool m_testCodeSet = false;

  // 工单
  QPushButton *m_fetch = nullptr;
  QPushButton *m_preview = nullptr;
  QPushButton *m_import = nullptr;
  QPushButton *m_release = nullptr;
  QPushButton *m_fill = nullptr;
  QWidget *m_orderEmpty = nullptr;
  QWidget *m_orderBody = nullptr;
  QGridLayout *m_orderGrid = nullptr;
  QLabel *m_material = nullptr;
  QLabel *m_segment = nullptr;
  QLabel *m_snTitle = nullptr;
  QLabel *m_fillResult = nullptr;
  DataTable *m_snTable = nullptr;
  QJsonObject m_order;

  // 待回传
  DataTable *m_outboxTable = nullptr;
  StatusTag *m_outboxTag = nullptr;
  EmptyState *m_outboxEmpty = nullptr;
  QPushButton *m_outboxRefresh = nullptr;
  QPushButton *m_retry = nullptr;
  int m_outboxPending = 0;
};
