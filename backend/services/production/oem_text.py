"""生成 u-boot 侧拉取并烧录的 OEM.txt。

字段与设备端 `/usr/sbin/read_oem.sh` 一致（SN/DEVICE_SN/MAC0/MAC1/PRODUCT_TYPE/...）。
格式先按 `key = value` 逐行输出；若 u-boot 侧要求别的格式，改这里即可，不影响流程。
"""
from __future__ import annotations

# 顺序与 read_oem.sh 的解析顺序保持一致，便于人工比对
OEM_FIELD_ORDER = [
    "SN", "DEVICE_SN", "MAC0", "MAC1",
    "PRODUCT_TYPE", "MODULE_TYPE",
    "INTERFACE_FLAG", "AGING_FLAG", "CONSOLE_FLAG", "PHY_LED_FLAG",
    "VENDER", "DTS_TYPE", "HW_VERSION", "PRODUCT", "CHIP",
]


def build_oem_text(fields: dict, flavor: str = "ini") -> str:
    """拼 OEM.txt 内容。

    flavor="ini"：`KEY = VALUE`，与 /factory/OEMconfig.ini 同构；
    flavor="env"：`KEY=VALUE`，便于 u-boot `env import`。
    """
    sep = " = " if flavor == "ini" else "="
    lines = ["[base]"] if flavor == "ini" else []
    for key in OEM_FIELD_ORDER:
        if key not in fields:
            continue
        lines.append(f"{key}{sep}{fields.get(key) or ''}".rstrip())
    return "\n".join(lines) + "\n"


def default_fields(sn: str, sn1: str, mac0: str, mac1: str, product: dict) -> dict:
    """按号池选中的 SN/MAC + 产品线定义补全字段。"""
    return {
        "SN": sn,
        "DEVICE_SN": sn1 or sn,
        "MAC0": (mac0 or "").lower(),
        "MAC1": (mac1 or "").lower(),
        "PRODUCT_TYPE": product.get("product_type", ""),
        "MODULE_TYPE": product.get("module_type", ""),
        # 烧录时两个标志必须为 0：INTERFACE_FLAG 由接口测试通过后的 set_interface_flag 置 1，
        # 在这里提前置 1 会让设备看起来"已测过"
        "INTERFACE_FLAG": "0x00",
        "AGING_FLAG": "0x00",
        "CONSOLE_FLAG": "0x00",
        "PHY_LED_FLAG": "0x00",
        "VENDER": product.get("vender", "SOPHGO"),
        "DTS_TYPE": product.get("dts_type", ""),
        "HW_VERSION": product.get("hw_version") or "V1.0",
        "PRODUCT": product.get("product", ""),
        "CHIP": product.get("chip", ""),
    }


def line_fields(line: str, sn: str, sn1: str, mac0: str, mac1: str,
                product: dict, preserve_identity: bool = False) -> dict:
    """按产品线生成 OEM 字段。

    SE13 的 SN/MAC 是设备出厂已有的，平台写 oem.bin 时必须是全 0；
    U-Boot 会自行把设备内置 OEM 的 SN/MAC 合并进来。这里只填 DEVICE_SN
    和产品信息，避免把设备原有的 SN/MAC 覆盖掉。

    preserve_identity=True 用于返工（keep/reburn）：任何产品线都保留板端
    原有 SN0/MAC（OEM bin 里留空由 U-Boot 合并），只写 DEVICE_SN=目标值
    （keep 为板上现号，reburn 为 new_device_sn）。
    """
    fields = default_fields("", sn1, "", "", product)
    if preserve_identity or str(line or "").upper() == "SE13":
        # DEVICE_SN 优先取号池 sn1；只有 Device SN 的工单 sn0 就是设备识别号
        fields["SN"] = ""
        fields["DEVICE_SN"] = (sn1 or sn or "")
        fields["MAC0"] = ""
        fields["MAC1"] = ""
        return fields
    return default_fields(sn, sn1, mac0, mac1, product)
