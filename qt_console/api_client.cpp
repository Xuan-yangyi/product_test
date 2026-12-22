#include "api_client.h"

#include <QJsonParseError>
#include <QNetworkAccessManager>
#include <QNetworkReply>
#include <QNetworkRequest>

ApiClient::ApiClient(const QString &baseUrl, QObject *parent)
    : QObject(parent), m_nam(new QNetworkAccessManager(this)) {
  QString b = baseUrl.trimmed();
  if (!b.endsWith(QLatin1Char('/'))) b += QLatin1Char('/');
  m_base = QUrl(b);
}

void ApiClient::get(const QString &path, Callback cb) {
  getWithStatus(
      path, [cb = std::move(cb)](const QJsonDocument &doc, bool ok,
                                 const QString &error, int) {
        if (cb) cb(doc, ok, error);
      });
}

void ApiClient::getWithStatus(const QString &path, StatusCallback cb) {
  send("GET", path, QJsonDocument(), std::move(cb));
}

void ApiClient::post(const QString &path, const QJsonObject &body, Callback cb) {
  send("POST", path, QJsonDocument(body),
       [cb = std::move(cb)](const QJsonDocument &doc, bool ok,
                            const QString &error, int) {
         if (cb) cb(doc, ok, error);
       });
}

void ApiClient::send(const QByteArray &method, const QString &path,
                     const QJsonDocument &body, StatusCallback cb) {
  QString p = path;
  while (p.startsWith(QLatin1Char('/'))) p.remove(0, 1);

  QNetworkRequest req(m_base.resolved(QUrl(p)));
  req.setHeader(QNetworkRequest::ContentTypeHeader,
                QStringLiteral("application/json"));

  QNetworkReply *reply = nullptr;
  if (method == "GET") {
    reply = m_nam->get(req);
  } else {
    reply = m_nam->post(req, body.toJson(QJsonDocument::Compact));
  }

  connect(reply, &QNetworkReply::finished, this,
          [reply, cb = std::move(cb)]() {
            const QByteArray raw = reply->readAll();
            QJsonParseError perr{};
            const QJsonDocument doc = QJsonDocument::fromJson(raw, &perr);
            const int http =
                reply->attribute(QNetworkRequest::HttpStatusCodeAttribute)
                    .toInt();
            const bool transportOk = reply->error() == QNetworkReply::NoError;
            const bool ok = transportOk && (http == 0 || http < 400) &&
                            perr.error == QJsonParseError::NoError;
            QString err;
            if (!transportOk) {
              err = reply->errorString();
            } else if (http >= 400) {
              err = QStringLiteral("HTTP %1: %2")
                        .arg(http)
                        .arg(QString::fromUtf8(raw.left(300)));
            } else if (perr.error != QJsonParseError::NoError) {
              err = QStringLiteral("JSON: %1").arg(perr.errorString());
            }
            if (cb) cb(doc, ok, err, http);
            reply->deleteLater();
          });
}
