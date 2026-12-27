#include "pages/result_detail_page.h"

#include "api_client.h"
#include "ui/theme.h"
#include "ui/widgets.h"

#include <QComboBox>
#include <QFormLayout>
#include <QHBoxLayout>
#include <QJsonArray>
#include <QJsonDocument>
#include <QLabel>
#include <QPlainTextEdit>
#include <QPushButton>
#include <QScrollArea>
#include <QTabWidget>
#include <QTextBrowser>
#include <QTextDocument>
#include <QUrl>
#include <QVBoxLayout>

namespace {

struct BadgeSpec {
  QString text;
  StatusTag::Kind kind;
};

BadgeSpec badgeFor(const QString &result) {
  if (result == QStringLiteral("pass") || result == QStringLiteral("completed"))
    return {QStringLiteral("PASS"), StatusTag::Success};
  if (result == QStringLiteral("fail") || result == QStringLiteral("failed"))
    return {QStringLiteral("FAIL"), StatusTag::Danger};
  if (result == QStringLiteral("running"))
    return {QStringLiteral("RUN"), StatusTag::Warning};
  if (result == QStringLiteral("interrupted"))
    return {QStringLiteral("中断"), StatusTag::Warning};
  if (result == QStringLiteral("pending"))
    return {QStringLiteral("WAIT"), StatusTag::Info};
  if (result == QStringLiteral("skip"))
    return {QStringLiteral("SKIP"), StatusTag::Info};
  if (result == QStringLiteral("stopped"))
    return {QStringLiteral("STOP"), StatusTag::Info};
  return {result.isEmpty() ? QStringLiteral("-") : result.toUpper(),
          StatusTag::Info};
}

QString formatDateTime(const QString &iso) {
  if (iso.isEmpty()) return QStringLiteral("-");
  QString text = iso;
  text.replace(QLatin1Char('T'), QLatin1Char(' '));
  if (text.size() > 19) text = text.left(19);
  return text;
}

QString formatDuration(double seconds) {
  if (seconds <= 0) return QStringLiteral("-");
  const int total = static_cast<int>(seconds);
  const int h = total / 3600;
  const int m = (total % 3600) / 60;
  const int s = total % 60;
  if (h > 0)
    return QStringLiteral("%1h %2m %3s").arg(h).arg(m).arg(s);
  if (m > 0) return QStringLiteral("%1m %2s").arg(m).arg(s);
  return QStringLiteral("%1s").arg(s);
}

void setMarkdownText(QTextBrowser *browser, const QString &text) {
#if QT_VERSION >= QT_VERSION_CHECK(5, 14, 0)
  browser->document()->setMarkdown(text);
#else
  browser->setPlainText(text);
#endif
}

QString extractAnalysis(const QJsonObject &obj) {
  QString text = obj.value(QStringLiteral("analysis")).toString();
  if (text.isEmpty()) text = obj.value(QStringLiteral("reply")).toString();
  if (text.isEmpty()) text = obj.value(QStringLiteral("content")).toString();
  if (text.isEmpty() && !obj.isEmpty())
    text = QString::fromUtf8(
        QJsonDocument(obj).toJson(QJsonDocument::Indented));
  if (text.isEmpty()) text = QStringLiteral("分析完成，无特殊发现。");
  return text;
}

QWidget *tagCell(const BadgeSpec &spec, QWidget *parent) {
  auto *host = new QWidget(parent);
  auto *layout = new QHBoxLayout(host);
  layout->setContentsMargins(0, 0, 0, 0);
  layout->setAlignment(Qt::AlignCenter);
  layout->addWidget(new StatusTag(spec.kind, spec.text, host));
  return host;
}

QStringList logLines(const QJsonDocument &doc) {
  QStringList lines;
  if (!doc.isObject()) return lines;
  const QJsonArray array =
      doc.object().value(QStringLiteral("lines")).toArray();
  for (const QJsonValue &value : array) lines << value.toString();
  return lines;
}

}  // namespace

ResultDetailPage::ResultDetailPage(ApiClient *api, QWidget *parent)
    : PageWidget(api, parent) {
  auto *root = new QVBoxLayout(this);
  root->setContentsMargins(Theme::ContentPadding, Theme::ContentPadding,
                           Theme::ContentPadding, Theme::ContentPadding);
  root->setSpacing(16);

  // ---------------- 顶部：返回 + 标题 ----------------
  auto *topRow = new QHBoxLayout();
  topRow->setSpacing(12);
  auto *back = new QPushButton(QStringLiteral("← 返回"), this);
  auto *header = new PageHeader(QStringLiteral("测试详情"), this);
  topRow->addWidget(back);
  topRow->addWidget(header, 1);
  root->addLayout(topRow);

  auto *scroll = new QScrollArea(this);
  scroll->setWidgetResizable(true);
  scroll->setFrameShape(QFrame::NoFrame);
  scroll->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
  auto *container = new QWidget(scroll);
  auto *content = new QVBoxLayout(container);
  content->setContentsMargins(0, 0, 0, 0);
  content->setSpacing(16);
  scroll->setWidget(container);
  root->addWidget(scroll, 1);

  m_empty = new EmptyState(QStringLiteral("暂无数据"), container);
  m_empty->hide();
  content->addWidget(m_empty);

  // ---------------- 概览 ----------------
  m_overviewCard = new Card(QStringLiteral("测试概览"), container);
  auto *form = new QFormLayout();
  form->setHorizontalSpacing(18);
  form->setVerticalSpacing(8);
  form->setLabelAlignment(Qt::AlignRight | Qt::AlignVCenter);

  auto makeValue = [this](const QString &text) {
    auto *label = new QLabel(text, this);
    label->setTextInteractionFlags(Qt::TextSelectableByMouse);
    return label;
  };
  m_testIdValue = makeValue(QStringLiteral("-"));
  m_testTypeValue = makeValue(QStringLiteral("-"));
  m_testCodeValue = makeValue(QStringLiteral("-"));
  m_woNoValue = makeValue(QStringLiteral("-"));
  m_productValue = makeValue(QStringLiteral("-"));
  m_serialValue = makeValue(QStringLiteral("-"));
  m_deviceSnValue = makeValue(QStringLiteral("-"));
  m_refSnValue = makeValue(QStringLiteral("-"));
  m_claimKeyValue = makeValue(QStringLiteral("-"));
  m_boardSnValue = makeValue(QStringLiteral("-"));
  m_deviceIpValue = makeValue(QStringLiteral("-"));
  m_stopReasonValue = makeValue(QStringLiteral("-"));
  m_countsValue = makeValue(QStringLiteral("0 / 0 / 0"));
  m_durationValue = makeValue(QStringLiteral("-"));
  m_createdValue = makeValue(QStringLiteral("-"));
  m_finishedValue = makeValue(QStringLiteral("-"));

  m_statusTag = new StatusTag(StatusTag::Info, QStringLiteral("-"));
  auto *statusHost = new QWidget(m_overviewCard);
  auto *statusLayout = new QHBoxLayout(statusHost);
  statusLayout->setContentsMargins(0, 0, 0, 0);
  statusLayout->setAlignment(Qt::AlignLeft);
  statusLayout->addWidget(m_statusTag);
  statusLayout->addStretch(1);

  form->addRow(mutedLabel(QStringLiteral("测试 ID")), m_testIdValue);
  form->addRow(mutedLabel(QStringLiteral("测试类型")), m_testTypeValue);
  form->addRow(mutedLabel(QStringLiteral("产测码")), m_testCodeValue);
  form->addRow(mutedLabel(QStringLiteral("工单号")), m_woNoValue);
  form->addRow(mutedLabel(QStringLiteral("产品型号")), m_productValue);
  form->addRow(mutedLabel(QStringLiteral("序列号")), m_serialValue);
  form->addRow(mutedLabel(QStringLiteral("Device SN")), m_deviceSnValue);
  form->addRow(mutedLabel(QStringLiteral("原 DEVICE_SN（ref_sn）")),
               m_refSnValue);
  form->addRow(mutedLabel(QStringLiteral("认领键（claim_key）")),
               m_claimKeyValue);
  form->addRow(mutedLabel(QStringLiteral("主板 SN")), m_boardSnValue);
  form->addRow(mutedLabel(QStringLiteral("设备 IP")), m_deviceIpValue);
  form->addRow(mutedLabel(QStringLiteral("状态")), statusHost);
  form->addRow(mutedLabel(QStringLiteral("停止原因")), m_stopReasonValue);
  form->addRow(mutedLabel(QStringLiteral("通过/失败/跳过")), m_countsValue);
  form->addRow(mutedLabel(QStringLiteral("耗时")), m_durationValue);
  form->addRow(mutedLabel(QStringLiteral("创建时间")), m_createdValue);
  form->addRow(mutedLabel(QStringLiteral("完成时间")), m_finishedValue);
  m_overviewCard->addWidget(
      [form, card = m_overviewCard]() {
        auto *host = new QWidget(card);
        host->setLayout(form);
        return host;
      }());
  content->addWidget(m_overviewCard);

  m_skipAlert = new QLabel(container);
  m_skipAlert->setObjectName(QStringLiteral("skipAlert"));
  m_skipAlert->setWordWrap(true);
  m_skipAlert->setTextFormat(Qt::RichText);
  m_skipAlert->setStyleSheet(QStringLiteral(
      "color:%1; background-color: rgba(230,162,60,0.12);"
      " border: 1px solid %1; border-radius: 4px; padding: 8px;")
      .arg(QString::fromLatin1(Theme::Warning)));
  m_skipAlert->hide();
  content->addWidget(m_skipAlert);

  // ---------------- 步骤 ----------------
  m_stepsCard = new Card(QStringLiteral("步骤结果"), container);
  m_stepsTable = new DataTable(m_stepsCard);
  m_stepsTable->setHeaders({QStringLiteral("#"),
                            QStringLiteral("步骤"),
                            QStringLiteral("结果"),
                            QStringLiteral("耗时"),
                            QStringLiteral("消息")});
  m_stepsTable->setMinimumHeight(160);
  m_stepsCard->addWidget(m_stepsTable);
  m_stepsCard->hide();
  content->addWidget(m_stepsCard);

  // ---------------- 日志 ----------------
  m_logCard = new Card(QStringLiteral("测试日志"), container);
  m_tabs = new QTabWidget(m_logCard);
  m_tabs->setMinimumHeight(320);

  m_agingLog = new QPlainTextEdit(m_tabs);
  m_agingLog->setObjectName(QStringLiteral("logView"));
  m_agingLog->setReadOnly(true);
  m_agingLog->setLineWrapMode(QPlainTextEdit::WidgetWidth);
  m_agingLog->setPlaceholderText(QStringLiteral("暂无老化日志"));
  m_tabs->addTab(m_agingLog, QStringLiteral("老化日志"));

  m_syslog = new QPlainTextEdit(m_tabs);
  m_syslog->setObjectName(QStringLiteral("logView"));
  m_syslog->setReadOnly(true);
  m_syslog->setLineWrapMode(QPlainTextEdit::WidgetWidth);
  m_syslog->setPlaceholderText(QStringLiteral("暂无系统日志"));
  m_tabs->addTab(m_syslog, QStringLiteral("系统日志"));

  auto *aiTab = new QWidget(m_tabs);
  auto *aiLayout = new QVBoxLayout(aiTab);
  aiLayout->setContentsMargins(10, 10, 10, 10);
  aiLayout->setSpacing(8);
  auto *aiControls = new QHBoxLayout();
  aiControls->setSpacing(8);
  m_aiKind = new QComboBox(aiTab);
  m_aiKind->addItem(QStringLiteral("接口测试"), QStringLiteral("interface"));
  m_aiKind->addItem(QStringLiteral("老化测试"), QStringLiteral("aging"));
  m_aiKind->addItem(QStringLiteral("全部"), QStringLiteral("all"));
  m_aiQuick = new QPushButton(QStringLiteral("快速分析"), aiTab);
  m_aiQuick->setObjectName(QStringLiteral("primary"));
  m_aiErrors = new QPushButton(QStringLiteral("分析错误"), aiTab);
  m_aiErrors->setObjectName(QStringLiteral("warning"));
  m_aiClaude = new QPushButton(QStringLiteral("深度分析 (Claude)"), aiTab);
  m_aiClaude->setObjectName(QStringLiteral("success"));
  m_aiSummary = new QPushButton(QStringLiteral("生成汇总报告"), aiTab);
  aiControls->addWidget(m_aiKind);
  aiControls->addWidget(m_aiQuick);
  aiControls->addWidget(m_aiErrors);
  aiControls->addWidget(m_aiClaude);
  aiControls->addWidget(m_aiSummary);
  aiControls->addStretch(1);
  aiLayout->addLayout(aiControls);
  m_aiStatus = new QLabel(
      QStringLiteral("点击按钮分析本测试日志；汇总报告会在新页面打开"), aiTab);
  m_aiStatus->setObjectName(QStringLiteral("muted"));
  aiLayout->addWidget(m_aiStatus);
  m_aiBrowser = new QTextBrowser(aiTab);
  m_aiBrowser->setPlaceholderText(QStringLiteral("AI 分析结果将显示在这里"));
  aiLayout->addWidget(m_aiBrowser, 1);
  m_tabs->addTab(aiTab, QStringLiteral("AI 分析"));

  m_logCard->addWidget(m_tabs);
  content->addWidget(m_logCard, 1);

  connect(back, &QPushButton::clicked, this, [this]() {
    emit navigate(Route::Results, QJsonObject());
  });
  connect(m_aiQuick, &QPushButton::clicked, this, [this]() {
    const QByteArray id = QUrl::toPercentEncoding(m_id);
    runAnalysis(QStringLiteral("ai/analyze/") + QString::fromUtf8(id),
                QStringLiteral("正在分析日志…"));
  });
  connect(m_aiErrors, &QPushButton::clicked, this, [this]() {
    const QByteArray id = QUrl::toPercentEncoding(m_id);
    runAnalysis(QStringLiteral("ai/analyze/") + QString::fromUtf8(id) +
                    QStringLiteral("/errors"),
                QStringLiteral("正在分析错误…"));
  });
  connect(m_aiClaude, &QPushButton::clicked, this, [this]() {
    const QByteArray id = QUrl::toPercentEncoding(m_id);
    runAnalysis(QStringLiteral("ai/claude-analyze/") + QString::fromUtf8(id),
                QStringLiteral("Claude 深度分析中，可能需要 1-3 分钟…"));
  });
  connect(m_aiSummary, &QPushButton::clicked, this,
          [this]() { runSummary(); });
}

void ResultDetailPage::setParams(const QJsonObject &params) {
  QString id = params.value(QStringLiteral("id")).toString();
  if (id.isEmpty()) id = params.value(QStringLiteral("test_id")).toString();
  m_id = id;
}

void ResultDetailPage::activate() { refresh(); }

void ResultDetailPage::deactivate() {}

void ResultDetailPage::refresh() {
  if (m_id.isEmpty()) {
    showError(QStringLiteral("缺少测试 ID，请从测试结果列表进入"));
    return;
  }
  m_empty->hide();
  m_overviewCard->show();
  m_logCard->show();
  applyDetail(QJsonObject());
  loadDetail();
  loadLogs();
  loadSyslog();
}

void ResultDetailPage::showError(const QString &text) {
  m_empty->setText(text);
  m_empty->show();
  m_overviewCard->hide();
  if (m_skipAlert) m_skipAlert->hide();
  m_stepsCard->hide();
  m_logCard->hide();
}

void ResultDetailPage::loadDetail() {
  const QString id = QString::fromUtf8(QUrl::toPercentEncoding(m_id));
  api()->getWithStatus(
      QStringLiteral("results/") + id,
      [this](const QJsonDocument &doc, bool ok, const QString &error,
             int httpStatus) {
        if (!ok) {
          if (httpStatus == 404) {
            showError(QStringLiteral("测试结果不存在"));
          } else {
            showError(QStringLiteral("加载失败：%1").arg(error));
            emit statusMessage(QStringLiteral("测试详情加载失败：%1").arg(error),
                               true);
          }
          return;
        }
        if (!doc.isObject()) {
          showError(QStringLiteral("测试结果不存在"));
          return;
        }
        m_empty->hide();
        m_overviewCard->show();
        m_logCard->show();
        applyDetail(doc.object());
      });
}

void ResultDetailPage::applyDetail(const QJsonObject &detail) {
  auto text = [&detail](const char *key) {
    const QString value =
        detail.value(QString::fromLatin1(key)).toString();
    return value.isEmpty() ? QStringLiteral("-") : value;
  };

  m_testIdValue->setText(text("test_id"));
  m_testTypeValue->setText(text("test_type"));
  m_testCodeValue->setText(text("test_code"));
  m_woNoValue->setText(text("wo_no"));
  m_productValue->setText(text("product_model"));
  m_serialValue->setText(text("serial_number"));
  m_deviceSnValue->setText(text("device_sn"));
  const QJsonObject params =
      detail.value(QStringLiteral("params")).toObject();
  auto paramText = [&params](const char *key) {
    const QString value =
        params.value(QString::fromLatin1(key)).toString().trimmed();
    return value.isEmpty() ? QStringLiteral("-") : value;
  };
  m_refSnValue->setText(paramText("ref_sn"));
  m_claimKeyValue->setText(paramText("claim_key"));
  m_boardSnValue->setText(text("board_sn"));
  m_deviceIpValue->setText(text("device_ip"));
  const QString stopReason =
      detail.value(QStringLiteral("stop_reason")).toString().trimmed();
  QString stopReasonText = QStringLiteral("-");
  if (!stopReason.isEmpty()) {
    if (stopReason == QStringLiteral("aborted"))
      stopReasonText = QStringLiteral("人工停止");
    else if (stopReason == QStringLiteral("timeout"))
      stopReasonText = QStringLiteral("超时");
    else if (stopReason == QStringLiteral("stopped"))
      stopReasonText = QStringLiteral("已停止");
    else if (stopReason == QStringLiteral("interrupted"))
      stopReasonText = QStringLiteral("平台重启中断");
    else
      stopReasonText = stopReason;
  }
  m_stopReasonValue->setText(stopReasonText);

  const BadgeSpec badge = badgeFor(
      detail.value(QStringLiteral("status")).toString());
  m_statusTag->setTextAndKind(badge.text, badge.kind);

  m_countsValue->setText(QStringLiteral("%1 / %2 / %3")
                             .arg(detail.value(QStringLiteral("passed")).toInt())
                             .arg(detail.value(QStringLiteral("failed")).toInt())
                             .arg(detail.value(QStringLiteral("skipped"))
                                      .toInt()));
  m_durationValue->setText(formatDuration(
      detail.value(QStringLiteral("duration_seconds")).toDouble()));
  m_createdValue->setText(formatDateTime(
      detail.value(QStringLiteral("created_at")).toString()));
  m_finishedValue->setText(formatDateTime(
      detail.value(QStringLiteral("finished_at")).toString()));

  const QJsonArray steps =
      detail.value(QStringLiteral("steps")).toArray();
  QStringList skipped;
  for (const QJsonValue &value : steps) {
    const QJsonObject step = value.toObject();
    if (step.value(QStringLiteral("result")).toString() !=
        QStringLiteral("skip"))
      continue;
    QString label = step.value(QStringLiteral("step_label")).toString();
    if (label.isEmpty())
      label = step.value(QStringLiteral("step_name")).toString();
    const QString msg = step.value(QStringLiteral("message")).toString();
    skipped << QStringLiteral("%1：%2")
                   .arg(label.toHtmlEscaped(),
                        msg.isEmpty() ? QStringLiteral("未验证")
                                      : msg.toHtmlEscaped());
  }
  if (m_skipAlert) {
    if (skipped.isEmpty()) {
      m_skipAlert->clear();
      m_skipAlert->hide();
    } else {
      m_skipAlert->setText(
          QStringLiteral("<b>本次测试有 %1 项跳过（未验证）</b><br/>%2")
              .arg(skipped.size())
              .arg(skipped.join(QStringLiteral("<br/>"))));
      m_skipAlert->show();
    }
  }
  m_stepsTable->setRowCountSafe(steps.size());
  m_stepsCard->setTitle(
      QStringLiteral("步骤结果 (%1)").arg(steps.size()));
  for (int row = 0; row < steps.size(); ++row) {
    const QJsonObject step = steps.at(row).toObject();
    m_stepsTable->setItem(
        row, 0,
        new QTableWidgetItem(
            QString::number(step.value(QStringLiteral("step_index")).toInt())));
    QString label = step.value(QStringLiteral("step_label")).toString();
    if (label.isEmpty())
      label = step.value(QStringLiteral("step_name")).toString();
    m_stepsTable->setItem(row, 1, new QTableWidgetItem(label));
    const BadgeSpec stepBadge = badgeFor(
        step.value(QStringLiteral("result")).toString());
    m_stepsTable->setCellWidget(row, 2, tagCell(stepBadge, m_stepsTable));
    const int durationMs =
        step.value(QStringLiteral("duration_ms")).toInt();
    m_stepsTable->setItem(
        row, 3,
        new QTableWidgetItem(durationMs > 0
                                 ? QStringLiteral("%1ms").arg(durationMs)
                                 : QStringLiteral("-")));
    m_stepsTable->setItem(
        row, 4,
        new QTableWidgetItem(
            step.value(QStringLiteral("message")).toString()));
  }
  m_stepsCard->setVisible(steps.size() > 0);
}

void ResultDetailPage::loadLogs() {
  const QString id = QString::fromUtf8(QUrl::toPercentEncoding(m_id));
  api()->get(QStringLiteral("results/") + id + QStringLiteral("/logs"),
             [this](const QJsonDocument &doc, bool ok, const QString &) {
               m_agingLog->clear();
               if (!ok) {
                 m_agingLog->setPlaceholderText(
                     QStringLiteral("老化日志加载失败"));
                 return;
               }
               const QStringList lines = logLines(doc);
               m_agingLog->setPlaceholderText(QStringLiteral("暂无老化日志"));
               m_agingLog->setPlainText(lines.join(QLatin1Char('\n')));
             });
}

void ResultDetailPage::loadSyslog() {
  const QString id = QString::fromUtf8(QUrl::toPercentEncoding(m_id));
  api()->get(QStringLiteral("results/") + id + QStringLiteral("/syslog"),
             [this](const QJsonDocument &doc, bool ok, const QString &) {
               m_syslog->clear();
               if (!ok) {
                 m_syslog->setPlaceholderText(
                     QStringLiteral("系统日志加载失败"));
                 return;
               }
               const QStringList lines = logLines(doc);
               m_syslog->setPlaceholderText(QStringLiteral("暂无系统日志"));
               m_syslog->setPlainText(lines.join(QLatin1Char('\n')));
             });
}

void ResultDetailPage::setAiBusy(bool busy) {
  m_aiQuick->setEnabled(!busy);
  m_aiErrors->setEnabled(!busy);
  m_aiClaude->setEnabled(!busy);
  m_aiSummary->setEnabled(!busy);
}

void ResultDetailPage::runAnalysis(const QString &path,
                                   const QString &busyText) {
  if (m_id.isEmpty()) return;
  setAiBusy(true);
  m_aiStatus->setText(busyText);
  api()->post(path, QJsonObject(),
              [this](const QJsonDocument &doc, bool ok,
                     const QString &error) {
                setAiBusy(false);
                if (!ok) {
                  m_aiStatus->setText(
                      QStringLiteral("分析失败：%1").arg(error));
                  emit statusMessage(
                      QStringLiteral("AI 分析失败：%1").arg(error), true);
                  return;
                }
                setMarkdownText(
                    m_aiBrowser,
                    extractAnalysis(doc.isObject() ? doc.object()
                                                   : QJsonObject()));
                m_aiStatus->setText(QStringLiteral("分析完成"));
              });
}

void ResultDetailPage::runSummary() {
  if (m_id.isEmpty()) return;
  const QString kind = m_aiKind->currentData().toString();
  QJsonObject body;
  body.insert(QStringLiteral("scope"), QStringLiteral("selected"));
  QJsonArray ids;
  ids.append(m_id);
  body.insert(QStringLiteral("test_ids"), ids);
  body.insert(QStringLiteral("product_lines"), QJsonArray());
  body.insert(QStringLiteral("filters"), QJsonObject());
  body.insert(QStringLiteral("limit"), 1);

  setAiBusy(true);
  m_aiStatus->setText(
      QStringLiteral("正在生成汇总报告（约 30~90 秒）…"));
  api()->post(QStringLiteral("ai/summary/") + kind, body,
              [this](const QJsonDocument &doc, bool ok,
                     const QString &error) {
                setAiBusy(false);
                if (!ok) {
                  m_aiStatus->setText(
                      QStringLiteral("生成失败：%1").arg(error));
                  emit statusMessage(
                      QStringLiteral("AI 汇总分析失败：%1").arg(error), true);
                  return;
                }
                const QJsonObject obj = doc.isObject() ? doc.object()
                                                       : QJsonObject();
                const QString reportId =
                    obj.value(QStringLiteral("report_id")).toString();
                if (!reportId.isEmpty()) {
                  m_aiStatus->setText(QStringLiteral("报告已生成，正在打开…"));
                  QJsonObject params;
                  params.insert(QStringLiteral("id"), reportId);
                  emit navigate(Route::AiReport, params);
                  return;
                }
                const QString analysis = extractAnalysis(obj);
                setMarkdownText(m_aiBrowser, analysis);
                m_aiStatus->setText(QStringLiteral("未生成报告，已显示分析内容"));
              });
}
