#include "ui/shell_audit.h"

#include <QDate>
#include <QDateTime>
#include <QDir>
#include <QFile>
#include <QRegularExpression>
#include <QTextStream>

#include <cstdio>

namespace {
QString jsonEscape(const QString &text) {
  QString out;
  out.reserve(text.size());
  for (QChar ch : text) {
    switch (ch.unicode()) {
      case '\\': out += QStringLiteral("\\\\"); break;
      case '"': out += QStringLiteral("\\\""); break;
      case '\n': out += QStringLiteral("\\n"); break;
      case '\r': out += QStringLiteral("\\r"); break;
      case '\t': out += QStringLiteral("\\t"); break;
      default:
        if (ch.unicode() < 0x20) {
          out += QStringLiteral("\\u%1").arg(ch.unicode(), 4, 16, QLatin1Char('0'));
        } else {
          out += ch;
        }
    }
  }
  return out;
}
}  // namespace

ShellAudit::ShellAudit(const QString &logDir)
    : m_logDir(logDir.isEmpty()
                   ? QStringLiteral("/data/product_test/log/shell")
                   : logDir) {}

QString ShellAudit::logPathForDate(const QString &date) const {
  const QString day =
      date.isEmpty() ? QDate::currentDate().toString(QStringLiteral("yyyyMMdd"))
                     : date;
  return QDir(m_logDir).filePath(day + QStringLiteral(".log"));
}

QString ShellAudit::redact(const QString &command) {
  QString out = command;

  // --password value / --token value 风格（先处理，避免污染 Authorization 的值）
  static const QRegularExpression flag(
      QStringLiteral(
          "(?i)(--?[A-Za-z0-9_-]*(?:password|passwd|token|secret|key)"
          "[A-Za-z0-9_-]*)(\\s+)(\\S+)"));
  out.replace(flag, QStringLiteral("\\1\\2***"));

  // Authorization: Bearer xxx / Basic xxx（先于 key=value 处理，避免只遮住 "Bearer"）
  static const QRegularExpression bearer(
      QStringLiteral("(?i)\\b(Bearer|Basic)(\\s+)(\\S+)"));
  out.replace(bearer, QStringLiteral("\\1\\2***"));

  // key=value / key: value / key value（password/token/secret 等敏感关键字）
  static const QRegularExpression kv(
      QStringLiteral(
          "(?i)\\b(password|password[_-]?\\w*|passwd|passphrase|token|"
          "access[_-]?token|refresh[_-]?token|secret|api[_-]?key|"
          "access[_-]?key|private[_-]?key|authorization)\\b"
          "(\\s*[=:]\\s*|\\s+)(\\S+)"));
  out.replace(kv, QStringLiteral("\\1\\2***"));
  return out;
}

QString ShellAudit::formatLine(const Entry &entry, const QString &time) {
  const QString when =
      time.isEmpty()
          ? QDateTime::currentDateTime().toString(QStringLiteral("yyyy-MM-dd HH:mm:ss"))
          : time;
  // 用 JSONL 便于 grep 与后续解析；cmd 已打码。
  return QStringLiteral(
             "{\"time\":\"%1\",\"operator\":\"%2\",\"root\":%3,\"cmd\":\"%4\"}")
      .arg(jsonEscape(when), jsonEscape(entry.operatorName),
           entry.root ? QStringLiteral("true") : QStringLiteral("false"),
           jsonEscape(redact(entry.command)));
}

bool ShellAudit::writeLine(const Entry &entry) {
  // 写失败不阻断终端：只返回 false，绝不抛异常。
  const QString path = logPathForDate();
  const QString dir = QDir(m_logDir).absolutePath();
  if (!QDir().mkpath(dir)) {
    std::fprintf(stderr, "ShellAudit: mkpath failed: %s\n",
                 qPrintable(dir));
    return false;
  }
  QFile file(path);
  if (!file.open(QIODevice::WriteOnly | QIODevice::Append | QIODevice::Text)) {
    std::fprintf(stderr, "ShellAudit: open failed: %s (%s)\n",
                 qPrintable(path), qPrintable(file.errorString()));
    return false;
  }
  const QString line = formatLine(entry, QString()) + QLatin1Char('\n');
  const QByteArray bytes = line.toUtf8();
  if (file.write(bytes) != bytes.size() || !file.flush()) {
    std::fprintf(stderr, "ShellAudit: write failed: %s (%s)\n",
                 qPrintable(path), qPrintable(file.errorString()));
    return false;
  }
  return true;
}
