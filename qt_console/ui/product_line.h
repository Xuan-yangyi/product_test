#pragma once

#include <QString>

// Product lines match the main Vue console store
// (frontend/src/stores/productLine.ts).
enum class ProductLine { Athena2, X2, SM13 };

QString productLineKey(ProductLine line);
QString productLineLabel(ProductLine line);
ProductLine productLineFromKey(const QString &key);

ProductLine loadProductLine();
void saveProductLine(ProductLine line);
