#include "pages/firmware_prepare_dialog.h"

#include "api_client.h"
#include "ui/theme.h"

#include <QDialogButtonBox>
#include <QHBoxLayout>
#include <QJsonDocument>
#include <QStringList>
#include <QLabel>
#include <QProgressBar>
#include <QPushButton>
#include <QTimer>
#include <QVBoxLayout>

namespace {
QString humanError(const QString &code) {
  if (code == QStringLiteral("package_not_found") ||
      code == QStringLiteral("fw_package_not_found"))
    return QStringLiteral("固件池里没有这个版本，请产线负责人导入固件包");
  if (code == QStringLiteral("disk_full") ||
      code == QStringLiteral("fw_disk_low"))
    return QStringLiteral("存储空间不足，无法解压固件");
  if (code == QStringLiteral("tftp_busy") ||
      code == QStringLiteral("fw_tftp_busy"))
    return QStringLiteral("有板子正在烧录，请稍后重试");
  if (code == QStringLiteral("extra_files") ||
      code == QStringLiteral("fw_root_not_clean"))
    return QStringLiteral("TFTP 根有清单外文件，请产线负责人处理");
  if (code == QStringLiteral("package_not_attested"))
    return QStringLiteral("该固件包未背书，请先在固件页确认");
  if (code == QStringLiteral("identity_failed"))
    return QStringLiteral("固件包校验未通过");
  if (code == QStringLiteral("interrupted"))
    return QStringLiteral("平台重启，固件准备已中断，请重新拉码");
  if (code == QStringLiteral("fw_job_not_cancellable"))
    return QStringLiteral("固件已开始清理/解压，不能取消");
  if (code == QStringLiteral("cancelled"))
    return QStringLiteral("已取消固件准备");
  return QStringLiteral("固件准备失败，请上报产线负责人");
}

QString gb(qint64 bytes) {
  return QStringLiteral("%1 GB").arg(bytes / 1073741824.0, 0, 'f', 2);
}
}  // namespace

FirmwarePrepareDialog::FirmwarePrepareDialog(ApiClient *api,
                                             const QString &jobId,
                                             const QString &targetText,
                                             bool noFlash, QWidget *parent,
                                             bool autoPoll)
    : QDialog(parent), m_api(api), m_jobId(jobId),
      m_targetText(targetText), m_noFlash(noFlash), m_autoPoll(autoPoll) {
  setWindowTitle(QStringLiteral("正在准备固件"));
  setWindowModality(Qt::ApplicationModal);
  setMinimumWidth(560);
  auto *root = new QVBoxLayout(this);
  root->setSpacing(10);
  m_header = new QLabel(this);
  m_header->setWordWrap(true);
  m_header->setStyleSheet(QStringLiteral("font-size:16px;font-weight:bold;"));
  root->addWidget(m_header);

  const QStringList names = noFlash
      ? QStringList{QStringLiteral("① 检查当前固件"),
                    QStringLiteral("② 清理 TFTP 根"),
                    QStringLiteral("③ 完成")}
      : QStringList{QStringLiteral("① 检查当前固件"),
                    QStringLiteral("② 查找固件包"),
                    QStringLiteral("③ 解压固件"),
                    QStringLiteral("④ 写入完成")};
  for (int i = 0; i < names.size(); ++i) {
    auto *l = new QLabel(names[i] + QStringLiteral("    等待中"), this);
    l->setWordWrap(true);
    m_stageLabels[i] = l;
    root->addWidget(l);
  }
  m_bar = new QProgressBar(this);
  m_bar->setRange(0, 100);
  m_bar->setValue(0);
  m_bar->setTextVisible(true);
  if (noFlash) {
    setMinimumWidth(420);
    m_bar->hide();
  } else {
    root->addWidget(m_bar);
  }
  m_detail = new QLabel(QStringLiteral("正在连接准备任务…"), this);
  m_detail->setWordWrap(true);
  root->addWidget(m_detail);
  m_errorLabel = new QLabel(this);
  m_errorLabel->setWordWrap(true);
  m_errorLabel->setStyleSheet(QStringLiteral("color:#c62828;"));
  m_errorLabel->hide();
  root->addWidget(m_errorLabel);

  auto *row = new QHBoxLayout();
  row->addStretch(1);
  m_cancel = new QPushButton(QStringLiteral("取消"), this);
  row->addWidget(m_cancel);
  root->addLayout(row);
  connect(m_cancel, &QPushButton::clicked, this,
          [this]() { cancelJob(); });
  m_timer = new QTimer(this);
  connect(m_timer, &QTimer::timeout, this, [this]() { poll(); });
  if (m_autoPoll) {
    m_timer->start(700);
    poll();
  }
  m_header->setText(noFlash
      ? QStringLiteral("正在准备固件（本次不需要烧录）")
      : QStringLiteral("正在准备固件（本次需要烧录 %1）").arg(m_targetText));
}

void FirmwarePrepareDialog::poll() {
  if (m_done) return;
  m_api->get(QStringLiteral("firmware/jobs/%1").arg(m_jobId),
             [this](const QJsonDocument &doc, bool ok, const QString &err) {
               if (!ok) {
                 finishWithError(err.isEmpty()
                                     ? QStringLiteral("无法读取固件准备进度")
                                     : err);
                 return;
               }
               const QJsonObject data =
                   doc.object().value(QStringLiteral("data")).toObject();
               applyJob(data);
             });
}

void FirmwarePrepareDialog::applyJob(const QJsonObject &job) {
  m_job = job;
  const QString status = job.value(QStringLiteral("status")).toString();
  const QString stage = job.value(QStringLiteral("stage")).toString();
  const int percent = job.value(QStringLiteral("percent")).toInt();
  const qint64 done = qint64(job.value(QStringLiteral("bytes_done")).toDouble());
  const qint64 total = qint64(job.value(QStringLiteral("bytes_total")).toDouble());
  m_bar->setValue(qBound(0, percent, 100));
  if (total > 0)
    m_detail->setText(QStringLiteral("%1 / %2").arg(gb(done), gb(total)));
  else
    m_detail->setText(QStringLiteral("%1%").arg(qBound(0, percent, 100)));

  int idx = 0;
  if (m_noFlash) {
    idx = stage == QStringLiteral("cleaning") ? 1
        : (stage == QStringLiteral("done") || status == QStringLiteral("done")) ? 2 : 0;
  } else {
    if (stage == QStringLiteral("locating") || stage == QStringLiteral("verifying"))
      idx = 1;
    else if (stage == QStringLiteral("extracting"))
      idx = 2;
    else if (stage == QStringLiteral("finalizing") ||
             stage == QStringLiteral("done") || status == QStringLiteral("done"))
      idx = 3;
  }
  for (int i = 0; i < 4; ++i) {
    if (!m_stageLabels[i]) continue;
    QString suffix;
    if (i < idx || status == QStringLiteral("done")) suffix = QStringLiteral("    ✔");
    else if (i == idx) suffix = QStringLiteral("    进行中");
    else suffix = QStringLiteral("    等待中");
    QString text = m_stageLabels[i]->text();
    const int p = text.indexOf(QStringLiteral("    "));
    if (p >= 0) text = text.left(p);
    m_stageLabels[i]->setText(text + suffix);
    m_stageLabels[i]->setStyleSheet(
        (i < idx || status == QStringLiteral("done"))
            ? QStringLiteral("color:#2e7d32;")
            : (i == idx ? QStringLiteral("color:#409eff;") : QString()));
  }
  if (stage == QStringLiteral("cleaning") ||
      stage == QStringLiteral("extracting") ||
      stage == QStringLiteral("finalizing"))
    m_cancel->setEnabled(false);

  if (status == QStringLiteral("done")) {
    m_done = true;
    m_timer->stop();
    m_cancel->setEnabled(false);
    m_bar->setValue(100);
    if (m_autoPoll) accept();
    return;
  }
  if (status == QStringLiteral("failed") ||
      status == QStringLiteral("interrupted") ||
      status == QStringLiteral("cancelled")) {
    m_error = humanError(job.value(QStringLiteral("error_code")).toString());
    finishWithError(m_error);
  }
}

void FirmwarePrepareDialog::cancelJob() {
  if (m_done) return;
  m_cancel->setEnabled(false);
  m_api->post(QStringLiteral("firmware/jobs/%1/cancel").arg(m_jobId),
              QJsonObject(),
              [this](const QJsonDocument &, bool ok, const QString &err) {
                if (!ok) {
                  m_cancel->setEnabled(true);
                  m_errorLabel->setText(err);
                  m_errorLabel->show();
                  return;
                }
                m_cancelled = true;
                m_done = true;
                m_timer->stop();
                m_error = QStringLiteral("已取消固件准备");
                reject();
              });
}

void FirmwarePrepareDialog::finishWithError(const QString &text) {
  if (m_done) return;
  m_done = true;
  m_timer->stop();
  m_error = text;
  m_cancel->setText(QStringLiteral("关闭"));
  m_cancel->setEnabled(true);
  disconnect(m_cancel, nullptr, this, nullptr);
  connect(m_cancel, &QPushButton::clicked, this, &QDialog::reject);
  m_errorLabel->setText(text);
  m_errorLabel->show();
  m_detail->setText(QStringLiteral("准备未完成"));
}
