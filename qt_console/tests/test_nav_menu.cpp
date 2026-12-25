#include <QPushButton>
#include <QSettings>
#include <QtTest>

#include "ui/nav_menu.h"
#include "ui/theme.h"

class TestNavMenu : public QObject {
  Q_OBJECT

 private slots:
  void initTestCase() {
    QSettings settings(QStringLiteral("product-test"),
                       QStringLiteral("qt-console"));
    settings.setValue(QStringLiteral("ui/nav_collapsed"), false);
    settings.sync();
  }

  void widthAndCollapse() {
    NavMenu nav;
    QCOMPARE(nav.width(), Theme::NavWidth);
    nav.setCollapsed(true);
    QCOMPARE(nav.width(), Theme::NavCollapsedWidth);
    nav.setCollapsed(false);
    QCOMPARE(nav.width(), Theme::NavWidth);
  }

  void groupsFollowProductLine() {
    NavMenu nav;
    nav.setProductLine(ProductLine::SM13);
    QCOMPARE(nav.findChildren<QPushButton *>(QStringLiteral("navItem")).size(),
             9);
    nav.setProductLine(ProductLine::Athena2);
    QCOMPARE(nav.findChildren<QPushButton *>(QStringLiteral("navItem")).size(),
             8);

    bool hasProduction = false;
    for (QPushButton *button :
         nav.findChildren<QPushButton *>(QStringLiteral("navItem"))) {
      if (button->property("navText").toString() ==
          QStringLiteral("生产测试")) {
        hasProduction = true;
      }
    }
    QVERIFY(!hasProduction);
  }

  void collapsedItemsAreIconOnly() {
    NavMenu nav;
    nav.setProductLine(ProductLine::SM13);
    nav.setCollapsed(true);
    for (QPushButton *button :
         nav.findChildren<QPushButton *>(QStringLiteral("navItem"))) {
      QVERIFY(button->text().isEmpty());
      QVERIFY(!button->icon().isNull());
    }
    nav.setCollapsed(false);
    for (QPushButton *button :
         nav.findChildren<QPushButton *>(QStringLiteral("navItem"))) {
      QVERIFY(!button->text().isEmpty());
    }
  }
};

QTEST_MAIN(TestNavMenu)
#include "test_nav_menu.moc"
