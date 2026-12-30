#pragma once

#include <QJsonDocument>
#include <QJsonObject>
#include <QMap>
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
  using FileCallback =
      std::function<void(bool ok, const QString &errorOrPath)>;

  explicit ApiClient(const QString &baseUrl, QObject *parent = nullptr);

  // context: 回调所属的 QObject（通常是发起请求的页面）。context 销毁后
  // 挂起的 reply 仍会被清理，但回调不会再触发，避免捕获的 this 悬空。
  // 传 nullptr 时沿用旧行为（以 ApiClient 自身为上下文）。
  void get(const QString &path, Callback cb, QObject *context = nullptr);
  // Same as get(), but also reports the HTTP status code so callers can treat
  // a missing resource (404) differently from a transport failure.
  void getWithStatus(const QString &path, StatusCallback cb,
                     QObject *context = nullptr);
  void post(const QString &path, const QJsonObject &body, Callback cb,
            QObject *context = nullptr);
  void put(const QString &path, const QJsonObject &body, Callback cb,
           QObject *context = nullptr);
  void del(const QString &path, Callback cb, QObject *context = nullptr);

  // multipart/form-data uploads (OEM CSV import, profile OEM file, ...).
  void postMultipart(const QString &path, const QMap<QString, QString> &fields,
                     const QString &fileField, const QString &filePath,
                     Callback cb, QObject *context = nullptr);
  void putMultipart(const QString &path, const QMap<QString, QString> &fields,
                    const QString &fileField, const QString &filePath,
                    Callback cb, QObject *context = nullptr);

  // Streams the response body into localPath (CSV export, capture image...).
  void download(const QString &path, const QString &localPath,
                FileCallback cb);

  // Absolute URL for a backend-relative path (used for images).
  QUrl resolve(const QString &path) const;

 private:
  void send(const QByteArray &method, const QString &path,
            const QJsonDocument &body, StatusCallback cb,
            QObject *context = nullptr);
  void sendMultipart(const QByteArray &method, const QString &path,
                     const QMap<QString, QString> &fields,
                     const QString &fileField, const QString &filePath,
                     Callback cb, QObject *context = nullptr);

  QNetworkAccessManager *m_nam = nullptr;
  QUrl m_base;
};
