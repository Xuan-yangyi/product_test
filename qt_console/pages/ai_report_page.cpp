#include "pages/ai_report_page.h"

#include "api_client.h"
#include "ui/theme.h"
#include "ui/widgets.h"

#include <QDateTime>
#include <QHBoxLayout>
#include <QJsonArray>
#include <QJsonDocument>
#include <QLabel>
#include <QPushButton>
#include <QTextBrowser>
#include <QTextDocument>
#include <QUrl>
#include <QVBoxLayout>

namespace {

QString providerLabel(const QString &provider) {
  if (provider == QStringLiteral("claude")) return QStringLiteral("Claude CLI");
  if (provider == QStringLiteral("api")) return QStringLiteral("API Key");
  return QStringLiteral("不可用");
}

QString escapePipe(QString text) {
  text.replace(QLatin1Char('|'), QStringLiteral("\\|"));
  return text;
}

void setMarkdownText(QTextBrowser *browser, const QString &text) {
#if QT_VERSION >= QT_VERSION_CHECK(5, 14, 0)
  browser->document()->setMarkdown(text);
#else
  browser->setPlainText(text);
#endif
}

QString buildMarkdown(const QJsonObject &report) {
  QString title = report.value(QStringLiteral("title")).toString();
  if (title.isEmpty()) title = QStringLiteral("AI 汇总分析报告");
  QString kind = report.value(QStringLiteral("kind_label")).toString();
  if (kind.isEmpty()) kind = report.value(QStringLiteral("kind")).toString();
  const QString provider =
      providerLabel(report.value(QStringLiteral("provider")).toString());
  const double createdEpoch =
      report.value(QStringLiteral("created_at")).toDouble();
  const QString createdAt =
      createdEpoch > 0
          ? QDateTime::fromSecsSinceEpoch(
                static_cast<qint64>(createdEpoch))
                .toString(QStringLiteral("yyyy-MM-dd HH:mm:ss"))
          : QStringLiteral("-");

  QStringList lines;
  lines << QStringLiteral("# %1").arg(title) << QString();
  lines << QStringLiteral("`%1` · 引擎：%2 · 生成时间：%3")
               .arg(kind.isEmpty() ? QStringLiteral("AI") : kind, provider,
                    createdAt);
  lines << QString();

  const QJsonObject stats = report.value(QStringLiteral("stats")).toObject();
  if (!stats.isEmpty()) {
    lines << QStringLiteral(
                 "**总数**: %1　**通过**: %2　**失败**: %3　"
                 "**通过率**: %4%")
                 .arg(stats.value(QStringLiteral("total")).toInt())
                 .arg(stats.value(QStringLiteral("passed")).toInt())
                 .arg(stats.value(QStringLiteral("failed")).toInt())
                 .arg(stats.value(QStringLiteral("pass_rate")).toDouble());
    if (stats.contains(QStringLiteral("abnormal")))
      lines << QStringLiteral("**异常状态**: %1　**分析样本**: %2")
                   .arg(stats.value(QStringLiteral("abnormal")).toInt())
                   .arg(stats.value(QStringLiteral("analyzed")).toInt());
    lines << QString();
  }

  const QJsonArray groups =
      report.value(QStringLiteral("groups")).toArray();
  if (!groups.isEmpty()) {
    lines << QStringLiteral("| 产品线 | 总数 | 通过 | 失败 | 通过率 |");
    lines << QStringLiteral("| --- | --- | --- | --- | --- |");
    for (const QJsonValue &value : groups) {
      const QJsonObject group = value.toObject();
      lines << QStringLiteral("| %1 | %2 | %3 | %4 | %5% |")
                   .arg(escapePipe(
                       group.value(QStringLiteral("model")).toString()))
                   .arg(group.value(QStringLiteral("total")).toInt())
                   .arg(group.value(QStringLiteral("passed")).toInt())
                   .arg(group.value(QStringLiteral("failed")).toInt())
                   .arg(group.value(QStringLiteral("pass_rate")).toDouble());
    }
    lines << QString();
  }

  QString content = report.value(QStringLiteral("content")).toString();
  if (content.trimmed().isEmpty())
    content = QStringLiteral("（报告内容为空）");
  lines << QStringLiteral("---") << QString() << content;
  return lines.join(QLatin1Char('\n'));
}

}  // namespace

AiReportPage::AiReportPage(ApiClient *api, QWidget *parent)
    : PageWidget(api, parent) {
  auto *layout = new QVBoxLayout(this);
  layout->setContentsMargins(Theme::ContentPadding, Theme::ContentPadding,
                             Theme::ContentPadding, Theme::ContentPadding);
  layout->setSpacing(16);

  auto *header = new PageHeader(QStringLiteral("AI 分析报告"), this);
  header->addAction([this]() {
    auto *back = new QPushButton(QStringLiteral("← 返回结果页"), this);
    connect(back, &QPushButton::clicked, this, [this]() {
      emit navigate(Route::Results, QJsonObject());
    });
    return back;
  }());
  m_refreshButton = new QPushButton(QStringLiteral("刷新"), this);
  m_refreshButton->setObjectName(QStringLiteral("primary"));
  header->addAction(m_refreshButton);
  layout->addWidget(header);

  m_reportCard = new Card(QString(), this);
  m_browser = new QTextBrowser(m_reportCard);
  m_browser->setOpenExternalLinks(false);
  m_reportCard->addWidget(m_browser);
  m_empty = new EmptyState(QStringLiteral("暂无报告"), m_reportCard);
  m_empty->hide();
  m_reportCard->addWidget(m_empty);
  layout->addWidget(m_reportCard, 1);

  connect(m_refreshButton, &QPushButton::clicked, this,
          [this]() { refresh(); });
}

void AiReportPage::setParams(const QJsonObject &params) {
  QString id = params.value(QStringLiteral("id")).toString();
  if (id.isEmpty()) id = params.value(QStringLiteral("report_id")).toString();
  m_id = id;
}

void AiReportPage::activate() { refresh(); }

void AiReportPage::deactivate() {}

void AiReportPage::refresh() {
  if (m_id.isEmpty()) {
    showEmpty(QStringLiteral("缺少报告 ID，请返回结果页重新生成"));
    return;
  }
  m_refreshButton->setEnabled(false);
  m_empty->setText(QStringLiteral("正在加载报告…"));
  m_empty->show();
  m_browser->hide();

  const QString id = QString::fromUtf8(QUrl::toPercentEncoding(m_id));
  api()->getWithStatus(
      QStringLiteral("ai/summary/report/") + id,
      [this](const QJsonDocument &doc, bool ok, const QString &error,
             int httpStatus) {
        m_refreshButton->setEnabled(true);
        if (!ok) {
          if (httpStatus == 404)
            showEmpty(QStringLiteral("报告不存在或已过期"));
          else
            showEmpty(QStringLiteral("加载失败：%1").arg(error));
          return;
        }
        if (!doc.isObject()) {
          showEmpty(QStringLiteral("报告不存在或已过期"));
          return;
        }
        renderReport(doc.object());
      });
}

void AiReportPage::showEmpty(const QString &text) {
  m_browser->hide();
  m_empty->setText(text);
  m_empty->show();
  m_reportCard->setTitle(QString());
}

void AiReportPage::renderReport(const QJsonObject &report) {
  m_empty->hide();
  m_browser->show();
  const QString title = report.value(QStringLiteral("title")).toString();
  m_reportCard->setTitle(title.isEmpty()
                             ? QStringLiteral("AI 汇总分析报告")
                             : title);
  setMarkdownText(m_browser, buildMarkdown(report));
}
