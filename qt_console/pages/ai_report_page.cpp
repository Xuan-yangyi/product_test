#include "pages/ai_report_page.h"

#include "ui/widgets.h"

#include <QVBoxLayout>

AiReportPage::AiReportPage(ApiClient *api, QWidget *parent)
    : PageWidget(api, parent) {
  auto *layout = new QVBoxLayout(this);
  layout->setContentsMargins(20, 20, 20, 20);
  layout->setSpacing(16);
  layout->addWidget(new PageHeader(QStringLiteral("AI 分析报告"), this));

  auto *card = new Card(QStringLiteral("开发中"), this);
  m_content = card;
  card->addWidget(
      new EmptyState(QStringLiteral("该页面正在迁移 main 主线功能"), card));
  layout->addWidget(card, 1);
}

void AiReportPage::activate() { refresh(); }

void AiReportPage::deactivate() {}

void AiReportPage::setParams(const QJsonObject &params) {
  Q_UNUSED(params)
}

void AiReportPage::refresh() {}
