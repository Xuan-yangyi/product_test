#pragma once

#include "pages/page_widget.h"

#include <QJsonDocument>

class ApiClient;
class DataTable;
class QComboBox;
class QDateEdit;
class QLabel;
class QLineEdit;
class QPushButton;
class QTabWidget;
class QWidget;

// OEM 数据页（对齐 frontend/src/views/OemPoolView.vue）：
// SN 号池 / MAC 号池 / SN↔MAC 绑定关系三个 tab，按产品线隔离。
class OemPage : public PageWidget {
  Q_OBJECT

 public:
  explicit OemPage(ApiClient *api, QWidget *parent = nullptr);
  void activate() override;
  void deactivate() override;
  void onProductLineChanged(ProductLine line) override;

 private:
  struct PoolUi {
    QWidget *page = nullptr;
    DataTable *table = nullptr;
    QLineEdit *search = nullptr;
    QLineEdit *importBatch = nullptr;
    QComboBox *status = nullptr;
    QComboBox *batch = nullptr;
    QLabel *counts = nullptr;
    QLabel *hint = nullptr;
    QPushButton *refresh = nullptr;
  };

  QWidget *buildPoolTab(const QString &kind, PoolUi *ui);
  QWidget *buildBindingsTab();

  void loadTab(int index, bool force = true);
  void loadPool(const QString &kind);
  void loadBindings();
  void importCsv(const QString &kind);
  void importFromDir(const QString &kind);
  void handleImportResult(const QString &kind, const QString &prefix,
                          const QJsonDocument &doc, bool ok,
                          const QString &error);
  void setLine(const QString &line, bool reload);
  void updateLineLabel();

  PoolUi m_sn;
  PoolUi m_mac;
  QTabWidget *m_tabs = nullptr;
  QLabel *m_lineLabel = nullptr;

  QLineEdit *m_bindSearch = nullptr;
  QDateEdit *m_bindStart = nullptr;
  QDateEdit *m_bindEnd = nullptr;
  DataTable *m_bindTable = nullptr;
  QLabel *m_bindHint = nullptr;

  QString m_line = QStringLiteral("SE13");
  // Tabs are loaded lazily: opening the page used to fire SN + MAC + bindings
  // at once and froze the GUI while ~4800 cells were inserted.
  bool m_dirty[3] = {true, true, true};
};
