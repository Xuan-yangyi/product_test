#include <QtTest>

#include "ui/theme.h"

class TestTheme : public QObject {
  Q_OBJECT

 private slots:
  void tokensMatchMain() {
    QCOMPARE(QString(Theme::BgPrimary), QString("#1a1a2e"));
    QCOMPARE(QString(Theme::BgSecondary), QString("#16213e"));
    QCOMPARE(QString(Theme::BgCard), QString("#0f3460"));
    QCOMPARE(QString(Theme::Border), QString("#2a2a4a"));
    QCOMPARE(QString(Theme::Accent), QString("#409eff"));
    QCOMPARE(QString(Theme::Success), QString("#67c23a"));
    QCOMPARE(QString(Theme::Warning), QString("#e6a23c"));
    QCOMPARE(QString(Theme::Danger), QString("#f56c6c"));
    QCOMPARE(QString(Theme::Info), QString("#909399"));
    QCOMPARE(QString(Theme::TextPrimary), QString("#e0e0e0"));
    QCOMPARE(QString(Theme::TextSecondary), QString("#b9c6de"));
  }

  void shellMetricsMatchMain() {
    QCOMPARE(Theme::NavWidth, 216);
    QCOMPARE(Theme::NavCollapsedWidth, 80);
    QCOMPARE(Theme::StatusBarHeight, 36);
    QCOMPARE(Theme::ContentPadding, 20);
    QCOMPARE(Theme::CardRadius, 4);
  }

  void styleSheetContainsCoreRules() {
    const QString qss = Theme::styleSheet();
    QVERIFY(qss.contains(QStringLiteral("QTableWidget")));
    QVERIFY(qss.contains(QStringLiteral("#0f3460")));
    QVERIFY(qss.contains(QStringLiteral("#409eff")));
    QVERIFY(qss.contains(QStringLiteral("QPushButton#primary")));
    QVERIFY(qss.contains(QStringLiteral("QLabel#pageTitle")));
  }
};

QTEST_APPLESS_MAIN(TestTheme)
#include "test_theme.moc"
