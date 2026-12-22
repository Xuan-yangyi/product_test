#pragma once

#include <QPointF>
#include <QString>
#include <QVector>
#include <QWidget>

class QPaintEvent;

// Shared QPainter line-chart canvas for the aging page.  The look follows the
// main Vue console (TempChart.vue / LoopTimingChart.vue): dark panel, thin
// grid, a single accent-coloured polyline and secondary-coloured labels.
class ChartCanvas : public QWidget {
 public:
  explicit ChartCanvas(QWidget *parent = nullptr);

  // Points are (x, y) pairs; x is the category value (seconds or loop number)
  // and y the measured value.  An empty vector paints the "no data" hint.
  void setPoints(const QVector<QPointF> &points);
  QVector<QPointF> points() const { return m_points; }

  void setTitle(const QString &title);
  void setAxisTitles(const QString &xTitle, const QString &yTitle);
  void setYDecimals(int decimals);

  QSize sizeHint() const override;
  QSize minimumSizeHint() const override;

 protected:
  void paintEvent(QPaintEvent *event) override;

 private:
  QRectF plotRect() const;
  QPointF mapPoint(const QPointF &point, const QRectF &plot, double xMin,
                   double xMax, double yMin, double yMax) const;

  QVector<QPointF> m_points;
  QString m_title;
  QString m_xTitle;
  QString m_yTitle;
  int m_yDecimals = 1;
};

// Chip temperature over aging time (GET tests/{id}/temperature).
class TemperatureChart : public ChartCanvas {
 public:
  explicit TemperatureChart(QWidget *parent = nullptr);
};

// Per-loop aging duration (GET tests/{id}/loop-timing).
class LoopTimingChart : public ChartCanvas {
 public:
  explicit LoopTimingChart(QWidget *parent = nullptr);
};

// Compact inline trend line, e.g. for a node card.
class SparklineWidget : public QWidget {
 public:
  explicit SparklineWidget(QWidget *parent = nullptr);
  void setPoints(const QVector<QPointF> &points);

 protected:
  void paintEvent(QPaintEvent *event) override;

 private:
  QVector<QPointF> m_points;
};
