#pragma once

#include <QString>
#include <QStringList>

// Product lines match the main Vue console store
// (frontend/src/stores/productLine.ts).
enum class ProductLine { Athena2, X2, SM13 };

QString productLineKey(ProductLine line);
QString productLineLabel(ProductLine line);
ProductLine productLineFromKey(const QString &key);

ProductLine loadProductLine();
void saveProductLine(ProductLine line);

// main/src/stores/productLine.ts equivalents used by the test pages.
QString interfaceTestType(ProductLine line);   // se9_/se13_/sm13_interface_test
QString agingTestType(ProductLine line);       // se9_/se13_/sm13_aging_test
QStringList defaultProfiles(ProductLine line);
QString oemLineKey(ProductLine line);          // A2 / SE13 / SM13
