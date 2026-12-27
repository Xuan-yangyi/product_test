#pragma once

#include <QJsonArray>
#include <QJsonObject>
#include <QJsonValue>
#include <QString>

// 返工任务详情共用的 relabel 字段解析（interface_page / production_page）。
// 契约（docs/rework-order-development-20261227.md 6.1/6.6）：
//   - relabel_required：后端 INTEGER 0/1（兼容 bool / 字符串）
//   - 新 DEVICE_SN 的规范字段是 items[].new_device_sn，按当前/最近通过的
//     DEVICE_SN 匹配条目；任务行直接带 new_device_sn 也优先使用
//   - relabel_device_sn 仅作为旧数据回退，不是规范字段
namespace ReworkRelabel {

inline bool required(const QJsonObject &task) {
  const QJsonValue v = task.value(QStringLiteral("relabel_required"));
  if (v.isBool()) return v.toBool();
  if (v.isDouble()) return v.toInt() != 0;
  const QString s = v.toString().trimmed().toLower();
  return s == QStringLiteral("1") || s == QStringLiteral("true") ||
         s == QStringLiteral("yes");
}

inline QString newDeviceSn(const QJsonObject &task) {
  QString newSn;
  const QJsonArray items = task.value(QStringLiteral("items")).toArray();
  if (!items.isEmpty()) {
    const QString currentSn = task.value(QStringLiteral("current_device_sn"))
                                  .toString().trimmed();
    const QString passedSn = task.value(QStringLiteral("last_passed_sn"))
                                 .toString().trimmed();
    for (const QJsonValue &itemValue : items) {
      const QJsonObject item = itemValue.toObject();
      const QString itemNew =
          item.value(QStringLiteral("new_device_sn")).toString().trimmed();
      if (itemNew.isEmpty()) continue;
      const QString itemOld =
          item.value(QStringLiteral("device_sn")).toString().trimmed();
      if ((!currentSn.isEmpty() && itemOld == currentSn) ||
          (!passedSn.isEmpty() && itemOld == passedSn)) {
        newSn = itemNew;
        break;
      }
    }
    if (newSn.isEmpty()) {
      for (const QJsonValue &itemValue : items) {
        const QString itemNew = itemValue.toObject()
            .value(QStringLiteral("new_device_sn")).toString().trimmed();
        if (!itemNew.isEmpty()) {
          newSn = itemNew;
          break;
        }
      }
    }
  }
  if (newSn.isEmpty())
    newSn = task.value(QStringLiteral("new_device_sn")).toString().trimmed();
  // 兼容旧数据回退（规范字段是 items[].new_device_sn）
  if (newSn.isEmpty())
    newSn = task.value(QStringLiteral("relabel_device_sn")).toString().trimmed();
  if (newSn.isEmpty())
    newSn = task.value(QStringLiteral("current_device_sn")).toString().trimmed();
  if (newSn.isEmpty())
    newSn = task.value(QStringLiteral("last_passed_sn")).toString().trimmed();
  return newSn;
}

}  // namespace ReworkRelabel
