#pragma once

#include <QWidget>

class ApiClient;
class QLabel;
class QPushButton;
class QTimer;

// Top status bar, 36px tall, mirrors frontend/src/components/StatusBar.vue.
class StatusBar : public QWidget {
  Q_OBJECT

 public:
  explicit StatusBar(ApiClient *api, QWidget *parent = nullptr);

  void setMessage(const QString &text, bool error = false);

 signals:
  void healthChanged(bool online, const QString &version);

 private slots:
  void refreshHealth();
  void refreshSerials();
  void refreshRunning();
  void refreshNetwork();
  void tick();
  void showNetworkDialog();

 private:
  void setOnline(bool online);

  ApiClient *m_api = nullptr;
  QLabel *m_dot = nullptr;
  QLabel *m_system = nullptr;
  QLabel *m_serials = nullptr;
  QLabel *m_running = nullptr;
  QPushButton *m_network = nullptr;
  QLabel *m_message = nullptr;
  QLabel *m_time = nullptr;
  QTimer *m_healthTimer = nullptr;
  QTimer *m_serialTimer = nullptr;
  QTimer *m_runningTimer = nullptr;
  QTimer *m_clockTimer = nullptr;
  QTimer *m_messageTimer = nullptr;
  QTimer *m_networkTimer = nullptr;
  bool m_online = false;
  bool m_networkOk = true;
  bool m_networkLogged = false;
  QString m_lastNetworkSummary;
  QString m_clockFormat = QStringLiteral("yyyy-MM-dd HH:mm:ss");
};
