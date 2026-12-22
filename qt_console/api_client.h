#pragma once

#include <QJsonDocument>
#include <QJsonObject>
#include <QObject>
#include <QUrl>

#include <functional>

class QNetworkAccessManager;

// Small asynchronous JSON client for the existing FastAPI backend.
// The native console never talks to SSH/TFTP directly; it only uses the
// same REST API as the Vue frontend.
class ApiClient : public QObject {
  Q_OBJECT

 public:
  using Callback =
      std::function<void(const QJsonDocument &doc, bool ok, const QString &error)>;
  using StatusCallback = std::function<void(const QJsonDocument &doc, bool ok,
                                            const QString &error, int httpStatus)>;

  explicit ApiClient(const QString &baseUrl, QObject *parent = nullptr);

  void get(const QString &path, Callback cb);
  // Same as get(), but also reports the HTTP status code so callers can treat
  // a missing resource (404) differently from a transport failure.
  void getWithStatus(const QString &path, StatusCallback cb);
  void post(const QString &path, const QJsonObject &body, Callback cb);

 private:
  void send(const QByteArray &method, const QString &path,
            const QJsonDocument &body, StatusCallback cb);

  QNetworkAccessManager *m_nam = nullptr;
  QUrl m_base;
};
