#pragma once

#include <QJsonArray>
#include <QJsonObject>
#include <QMainWindow>
#include <QString>

class QLabel;
class QPlainTextEdit;
class QTableWidget;
class QTimer;
class ApiClient;
class DrmVideoPlane;
class BmcvVideoSource;

class MainWindow : public QMainWindow {
  Q_OBJECT

 public:
  explicit MainWindow(const QString &apiBase, QWidget *parent = nullptr);
  ~MainWindow() override;

 private slots:
  void refreshTasks();
  void refreshDetail();
  void refreshHealth();
  void pollInteractions();
  void onTaskSelectionChanged();
  void openCreateTask();
  void pauseSelected();
  void resumeSelected();
  void cancelSelected();
  void testVideoOverlay();
  void toggleCameraPreview();
  void pollCameraState();

 private:
  void buildUi();
  void applyTasks(const QJsonArray &items);
  void applyTask(const QJsonObject &task);
  void applyTest(const QJsonObject &test);
  void applyRuns(const QJsonArray &items);
  void updateButtons();
  QString selectedTaskId() const;
  QString taskIdAt(int row) const;
  QJsonObject findTaskByTestId(const QString &testId) const;
  void setStatusMessage(const QString &text, bool error = false);

  ApiClient *m_api = nullptr;
  DrmVideoPlane *m_video = nullptr;
  BmcvVideoSource *m_camera = nullptr;

  QTableWidget *m_tasks = nullptr;
  QTableWidget *m_cases = nullptr;
  QTableWidget *m_runs = nullptr;
  QPlainTextEdit *m_log = nullptr;
  QLabel *m_headline = nullptr;
  QLabel *m_detailLine = nullptr;
  QLabel *m_videoHost = nullptr;
  QLabel *m_status = nullptr;
  QLabel *m_health = nullptr;

  QTimer *m_taskTimer = nullptr;
  QTimer *m_detailTimer = nullptr;
  QTimer *m_interactTimer = nullptr;
  QTimer *m_healthTimer = nullptr;
  QTimer *m_cameraTimer = nullptr;

  QJsonArray m_taskItems;
  QJsonObject m_currentTask;
  QString m_selectedTaskId;
  QString m_currentTestId;
  QString m_staleTestId;
  bool m_interactionBusy = false;
};
