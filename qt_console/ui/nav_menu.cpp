#include "ui/nav_menu.h"

#include "ui/theme.h"

#include <QAbstractButton>
#include <QAction>
#include <QButtonGroup>
#include <QHBoxLayout>
#include <QMenu>
#include <QPushButton>
#include <QToolButton>
#include <QVBoxLayout>

namespace {
struct NavEntry {
  Route route;
  const char *label;
  bool sm13Only;
};

const NavEntry kEntries[] = {
    // Main v2.1.17: 工单任务 is pinned above the product-line pages.
    {Route::Idh, "工单任务", false},
    {Route::Production, "生产测试", true},
    {Route::Aging, "老化测试", false},
    {Route::InterfaceTest, "接口测试", false},
    {Route::Results, "测试结果", false},
    {Route::Oem, "OEM 数据", false},
    {Route::SnCapture, "SN 抓拍", false},
    {Route::Camera, "调机预览", false},
    {Route::Config, "配置管理", false},
};
}  // namespace

NavMenu::NavMenu(QWidget *parent) : QWidget(parent) {
  setObjectName(QStringLiteral("navMenu"));
  setFixedWidth(Theme::NavWidth);

  auto *layout = new QVBoxLayout(this);
  layout->setContentsMargins(0, 0, 0, 0);
  layout->setSpacing(0);

  // Product-line dropdown, 56px tall.
  auto *logo = new QWidget(this);
  logo->setObjectName(QStringLiteral("navLogo"));
  logo->setFixedHeight(56);
  auto *logoLayout = new QHBoxLayout(logo);
  logoLayout->setContentsMargins(8, 0, 8, 0);
  logoLayout->setAlignment(Qt::AlignCenter);

  m_lineButton = new QToolButton(logo);
  m_lineButton->setObjectName(QStringLiteral("navLineButton"));
  m_lineButton->setPopupMode(QToolButton::InstantPopup);
  m_lineButton->setCursor(Qt::PointingHandCursor);

  auto *menu = new QMenu(m_lineButton);
  for (ProductLine line :
       {ProductLine::Athena2, ProductLine::X2, ProductLine::SM13}) {
    QAction *action = menu->addAction(productLineLabel(line));
    const QString key = productLineKey(line);
    connect(action, &QAction::triggered, this, [this, key]() {
      const ProductLine selected = productLineFromKey(key);
      if (selected == m_line) return;
      setProductLine(selected);
      saveProductLine(selected);
      emit productLineChanged(selected);
    });
  }
  m_lineButton->setMenu(menu);
  logoLayout->addWidget(m_lineButton);
  layout->addWidget(logo);

  m_itemsHost = new QWidget(this);
  m_itemsLayout = new QVBoxLayout(m_itemsHost);
  m_itemsLayout->setContentsMargins(0, 6, 0, 0);
  m_itemsLayout->setSpacing(0);
  m_itemsLayout->addStretch(1);
  layout->addWidget(m_itemsHost, 1);

  m_group = new QButtonGroup(this);
  m_group->setExclusive(true);
  connect(m_group, &QButtonGroup::idClicked, this, [this](int id) {
    emit routeSelected(static_cast<Route>(id));
  });

  setProductLine(loadProductLine());
}

void NavMenu::setProductLine(ProductLine line) {
  m_line = line;
  m_lineButton->setText(productLineLabel(line) + QStringLiteral("  ▾"));
  rebuildItems();
}

void NavMenu::rebuildItems() {
  // Remove previous item buttons (keep the trailing stretch).
  for (QAbstractButton *button : m_group->buttons()) {
    m_group->removeButton(button);
    button->deleteLater();
  }

  const int insertAt = m_itemsLayout->count() > 0
                           ? m_itemsLayout->count() - 1
                           : 0;
  int added = 0;
  for (const NavEntry &entry : kEntries) {
    if (entry.sm13Only && m_line != ProductLine::SM13) continue;
    auto *button = new QPushButton(QString::fromUtf8(entry.label), m_itemsHost);
    button->setObjectName(QStringLiteral("navItem"));
    button->setCheckable(true);
    button->setCursor(Qt::PointingHandCursor);
    button->setFixedHeight(46);
    m_group->addButton(button, static_cast<int>(entry.route));
    m_itemsLayout->insertWidget(insertAt + added, button);
    ++added;
  }

  // Keep the current selection highlighted if it is still visible.
  bool visible = false;
  for (QAbstractButton *button : m_group->buttons()) {
    if (m_group->id(button) == static_cast<int>(m_current)) {
      button->setChecked(true);
      visible = true;
      break;
    }
  }
  if (!visible && m_line != ProductLine::SM13) {
    m_current = Route::InterfaceTest;
    for (QAbstractButton *button : m_group->buttons()) {
      if (m_group->id(button) == static_cast<int>(Route::InterfaceTest)) {
        button->setChecked(true);
        break;
      }
    }
  }
}

void NavMenu::setCurrent(Route route) {
  m_current = route;
  for (QAbstractButton *button : m_group->buttons()) {
    if (m_group->id(button) == static_cast<int>(route)) {
      button->setChecked(true);
      return;
    }
  }
  // Route not present in the menu (detail pages): keep the parent entry lit.
  if (route == Route::ResultDetail || route == Route::AiReport) {
    for (QAbstractButton *button : m_group->buttons()) {
      if (m_group->id(button) == static_cast<int>(Route::Results)) {
        button->setChecked(true);
        break;
      }
    }
  }
}
