#pragma once

#include "pages/page_widget.h"
#include "ui/product_line.h"

#include <QWidget>

class QButtonGroup;
class QToolButton;
class QVBoxLayout;

// Left navigation, 200px wide, mirrors frontend/src/components/NavMenu.vue.
class NavMenu : public QWidget {
  Q_OBJECT

 public:
  explicit NavMenu(QWidget *parent = nullptr);

  void setCurrent(Route route);
  void setProductLine(ProductLine line);
  ProductLine productLine() const { return m_line; }

 signals:
  void routeSelected(Route route);
  void productLineChanged(ProductLine line);

 private:
  void rebuildItems();

  QToolButton *m_lineButton = nullptr;
  QWidget *m_itemsHost = nullptr;
  QVBoxLayout *m_itemsLayout = nullptr;
  QButtonGroup *m_group = nullptr;
  ProductLine m_line = ProductLine::SM13;
  Route m_current = Route::Production;
};
