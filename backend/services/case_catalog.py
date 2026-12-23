"""接口测试用例目录（配置管理为唯一展示来源）。

目前只覆盖 SE13 接口测试：其它产品线保持原有 ini 行为，避免影响现场。
已废弃的 hdmi_resolution_check / usb_flash_check / memory_storage_check /
hw_status_check 不在目录里，即使 ini 中还残留也不会展示，也不会被执行。
"""

# 与「配置管理」页面（ConfigManageView.vue）的分组和中文标签保持一致
SE13_GROUPS = [
    ("烧录", [
        ("burn_emmc", "烧录eMMC"),
        ("burn_oem", "烧录OEM"),
        ("burn_board_sn", "烧录主板SN"),
        ("burn_device_sn", "烧录设备SN"),
        ("set_interface_flag", "设置接口标志"),
    ]),
    ("基础检查", [
        ("chip_type_check", "芯片型号检查"),
        ("ddr_size_check", "DDR容量检查"),
        ("firmware_version_check", "固件版本检查"),
        ("emmc_check", "eMMC检查"),
    ]),
    ("外设自动检查", [
        ("audio_check", "音频检查"),
        ("audio_digital_loopback_check", "音频数字回环"),
        ("usb_check", "USB检查"),
        ("sdcard_check", "SD卡检测"),
        ("hdmi_camera_check", "HDMI自动识别"),
        ("i2c_pmbus_check", "I2C回环（PMBus）"),
        ("i2c_rtc_check", "I2C回环（RTC）"),
        ("uart_loopback_check", "UART1自回环"),
        ("can_loopback_check", "CAN回环"),
        ("fan_tach_check", "风扇转速"),
        ("pcie_loopback_check", "PCIE回环"),
        ("usb1_uart0_loopback_check", "USB1+UART0回环"),
        ("usb0_rtc_uart_loopback_check", "USB0+RTC UART回环"),
        ("can_check", "CAN检测"),
        ("phoenix_check", "凤凰端子检查"),
        ("rs232_check", "RS232检查"),
        ("rs485_check", "RS485检查"),
        ("io_check", "IO检查"),
    ]),
    ("网络检查", [
        ("eth_check", "以太网检查"),
        ("4g_check", "4G检查"),
        ("5g_check", "5G检查"),
        ("wifi_check", "WiFi检查"),
        ("bluetooth_check", "蓝牙检查"),
    ]),
    ("存储/文件", [
        ("drive_check", "硬盘检查"),
        ("upload_test_files", "上传测试文件"),
        ("remove_test_files", "清理测试文件"),
    ]),
    ("外设人工检查", [
        ("led_check", "LED检查"),
        ("hdmi_check", "HDMI检查"),
        ("power_key_check", "电源键检查"),
        ("reset_key_check", "复位键检查"),
        ("rtc_cell_check", "RTC电池检查"),
    ]),
]

SE13_SECTION = "se13_interface_test"

# 明确废弃、不再展示与执行的用例
DROPPED_CASES = {
    "hdmi_resolution_check",
    "usb_flash_check",
    "memory_storage_check",
    "hw_status_check",
}


def is_se13_interface(test_type: str) -> bool:
    section = (test_type or "").strip().lower()
    return section in (SE13_SECTION, "se13_interface_test")


def se13_cases() -> list:
    """按目录顺序返回 [{name, label, group}]。"""
    cases = []
    for group, items in SE13_GROUPS:
        for name, label in items:
            cases.append({"name": name, "label": label, "group": group})
    return cases


SE13_CASE_NAMES = {c["name"] for c in se13_cases()}
