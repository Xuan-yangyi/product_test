#pragma once

#include "pages/page_widget.h"
#include "ui/product_line.h"

#include <QVector>
#include <QWidget>

class QButtonGroup;
class QLabel;
class QPushButton;
class QToolButton;
class QVBoxLayout;

// Left navigation, 216px wide (72px collapsed), mirrors
// frontend/src/components/NavMenu.vue: brand + grouped routes + footer.
class NavMenu : public QWidget {
  Q_OBJECT

 public:
  explicit NavMenu(QWidget *parent = nullptr);

  void setCurrent(Route route);
  void setProductLine(ProductLine line);
  ProductLine productLine() const { return m_line; }
  bool isCollapsed() const { return m_collapsed; }

 public slots:
  void setCollapsed(bool collapsed);
  void toggleCollapsed() { setCollapsed(!m_collapsed); }

 signals:
  void routeSelected(Route route);
  void productLineChanged(ProductLine line);

 private:
  void rebuildItems();
  void clearItems();
  void applyCollapsedState();
  void addGroupLabel(const QString &text);
  void addItem(Route route, const QString &label);

  QLabel *m_brandDot = nullptr;
  QToolButton *m_lineButton = nullptr;
  QLabel *m_subtitle = nullptr;
  QWidget *m_itemsHost = nullptr;
  QVBoxLayout *m_itemsLayout = nullptr;
  QButtonGroup *m_group = nullptr;
  QVector<QLabel *> m_groupLabels;
  QLabel *m_version = nullptr;
  QPushButton *m_collapseButton = nullptr;
  ProductLine m_line = ProductLine::SM13;
  Route m_current = Route::Production;
  bool m_collapsed = false;
};
