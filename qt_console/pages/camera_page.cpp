#include "pages/camera_page.h"

#include "ui/widgets.h"

#include <QVBoxLayout>

CameraPage::CameraPage(ApiClient *api, QWidget *parent)
    : PageWidget(api, parent) {
  auto *layout = new QVBoxLayout(this);
  layout->setContentsMargins(20, 20, 20, 20);
  layout->setSpacing(16);
  layout->addWidget(new PageHeader(QStringLiteral("调机预览"), this));

  auto *card = new Card(QStringLiteral("开发中"), this);
  m_content = card;
  card->addWidget(
      new EmptyState(QStringLiteral("该页面正在迁移 main 主线功能"), card));
  layout->addWidget(card, 1);
}

void CameraPage::activate() { refresh(); }

void CameraPage::deactivate() {}

void CameraPage::refresh() {}
