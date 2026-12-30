#include "api_client.h"

#include <QFile>
#include <QFileInfo>
#include <QHttpMultiPart>
#include <QJsonParseError>
#include <QNetworkAccessManager>
#include <QNetworkReply>
#include <QNetworkRequest>
#include <QSaveFile>

namespace {
bool parseReply(QNetworkReply *reply, QByteArray *raw, QJsonDocument *doc,
                QString *error, int *http) {
  *raw = reply->readAll();
  *http = reply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();

  QJsonParseError perr{};
  *doc = QJsonDocument::fromJson(*raw, &perr);

  const bool transportOk = reply->error() == QNetworkReply::NoError;
  // A successful DELETE/POST may return an empty body; that is not a JSON
  // error.
  const bool empty = raw->trimmed().isEmpty();
  const bool jsonOk = empty || perr.error == QJsonParseError::NoError;
  const bool ok = transportOk && (*http == 0 || *http < 400) && jsonOk;

  if (*http >= 400) {
    // Qt turns HTTP 4xx/5xx into a transport error and its errorString() only
    // says "Error transferring ... server replied: Conflict", hiding the
    // FastAPI {"detail": "..."} message.  Surface the status and body so
    // callers can show the backend reason (e.g. loop budget exhausted 409).
    *error = QStringLiteral("HTTP %1: %2")
                 .arg(*http)
                 .arg(QString::fromUtf8(raw->left(300)));
  } else if (!transportOk) {
    *error = reply->errorString();
  } else if (!jsonOk) {
    *error = QStringLiteral("JSON: %1").arg(perr.errorString());
  }
  return ok;
}
}  // namespace

ApiClient::ApiClient(const QString &baseUrl, QObject *parent)
    : QObject(parent), m_nam(new QNetworkAccessManager(this)) {
  QString b = baseUrl.trimmed();
  if (!b.endsWith(QLatin1Char('/'))) b += QLatin1Char('/');
  m_base = QUrl(b);
}

QUrl ApiClient::resolve(const QString &path) const {
  QString p = path;
  while (p.startsWith(QLatin1Char('/'))) p.remove(0, 1);
  return m_base.resolved(QUrl(p));
}

void ApiClient::get(const QString &path, Callback cb, QObject *context) {
  getWithStatus(
      path,
      [cb = std::move(cb)](const QJsonDocument &doc, bool ok,
                           const QString &error, int) {
        if (cb) cb(doc, ok, error);
      },
      context);
}

void ApiClient::getWithStatus(const QString &path, StatusCallback cb,
                              QObject *context) {
  send("GET", path, QJsonDocument(), std::move(cb), context);
}

void ApiClient::post(const QString &path, const QJsonObject &body, Callback cb,
                     QObject *context) {
  send("POST", path, QJsonDocument(body),
       [cb = std::move(cb)](const QJsonDocument &doc, bool ok,
                            const QString &error, int) {
         if (cb) cb(doc, ok, error);
       },
       context);
}

void ApiClient::put(const QString &path, const QJsonObject &body, Callback cb,
                    QObject *context) {
  send("PUT", path, QJsonDocument(body),
       [cb = std::move(cb)](const QJsonDocument &doc, bool ok,
                            const QString &error, int) {
         if (cb) cb(doc, ok, error);
       },
       context);
}

void ApiClient::del(const QString &path, Callback cb, QObject *context) {
  send("DELETE", path, QJsonDocument(),
       [cb = std::move(cb)](const QJsonDocument &doc, bool ok,
                            const QString &error, int) {
         if (cb) cb(doc, ok, error);
       },
       context);
}

void ApiClient::send(const QByteArray &method, const QString &path,
                     const QJsonDocument &body, StatusCallback cb,
                     QObject *context) {
  QNetworkRequest req(resolve(path));
  req.setHeader(QNetworkRequest::ContentTypeHeader,
                QStringLiteral("application/json"));

  QNetworkReply *reply = nullptr;
  if (method == "GET") {
    reply = m_nam->get(req);
  } else if (method == "PUT") {
    reply = m_nam->put(req, body.toJson(QJsonDocument::Compact));
  } else if (method == "DELETE") {
    reply = m_nam->deleteResource(req);
  } else {
    reply = m_nam->post(req, body.toJson(QJsonDocument::Compact));
  }

  if (!context) context = this;
  // reply 自身负责清理；业务回调绑定到 context，页面销毁后自动断开。
  connect(reply, &QNetworkReply::finished, reply, &QObject::deleteLater);
  connect(reply, &QNetworkReply::finished, context,
          [reply, cb = std::move(cb)]() {
            QByteArray raw;
            QJsonDocument doc;
            QString err;
            int http = 0;
            const bool ok = parseReply(reply, &raw, &doc, &err, &http);
            if (cb) cb(doc, ok, err, http);
          });
}

void ApiClient::postMultipart(const QString &path,
                              const QMap<QString, QString> &fields,
                              const QString &fileField,
                              const QString &filePath, Callback cb,
                              QObject *context) {
  sendMultipart("POST", path, fields, fileField, filePath, std::move(cb),
                context);
}

void ApiClient::putMultipart(const QString &path,
                             const QMap<QString, QString> &fields,
                             const QString &fileField,
                             const QString &filePath, Callback cb,
                             QObject *context) {
  sendMultipart("PUT", path, fields, fileField, filePath, std::move(cb),
                context);
}

void ApiClient::sendMultipart(const QByteArray &method, const QString &path,
                              const QMap<QString, QString> &fields,
                              const QString &fileField,
                              const QString &filePath, Callback cb,
                              QObject *context) {
  auto fail = [cb](const QString &message) {
    if (cb) cb(QJsonDocument(), false, message);
  };

  auto *multi = new QHttpMultiPart(QHttpMultiPart::FormDataType);
  for (auto it = fields.constBegin(); it != fields.constEnd(); ++it) {
    QHttpPart part;
    part.setHeader(QNetworkRequest::ContentDispositionHeader,
                   QStringLiteral("form-data; name=\"%1\"").arg(it.key()));
    part.setBody(it.value().toUtf8());
    multi->append(part);
  }

  if (!fileField.isEmpty() && !filePath.isEmpty()) {
    auto *file = new QFile(filePath);
    if (!file->open(QIODevice::ReadOnly)) {
      const QString message =
          QStringLiteral("无法打开文件: %1").arg(filePath);
      delete file;
      delete multi;
      fail(message);
      return;
    }
    QHttpPart filePart;
    filePart.setHeader(
        QNetworkRequest::ContentDispositionHeader,
        QStringLiteral("form-data; name=\"%1\"; filename=\"%2\"")
            .arg(fileField, QFileInfo(filePath).fileName()));
    filePart.setHeader(QNetworkRequest::ContentTypeHeader,
                       QStringLiteral("application/octet-stream"));
    filePart.setBodyDevice(file);
    file->setParent(multi);
    multi->append(filePart);
  }

  QNetworkRequest req(resolve(path));
  QNetworkReply *reply = nullptr;
  if (method == "PUT") {
    reply = m_nam->put(req, multi);
  } else {
    reply = m_nam->post(req, multi);
  }
  multi->setParent(reply);

  if (!context) context = this;
  connect(reply, &QNetworkReply::finished, reply, &QObject::deleteLater);
  connect(reply, &QNetworkReply::finished, context, [reply, cb]() {
    QByteArray raw;
    QJsonDocument doc;
    QString err;
    int http = 0;
    const bool ok = parseReply(reply, &raw, &doc, &err, &http);
    if (cb) cb(doc, ok, err);
  });
}

void ApiClient::download(const QString &path, const QString &localPath,
                         FileCallback cb) {
  auto *file = new QSaveFile(localPath);
  if (!file->open(QIODevice::WriteOnly)) {
    const QString message =
        QStringLiteral("无法写入文件: %1").arg(localPath);
    delete file;
    if (cb) cb(false, message);
    return;
  }

  QNetworkRequest req(resolve(path));
  QNetworkReply *reply = m_nam->get(req);
  connect(reply, &QNetworkReply::readyRead, file,
          [reply, file]() { file->write(reply->readAll()); });
  connect(reply, &QNetworkReply::finished, this, [reply, file, localPath, cb]() {
    file->write(reply->readAll());
    const int http =
        reply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
    const bool ok = reply->error() == QNetworkReply::NoError &&
                    (http == 0 || http < 400);
    QString error;
    if (!ok) {
      error = reply->error() == QNetworkReply::NoError
                  ? QStringLiteral("HTTP %1").arg(http)
                  : reply->errorString();
      file->cancelWriting();
    } else if (!file->commit()) {
      error = QStringLiteral("保存文件失败: %1").arg(localPath);
    }
    file->deleteLater();
    if (cb) cb(ok, ok ? localPath : error);
    reply->deleteLater();
  });
}
