/*
 * product-test UI kiosk
 *
 * Minimal Qt WebEngine wrapper for the existing Vue product-test UI.
 * It intentionally keeps the backend and frontend unchanged: the kiosk only
 * displays http://127.0.0.1:8099/ full-screen on the HDMI output.
 *
 * Build:
 *   cmake -S . -B build
 *   cmake --build build -j
 *
 * Run:
 *   ./build/product-test-ui
 *   ./build/product-test-ui --url 'http://127.0.0.1:8099/#/production'
 *
 * Escape hatch:
 *   F5 / Ctrl+R       reload page
 *   Ctrl+Alt+Q        quit kiosk
 */

#include <QApplication>
#include <QCommandLineOption>
#include <QCommandLineParser>
#include <QContextMenuEvent>
#include <QDir>
#include <QKeySequence>
#include <QShortcut>
#include <QStandardPaths>
#include <QTimer>
#include <QUrl>
#include <QWebEnginePage>
#include <QWebEngineProfile>
#include <QWebEngineSettings>
#include <QWebEngineView>

#include <unistd.h>

class KioskWebView : public QWebEngineView {
 public:
  using QWebEngineView::QWebEngineView;

 protected:
  // A kiosk should never expose the Chromium right-click menu.
  void contextMenuEvent(QContextMenuEvent *event) override { event->ignore(); }
};

static QString defaultCacheDir() {
  QString dir = qEnvironmentVariable("PT_KIOSK_CACHE");
  if (dir.isEmpty()) {
    const QString base =
        QStandardPaths::writableLocation(QStandardPaths::CacheLocation);
    dir = (base.isEmpty() ? QStringLiteral("/tmp") : base) +
          QStringLiteral("/product-test-kiosk");
  }
  return dir;
}

int main(int argc, char *argv[]) {
  // Qt WebEngine needs a shared OpenGL context.  Set this before QApplication.
  QCoreApplication::setAttribute(Qt::AA_ShareOpenGLContexts);

  // Qt WebEngine refuses to start as root unless the sandbox is disabled.
  // The systemd unit normally runs as the unprivileged linaro user, but this
  // keeps a manual root launch useful for bring-up/debugging.
  if (geteuid() == 0 && qEnvironmentVariableIsEmpty("QTWEBENGINE_DISABLE_SANDBOX"))
    qputenv("QTWEBENGINE_DISABLE_SANDBOX", "1");

  QApplication app(argc, argv);
  QCoreApplication::setApplicationName(QStringLiteral("product-test-ui"));
  QCoreApplication::setApplicationVersion(QStringLiteral("1.0"));
  QCoreApplication::setOrganizationName(QStringLiteral("product-test"));

  QCommandLineParser parser;
  parser.setApplicationDescription(
      QStringLiteral("Product-test HDMI kiosk (Qt WebEngine wrapper)"));
  parser.addHelpOption();
  parser.addVersionOption();

  QCommandLineOption urlOption(
      QStringList{QStringLiteral("u"), QStringLiteral("url")},
      QStringLiteral("URL to display"),
      QStringLiteral("url"),
      qEnvironmentVariable("PT_KIOSK_URL",
                           QStringLiteral("http://127.0.0.1:8099/#/production")));
  parser.addOption(urlOption);

  QCommandLineOption windowedOption(
      QStringLiteral("windowed"),
      QStringLiteral("Run in a normal window instead of full-screen"));
  parser.addOption(windowedOption);

  parser.process(app);

  const QUrl url(parser.value(urlOption));
  if (!url.isValid() || url.scheme().isEmpty()) {
    qCritical("invalid kiosk URL: %s", qPrintable(parser.value(urlOption)));
    return 2;
  }

  const QString cacheDir = defaultCacheDir();
  QDir().mkpath(cacheDir);
  QDir().mkpath(cacheDir + QStringLiteral("/storage"));

  // Keep profile/cache lifetime longer than the page/view below.
  QWebEngineProfile profile(QStringLiteral("product-test-kiosk"));
  profile.setCachePath(cacheDir);
  profile.setPersistentStoragePath(cacheDir + QStringLiteral("/storage"));
  profile.setHttpCacheType(QWebEngineProfile::DiskHttpCache);
  profile.setPersistentCookiesPolicy(QWebEngineProfile::AllowPersistentCookies);

  KioskWebView view;
  QWebEnginePage page(&profile, &view);
  view.setPage(&page);
  view.setContextMenuPolicy(Qt::NoContextMenu);
  view.setWindowFlags(Qt::Window | Qt::FramelessWindowHint);
  view.setCursor(Qt::ArrowCursor);

  QWebEngineSettings *settings = page.settings();
  settings->setAttribute(QWebEngineSettings::JavascriptEnabled, true);
  settings->setAttribute(QWebEngineSettings::LocalStorageEnabled, true);
  settings->setAttribute(QWebEngineSettings::JavascriptCanOpenWindows, false);
  settings->setAttribute(QWebEngineSettings::FullScreenSupportEnabled, true);
  settings->setAttribute(QWebEngineSettings::PlaybackRequiresUserGesture, false);
  settings->setAttribute(QWebEngineSettings::ShowScrollBars, false);

  // If the backend is still starting (or was restarted), keep retrying instead
  // of leaving a white screen on the operator display.
  QObject::connect(&view, &QWebEngineView::loadFinished, &view,
                   [&view, url](bool ok) {
                     if (!ok) {
                       qWarning("kiosk load failed, retry in 3s: %s",
                                qPrintable(url.toString()));
                       QTimer::singleShot(3000, &view,
                                          [&view, url]() { view.load(url); });
                     }
                   });

  // Chromium renderer crash: reload rather than showing a dead page.
  QObject::connect(
      &page, &QWebEnginePage::renderProcessTerminated, &view,
      [&view, url](QWebEnginePage::RenderProcessTerminationStatus status,
                   int exitCode) {
        qWarning("kiosk renderer terminated (status=%d, code=%d), reloading",
                 static_cast<int>(status), exitCode);
        QTimer::singleShot(1000, &view, [&view, url]() { view.load(url); });
      });

  QShortcut reloadShortcut(QKeySequence::Refresh, &view);
  QObject::connect(&reloadShortcut, &QShortcut::activated, &view,
                   [&view, url]() { view.load(url); });

  QShortcut quitShortcut(QKeySequence(QStringLiteral("Ctrl+Alt+Q")), &view);
  QObject::connect(&quitShortcut, &QShortcut::activated, &app,
                   &QApplication::quit);

  qInfo("kiosk URL: %s", qPrintable(url.toString()));
  qInfo("kiosk cache: %s", qPrintable(cacheDir));

  view.resize(1920, 1080);
  view.load(url);
  if (parser.isSet(windowedOption))
    view.show();
  else
    view.showFullScreen();

  return app.exec();
}
