#include "ui/charts.h"

#include "ui/theme.h"

#include <QCheckBox>
#include <QFont>
#include <QFontMetrics>
#include <QHBoxLayout>
#include <QLinearGradient>
#include <QMouseEvent>
#include <QPaintEvent>
#include <QPainter>
#include <QPainterPath>
#include <QPolygonF>
#include <QVBoxLayout>

#include <algorithm>
#include <cmath>

namespace {

QColor color(const char *token) {
  return QColor(QString::fromLatin1(token));
}

const char *metricColorToken(AgingMetric metric) {
  switch (metric) {
    case AgingMetric::Temp: return "#f56c6c";
    case AgingMetric::Fan: return "#67c23a";
    case AgingMetric::CpuMhz: return "#409eff";
    case AgingMetric::TpuMhz: return "#66b1ff";
    case AgingMetric::CpuUtil: return "#e6a23c";
    case AgingMetric::TpuUtil: return "#f78fb3";
    case AgingMetric::VencFps: return "#a29bfe";
    case AgingMetric::VdecFps: return "#1abc9c";
    case AgingMetric::JpuFps: return "#fd9644";
  }
  return "#ffffff";
}

QColor metricColor(AgingMetric metric) {
  return QColor(QString::fromLatin1(metricColorToken(metric)));
}

struct AxisRange {
  bool valid = false;
  double min = 0.0;
  double max = 0.0;
};

AxisRange computeRange(const QVector<AgingMetricPoint> &points,
                       const std::array<bool, kAgingMetricCount> &visible,
                       bool rightAxis) {
  AxisRange range;
  for (const AgingMetricPoint &point : points) {
    for (int i = 0; i < kAgingMetricCount; ++i) {
      const AgingMetric metric = static_cast<AgingMetric>(i);
      if (!visible[i]) continue;
      if (AgingMetricsChart::metricOnRightAxis(metric) != rightAxis) continue;
      const double v = point.value(metric);
      if (!std::isfinite(v)) continue;
      if (!range.valid) {
        range.valid = true;
        range.min = v;
        range.max = v;
      } else {
        range.min = std::min(range.min, v);
        range.max = std::max(range.max, v);
      }
    }
  }
  if (!range.valid) return range;
  if (range.max - range.min < 1e-9) {
    const double pad = std::max(1.0, std::fabs(range.min) * 0.05);
    range.min -= pad;
    range.max += pad;
  } else {
    const double pad = (range.max - range.min) * 0.08;
    range.min -= pad;
    range.max += pad;
  }
  return range;
}

}  // namespace

ChartCanvas::ChartCanvas(QWidget *parent) : QWidget(parent) {
  setMinimumHeight(240);
  setSizePolicy(QSizePolicy::Expanding, QSizePolicy::Expanding);
}

void ChartCanvas::setPoints(const QVector<QPointF> &points) {
  m_points = points;
  update();
}

void ChartCanvas::setTitle(const QString &title) {
  m_title = title;
  update();
}

void ChartCanvas::setAxisTitles(const QString &xTitle, const QString &yTitle) {
  m_xTitle = xTitle;
  m_yTitle = yTitle;
  update();
}

void ChartCanvas::setYDecimals(int decimals) {
  m_yDecimals = qBound(0, decimals, 3);
  update();
}

QSize ChartCanvas::sizeHint() const { return QSize(640, 300); }

QSize ChartCanvas::minimumSizeHint() const { return QSize(240, 180); }

QRectF ChartCanvas::plotRect() const {
  return QRectF(rect()).adjusted(64, 36, -20, -50);
}

QPointF ChartCanvas::mapPoint(const QPointF &point, const QRectF &plot,
                              double xMin, double xMax, double yMin,
                              double yMax) const {
  const double xSpan = xMax - xMin;
  const double ySpan = yMax - yMin;
  const double fx = xSpan > 0.0 ? (point.x() - xMin) / xSpan : 0.5;
  const double fy = ySpan > 0.0 ? (point.y() - yMin) / ySpan : 0.5;
  return QPointF(plot.left() + fx * plot.width(),
                 plot.bottom() - fy * plot.height());
}

void ChartCanvas::paintEvent(QPaintEvent *event) {
  Q_UNUSED(event);

  QPainter painter(this);
  painter.setRenderHint(QPainter::Antialiasing, true);
  painter.fillRect(rect(), color(Theme::BgSecondary));
  painter.setPen(QPen(color(Theme::Border), 1));
  painter.drawRect(rect().adjusted(0, 0, -1, -1));

  QFont titleFont = font();
  titleFont.setPointSizeF(qMax(10.0, titleFont.pointSizeF() + 1.0));
  titleFont.setBold(true);
  painter.setFont(titleFont);
  painter.setPen(color(Theme::TextPrimary));
  painter.drawText(QRectF(16, 6, width() - 32, 24),
                   Qt::AlignLeft | Qt::AlignVCenter, m_title);

  QFont labelFont = font();
  labelFont.setPointSizeF(qMax(7.5, labelFont.pointSizeF() - 1.5));
  painter.setFont(labelFont);

  const QRectF plot = plotRect();
  if (plot.width() < 40 || plot.height() < 30) return;

  if (m_points.isEmpty()) {
    painter.setPen(color(Theme::TextSecondary));
    painter.drawText(plot, Qt::AlignCenter, QStringLiteral("暂无数据"));
    return;
  }

  double xMin = m_points.first().x();
  double xMax = m_points.first().x();
  double yMin = m_points.first().y();
  double yMax = m_points.first().y();
  for (const QPointF &point : m_points) {
    xMin = std::min(xMin, point.x());
    xMax = std::max(xMax, point.x());
    yMin = std::min(yMin, point.y());
    yMax = std::max(yMax, point.y());
  }

  // Give degenerate ranges a usable window so lines and labels stay visible.
  if (xMax - xMin < 1e-9) {
    xMin -= 1.0;
    xMax += 1.0;
  }
  if (yMax - yMin < 1e-9) {
    const double pad = std::max(1.0, std::fabs(yMin) * 0.05);
    yMin -= pad;
    yMax += pad;
  } else {
    const double pad = (yMax - yMin) * 0.08;
    yMin -= pad;
    yMax += pad;
    if (m_points.first().y() >= 0.0 && yMin < 0.0) yMin = 0.0;
  }

  const double xSpan = xMax - xMin;
  const double ySpan = yMax - yMin;

  // Grid + axis labels.
  painter.setPen(QPen(color(Theme::Border), 1));
  const int yTicks = 4;
  for (int i = 0; i <= yTicks; ++i) {
    const double y = plot.top() + plot.height() * i / yTicks;
    painter.setPen(QPen(color(Theme::Border), 1));
    painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y));
    const double value = yMax - ySpan * i / yTicks;
    painter.setPen(color(Theme::TextSecondary));
    painter.drawText(QRectF(0, y - 8, plot.left() - 8, 16),
                     Qt::AlignRight | Qt::AlignVCenter,
                     QString::number(value, 'f', m_yDecimals));
  }

  const int xTicks = qBound(1, m_points.size() - 1, 5);
  for (int i = 0; i <= xTicks; ++i) {
    const double x = plot.left() + plot.width() * i / xTicks;
    painter.setPen(QPen(color(Theme::Border), 1));
    painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()));
    const double value = xMin + xSpan * i / xTicks;
    painter.setPen(color(Theme::TextSecondary));
    painter.drawText(QRectF(x - 32, plot.bottom() + 6, 64, 16),
                     Qt::AlignHCenter | Qt::AlignTop,
                     QString::number(value, 'f', 0));
  }

  painter.setPen(color(Theme::TextSecondary));
  if (!m_xTitle.isEmpty()) {
    painter.drawText(QRectF(plot.left(), height() - 22, plot.width(), 16),
                     Qt::AlignRight | Qt::AlignVCenter, m_xTitle);
  }
  if (!m_yTitle.isEmpty()) {
    painter.save();
    painter.translate(15, plot.center().y());
    painter.rotate(-90);
    painter.drawText(QRectF(-plot.height() / 2, -8, plot.height(), 16),
                     Qt::AlignCenter, m_yTitle);
    painter.restore();
  }

  // Soft area under the line plus the accent polyline itself.
  QPolygonF line;
  line.reserve(m_points.size() + 1);
  for (const QPointF &point : m_points) {
    line << mapPoint(point, plot, xMin, xMax, yMin, yMax);
  }

  QPolygonF area = line;
  area << QPointF(line.last().x(), plot.bottom())
       << QPointF(line.first().x(), plot.bottom());

  QColor accent = color(Theme::Accent);
  QLinearGradient gradient(plot.topLeft(), plot.bottomLeft());
  QColor top = accent;
  top.setAlpha(70);
  QColor bottom = accent;
  bottom.setAlpha(0);
  gradient.setColorAt(0.0, top);
  gradient.setColorAt(1.0, bottom);
  painter.setPen(Qt::NoPen);
  painter.setBrush(gradient);
  painter.drawPolygon(area);

  painter.setBrush(Qt::NoBrush);
  painter.setPen(QPen(accent, 2));
  painter.drawPolyline(line);

  if (m_points.size() == 1) {
    painter.setBrush(accent);
    painter.drawEllipse(line.first(), 3.0, 3.0);
  }
}

TemperatureChart::TemperatureChart(QWidget *parent) : ChartCanvas(parent) {
  setTitle(QStringLiteral("芯片温度"));
  setAxisTitles(QStringLiteral("时间 (s)"), QStringLiteral("温度 (°C)"));
  setYDecimals(1);
}

// ---------------------------------------------------------------------------
// AgingMetricsChart
// ---------------------------------------------------------------------------

QString AgingMetricsChart::metricKey(AgingMetric metric) {
  switch (metric) {
    case AgingMetric::Temp: return QStringLiteral("temp");
    case AgingMetric::Fan: return QStringLiteral("fan");
    case AgingMetric::CpuMhz: return QStringLiteral("cpu_mhz");
    case AgingMetric::TpuMhz: return QStringLiteral("tpu_mhz");
    case AgingMetric::CpuUtil: return QStringLiteral("cpu_util");
    case AgingMetric::TpuUtil: return QStringLiteral("tpu_util");
    case AgingMetric::VencFps: return QStringLiteral("venc_fps");
    case AgingMetric::VdecFps: return QStringLiteral("vdec_fps");
    case AgingMetric::JpuFps: return QStringLiteral("jpu_fps");
  }
  return QString();
}

QString AgingMetricsChart::metricLabel(AgingMetric metric) {
  switch (metric) {
    case AgingMetric::Temp: return QStringLiteral("温度");
    case AgingMetric::Fan: return QStringLiteral("风扇");
    case AgingMetric::CpuMhz: return QStringLiteral("CPU 频率");
    case AgingMetric::TpuMhz: return QStringLiteral("TPU 频率");
    case AgingMetric::CpuUtil: return QStringLiteral("CPU 利用率");
    case AgingMetric::TpuUtil: return QStringLiteral("TPU 利用率");
    case AgingMetric::VencFps: return QStringLiteral("VENC fps");
    case AgingMetric::VdecFps: return QStringLiteral("VDEC fps");
    case AgingMetric::JpuFps: return QStringLiteral("JPU fps");
  }
  return QString();
}

QString AgingMetricsChart::metricUnit(AgingMetric metric) {
  switch (metric) {
    case AgingMetric::Temp: return QStringLiteral("°C");
    case AgingMetric::Fan: return QStringLiteral("RPM");
    case AgingMetric::CpuMhz:
    case AgingMetric::TpuMhz: return QStringLiteral("MHz");
    case AgingMetric::CpuUtil:
    case AgingMetric::TpuUtil: return QStringLiteral("%");
    case AgingMetric::VencFps:
    case AgingMetric::VdecFps:
    case AgingMetric::JpuFps: return QStringLiteral("fps");
  }
  return QString();
}

bool AgingMetricsChart::metricOnRightAxis(AgingMetric metric) {
  switch (metric) {
    case AgingMetric::Temp:
    case AgingMetric::Fan:
    case AgingMetric::CpuMhz:
    case AgingMetric::TpuMhz:
      return false;
    case AgingMetric::CpuUtil:
    case AgingMetric::TpuUtil:
    case AgingMetric::VencFps:
    case AgingMetric::VdecFps:
    case AgingMetric::JpuFps:
      return true;
  }
  return false;
}

QString AgingMetricsChart::formatMetric(AgingMetric metric, double value,
                                        bool withUnit) {
  if (!std::isfinite(value)) return QStringLiteral("-");
  int decimals = 1;
  switch (metric) {
    case AgingMetric::Fan:
    case AgingMetric::CpuMhz:
    case AgingMetric::TpuMhz:
      decimals = 0;
      break;
    case AgingMetric::VencFps:
    case AgingMetric::VdecFps:
    case AgingMetric::JpuFps:
      decimals = 0;
      break;
    default:
      decimals = 1;
      break;
  }
  QString text = QString::number(value, 'f', decimals);
  if (!withUnit) return text;
  const QString unit = metricUnit(metric);
  return unit == QStringLiteral("%") ? text + unit
                                     : text + QStringLiteral(" ") + unit;
}

QVector<AgingMetricPoint> AgingMetricsChart::downsample(
    const QVector<AgingMetricPoint> &points, int maxPoints) {
  if (maxPoints <= 0) maxPoints = 1000;
  if (points.size() <= maxPoints) return points;
  QVector<AgingMetricPoint> out;
  out.reserve(maxPoints);
  const int n = points.size();
  for (int i = 0; i < maxPoints; ++i) {
    const int index = static_cast<int>(
        std::llround(static_cast<double>(i) * (n - 1) / (maxPoints - 1)));
    const int clamped = qBound(0, index, n - 1);
    if (out.isEmpty() || out.last().timeSec != points.at(clamped).timeSec)
      out.append(points.at(clamped));
  }
  return out;
}

class AgingMetricsPlot : public QWidget {
 public:
  explicit AgingMetricsPlot(AgingMetricsChart *chart)
      : QWidget(chart), m_chart(chart) {
    setMouseTracking(true);
    setMinimumHeight(240);
    setSizePolicy(QSizePolicy::Expanding, QSizePolicy::Expanding);
  }

  QSize sizeHint() const override { return QSize(640, 300); }

 protected:
  void paintEvent(QPaintEvent *event) override {
    Q_UNUSED(event);
    AgingMetricsChart *c = m_chart;
    QPainter painter(this);
    painter.setRenderHint(QPainter::Antialiasing, true);
    painter.fillRect(rect(), color(Theme::BgSecondary));
    painter.setPen(QPen(color(Theme::Border), 1));
    painter.drawRect(rect().adjusted(0, 0, -1, -1));

    QFont labelFont = font();
    labelFont.setPointSizeF(qMax(7.5, labelFont.pointSizeF() - 1.5));
    painter.setFont(labelFont);

    const QRectF plot = c->plotRect();
    if (plot.width() < 40 || plot.height() < 30) return;

    const QVector<AgingMetricPoint> &pts = c->m_points;
    if (pts.isEmpty()) {
      painter.setPen(color(Theme::TextSecondary));
      painter.drawText(plot, Qt::AlignCenter, QStringLiteral("暂无数据"));
      return;
    }

    double xMin = pts.first().timeSec;
    double xMax = pts.last().timeSec;
    if (xMax - xMin < 1e-9) {
      xMin -= 1.0;
      xMax += 1.0;
    }
    const AxisRange left = computeRange(pts, c->m_visible, false);
    const AxisRange right = computeRange(pts, c->m_visible, true);
    const bool showLeft = left.valid;
    const bool showRight = right.valid;
    const double leftMin = showLeft ? left.min : 0.0;
    const double leftMax = showLeft ? left.max : 1.0;
    const double rightMin = showRight ? right.min : 0.0;
    const double rightMax = showRight ? right.max : 1.0;

    auto mapX = [&](double t) {
      const double span = xMax - xMin;
      const double fx = span > 0.0 ? (t - xMin) / span : 0.5;
      return plot.left() + fx * plot.width();
    };
    auto mapY = [&](double v, const AxisRange &r, bool rightAxis) {
      const double lo = rightAxis ? rightMin : leftMin;
      const double hi = rightAxis ? rightMax : leftMax;
      const double span = hi - lo;
      const double fy = span > 0.0 ? (v - lo) / span : 0.5;
      return plot.bottom() - fy * plot.height();
    };

    // Grid + left Y ticks.
    const int yTicks = 4;
    for (int i = 0; i <= yTicks; ++i) {
      const double y = plot.top() + plot.height() * i / yTicks;
      painter.setPen(QPen(color(Theme::Border), 1));
      painter.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y));
      if (showLeft) {
        const double value = leftMax - (leftMax - leftMin) * i / yTicks;
        painter.setPen(color(Theme::TextSecondary));
        painter.drawText(QRectF(0, y - 8, plot.left() - 8, 16),
                         Qt::AlignRight | Qt::AlignVCenter,
                         QString::number(value, 'f', leftMax - leftMin < 10 ? 1 : 0));
      }
      if (showRight) {
        const double value = rightMax - (rightMax - rightMin) * i / yTicks;
        painter.setPen(color(Theme::TextSecondary));
        painter.drawText(QRectF(plot.right() + 8, y - 8, width() - plot.right() - 10, 16),
                         Qt::AlignLeft | Qt::AlignVCenter,
                         QString::number(value, 'f', rightMax - rightMin < 10 ? 1 : 0));
      }
    }

    // X ticks (seconds).
    const int xTicks = qBound(1, static_cast<int>(pts.size()) - 1, 5);
    for (int i = 0; i <= xTicks; ++i) {
      const double x = plot.left() + plot.width() * i / xTicks;
      painter.setPen(QPen(color(Theme::Border), 1));
      painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()));
      const double value = xMin + (xMax - xMin) * i / xTicks;
      painter.setPen(color(Theme::TextSecondary));
      painter.drawText(QRectF(x - 32, plot.bottom() + 6, 64, 16),
                       Qt::AlignHCenter | Qt::AlignTop,
                       QString::number(value, 'f', 0));
    }

    // Axis titles.
    painter.setPen(color(Theme::TextSecondary));
    painter.drawText(QRectF(plot.left(), height() - 22, plot.width(), 16),
                     Qt::AlignRight | Qt::AlignVCenter, QStringLiteral("时间 (s)"));
    if (showLeft) {
      painter.save();
      painter.translate(15, plot.center().y());
      painter.rotate(-90);
      painter.drawText(QRectF(-plot.height() / 2, -8, plot.height(), 16),
                       Qt::AlignCenter, QStringLiteral("℃ / MHz / RPM"));
      painter.restore();
    }
    if (showRight) {
      painter.save();
      painter.translate(width() - 12, plot.center().y());
      painter.rotate(90);
      painter.drawText(QRectF(-plot.height() / 2, -8, plot.height(), 16),
                       Qt::AlignCenter, QStringLiteral("% / fps"));
      painter.restore();
    }

    // Series lines (gaps on missing values).
    for (int mi = 0; mi < kAgingMetricCount; ++mi) {
      if (!c->m_visible[mi]) continue;
      const AgingMetric metric = static_cast<AgingMetric>(mi);
      const bool rightAxis = AgingMetricsChart::metricOnRightAxis(metric);
      const AxisRange &range = rightAxis ? right : left;
      if (!range.valid) continue;
      const QColor penColor = metricColor(metric);
      painter.setPen(QPen(penColor, 2));
      painter.setBrush(Qt::NoBrush);
      QPainterPath path;
      bool haveOpen = false;
      for (const AgingMetricPoint &p : pts) {
        const double v = p.value(metric);
        if (!std::isfinite(v)) {
          haveOpen = false;
          continue;
        }
        const QPointF xy(mapX(p.timeSec), mapY(v, range, rightAxis));
        if (!haveOpen) {
          path.moveTo(xy);
          haveOpen = true;
        } else {
          path.lineTo(xy);
        }
      }
      painter.drawPath(path);
      if (pts.size() == 1 && std::isfinite(pts.first().value(metric))) {
        painter.setBrush(penColor);
        painter.drawEllipse(
            QPointF(mapX(pts.first().timeSec),
                    mapY(pts.first().value(metric), range, rightAxis)),
            3.0, 3.0);
      }
    }

    // Hover crosshair + markers + tooltip with all metrics.
    if (c->m_hoverIndex >= 0 && c->m_hoverIndex < pts.size()) {
      const AgingMetricPoint &p = pts.at(c->m_hoverIndex);
      const double x = mapX(p.timeSec);
      painter.setPen(QPen(color(Theme::Accent), 1, Qt::DashLine));
      painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()));
      for (int mi = 0; mi < kAgingMetricCount; ++mi) {
        if (!c->m_visible[mi]) continue;
        const AgingMetric metric = static_cast<AgingMetric>(mi);
        const double v = p.value(metric);
        if (!std::isfinite(v)) continue;
        const bool rightAxis = AgingMetricsChart::metricOnRightAxis(metric);
        const AxisRange &range = rightAxis ? right : left;
        if (!range.valid) continue;
        painter.setPen(QPen(metricColor(metric), 2));
        painter.setBrush(metricColor(metric));
        painter.drawEllipse(
            QPointF(x, mapY(v, range, rightAxis)), 3.0, 3.0);
      }

      const QString text = c->hoverText(c->m_hoverIndex);
      const QStringList lines = text.split(QLatin1Char('\n'));
      QFont tooltipFont = font();
      tooltipFont.setPointSizeF(qMax(7.5, tooltipFont.pointSizeF() - 1.0));
      painter.setFont(tooltipFont);
      const QFontMetrics fm(tooltipFont);
      int textWidth = 0;
      for (const QString &line : lines)
        textWidth = std::max(textWidth, fm.horizontalAdvance(line));
      const int lineH = fm.height();
      const int boxW = qMin(textWidth + 16, static_cast<int>(plot.width()) - 16);
      const int boxH = lineH * lines.size() + 10;
      double bx = x + 12;
      if (bx + boxW > plot.right() - 4) bx = x - 12 - boxW;
      bx = qMax(plot.left() + 4, bx);
      double by = plot.top() + 8;
      if (c->m_hoverPos.y() > plot.center().y())
        by = plot.bottom() - boxH - 8;
      const QRectF box(bx, by, boxW, boxH);
      painter.setPen(QPen(color(Theme::Border), 1));
      painter.setBrush(QColor(0, 0, 0, 210));
      painter.drawRoundedRect(box, 4, 4);
      painter.setPen(color(Theme::TextPrimary));
      for (int i = 0; i < lines.size(); ++i) {
        painter.drawText(QRectF(box.left() + 8, box.top() + 5 + i * lineH,
                                boxW - 16, lineH),
                         Qt::AlignLeft | Qt::AlignVCenter, lines.at(i));
      }
    }
  }

  void mouseMoveEvent(QMouseEvent *event) override {
    AgingMetricsChart *c = m_chart;
    const QPointF pos = event->localPos();
    const int index = c->nearestPointIndex(pos.x());
    c->updateHover(index, pos);
  }

  void leaveEvent(QEvent *event) override {
    Q_UNUSED(event);
    m_chart->clearHover();
  }

 private:
  AgingMetricsChart *m_chart;
};

AgingMetricsChart::AgingMetricsChart(QWidget *parent) : QWidget(parent) {
  m_visible.fill(false);
  m_checks.fill(nullptr);
  // Default display: temperature + CPU/TPU utilization.
  m_visible[static_cast<int>(AgingMetric::Temp)] = true;
  m_visible[static_cast<int>(AgingMetric::CpuUtil)] = true;
  m_visible[static_cast<int>(AgingMetric::TpuUtil)] = true;

  setObjectName(QStringLiteral("agingMetricsChart"));
  auto *layout = new QVBoxLayout(this);
  layout->setContentsMargins(0, 0, 0, 0);
  layout->setSpacing(6);

  // Legend: multi-select checkboxes (clickable).
  m_legend = new QWidget(this);
  m_legend->setObjectName(QStringLiteral("agingMetricsLegend"));
  auto *legendLayout = new QHBoxLayout(m_legend);
  legendLayout->setContentsMargins(2, 2, 2, 2);
  legendLayout->setSpacing(10);
  for (int i = 0; i < kAgingMetricCount; ++i) {
    const AgingMetric metric = static_cast<AgingMetric>(i);
    auto *check = new QCheckBox(metricLabel(metric), m_legend);
    check->setObjectName(QStringLiteral("agingMetricLegend-") +
                        metricKey(metric));
    check->setChecked(m_visible[i]);
    check->setStyleSheet(
        QStringLiteral("color:%1;").arg(metricColor(metric).name()));
    connect(check, &QCheckBox::toggled, this,
            [this, metric](bool checked) { setMetricVisible(metric, checked); });
    legendLayout->addWidget(check);
    m_checks[i] = check;
  }
  legendLayout->addStretch(1);
  layout->addWidget(m_legend);

  m_plot = new AgingMetricsPlot(this);
  m_plot->setObjectName(QStringLiteral("agingMetricsPlot"));
  layout->addWidget(m_plot, 1);
}

void AgingMetricsChart::setPoints(const QVector<AgingMetricPoint> &points) {
  m_points = downsample(points, 1000);
  m_hoverIndex = -1;
  m_plot->update();
}

void AgingMetricsChart::setMetricVisible(AgingMetric metric, bool visible) {
  const int i = static_cast<int>(metric);
  if (i < 0 || i >= kAgingMetricCount) return;
  m_visible[i] = visible;
  if (m_checks[i] && m_checks[i]->isChecked() != visible) {
    QSignalBlocker blocker(m_checks[i]);
    m_checks[i]->setChecked(visible);
  }
  m_plot->update();
}

bool AgingMetricsChart::isMetricVisible(AgingMetric metric) const {
  const int i = static_cast<int>(metric);
  if (i < 0 || i >= kAgingMetricCount) return false;
  return m_visible[i];
}

QCheckBox *AgingMetricsChart::legendCheckBox(AgingMetric metric) const {
  const int i = static_cast<int>(metric);
  return (i >= 0 && i < kAgingMetricCount) ? m_checks[i] : nullptr;
}

QVector<AgingMetric> AgingMetricsChart::visibleMetrics() const {
  QVector<AgingMetric> out;
  for (int i = 0; i < kAgingMetricCount; ++i) {
    if (m_visible[i]) out.append(static_cast<AgingMetric>(i));
  }
  return out;
}

QString AgingMetricsChart::hoverText(int index) const {
  if (index < 0 || index >= m_points.size()) return QString();
  const AgingMetricPoint &p = m_points.at(index);
  QStringList lines;
  lines << QStringLiteral("时间：%1 s").arg(p.timeSec, 0, 'f', 0);
  for (int i = 0; i < kAgingMetricCount; ++i) {
    const AgingMetric metric = static_cast<AgingMetric>(i);
    lines << QStringLiteral("%1：%2")
                 .arg(metricLabel(metric),
                      formatMetric(metric, p.value(metric), true));
  }
  return lines.join(QLatin1Char('\n'));
}

void AgingMetricsChart::setHoverIndex(int index) {
  if (index < 0 || index >= m_points.size()) {
    m_hoverIndex = -1;
  } else {
    m_hoverIndex = index;
  }
  m_plot->update();
}

QSize AgingMetricsChart::sizeHint() const { return QSize(640, 340); }
QSize AgingMetricsChart::minimumSizeHint() const { return QSize(280, 240); }

QRectF AgingMetricsChart::plotRect() const {
  const bool right = computeRange(m_points, m_visible, true).valid;
  return QRectF(m_plot->rect())
      .adjusted(64, 16, right ? -64 : -20, -50);
}

int AgingMetricsChart::nearestPointIndex(double mouseX) const {
  if (m_points.isEmpty()) return -1;
  const QRectF plot = plotRect();
  double xMin = m_points.first().timeSec;
  double xMax = m_points.last().timeSec;
  if (xMax - xMin < 1e-9) {
    xMin -= 1.0;
    xMax += 1.0;
  }
  double best = 1e18;
  int bestIndex = -1;
  for (int i = 0; i < m_points.size(); ++i) {
    const double fx = (m_points.at(i).timeSec - xMin) / (xMax - xMin);
    const double x = plot.left() + fx * plot.width();
    const double d = std::fabs(x - mouseX);
    if (d < best) {
      best = d;
      bestIndex = i;
    }
  }
  return bestIndex;
}

void AgingMetricsChart::updateHover(int index, const QPointF &pos) {
  m_hoverPos = pos;
  m_hoverIndex = index;
  m_plot->update();
}

void AgingMetricsChart::clearHover() {
  m_hoverIndex = -1;
  m_plot->update();
}

LoopTimingChart::LoopTimingChart(QWidget *parent) : ChartCanvas(parent) {
  setTitle(QStringLiteral("每轮耗时"));
  setAxisTitles(QStringLiteral("轮次"), QStringLiteral("耗时 (秒)"));
  setYDecimals(0);
}

SparklineWidget::SparklineWidget(QWidget *parent) : QWidget(parent) {
  setMinimumSize(120, 32);
  setSizePolicy(QSizePolicy::Expanding, QSizePolicy::Fixed);
}

void SparklineWidget::setPoints(const QVector<QPointF> &points) {
  m_points = points;
  update();
}

void SparklineWidget::paintEvent(QPaintEvent *event) {
  Q_UNUSED(event);
  QPainter painter(this);
  painter.setRenderHint(QPainter::Antialiasing, true);
  painter.fillRect(rect(), color(Theme::BgSecondary));
  if (m_points.size() < 2) return;

  double yMin = m_points.first().y();
  double yMax = m_points.first().y();
  for (const QPointF &point : m_points) {
    yMin = std::min(yMin, point.y());
    yMax = std::max(yMax, point.y());
  }
  const double span = (yMax - yMin) > 1e-9 ? (yMax - yMin) : 1.0;
  const QRectF plot = QRectF(rect()).adjusted(3, 3, -3, -3);

  QPolygonF line;
  line.reserve(m_points.size());
  for (int i = 0; i < m_points.size(); ++i) {
    const double fx =
        m_points.size() > 1 ? static_cast<double>(i) / (m_points.size() - 1)
                            : 0.5;
    const double fy = (m_points.at(i).y() - yMin) / span;
    line << QPointF(plot.left() + fx * plot.width(),
                    plot.bottom() - fy * plot.height());
  }
  painter.setPen(QPen(color(Theme::Accent), 1.5));
  painter.drawPolyline(line);
}
