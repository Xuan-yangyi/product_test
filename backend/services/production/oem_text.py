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
        "HW_VERSION": product.get("hw_version", "V1"),
        "PRODUCT": product.get("product", ""),
        "CHIP": product.get("chip", ""),
    }
