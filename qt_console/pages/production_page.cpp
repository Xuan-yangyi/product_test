#include "pages/production_page.h"

#include "ui/widgets.h"

#include <QVBoxLayout>

ProductionPage::ProductionPage(ApiClient *api, QWidget *parent)
    : PageWidget(api, parent) {
  auto *layout = new QVBoxLayout(this);
  layout->setContentsMargins(20, 20, 20, 20);
  layout->setSpacing(16);
  layout->addWidget(new PageHeader(QStringLiteral("生产测试"), this));

  auto *card = new Card(QStringLiteral("开发中"), this);
  m_content = card;
  card->addWidget(
      new EmptyState(QStringLiteral("该页面正在迁移 main 主线功能"), card));
  layout->addWidget(card, 1);
}

void ProductionPage::activate() { refresh(); }

void ProductionPage::deactivate() {}

void ProductionPage::refresh() {}
