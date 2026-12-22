#pragma once

#include "pages/page_widget.h"
#include "ui/product_line.h"

#include <QHash>
#include <QJsonObject>
#include <QMainWindow>

class ApiClient;
class NavMenu;
class PageWidget;
class QStackedWidget;
class StatusBar;

// Application shell: 200px navigation + 36px status bar + page stack.
class MainWindow : public QMainWindow {
  Q_OBJECT

 public:
  explicit MainWindow(const QString &apiBase, QWidget *parent = nullptr);
  ~MainWindow() override;

  void goTo(Route route, const QJsonObject &params = QJsonObject());

 private:
  void buildUi();
  void registerPage(Route route, PageWidget *page);
  void applyProductLine(ProductLine line);
  void restoreSession();
  void saveSession();

  ApiClient *m_api = nullptr;
  NavMenu *m_nav = nullptr;
  StatusBar *m_status = nullptr;
  QStackedWidget *m_stack = nullptr;
  QHash<int, PageWidget *> m_pages;
  Route m_current = Route::Production;
  ProductLine m_productLine = ProductLine::SM13;
};
