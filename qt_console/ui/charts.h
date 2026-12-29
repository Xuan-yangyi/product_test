#pragma once

#include <QPointF>
#include <QString>
#include <QVector>
#include <QWidget>

#include <array>
#include <cmath>
#include <limits>

class QCheckBox;
class QMouseEvent;
class QPaintEvent;
class AgingMetricsPlot;

// Aggregated aging metrics chart (Phase 1): multiple series, dual Y axes,
// clickable multi-select legend and hover tooltip showing every metric.
enum class AgingMetric {
  Temp = 0,
  Fan,
  CpuMhz,
  TpuMhz,
  CpuUtil,
  TpuUtil,
  VencFps,
  VdecFps,
  JpuFps,
};

constexpr int kAgingMetricCount = 9;

struct AgingMetricPoint {
  double timeSec = 0.0;
  std::array<double, kAgingMetricCount> values;

  AgingMetricPoint() {
    values.fill(std::numeric_limits<double>::quiet_NaN());
  }
  double value(AgingMetric metric) const {
    return values[static_cast<int>(metric)];
  }
  void set(AgingMetric metric, double value) {
    values[static_cast<int>(metric)] = value;
  }
  bool has(AgingMetric metric) const {
    return std::isfinite(value(metric));
  }
};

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

// Multi-metric aging chart (GET tests/{id}/metrics).
class AgingMetricsChart : public QWidget {
  Q_OBJECT

 public:
  explicit AgingMetricsChart(QWidget *parent = nullptr);

  static QString metricKey(AgingMetric metric);
  static QString metricLabel(AgingMetric metric);
  static QString metricUnit(AgingMetric metric);
  static bool metricOnRightAxis(AgingMetric metric);
  // "-" for missing/NaN values, otherwise number + optional unit.
  static QString formatMetric(AgingMetric metric, double value,
                              bool withUnit = true);
  // Uniformly thin samples down to <= maxPoints, preserving first and last.
  static QVector<AgingMetricPoint> downsample(
      const QVector<AgingMetricPoint> &points, int maxPoints = 1000);

  void setPoints(const QVector<AgingMetricPoint> &points);
  const QVector<AgingMetricPoint> &points() const { return m_points; }

  void setMetricVisible(AgingMetric metric, bool visible);
  bool isMetricVisible(AgingMetric metric) const;
  QCheckBox *legendCheckBox(AgingMetric metric) const;
  QVector<AgingMetric> visibleMetrics() const;

  // Tooltip text for a sample index (all metrics, "-" when missing).
  QString hoverText(int index) const;
  void setHoverIndex(int index);
  int hoverIndex() const { return m_hoverIndex; }

  QSize sizeHint() const override;
  QSize minimumSizeHint() const override;

  // Internal plot helpers (public for AgingMetricsPlot).
  QRectF plotRect() const;
  int nearestPointIndex(double mouseX) const;
  void updateHover(int index, const QPointF &pos);
  void clearHover();

 private:
  friend class AgingMetricsPlot;
  AgingMetricsPlot *m_plot = nullptr;
  QWidget *m_legend = nullptr;
  QVector<AgingMetricPoint> m_points;
  std::array<bool, kAgingMetricCount> m_visible;
  std::array<QCheckBox *, kAgingMetricCount> m_checks;
  int m_hoverIndex = -1;
  QPointF m_hoverPos;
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
