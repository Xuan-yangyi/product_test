#include "ui/network_info.h"

#include <QFile>
#include <QNetworkInterface>

#include <algorithm>

namespace {

quint64 readCounter(const QString &name, const QString &counter) {
  QFile file(QStringLiteral("/sys/class/net/%1/statistics/%2")
                 .arg(name, counter));
  if (!file.open(QIODevice::ReadOnly)) return 0;
  return file.readAll().trimmed().toULongLong();
}

int rank(const QString &name) {
  if (name == QStringLiteral("eth0")) return 0;
  if (name == QStringLiteral("eth1")) return 1;
  if (name.startsWith(QStringLiteral("eth"))) return 2;
  return 3;
}

}  // namespace

QVector<LocalInterfaceInfo> localInterfaces() {
  QVector<LocalInterfaceInfo> result;
  for (const QNetworkInterface &iface : QNetworkInterface::allInterfaces()) {
    if (iface.flags().testFlag(QNetworkInterface::IsLoopBack)) continue;

    LocalInterfaceInfo info;
    info.name = iface.name();
    info.up = iface.flags().testFlag(QNetworkInterface::IsUp);
    info.running = iface.flags().testFlag(QNetworkInterface::IsRunning);
    info.mac = iface.hardwareAddress();

    for (const QNetworkAddressEntry &entry : iface.addressEntries()) {
      if (entry.ip().protocol() != QAbstractSocket::IPv4Protocol) continue;
      info.ipv4 = entry.ip().toString();
      info.netmask = entry.netmask().toString();
      break;
    }
    if (info.ipv4.isEmpty() && !info.name.startsWith(QStringLiteral("eth")))
      continue;

    info.rxBytes = readCounter(info.name, QStringLiteral("rx_bytes"));
    info.txBytes = readCounter(info.name, QStringLiteral("tx_bytes"));
    result.append(info);
  }
  std::sort(result.begin(), result.end(),
            [](const LocalInterfaceInfo &a, const LocalInterfaceInfo &b) {
              const int ra = rank(a.name);
              const int rb = rank(b.name);
              if (ra != rb) return ra < rb;
              return a.name < b.name;
            });
  return result;
}

QString formatByteCount(quint64 bytes) {
  const double kb = 1024.0;
  const double mb = kb * 1024.0;
  const double gb = mb * 1024.0;
  if (bytes >= static_cast<quint64>(gb))
    return QStringLiteral("%1 GB").arg(bytes / gb, 0, 'f', 2);
  if (bytes >= static_cast<quint64>(mb))
    return QStringLiteral("%1 MB").arg(bytes / mb, 0, 'f', 1);
  if (bytes >= static_cast<quint64>(kb))
    return QStringLiteral("%1 KB").arg(bytes / kb, 0, 'f', 0);
  return QStringLiteral("%1 B").arg(bytes);
}
