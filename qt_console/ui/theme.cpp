#include "ui/theme.h"

#include <QApplication>
#include <QFont>
#include <QPalette>
#include <QStyleFactory>

namespace Theme {

QString styleSheet() {
  return QStringLiteral(R"QSS(
/* ---------- base ---------- */
QWidget {
  color: #e0e0e0;
  font-family: "Microsoft YaHei", "PingFang SC", "Helvetica Neue", sans-serif;
  font-size: 14px;
}
QMainWindow, QDialog, QStackedWidget, QScrollArea {
  background-color: #1a1a2e;
}
QToolTip {
  background-color: #16213e;
  color: #e0e0e0;
  border: 1px solid #2a2a4a;
  padding: 4px 8px;
}

/* ---------- cards ---------- */
QFrame#card {
  background-color: #0f3460;
  border: 1px solid #2a2a4a;
  border-radius: 4px;
}
QLabel#cardTitle {
  font-size: 15px;
  font-weight: bold;
  color: #e0e0e0;
}
QFrame#cardDivider {
  background-color: #2a2a4a;
  border: none;
  max-height: 1px;
}
QLabel#pageTitle {
  font-size: 22px;
  font-weight: bold;
  color: #e0e0e0;
}
QLabel#sectionTitle {
  font-size: 15px;
  font-weight: bold;
  color: #e0e0e0;
}
QLabel#muted {
  color: #b9c6de;
}
QLabel#subtle {
  color: #909399;
  font-size: 13px;
}
QLabel#emptyText {
  color: #909399;
  font-size: 14px;
}

/* ---------- status tags ---------- */
QLabel#statusTag {
  border-radius: 3px;
  padding: 1px 8px;
  font-size: 12px;
}
QLabel#statusTag[tagKind="info"]    { color: #909399; background-color: rgba(144,147,153,0.15); }
QLabel#statusTag[tagKind="success"] { color: #67c23a; background-color: rgba(103,194,58,0.15); }
QLabel#statusTag[tagKind="warning"] { color: #e6a23c; background-color: rgba(230,162,60,0.15); }
QLabel#statusTag[tagKind="danger"]  { color: #f56c6c; background-color: rgba(245,108,108,0.15); }
QLabel#statusTag[tagKind="primary"] { color: #409eff; background-color: rgba(64,158,255,0.15); }

/* ---------- navigation ---------- */
QWidget#navMenu {
  background-color: #16213e;
  border-right: 1px solid #2a2a4a;
}
QWidget#navBrand {
  background-color: #16213e;
}
QLabel#navBrandDot {
  background-color: #409eff;
  border-radius: 4px;
}
QLabel#navSubtitle {
  color: #7c8aa5;
  font-size: 11px;
  padding-left: 16px;
}
QToolButton#navLineButton {
  color: #e0e0e0;
  font-size: 15px;
  font-weight: bold;
  padding: 2px 6px;
  border: none;
  background: transparent;
}
QToolButton#navLineButton:hover {
  color: #66b1ff;
}
QToolButton#navLineButton::menu-indicator {
  image: none;
  width: 0px;
}
QToolButton#navLineButton[navCollapsed="true"] {
  color: #409eff;
  font-size: 11px;
  padding: 2px 0;
}
QLabel#navGroupLabel {
  color: #7c8aa5;
  font-size: 11px;
  padding-left: 10px;
}
QFrame#navDivider {
  background-color: #2a2a4a;
  border: none;
}
QPushButton#navItem {
  background-color: transparent;
  border: none;
  border-left: 3px solid transparent;
  border-radius: 8px;
  color: #b9c6de;
  font-size: 14px;
  text-align: left;
  padding-left: 8px;
}
QPushButton#navItem:hover {
  background-color: rgba(255, 255, 255, 0.06);
  color: #ffffff;
}
QPushButton#navItem:checked {
  background-color: rgba(64, 158, 255, 0.16);
  border-left: 3px solid #409eff;
  color: #e8f2ff;
  font-weight: bold;
}
QPushButton#navItem[navCollapsed="true"] {
  padding-left: 0;
  text-align: center;
}
QWidget#navFooter {
  background-color: #16213e;
  border-top: 1px solid #2a2a4a;
}
QLabel#navVersion {
  color: #7c8aa5;
  font-size: 11px;
}
QPushButton#navCollapse {
  background: transparent;
  border: none;
  border-radius: 6px;
  color: #7c8aa5;
  font-size: 15px;
}
QPushButton#navCollapse:hover {
  background-color: rgba(255, 255, 255, 0.06);
  color: #e0e0e0;
}
QWidget#statusBar {
  background-color: #16213e;
  border-bottom: 1px solid #2a2a4a;
}
QPushButton#statusLink {
  background-color: transparent;
  border: none;
  color: #b9c6de;
  font-size: 12px;
  padding: 0 4px;
  text-align: left;
}
QPushButton#statusLink:hover {
  color: #409eff;
}

/* ---------- buttons ---------- */
QPushButton {
  background-color: #16213e;
  color: #e0e0e0;
  border: 1px solid #2a2a4a;
  border-radius: 4px;
  padding: 6px 14px;
  min-height: 20px;
}
QPushButton:hover {
  border-color: #409eff;
  color: #ffffff;
}
QPushButton:pressed {
  background-color: #1a1a2e;
}
QPushButton:disabled {
  color: #666680;
  border-color: #2a2a4a;
  background-color: #14142a;
}
QPushButton#primary {
  background-color: #409eff;
  border-color: #409eff;
  color: #ffffff;
}
QPushButton#primary:hover {
  background-color: #66b1ff;
  border-color: #66b1ff;
}
QPushButton#success {
  background-color: #67c23a;
  border-color: #67c23a;
  color: #ffffff;
}
QPushButton#warning {
  background-color: #e6a23c;
  border-color: #e6a23c;
  color: #ffffff;
}
QPushButton#danger {
  background-color: #f56c6c;
  border-color: #f56c6c;
  color: #ffffff;
}
QPushButton#linkButton {
  background-color: transparent;
  border: none;
  color: #409eff;
  padding: 2px 4px;
}
QPushButton#linkButton:hover {
  color: #66b1ff;
  text-decoration: underline;
}
QToolButton {
  background-color: transparent;
  color: #409eff;
  border: none;
  font-size: 16px;
  font-weight: bold;
}
QToolButton:hover {
  color: #66b1ff;
}
QToolButton::menu-indicator {
  image: none;
}

/* ---------- inputs ---------- */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateTimeEdit, QDateEdit,
QTextEdit, QPlainTextEdit {
  background-color: #1a1a2e;
  color: #e0e0e0;
  border: 1px solid #2a2a4a;
  border-radius: 4px;
  padding: 6px 8px;
  min-height: 20px;
  selection-background-color: #409eff;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus,
QTextEdit:focus, QPlainTextEdit:focus, QDateTimeEdit:focus, QDateEdit:focus {
  border-color: #409eff;
}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {
  color: #666680;
  background-color: #14142a;
}
QComboBox::drop-down {
  border: none;
  width: 20px;
}
QComboBox QAbstractItemView {
  background-color: #16213e;
  color: #e0e0e0;
  border: 1px solid #2a2a4a;
  selection-background-color: #0f3460;
  selection-color: #409eff;
  outline: none;
}
QSpinBox::up-button, QSpinBox::down-button,
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {
  background-color: #16213e;
  border: none;
  width: 14px;
}
QCheckBox, QRadioButton {
  color: #e0e0e0;
  spacing: 6px;
}
QCheckBox::indicator, QRadioButton::indicator {
  width: 14px;
  height: 14px;
  border: 1px solid #2a2a4a;
  border-radius: 2px;
  background-color: #1a1a2e;
}
QCheckBox::indicator:checked, QRadioButton::indicator:checked {
  background-color: #409eff;
  border-color: #409eff;
}
QCheckBox::indicator:disabled {
  background-color: #14142a;
  border-color: #2a2a4a;
}

/* ---------- tables ---------- */
QTableWidget, QTableView {
  background-color: #0f3460;
  alternate-background-color: #132d54;
  gridline-color: #2a2a4a;
  border: 1px solid #2a2a4a;
  border-radius: 4px;
  selection-background-color: #1b4a7a;
  selection-color: #ffffff;
  outline: none;
}
QTableWidget::item, QTableView::item {
  padding: 4px 6px;
  border: none;
}
QHeaderView::section {
  background-color: #16213e;
  color: #b9c6de;
  border: none;
  border-bottom: 1px solid #2a2a4a;
  border-right: 1px solid #2a2a4a;
  padding: 6px;
  font-weight: bold;
}
QTableCornerButton::section {
  background-color: #16213e;
  border: none;
}

/* ---------- tabs ---------- */
QTabWidget::pane {
  border: 1px solid #2a2a4a;
  border-radius: 4px;
  background-color: #0f3460;
}
QTabBar::tab {
  background-color: #16213e;
  color: #b9c6de;
  padding: 6px 14px;
  border: 1px solid #2a2a4a;
  border-bottom: none;
}
QTabBar::tab:selected {
  color: #409eff;
  background-color: #0f3460;
  border-bottom: 2px solid #409eff;
}
QTabBar::tab:hover {
  color: #ffffff;
}

/* ---------- lists, trees, menus ---------- */
QListWidget, QTreeWidget {
  background-color: #0f3460;
  border: 1px solid #2a2a4a;
  border-radius: 4px;
  outline: none;
}
QListWidget::item {
  padding: 7px 10px;
  border-bottom: 1px solid #1c3a63;
}
QListWidget::item:selected {
  background-color: #1b4a7a;
  color: #ffffff;
}
QMenu {
  background-color: #16213e;
  color: #e0e0e0;
  border: 1px solid #2a2a4a;
  padding: 4px;
}
QMenu::item {
  padding: 6px 22px 6px 14px;
  border-radius: 3px;
}
QMenu::item:selected {
  background-color: #0f3460;
  color: #409eff;
}

/* ---------- scrollbars ---------- */
QScrollBar:vertical {
  background: #1a1a2e;
  width: 6px;
  margin: 0;
}
QScrollBar::handle:vertical {
  background: #3a3a5a;
  border-radius: 3px;
  min-height: 24px;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
  height: 0;
}
QScrollBar:horizontal {
  background: #1a1a2e;
  height: 6px;
  margin: 0;
}
QScrollBar::handle:horizontal {
  background: #3a3a5a;
  border-radius: 3px;
  min-width: 24px;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
  width: 0;
}

/* ---------- progress ---------- */
QProgressBar {
  background-color: #1a1a2e;
  border: 1px solid #2a2a4a;
  border-radius: 4px;
  text-align: center;
  color: #e0e0e0;
  height: 16px;
}
QProgressBar::chunk {
  background-color: #409eff;
  border-radius: 3px;
}

/* ---------- misc ---------- */
QSplitter::handle {
  background-color: #2a2a4a;
}
QGroupBox {
  border: 1px solid #2a2a4a;
  border-radius: 4px;
  margin-top: 12px;
  padding-top: 8px;
}
QGroupBox::title {
  subcontrol-origin: margin;
  left: 10px;
  padding: 0 4px;
  color: #b9c6de;
}
QTextBrowser {
  background-color: #0f3460;
  border: 1px solid #2a2a4a;
  border-radius: 4px;
}
QPlainTextEdit#logView {
  background-color: #0b0b18;
  color: #c8d3e8;
  font-family: "Consolas", "Courier New", monospace;
  font-size: 12px;
  border: 1px solid #2a2a4a;
}
QStatusBar {
  background-color: #16213e;
  color: #b9c6de;
}
)QSS");
}

void apply(QApplication &app) {
  QApplication::setStyle(QStyleFactory::create(QStringLiteral("Fusion")));
  QPalette palette = app.palette();
  palette.setColor(QPalette::Window, QColor(QString::fromLatin1(BgPrimary)));
  palette.setColor(QPalette::WindowText,
                   QColor(QString::fromLatin1(TextPrimary)));
  palette.setColor(QPalette::Base, QColor(QString::fromLatin1(BgInput)));
  palette.setColor(QPalette::AlternateBase,
                   QColor(QString::fromLatin1(BgSecondary)));
  palette.setColor(QPalette::Text, QColor(QString::fromLatin1(TextPrimary)));
  palette.setColor(QPalette::Button, QColor(QString::fromLatin1(BgSecondary)));
  palette.setColor(QPalette::ButtonText,
                   QColor(QString::fromLatin1(TextPrimary)));
  palette.setColor(QPalette::Highlight,
                   QColor(QString::fromLatin1(Accent)));
  palette.setColor(QPalette::HighlightedText, QColor(QStringLiteral("#ffffff")));
  app.setPalette(palette);

  QFont font(QStringLiteral("Microsoft YaHei"));
  font.setPointSize(10);
  app.setFont(font);

  app.setStyleSheet(styleSheet());
}

}  // namespace Theme
