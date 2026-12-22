#pragma once

#include <QFrame>
#include <QLabel>
#include <QTableWidget>
#include <QWidget>

class QHBoxLayout;
class QVBoxLayout;

// Page title + optional subtitle + right-aligned action widgets.
class PageHeader : public QWidget {
  Q_OBJECT

 public:
  explicit PageHeader(const QString &title, QWidget *parent = nullptr);
  void setTitle(const QString &title);
  void setSubtitle(const QString &subtitle);
  // Per-page title size: main uses 18px on production and 24px on interface.
  void setTitlePixelSize(int pixels);
  void addAction(QWidget *action);
  QHBoxLayout *actionLayout() const { return m_actions; }

 private:
  QLabel *m_title = nullptr;
  QLabel *m_subtitle = nullptr;
  QHBoxLayout *m_actions = nullptr;
};

// Card with the main-console background (#0f3460), title row and body layout.
class Card : public QFrame {
  Q_OBJECT

 public:
  explicit Card(const QString &title = QString(), QWidget *parent = nullptr);
  void setTitle(const QString &title);
  QVBoxLayout *body() const { return m_body; }
  void addWidget(QWidget *widget);

 private:
  QLabel *m_title = nullptr;
  QWidget *m_header = nullptr;
  QVBoxLayout *m_body = nullptr;
};

// Small colored status label (info/success/warning/danger).
class StatusTag : public QLabel {
  Q_OBJECT

 public:
  enum Kind { Info, Success, Warning, Danger, Primary };
  Q_ENUM(Kind)

  StatusTag(Kind kind, const QString &text, QWidget *parent = nullptr);
  void setKind(Kind kind);
  void setTextAndKind(const QString &text, Kind kind);

 private:
  void applyKind(Kind kind);
};

// Centered empty-state placeholder.
class EmptyState : public QWidget {
  Q_OBJECT

 public:
  explicit EmptyState(const QString &text, QWidget *parent = nullptr);
  void setText(const QString &text);

 private:
  QLabel *m_text = nullptr;
};

class SectionTitle : public QLabel {
  Q_OBJECT

 public:
  explicit SectionTitle(const QString &text, QWidget *parent = nullptr);
};

// Table pre-configured like the main console tables.
class DataTable : public QTableWidget {
  Q_OBJECT

 public:
  explicit DataTable(QWidget *parent = nullptr);
  void setHeaders(const QStringList &headers);
  void setRowCountSafe(int rows);
  void resizeToContents();
};

// Transient bottom-center notification, mimics ElMessage.
class Toast {
 public:
  static void show(QWidget *anchor, const QString &text, bool error = false,
                   int milliseconds = 2500);
};

// Convenience constructor for a muted label.
QLabel *mutedLabel(const QString &text, QWidget *parent = nullptr);
