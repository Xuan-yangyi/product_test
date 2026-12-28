#pragma once

#include <QString>
#include <QStringList>

// 平台终端审计（T4）：
// - 每次输入按行落盘到 <logDir>/<YYYYMMDD>.log；
// - 每条记录包含：时间、操作员、root 标志、命令；
// - 写入前对 password/token/secret 等敏感关键字打码；
// - 写失败不抛异常、不阻断终端，只返回 false 并记平台日志。
class ShellAudit {
 public:
  struct Entry {
    QString command;
    bool root = false;
    QString operatorName;
  };

  explicit ShellAudit(const QString &logDir = QString());

  // 返回当天日志文件路径（<logDir>/<YYYYMMDD>.log）。
  QString logPathForDate(const QString &date = QString()) const;
  QString logDir() const { return m_logDir; }

  // 追加一行；返回是否写入成功。失败不阻断。
  bool writeLine(const Entry &entry);
  // 仅打码，不落盘（供单测与预览）。
  static QString redact(const QString &command);
  static QString formatLine(const Entry &entry, const QString &time);

 private:
  QString m_logDir;
};
