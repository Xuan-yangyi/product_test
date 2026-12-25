#pragma once

#include <QDialog>
#include <QJsonArray>
#include <QJsonObject>
#include <QStringList>

class ApiClient;
class QCloseEvent;
class QComboBox;
class QLabel;
class QLineEdit;
class QPlainTextEdit;
class QProcess;
class QPushButton;
class QSpinBox;
class DataTable;

// OEM SN/MAC pool picker shared by production, IDH and OEM pages.
class OemPickerDialog : public QDialog {
  Q_OBJECT

 public:
  OemPickerDialog(ApiClient *api, const QString &kind,
                  QWidget *parent = nullptr);

  // OEM data is isolated per line: A2 / SE13 / SM13.
  void setLine(const QString &line);
  QJsonObject selected() const;

 private:
  void refresh();
  void fillTable();
  void updateButtons();

  ApiClient *m_api = nullptr;
  QString m_kind;   // "sn" or "mac"
  QString m_line = QStringLiteral("SE13");
  QJsonArray m_items;

  QComboBox *m_status = nullptr;
  QLineEdit *m_batch = nullptr;
  QLabel *m_hint = nullptr;
  DataTable *m_table = nullptr;
  QPushButton *m_ok = nullptr;
};

// Manual-interaction popup for the production flow
// (frontend/src/components/InteractDialog.vue).
class InteractDialog : public QDialog {
  Q_OBJECT

 public:
  explicit InteractDialog(const QJsonObject &request,
                          QWidget *parent = nullptr);
  QJsonObject response() const { return m_response; }

 private:
  void respond(const QString &action);

  QJsonObject m_response;
  QLineEdit *m_input = nullptr;
  QComboBox *m_select = nullptr;
  QString m_valueKey;
};

// File picker dialog that does not upload by itself; the caller decides
// between postMultipart()/putMultipart().
class UploadDialog : public QDialog {
  Q_OBJECT

 public:
  UploadDialog(const QString &title, const QStringList &allowedSuffixes,
               QWidget *parent = nullptr);
  QString filePath() const;

 private:
  void browse();

  QStringList m_suffixes;
  QLineEdit *m_path = nullptr;
  QPushButton *m_ok = nullptr;
};

// Aging node SSH console: quick commands + free-form command execution.
// The backend runs the command over SSH (linaro/linaro) and returns
// stdout/stderr; this dialog only renders the result.
class SshExecDialog : public QDialog {
  Q_OBJECT

 public:
  SshExecDialog(ApiClient *api, const QString &ip, const QString &model,
                const QString &deviceSn, QWidget *parent = nullptr);

 private:
  void addQuickRow(QWidget *parent);
  void run(const QString &command);
  void appendResult(const QString &command, const QJsonObject &doc,
                    bool ok, const QString &error);

  ApiClient *m_api = nullptr;
  QString m_ip;
  QString m_model;
  QString m_deviceSn;
  QLineEdit *m_input = nullptr;
  QSpinBox *m_timeout = nullptr;
  QPushButton *m_run = nullptr;
  QPlainTextEdit *m_output = nullptr;
  QLabel *m_status = nullptr;
};

// Interactive SSH shell (sshpass + ssh -tt) for aging nodes.
class SshShellDialog : public QDialog {
  Q_OBJECT

 public:
  SshShellDialog(const QString &ip, const QString &model,
                 const QString &deviceSn, QWidget *parent = nullptr);
  ~SshShellDialog() override;

 protected:
  void closeEvent(QCloseEvent *event) override;

 private:
  void startShell();
  void stopShell();
  void appendData(const QByteArray &data);

  QString m_ip;
  QPlainTextEdit *m_output = nullptr;
  QLineEdit *m_input = nullptr;
  QProcess *m_process = nullptr;
};

// Simple styled confirmation dialog.
class ConfirmDialog : public QDialog {
  Q_OBJECT

 public:
  ConfirmDialog(const QString &title, const QString &text,
                QWidget *parent = nullptr);
  static bool ask(QWidget *parent, const QString &title, const QString &text);
};
