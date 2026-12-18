"""生成 u-boot 侧烧进 eMMC boot1 的 OEM 原始二进制（512 字节整块）。

u-boot 的 `cvi_oem_write <addr> <size>` 会把内存里的裸数据按 512 字节块写到 boot1，
没有字段解析，所以这里必须自己按设备端 `read_oem.sh` 的布局拼字节。

布局（与板子 boot1 实测 + /usr/sbin/read_oem.sh 交叉确认）：

| 偏移 | 长度 | 字段 | 编码 |
|------|------|------|------|
| 0x00 | 32 | SN | ASCII，补 0 |
| 0x20 | 32 | DEVICE_SN | ASCII |
| 0x40 | 16 | MAC0 | 前 6 字节二进制，其余 0 |
| 0x50 | 16 | MAC1 | 同上 |
| 0x60 | 16 | PRODUCT_TYPE | 1 字节（0x16 → 22） |
| 0x70 | 16 | MODULE_TYPE | ASCII |
| 0x80 | 1 | INTERFACE_FLAG | 0x00（测试通过后由 set_interface_flag 置 0x01）|
| 0x81 | 1 | AGING_FLAG | 0x00 |
| 0x82 | 1 | CONSOLE_FLAG | 0x00（u-boot 读它选 console，0=UART0）|
| 0x83 | 1 | PHY_LED_FLAG | 0x00 |
| 0x90 | 16 | VENDER | ASCII |
| 0xA0 | 32 | DTS_TYPE | ASCII（u-boot 在 0x0A0 处读，必须无换行）|
| 0xC0 | 16 | HW_VERSION | ASCII |
| 0xD0 | 16 | PRODUCT | ASCII |
| 0xE0 | 16 | CHIP | ASCII |
| 0xF0 | 32 | DDR_SIZE | 全 0（本平台 u-boot 未启用，板子实测为 0）|

u-boot 的 mmc 写入按块对齐，只能整块覆盖，所以固定生成 512 字节，
第 0xF0 以后与保留区一律填 0，避免 tftp 缓冲区里的残留数据被写进去。
"""
from __future__ import annotations

OEM_BLOCK_SIZE = 512

# (字段名, 偏移, 长度, 编码)  —— 顺序与 read_oem.sh 的解析顺序一致
LAYOUT = [
    ("SN", 0x00, 32, "str"),
    ("DEVICE_SN", 0x20, 32, "str"),
    ("MAC0", 0x40, 16, "mac"),
    ("MAC1", 0x50, 16, "mac"),
    ("PRODUCT_TYPE", 0x60, 16, "type"),
    ("MODULE_TYPE", 0x70, 16, "str"),
    ("INTERFACE_FLAG", 0x80, 1, "flag"),
    ("AGING_FLAG", 0x81, 1, "flag"),
    ("CONSOLE_FLAG", 0x82, 1, "flag"),
    ("PHY_LED_FLAG", 0x83, 1, "flag"),
    ("VENDER", 0x90, 16, "str"),
    ("DTS_TYPE", 0xA0, 32, "str"),
    ("HW_VERSION", 0xC0, 16, "str"),
    ("PRODUCT", 0xD0, 16, "str"),
    ("CHIP", 0xE0, 16, "str"),
]


def _ascii(value, size: int) -> bytes:
    """字符串字段：UTF-8/ASCII 截断到 size，其余补 0；不写换行（u-boot 直接按 C 字符串读）。"""
    raw = str(value or "").strip().encode("utf-8")
    return raw[:size].ljust(size, b"\x00")


def _mac(value, size: int) -> bytes:
    """MAC 字段：去掉分隔符后按 16 进制转二进制，剩下的补 0。"""
    text = "".join(ch for ch in str(value or "") if ch not in ":-. ")
    if len(text) % 2:
        text = "0" + text
    try:
        raw = bytes.fromhex(text)
    except ValueError:
        raise ValueError(f"MAC 非法（需 12 位十六进制）: {value!r}")
    if len(raw) > size:
        raise ValueError(f"MAC 过长: {value!r}")
    return raw.ljust(size, b"\x00")


def _type_byte(value, size: int) -> bytes:
    """PRODUCT_TYPE：支持 0x16 / 16 / "0x16" 三种写法，写 1 字节。"""
    text = str(value or "").strip()
    try:
        num = int(text, 16) if text.lower().startswith("0x") else int(text)
    except ValueError:
        raise ValueError(f"PRODUCT_TYPE 非法: {value!r}")
    if not 0 <= num <= 0xFF:
        raise ValueError(f"PRODUCT_TYPE 超出 1 字节: {value!r}")
    return bytes([num]).ljust(size, b"\x00")


def _flag_byte(value, size: int) -> bytes:
    text = str(value or "0").strip()
    try:
        num = int(text, 16) if text.lower().startswith("0x") else int(text)
    except ValueError:
        raise ValueError(f"FLAG 非法: {value!r}")
    if not 0 <= num <= 0xFF:
        raise ValueError(f"FLAG 超出 1 字节: {value!r}")
    return bytes([num]).ljust(size, b"\x00")


_ENCODERS = {"str": _ascii, "mac": _mac, "type": _type_byte, "flag": _flag_byte}


def build_oem_bin(fields: dict) -> bytes:
    """按布局拼 512 字节 OEM 块；遇到非法值直接抛 ValueError，避免把错数据烧进 boot1。"""
    block = bytearray(OEM_BLOCK_SIZE)
    for name, offset, size, kind in LAYOUT:
        raw = _ENCODERS[kind](fields.get(name, ""), size)
        block[offset:offset + size] = raw
    return bytes(block)


def parse_oem_bin(blob: bytes) -> dict:
    """反向解析（仅用于自测与人工核对），返回 {字段: 文本值}。"""
    if len(blob) != OEM_BLOCK_SIZE:
        raise ValueError(f"OEM 块长度应为 {OEM_BLOCK_SIZE}，实际 {len(blob)}")
    out = {}
    for name, offset, size, kind in LAYOUT:
        raw = blob[offset:offset + size]
        if kind == "str":
            out[name] = raw.split(b"\x00", 1)[0].decode("utf-8", "ignore")
        elif kind == "mac":
            out[name] = raw[:6].hex()
        elif kind == "type":
            out[name] = f"0x{raw[0]:02x}"
        else:
            out[name] = f"0x{raw[0]:02x}"
    return out
