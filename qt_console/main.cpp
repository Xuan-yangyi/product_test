#include <QApplication>
#include <QCommandLineOption>
#include <QCommandLineParser>
#include <QDir>
#include <QEventLoop>
#include <QScreen>
#include <QElapsedTimer>
#include <QTimer>

#include "main_window.h"
#include "ui/crash_guard.h"
#include "ui/theme.h"

int main(int argc, char *argv[]) {
  // Render at the panel's native resolution while keeping the 1920x1080
  // logical layout (the service sets QT_SCALE_FACTOR=1.3333 on a 2560x1440
  // mode).  Without this the 1440p panel upscales a 1080p framebuffer and
  // the whole UI looks soft.
  QApplication::setAttribute(Qt::AA_EnableHighDpiScaling);
  QApplication app(argc, argv);
  QCoreApplication::setApplicationName(QStringLiteral("product-test-console"));
  QCoreApplication::setApplicationVersion(QStringLiteral("0.2"));
  QCoreApplication::setOrganizationName(QStringLiteral("product-test"));

  // 崩溃兜底：捕获 SIGSEGV/SIGBUS 等，先写崩溃日志再重新 raise 触发 core。
  CrashGuard::install();
  CrashGuard::recordAction(QStringLiteral("console start v%1")
                               .arg(QCoreApplication::applicationVersion()));

  Theme::apply(app);

  if (auto *screen = QGuiApplication::primaryScreen()) {
    qInfo() << "Qt screen" << screen->geometry() << "available"
            << screen->availableGeometry() << "dpr"
            << screen->devicePixelRatio() << "dpi"
            << screen->logicalDotsPerInch();
  }

  QCommandLineParser parser;
  parser.setApplicationDescription(
      QStringLiteral("Native Qt production-test console"));
  parser.addHelpOption();
  parser.addVersionOption();

  QCommandLineOption apiOption(
      QStringList{QStringLiteral("a"), QStringLiteral("api")},
      QStringLiteral("REST API base URL"), QStringLiteral("url"),
      qEnvironmentVariable("PT_CONSOLE_API",
                           QStringLiteral("http://127.0.0.1:8099/api/v1")));
  parser.addOption(apiOption);

  QCommandLineOption windowedOption(
      QStringLiteral("windowed"),
      QStringLiteral("Run in a window instead of full-screen"));
  parser.addOption(windowedOption);

  QCommandLineOption routeOption(
      QStringLiteral("route"),
      QStringLiteral("Initial page (production, aging, interface-test, ...)"),
      QStringLiteral("name"));
  parser.addOption(routeOption);

  QCommandLineOption sizeOption(
      QStringLiteral("size"),
      QStringLiteral("Window size WxH (layout check without a display)"),
      QStringLiteral("WxH"));
  parser.addOption(sizeOption);

  QCommandLineOption screenshotOption(
      QStringLiteral("screenshot"),
      QStringLiteral("Render every main page into PNGs in <dir> and exit"),
      QStringLiteral("dir"));
  parser.addOption(screenshotOption);
  parser.process(app);

  MainWindow window(parser.value(apiOption));
  if (parser.isSet(sizeOption)) {
    const QStringList parts = parser.value(sizeOption).split(QLatin1Char('x'));
    if (parts.size() == 2) {
      const int width = parts.at(0).toInt();
      const int height = parts.at(1).toInt();
      if (width >= 640 && height >= 360) window.resize(width, height);
    }
  }
  if (parser.isSet(routeOption)) {
    const QString name = parser.value(routeOption);
    for (int value = static_cast<int>(Route::Production);
         value <= static_cast<int>(Route::AiReport); ++value) {
      const Route route = static_cast<Route>(value);
      if (routeKey(route) == name) {
        window.goTo(route);
        break;
      }
    }
  }
  if (parser.isSet(screenshotOption)) {
    const QString dir = parser.value(screenshotOption);
    QDir().mkpath(dir);
    window.show();
    const Route routes[] = {
        Route::Production, Route::Aging,  Route::InterfaceTest,
        Route::Results,    Route::Oem,    Route::SnCapture,
        Route::Camera,     Route::Idh,    Route::Config,
        Route::Devices,    Route::ProductModel};
    for (Route route : routes) {
      window.goTo(route);
      QEventLoop loop;
      QTimer::singleShot(900, &loop, &QEventLoop::quit);
      loop.exec();
      window.grab().save(
          QStringLiteral("%1/%2.png").arg(dir, routeKey(route)));
    }
    return 0;
  }
  // Field diagnostics: PT_GUI_PROBE logs event-loop stalls, PT_AUTO_PAGE
  // navigates to a page a few seconds after startup (no keyboard needed).
  QElapsedTimer probeClock;
  qint64 probeLast = 0;
  if (qEnvironmentVariableIsSet("PT_GUI_PROBE")) {
    probeClock.start();
    auto *heartbeat = new QTimer(&app);
    QObject::connect(heartbeat, &QTimer::timeout, &app, [&probeClock, &probeLast]() {
      const qint64 now = probeClock.elapsed();
      const qint64 gap = now - probeLast;
      probeLast = now;
      if (gap > 100) qInfo() << "GUI stall" << gap << "ms";
    });
    heartbeat->start(20);
  }
  const QString autoPage = qEnvironmentVariable("PT_AUTO_PAGE");
  bool autoDelayOk = false;
  int autoDelay = qEnvironmentVariableIntValue("PT_AUTO_DELAY_MS", &autoDelayOk);
  if (!autoDelayOk || autoDelay <= 0) autoDelay = 4000;
  if (!autoPage.isEmpty()) {
    QTimer::singleShot(autoDelay, &window, [&window, autoPage]() {
      for (int value = static_cast<int>(Route::Production);
           value <= static_cast<int>(Route::AiReport); ++value) {
        const Route route = static_cast<Route>(value);
        if (routeKey(route) != autoPage) continue;
        QElapsedTimer timer;
        timer.start();
        window.goTo(route);
        qInfo() << "AUTO goTo" << autoPage << "returned in" << timer.elapsed()
                << "ms";
        break;
      }
    });
  }

  if (parser.isSet(windowedOption))
    window.show();
  else
    window.showFullScreen();
  return app.exec();
}
