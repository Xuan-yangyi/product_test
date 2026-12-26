#include "ui/nav_menu.h"

#include "ui/theme.h"

#include <QAbstractButton>
#include <QAction>
#include <QButtonGroup>
#include <QCoreApplication>
#include <QDir>
#include <QFile>
#include <QFrame>
#include <QHBoxLayout>
#include <QIcon>
#include <QLabel>
#include <QMenu>
#include <QPainter>
#include <QPixmap>
#include <QPolygonF>
#include <QPushButton>
#include <QSettings>
#include <QStyle>
#include <QToolButton>
#include <QVBoxLayout>
#include <QtMath>

namespace {
struct NavEntry {
  Route route;
  const char *label;
};

const NavEntry kTest[] = {
    {Route::Aging, "老化测试"},
    {Route::InterfaceTest, "接口测试"},
    {Route::Results, "测试结果"},
};
const NavEntry kResource[] = {
    {Route::Oem, "OEM 数据"},
    {Route::SnCapture, "外观检测"},
    {Route::Camera, "调机预览"},
};

QSettings navSettings() {
  return QSettings(QStringLiteral("product-test"),
                   QStringLiteral("qt-console"));
}

QString shortLineLabel(ProductLine line) {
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

// 18x18 monochrome route glyph, drawn with QPainter so the console does not
// depend on icon assets/fonts being present on the EGLFS image.
QPixmap navGlyph(Route route, const QColor &color) {
  constexpr int kSize = 18;
  QPixmap pm(kSize, kSize);
  pm.fill(Qt::transparent);
  QPainter p(&pm);
  p.setRenderHint(QPainter::Antialiasing, true);
  QPen pen(color, 1.5);
  pen.setCapStyle(Qt::RoundCap);
  pen.setJoinStyle(Qt::RoundJoin);
  p.setPen(pen);
  p.setBrush(Qt::NoBrush);
  auto line = [&p](qreal x1, qreal y1, qreal x2, qreal y2) {
    p.drawLine(QPointF(x1, y1), QPointF(x2, y2));
  };

  switch (route) {
    case Route::Idh:  // clipboard
      p.drawRoundedRect(QRectF(3.5, 3, 11, 12.5), 2, 2);
      p.drawRoundedRect(QRectF(6.5, 1.5, 5, 3), 1, 1);
      line(6, 8, 12, 8);
      line(6, 10.5, 12, 10.5);
      line(6, 13, 10, 13);
      break;
    case Route::Production:  // box with upload arrow
      p.drawRoundedRect(QRectF(2.5, 7, 13, 8), 1.5, 1.5);
      line(9, 8, 9, 3);
      line(6, 5.5, 9, 2.8);
      line(12, 5.5, 9, 2.8);
      break;
    case Route::Aging:  // clock
      p.drawEllipse(QRectF(2.5, 2.5, 13, 13));
      line(9, 5.5, 9, 9.3);
      line(9, 9.3, 12, 11);
      break;
    case Route::InterfaceTest:  // chip
      p.drawRoundedRect(QRectF(5.5, 5.5, 7, 7), 1.2, 1.2);
      for (int i = 0; i < 3; ++i) {
        const qreal x = 7 + i * 2;
        line(x, 2.5, x, 5.5);
        line(x, 12.5, x, 15.5);
      }
      for (int i = 0; i < 3; ++i) {
        const qreal y = 7 + i * 2;
        line(2.5, y, 5.5, y);
        line(12.5, y, 15.5, y);
      }
      break;
    case Route::Results:  // document
      p.drawRoundedRect(QRectF(4, 2.5, 10, 13), 1.5, 1.5);
      line(6.5, 6.5, 11.5, 6.5);
      line(6.5, 9.5, 11.5, 9.5);
      line(6.5, 12.5, 9.5, 12.5);
      break;
    case Route::Oem:  // database
      p.drawEllipse(QRectF(3.5, 2.5, 11, 4.5));
      line(3.5, 4.7, 3.5, 13.3);
      line(14.5, 4.7, 14.5, 13.3);
      p.drawArc(QRectF(3.5, 6.2, 11, 4.5), 180 * 16, 180 * 16);
      p.drawArc(QRectF(3.5, 11, 11, 4.5), 180 * 16, 180 * 16);
      break;
    case Route::SnCapture:  // image
      p.drawRoundedRect(QRectF(2.5, 4, 13, 10), 1.5, 1.5);
      p.drawEllipse(QRectF(5.8, 6.2, 2.4, 2.4));
      line(3.5, 13.5, 7, 9.5);
      line(7, 9.5, 10, 12.5);
      line(10, 12.5, 12, 10.5);
      line(12, 10.5, 15.5, 14);
      break;
    case Route::Camera:  // video camera
      p.drawRoundedRect(QRectF(2.5, 5.5, 9, 7), 1.5, 1.5);
      {
        QPolygonF lens;
        lens << QPointF(12, 8.4) << QPointF(15.5, 6)
             << QPointF(15.5, 12) << QPointF(12, 10.6);
        p.drawPolygon(lens);
      }
      break;
    case Route::Config:  // gear
      p.drawEllipse(QRectF(6.7, 6.7, 4.6, 4.6));
      for (int i = 0; i < 8; ++i) {
        const qreal a = i * M_PI / 4.0;
        line(9 + 5.0 * qCos(a), 9 + 5.0 * qSin(a),
             9 + 7.2 * qCos(a), 9 + 7.2 * qSin(a));
      }
      break;
    default:
      p.drawEllipse(QRectF(6, 6, 6, 6));
      break;
  }
  return pm;
}

QIcon navIcon(Route route) {
  QIcon icon;
  icon.addPixmap(navGlyph(route, QColor(Theme::TextSecondary)), QIcon::Normal,
                 QIcon::Off);
  icon.addPixmap(navGlyph(route, QColor(QStringLiteral("#ffffff"))),
                 QIcon::Active, QIcon::Off);
  icon.addPixmap(navGlyph(route, QColor(Theme::Accent)), QIcon::Normal,
                 QIcon::On);
  icon.addPixmap(navGlyph(route, QColor(Theme::Accent)), QIcon::Active,
                 QIcon::On);
  icon.addPixmap(navGlyph(route, QColor(Theme::Accent)), QIcon::Disabled,
                 QIcon::On);
  return icon;
}

QIcon chevronIcon(bool collapsed) {
  constexpr int kSize = 14;
  QPixmap pm(kSize, kSize);
  pm.fill(Qt::transparent);
  QPainter p(&pm);
  p.setRenderHint(QPainter::Antialiasing, true);
  QPen pen(QColor(QStringLiteral("#7c8aa5")), 1.6);
  pen.setCapStyle(Qt::RoundCap);
  pen.setJoinStyle(Qt::RoundJoin);
  p.setPen(pen);
  QPolygonF poly;
  if (collapsed) {
    poly << QPointF(5, 3) << QPointF(9, 7) << QPointF(5, 11);
  } else {
    poly << QPointF(9, 3) << QPointF(5, 7) << QPointF(9, 11);
  }
  p.drawPolyline(poly);
  return QIcon(pm);
}

QString appVersion() {
  QDir dir(QCoreApplication::applicationDirPath());
  for (int i = 0; i < 4; ++i) {
    QFile file(dir.filePath(QStringLiteral("VERSION")));
    if (file.open(QIODevice::ReadOnly)) {
      const QString version =
          QString::fromUtf8(file.readAll()).trimmed();
      if (!version.isEmpty()) return version;
    }
    if (!dir.cdUp()) break;
  }
  return QString();
}
}  // namespace

NavMenu::NavMenu(QWidget *parent) : QWidget(parent) {
  setObjectName(QStringLiteral("navMenu"));
  setFixedWidth(Theme::NavWidth);

  auto *layout = new QVBoxLayout(this);
  layout->setContentsMargins(0, 0, 0, 0);
  layout->setSpacing(0);

  // ---- 品牌区：状态点 + 产品线切换 + 副标题 ----
  auto *brand = new QWidget(this);
  brand->setObjectName(QStringLiteral("navBrand"));
  brand->setFixedHeight(64);
  auto *brandLayout = new QVBoxLayout(brand);
  brandLayout->setContentsMargins(14, 8, 10, 6);
  brandLayout->setSpacing(2);

  auto *brandRow = new QHBoxLayout();
  brandRow->setSpacing(8);
  m_brandDot = new QLabel(brand);
  m_brandDot->setObjectName(QStringLiteral("navBrandDot"));
  m_brandDot->setFixedSize(8, 8);
  m_brandDot->setToolTip(QStringLiteral("产测控制台"));
  brandRow->addWidget(m_brandDot);

  m_lineButton = new QToolButton(brand);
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
  brandRow->addWidget(m_lineButton, 1);
  brandLayout->addLayout(brandRow);

  m_subtitle = new QLabel(QStringLiteral("产测平台"), brand);
  m_subtitle->setObjectName(QStringLiteral("navSubtitle"));
  brandLayout->addWidget(m_subtitle);
  layout->addWidget(brand);

  // ---- 分组菜单 ----
  m_itemsHost = new QWidget(this);
  m_itemsLayout = new QVBoxLayout(m_itemsHost);
  m_itemsLayout->setContentsMargins(8, 2, 8, 2);
  m_itemsLayout->setSpacing(2);
  layout->addWidget(m_itemsHost, 1);

  // ---- 底部：版本 + 折叠 ----
  auto *footer = new QWidget(this);
  footer->setObjectName(QStringLiteral("navFooter"));
  footer->setFixedHeight(42);
  auto *footerRow = new QHBoxLayout(footer);
  footerRow->setContentsMargins(14, 0, 10, 0);
  footerRow->setSpacing(4);
  const QString version = appVersion();
  m_version = new QLabel(
      version.isEmpty() ? QStringLiteral("产测控制台")
                        : QStringLiteral("v%1").arg(version),
      footer);
  m_version->setObjectName(QStringLiteral("navVersion"));
  footerRow->addWidget(m_version, 1);
  m_collapseButton = new QPushButton(footer);
  m_collapseButton->setObjectName(QStringLiteral("navCollapse"));
  m_collapseButton->setFixedSize(28, 28);
  m_collapseButton->setCursor(Qt::PointingHandCursor);
  m_collapseButton->setIcon(chevronIcon(false));
  m_collapseButton->setIconSize(QSize(14, 14));
  m_collapseButton->setToolTip(QStringLiteral("折叠菜单"));
  footerRow->addWidget(m_collapseButton);
  layout->addWidget(footer);

  connect(m_collapseButton, &QPushButton::clicked, this,
          &NavMenu::toggleCollapsed);

  m_group = new QButtonGroup(this);
  m_group->setExclusive(true);
  connect(m_group, &QButtonGroup::idClicked, this, [this](int id) {
    emit routeSelected(static_cast<Route>(id));
  });

  m_collapsed =
      navSettings().value(QStringLiteral("ui/nav_collapsed"), false).toBool();
  setProductLine(loadProductLine());
  setCollapsed(m_collapsed);
}

void NavMenu::setProductLine(ProductLine line) {
  m_line = line;
  rebuildItems();
}

void NavMenu::clearItems() {
  for (QAbstractButton *button : m_group->buttons()) {
    m_group->removeButton(button);
  }
  while (QLayoutItem *item = m_itemsLayout->takeAt(0)) {
    if (QWidget *widget = item->widget()) {
      delete widget;
    }
    delete item;
  }
  m_groupLabels.clear();
}

void NavMenu::addGroupLabel(const QString &text) {
  auto *label = new QLabel(text, m_itemsHost);
  label->setObjectName(QStringLiteral("navGroupLabel"));
  label->setFixedHeight(26);
  m_itemsLayout->addWidget(label);
  m_groupLabels.append(label);
}

void NavMenu::addItem(Route route, const QString &label) {
  auto *button = new QPushButton(label, m_itemsHost);
  button->setObjectName(QStringLiteral("navItem"));
  button->setCheckable(true);
  button->setCursor(Qt::PointingHandCursor);
  button->setFixedHeight(42);
  button->setIcon(navIcon(route));
  button->setIconSize(QSize(18, 18));
  button->setProperty("navText", label);
  m_group->addButton(button, static_cast<int>(route));
  m_itemsLayout->addWidget(button);
}

void NavMenu::rebuildItems() {
  clearItems();

  auto addGroupGap = [this]() {
    auto *gap = new QWidget(m_itemsHost);
    gap->setFixedHeight(6);
    m_itemsLayout->addWidget(gap);
  };

  addGroupLabel(QStringLiteral("生产"));
  addItem(Route::Idh, QStringLiteral("工单任务"));
  addGroupGap();

  addGroupLabel(QStringLiteral("测试"));
  for (const NavEntry &entry : kTest) {
    // SM13 主入口给「SM13 接口测试」（接口循环，产测码；不依赖 SOC 串口）。
    if (m_line == ProductLine::SM13 && entry.route == Route::InterfaceTest) {
      addItem(entry.route, QStringLiteral("SM13 接口测试"));
      continue;
    }
    addItem(entry.route, QString::fromUtf8(entry.label));
  }
  // PM 裁决：非 SM13 的「产测循环」是死入口（goTo/restoreSession 会重定向到
  // 接口测试），导航项删除；ProductionPage/Route 保留给 SM13 工单任务使用。
  addGroupGap();

  addGroupLabel(QStringLiteral("资源"));
  for (const NavEntry &entry : kResource) {
    addItem(entry.route, QString::fromUtf8(entry.label));
  }
  addGroupGap();

  m_itemsLayout->addStretch(1);

  auto *divider = new QFrame(m_itemsHost);
  divider->setObjectName(QStringLiteral("navDivider"));
  divider->setFrameShape(QFrame::NoFrame);
  divider->setFixedHeight(1);
  m_itemsLayout->addWidget(divider);

  addItem(Route::Config, QStringLiteral("配置管理"));
  addItem(Route::Software, QStringLiteral("软件升级"));

  // 保持当前选中项；当前路由不在菜单里时按原逻辑回退。
  bool visible = false;
  for (QAbstractButton *button : m_group->buttons()) {
    if (m_group->id(button) == static_cast<int>(m_current)) {
      button->setChecked(true);
      visible = true;
      break;
    }
  }
  if (!visible) {
    m_current = Route::InterfaceTest;
    for (QAbstractButton *button : m_group->buttons()) {
      if (m_group->id(button) == static_cast<int>(Route::InterfaceTest)) {
        button->setChecked(true);
        break;
      }
    }
  }

  applyCollapsedState();
}

void NavMenu::applyCollapsedState() {
  setFixedWidth(m_collapsed ? Theme::NavCollapsedWidth : Theme::NavWidth);

  if (m_subtitle) m_subtitle->setVisible(!m_collapsed);
  if (m_lineButton) {
    m_lineButton->setText(
        m_collapsed
            ? shortLineLabel(m_line)
            : productLineLabel(m_line) + QStringLiteral("  ▾"));
    m_lineButton->setToolTip(productLineLabel(m_line));
    m_lineButton->setProperty("navCollapsed", m_collapsed);
    m_lineButton->style()->unpolish(m_lineButton);
    m_lineButton->style()->polish(m_lineButton);
  }

  for (QLabel *label : m_groupLabels) {
    label->setVisible(!m_collapsed);
  }

  for (QAbstractButton *button : m_group->buttons()) {
    const QString text = button->property("navText").toString();
    button->setText(m_collapsed ? QString() : text);
    button->setToolTip(text);
    button->setProperty("navCollapsed", m_collapsed);
    button->style()->unpolish(button);
    button->style()->polish(button);
  }

  if (m_version) m_version->setVisible(!m_collapsed);
  if (m_collapseButton) {
    m_collapseButton->setIcon(chevronIcon(m_collapsed));
    m_collapseButton->setToolTip(m_collapsed ? QStringLiteral("展开菜单")
                                             : QStringLiteral("折叠菜单"));
  }
}

void NavMenu::setCollapsed(bool collapsed) {
  m_collapsed = collapsed;
  applyCollapsedState();
  QSettings settings = navSettings();
  settings.setValue(QStringLiteral("ui/nav_collapsed"), collapsed);
  settings.sync();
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
