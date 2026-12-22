#include <QApplication>
#include <QCommandLineOption>
#include <QCommandLineParser>

#include "main_window.h"

int main(int argc, char *argv[]) {
  QApplication app(argc, argv);
  QCoreApplication::setApplicationName(QStringLiteral("product-test-console"));
  QCoreApplication::setApplicationVersion(QStringLiteral("0.1"));
  QCoreApplication::setOrganizationName(QStringLiteral("product-test"));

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
  parser.process(app);

  MainWindow window(parser.value(apiOption));
  if (parser.isSet(windowedOption))
    window.show();
  else
    window.showFullScreen();
  return app.exec();
}
