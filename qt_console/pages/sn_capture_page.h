#pragma once

#include "pages/page_widget.h"

#include <QHash>
#include <QPixmap>
#include <QPointer>
#include <QSet>
#include <QString>
#include <QVector>

class QDateEdit;
class QGridLayout;
class QLabel;
class QLineEdit;
class QNetworkAccessManager;
class QScrollArea;
class QStackedWidget;
class QWidget;
class EmptyState;

// SN 抓拍页（对齐 frontend/src/views/SnCaptureView.vue）：
// 按 SN/日期查询抓拍记录，按 (sn, captured_at) 把正面/背面配成一组卡片。
class SnCapturePage : public PageWidget {
  Q_OBJECT

 public:
  explicit SnCapturePage(ApiClient *api, QWidget *parent = nullptr);
  void activate() override;
  void deactivate() override;

 private:
  struct CaptureItem {
    int id = 0;
    QString sn;
    double score = 0.0;
    QString side;
    QString capturedAt;
    QString uploadedAt;
    QString imageUrl;
  };

  struct CapturePair {
    QString key;
    QString sn;
    QString capturedAt;
    QString uploadedAt;
    double score = 0.0;
    bool hasFront = false;
    bool hasBack = false;
    CaptureItem front;
    CaptureItem back;
  };

  void load();
  void rebuildGrid(const QVector<CapturePair> &pairs);
  void requestImage(const CaptureItem &item, QLabel *label, const QString &sn);
  void showImageDialog(const QPixmap &pixmap, const QString &sn);
  void setPlaceholder(const QString &text);

  QLineEdit *m_sn = nullptr;
  QDateEdit *m_start = nullptr;
  QDateEdit *m_end = nullptr;
  QLabel *m_summary = nullptr;
  QStackedWidget *m_stack = nullptr;
  EmptyState *m_empty = nullptr;
  QScrollArea *m_scroll = nullptr;
  QWidget *m_gridHost = nullptr;
  QGridLayout *m_grid = nullptr;

  QNetworkAccessManager *m_images = nullptr;
  QHash<int, QPixmap> m_cache;
  QSet<int> m_pending;
  QHash<int, QVector<QPointer<QLabel>>> m_waiters;
  int m_generation = 0;
};
