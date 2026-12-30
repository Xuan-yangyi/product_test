#include "main_window.h"

#include "api_client.h"
#include "pages/aging_page.h"
#include "pages/ai_report_page.h"
#include "pages/camera_page.h"
#include "pages/config_page.h"
#include "pages/firmware_page.h"
#include "pages/device_page.h"
#include "pages/idh_page.h"
#include "pages/interface_page.h"
#include "pages/oem_page.h"
#include "pages/product_model_page.h"
#include "pages/production_page.h"
#include "pages/result_detail_page.h"
#include "pages/results_page.h"
#include "pages/sn_capture_page.h"
#include "ui/crash_guard.h"
#include "ui/nav_menu.h"
#include "ui/platform_shell_dialog.h"
#include "ui/serial_monitor_dialog.h"
#include "ui/status_bar.h"
#include "ui/widgets.h"

#include <QAction>
#include <QGuiApplication>
#include <QHBoxLayout>
#include <QMenu>
#include <QMenuBar>
#include <QScreen>
#include <QSettings>
#include <QStackedWidget>
#include <QVBoxLayout>

MainWindow::MainWindow(const QString &apiBase, QWidget *parent)
    : QMainWindow(parent), m_api(new ApiClient(apiBase, this)) {
  setWindowTitle(QStringLiteral("Product Test 原生控制台"));
  // The logical layout is 1920x1080; run_console.sh sets QT_SCALE_FACTOR
  // from the panel resolution so any screen keeps the same apparent size.
  QSize available(1920, 1080);
  if (auto *screen = QGuiApplication::primaryScreen())
    available = screen->availableGeometry().size();
  resize(available);
  // 小屏时最小尺寸不能超过可用区域，否则窗口会被裁掉。
  setMinimumSize(qMin(1280, available.width()), qMin(720, available.height()));

  buildUi();
  restoreSession();
}

MainWindow::~MainWindow() {
  if (auto *page = m_pages.value(static_cast<int>(m_current))) {
    page->deactivate();
  }
}

void MainWindow::buildUi() {
  auto *central = new QWidget(this);
  auto *root = new QHBoxLayout(central);
  root->setContentsMargins(0, 0, 0, 0);
  root->setSpacing(0);

  m_nav = new NavMenu(central);
  root->addWidget(m_nav);

  auto *mainArea = new QWidget(central);
  auto *mainLayout = new QVBoxLayout(mainArea);
  mainLayout->setContentsMargins(0, 0, 0, 0);
  mainLayout->setSpacing(0);

  m_status = new StatusBar(m_api, mainArea);
  mainLayout->addWidget(m_status);

  m_stack = new QStackedWidget(mainArea);
  mainLayout->addWidget(m_stack, 1);

  root->addWidget(mainArea, 1);
  setCentralWidget(central);

  registerPage(Route::Production, new ProductionPage(m_api, this));
  registerPage(Route::Aging, new AgingPage(m_api, this));
  registerPage(Route::InterfaceTest, new InterfacePage(m_api, this));
  registerPage(Route::Results, new ResultsPage(m_api, this));
  registerPage(Route::ResultDetail, new ResultDetailPage(m_api, this));
  registerPage(Route::Oem, new OemPage(m_api, this));
  registerPage(Route::SnCapture, new SnCapturePage(m_api, this));
  registerPage(Route::Camera, new CameraPage(m_api, this));
  registerPage(Route::Idh, new IdhPage(m_api, this));
  registerPage(Route::Config, new ConfigPage(m_api, this));
  registerPage(Route::Firmware, new FirmwarePage(m_api, this));
  registerPage(Route::Devices, new DevicePage(m_api, this));
  registerPage(Route::ProductModel, new ProductModelPage(m_api, this));
  registerPage(Route::AiReport, new AiReportPage(m_api, this));

  connect(m_nav, &NavMenu::routeSelected, this,
          [this](Route route) { goTo(route); });
  connect(m_nav, &NavMenu::productLineChanged, this,
          [this](ProductLine line) {
            m_productLine = line;
            applyProductLine(line);
          });

  // 平台终端入口：顶部菜单「工具 → 平台终端」（不占用导航页）。
  auto *toolsMenu = menuBar()->addMenu(QStringLiteral("工具"));
  toolsMenu->setObjectName(QStringLiteral("toolsMenu"));
  auto *shellAction = toolsMenu->addAction(QStringLiteral("平台终端"));
  shellAction->setObjectName(QStringLiteral("platformShellAction"));
  connect(shellAction, &QAction::triggered, this,
          &MainWindow::openPlatformShell);
  auto *serialAction = toolsMenu->addAction(QStringLiteral("串口监视"));
  serialAction->setObjectName(QStringLiteral("serialMonitorAction"));
  connect(serialAction, &QAction::triggered, this,
          &MainWindow::openSerialMonitor);
}

void MainWindow::openSerialMonitor() {
  if (m_serialMonitor) {
    m_serialMonitor->show();
    m_serialMonitor->raise();
    m_serialMonitor->activateWindow();
    return;
  }
  m_serialMonitor = new SerialMonitorDialog(m_api, this);
  m_serialMonitor->setAttribute(Qt::WA_DeleteOnClose);
  connect(m_serialMonitor, &QObject::destroyed, this,
          [this]() { m_serialMonitor = nullptr; });
  m_serialMonitor->show();
}

void MainWindow::openPlatformShell() {
  if (m_shell) {
    m_shell->show();
    m_shell->raise();
    m_shell->activateWindow();
    return;
  }
  m_shell = new PlatformShellDialog(QString(), QString(), QStringLiteral("/data/product_test"), this);
  m_shell->setAttribute(Qt::WA_DeleteOnClose);
  connect(m_shell, &QObject::destroyed, this, [this]() { m_shell = nullptr; });
  m_shell->show();
}

void MainWindow::registerPage(Route route, PageWidget *page) {
  m_pages.insert(static_cast<int>(route), page);
  m_stack->addWidget(page);
  connect(page, &PageWidget::statusMessage, this,
          [this](const QString &text, bool error) {
            m_status->setMessage(text, error);
            Toast::show(m_stack->currentWidget(), text, error);
          });
  connect(page, &PageWidget::navigate, this,
          [this](Route target, const QJsonObject &params) {
            goTo(target, params);
          });
}

void MainWindow::goTo(Route route, const QJsonObject &params) {
  // SM13 主入口 = 接口循环（产测码）：不依赖 SOC 串口，刷机由 U-Boot 自动 TFTP 完成。
  // 产测循环（Route::Production）保留为高级入口，不再作为默认页。
  QJsonObject effective = params;
  if (route == Route::Production && m_productLine != ProductLine::SM13) {
    route = Route::InterfaceTest;
  }
  // 「软件升级」不是独立页：打开配置管理并切到 OTA tab。
  if (route == Route::Software) {
    if (auto *cfg = qobject_cast<ConfigPage *>(
            m_pages.value(static_cast<int>(Route::Config))))
      cfg->showOtaDialog();
    m_nav->setCurrent(Route::Software);
    return;
  }
  const Route navRoute = route;
  auto *page = m_pages.value(static_cast<int>(route));
  if (!page) return;

  if (auto *previous = m_pages.value(static_cast<int>(m_current))) {
    if (previous != page) previous->deactivate();
  }

  m_current = route;
  CrashGuard::setPage(routeKey(route));
  page->setParams(effective);
  m_stack->setCurrentWidget(page);
  m_nav->setCurrent(navRoute);
  page->activate();
  saveSession();
}

void MainWindow::applyProductLine(ProductLine line) {
  m_productLine = line;
  m_nav->setProductLine(line);
  // Every page must see the new line, not only the one currently visible.
  for (PageWidget *page : m_pages) {
    page->onProductLineChanged(line);
  }
  if (line != ProductLine::SM13 && m_current == Route::Production) {
    goTo(Route::InterfaceTest);
  }
}

void MainWindow::restoreSession() {
  m_productLine = loadProductLine();
  m_nav->setProductLine(m_productLine);

  QSettings settings(QStringLiteral("product-test"),
                     QStringLiteral("qt-console"));
  const QString saved =
      settings.value(QStringLiteral("ui/last_route")).toString();

  // SM13 默认落在接口循环；产测循环只在用户显式保存过时才恢复。
  Route route = Route::InterfaceTest;
  for (int value = static_cast<int>(Route::Production);
       value <= static_cast<int>(Route::Firmware); ++value) {
    const Route candidate = static_cast<Route>(value);
    if (routeKey(candidate) == saved) {
      route = candidate;
      break;
    }
  }
  // Detail pages need parameters and are never restored directly.
  if (route == Route::ResultDetail || route == Route::AiReport ||
      route == Route::ProductModel) {
    route = Route::Results;
  }
  if (m_productLine != ProductLine::SM13 && route == Route::Production) {
    route = Route::InterfaceTest;
  }
  m_current = route;
  goTo(route);
}

void MainWindow::saveSession() {
  QSettings settings(QStringLiteral("product-test"),
                     QStringLiteral("qt-console"));
  settings.setValue(QStringLiteral("ui/last_route"), routeKey(m_current));
  settings.sync();
}
