#include "ui/charts.h"

#include "ui/theme.h"

#include <QFont>
#include <QFontMetrics>
#include <QLinearGradient>
#include <QPaintEvent>
#include <QPainter>
#include <QPolygonF>

#include <algorithm>
#include <cmath>

namespace {

QColor color(const char *token) {
  return QColor(QString::fromLatin1(token));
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
