#pragma once

#include <QFrame>
#include <QLabel>
#include <QTableWidget>
#include <QWidget>

#include <functional>

class QHBoxLayout;
class QPushButton;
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
  Kind m_kind = Info;
  bool m_kindApplied = false;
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

// Single-line label that elides overflowing text with "..." and keeps the
// complete text in its tooltip (used for the second line of status cells).
class ElidedLabel : public QLabel {
  Q_OBJECT

 public:
  explicit ElidedLabel(QWidget *parent = nullptr);
  explicit ElidedLabel(const QString &text, QWidget *parent = nullptr);
  void setFullText(const QString &text);
  QString fullText() const { return m_full; }

 protected:
  void resizeEvent(QResizeEvent *event) override;

 private:
  void updateElide();
  QString m_full;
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

// 统一动作按钮反馈：点击即禁用并改成 busyText，请求结束后恢复。
// request 必须在所有成功/失败分支调用 done(ok, error)。
// 网络错误（QNetworkReply 错误）与业务错误（HTTP 4xx/5xx）分开提示；
// 处理中按钮不会被重复触发。
using ActionDone = std::function<void(bool ok, const QString &error)>;
void runAction(QPushButton *button, const QString &busyText,
               const QString &successText, QWidget *anchor,
               const std::function<void(ActionDone)> &request,
               const QString &failureLabel = QString(),
               int timeoutMs = 30000);

// Convenience constructor for a muted label.
QLabel *mutedLabel(const QString &text, QWidget *parent = nullptr);
