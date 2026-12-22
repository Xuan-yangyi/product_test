#include "ui/product_line.h"

#include <QSettings>

QString productLineKey(ProductLine line) {
  switch (line) {
    case ProductLine::Athena2:
      return QStringLiteral("Athena2");
    case ProductLine::X2:
      return QStringLiteral("X2");
    case ProductLine::SM13:
      return QStringLiteral("SM13");
  }
  return QStringLiteral("SM13");
}

QString productLineLabel(ProductLine line) {
  switch (line) {
    case ProductLine::Athena2:
      return QStringLiteral("Athena2 产测");
    case ProductLine::X2:
      return QStringLiteral("SE13 产测");
    case ProductLine::SM13:
      return QStringLiteral("SM13 产测");
  }
  return QStringLiteral("SM13 产测");
}

ProductLine productLineFromKey(const QString &key) {
  if (key == QStringLiteral("Athena2")) return ProductLine::Athena2;
  if (key == QStringLiteral("X2")) return ProductLine::X2;
  return ProductLine::SM13;
}

namespace {
QSettings settings() {
  return QSettings(QStringLiteral("product-test"),
                   QStringLiteral("qt-console"));
}
}  // namespace

ProductLine loadProductLine() {
  QSettings s = settings();
  return productLineFromKey(
      s.value(QStringLiteral("ui/product_line"), QStringLiteral("SM13"))
          .toString());
}

void saveProductLine(ProductLine line) {
  QSettings s = settings();
  s.setValue(QStringLiteral("ui/product_line"), productLineKey(line));
  s.sync();
}

QString interfaceTestType(ProductLine line) {
  switch (line) {
    case ProductLine::Athena2:
      return QStringLiteral("se9_interface_test");
    case ProductLine::X2:
      return QStringLiteral("se13_interface_test");
    case ProductLine::SM13:
      return QStringLiteral("sm13_interface_test");
  }
  return QStringLiteral("sm13_interface_test");
}

QString agingTestType(ProductLine line) {
  switch (line) {
    case ProductLine::Athena2:
      return QStringLiteral("se9_aging_test");
    case ProductLine::X2:
      return QStringLiteral("se13_aging_test");
    case ProductLine::SM13:
      return QStringLiteral("sm13_aging_test");
  }
  return QStringLiteral("sm13_aging_test");
}

QStringList defaultProfiles(ProductLine line) {
  switch (line) {
    case ProductLine::Athena2:
      return {QStringLiteral("SE9通用接口测试"),
              QStringLiteral("BM1688 EVB 通用接口测试"),
              QStringLiteral("SE9-16-BP1-18")};
    case ProductLine::X2:
      return {QStringLiteral("SE13 S64-A0-A3-10")};
    case ProductLine::SM13:
      return {QStringLiteral("SM13 S64-N3-83-10")};
  }
  return {};
}

QString oemLineKey(ProductLine line) {
  switch (line) {
    case ProductLine::Athena2:
      return QStringLiteral("A2");
    case ProductLine::X2:
      return QStringLiteral("SE13");
    case ProductLine::SM13:
      return QStringLiteral("SM13");
  }
  return QStringLiteral("SM13");
}
