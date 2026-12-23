#pragma once

#include <QString>
#include <QVector>

// Local (this box) network interface information, read from Qt + sysfs.
struct LocalInterfaceInfo {
  QString name;
  QString ipv4;
  QString netmask;
  QString mac;
  bool up = false;        // IFF_UP
  bool running = false;   // carrier / IFF_RUNNING
  quint64 rxBytes = 0;
  quint64 txBytes = 0;
};

// Non-loopback interfaces, eth0/eth1 first.  An eth* interface without an
// IPv4 address is still returned so the UI can show "无 IP".
QVector<LocalInterfaceInfo> localInterfaces();

QString formatByteCount(quint64 bytes);
