#include <QApplication>
#include <QCommandLineOption>
#include <QCommandLineParser>

#include "main_window.h"
#include "ui/theme.h"

int main(int argc, char *argv[]) {
  QApplication app(argc, argv);
  QCoreApplication::setApplicationName(QStringLiteral("product-test-console"));
  QCoreApplication::setApplicationVersion(QStringLiteral("0.2"));
  QCoreApplication::setOrganizationName(QStringLiteral("product-test"));

  Theme::apply(app);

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
  parser.process(app);

  MainWindow window(parser.value(apiOption));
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
  if (parser.isSet(windowedOption))
    window.show();
  else
    window.showFullScreen();
  return app.exec();
}
