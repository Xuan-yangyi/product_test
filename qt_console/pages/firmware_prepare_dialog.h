#pragma once

#include <QDialog>
#include <QJsonObject>
#include <QString>

class ApiClient;
class QLabel;
class QProgressBar;
class QPushButton;
class QTimer;

// 拉码时平台固件准备 job 的确定进度对话框。
class FirmwarePrepareDialog : public QDialog {
  Q_OBJECT

 public:
  FirmwarePrepareDialog(ApiClient *api, const QString &jobId,
                        const QString &targetText, bool noFlash,
                        QWidget *parent = nullptr, bool autoPoll = true);

  // offscreen 走查用：直接喂一条 job 状态，不发网络请求。
  void applyJob(const QJsonObject &job);

  QString errorText() const { return m_error; }
  QJsonObject job() const { return m_job; }
  bool cancelled() const { return m_cancelled; }

 private:
  void poll();
  void cancelJob();
  void finishWithError(const QString &text);

  ApiClient *m_api = nullptr;
  QString m_jobId;
  QString m_targetText;
  bool m_noFlash = false;
  bool m_cancelled = false;
  QString m_error;
  QJsonObject m_job;
  QLabel *m_header = nullptr;
  QLabel *m_stageLabels[4] = {nullptr, nullptr, nullptr};
  QProgressBar *m_bar = nullptr;
  QLabel *m_detail = nullptr;
  QLabel *m_errorLabel = nullptr;
  QPushButton *m_cancel = nullptr;
  QTimer *m_timer = nullptr;
  bool m_done = false;
  bool m_autoPoll = true;
};
