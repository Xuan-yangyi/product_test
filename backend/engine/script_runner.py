"""测试脚本执行器

读取 script_cmd_cfg.ini 配置，通过串口或 SSH 执行测试脚本命令，
并解析输出中的 PASS/FAIL 标志。
"""
import configparser
import logging
import re
import time
from typing import Optional, Dict
from ..config import Config

logger = logging.getLogger(__name__)


def product_for_test(test_type: str) -> str:
    """按最长已配置型号前缀匹配，支持带下划线的自定义产品。"""
    key = (test_type or "SE9").lower()
    folders = (d.name[:-4] for d in Config.CFG_DIR.glob("*_cfg") if d.is_dir())
    matches = [name for name in folders if re.fullmatch(r"[A-Za-z0-9_]+", name)
               and key.startswith(name.lower() + "_")]
    if matches:
        return max(matches, key=len)
    product = key.split("_", 1)[0].upper()
    if not re.fullmatch(r"[A-Z0-9]+", product):
        raise ValueError(f"无效的测试类型: {test_type}")
    return product


# case_name (test_case_config.ini key) → section_name (script_cmd_cfg.ini [section])
CASE_TO_SECTION = {
    "audio_check": "AUDIO",
    "usb_check": "USB",
    "eth_check": "ETH",
    "4g_check": "4G",
    "5g_check": "5G",
    "wifi_check": "WIFI",
    "bluetooth_check": "BLUETOOTH",
    "emmc_check": "EMMC",
    "drive_check": "DRIVE",
    "phoenix_check": "PHOENIX",
    "burn_board_sn": "SN",
    "burn_device_sn": "SN",
    "burn_mac": "MAC",
    "burn_oem": "OEM",
    "set_interface_flag": "INTERFACE_FLAG",
    "rs232_check": "RS232",
    "rs485_check": "RS485",
    "io_check": "IO",
    "can_check": "CAN",
    "ssd_check": "SSD",
    "hdmi_resolution_check": "HDMI_RESOLUTION",
    "usb_flash_check": "USB_FLASH",
    "memory_storage_check": "MEMORY_STORAGE",
    "hw_status_check": "HW_STATUS",
    "se13_usb_4g_check": "SE13_USB_4G",
    "i2c_pmbus_check": "I2C_PMBUS",
    "i2c_rtc_check": "I2C_RTC",
    "sdcard_check": "SDCARD",
    "uart_check": "UART",
    "uart_loopback_check": "UART_LOOPBACK",
    "can_loopback_check": "CAN_LOOPBACK",
    "fan_tach_check": "FAN_TACH",
    "pcie_loopback_check": "PCIE_LOOPBACK",
    "usb1_uart0_loopback_check": "USB1_UART0_LOOPBACK",
    "usb0_rtc_uart_loopback_check": "USB0_RTC_UART_LOOPBACK",
    "audio_digital_loopback_check": "AUDIO_DIGITAL_LOOPBACK",
}



class ScriptRunner:
    """测试脚本执行器

    读取 cfg/<subdir>/script_cmd_cfg.ini 中的测试脚本命令配置，
    通过串口或 SSH 执行命令，并检查输出中的 PASS/FAIL 标志。

    script_cmd_cfg.ini 格式：
    [test_case_name]
    exec_cmd = ./test_xxx.sh
    pass_flag = QA_PASS_XXX
    fail_flag = QA_FAIL_XXX
    case_timeout = 120
    """

    def __init__(self, test_type: str = None):
        self.product = product_for_test(test_type)
        self.data_dir = f"{self.product}_test_files"
        self._config = self._load_config(test_type)
        self._cases = self.get_test_cases()

    def _load_config(self, test_type: str = None) -> configparser.ConfigParser:
        """加载脚本命令配置

        根据测试类型从对应的子目录读取 script_cmd_cfg.ini。
        SE9 → SE9_cfg/, EVB → EVB_cfg/
        """
        if test_type:
            subdir = f"{self.product}_cfg"
            cfg_path = Config.CFG_DIR / subdir / "script_cmd_cfg.ini"
        else:
            cfg_path = Config.CFG_DIR / "script_cmd_cfg.ini"

        parser = configparser.ConfigParser(interpolation=None)
        parser.optionxform = str  # 保留原始大小写
        if cfg_path.exists():
            parser.read(str(cfg_path), encoding="utf-8")
        else:
            logger.warning("Script cmd config not found: %s", cfg_path)
        return parser

    def get_test_cases(self) -> Dict[str, dict]:
        """获取所有测试用例配置

        Returns:
            {case_name: {cmd, pass_flag, fail_flag, timeout, sudo, sudo_password}}
        """
        cases = {}
        for section in self._config.sections():
            cmd = self._config.get(section, "exec_cmd", fallback="").strip()
            if len(cmd) >= 2 and cmd.startswith('"') and cmd.endswith('"'):
                cmd = cmd[1:-1]
            cases[section] = {
                "cmd": cmd,
                "pass_flag": self._config.get(section, "pass_flag", fallback="PASS"),
                "fail_flag": self._config.get(section, "fail_flag", fallback="FAIL"),
                "timeout": self._config.getint(section, "case_timeout", fallback=30),
                "sudo": self._config.getboolean(section, "sudo", fallback=False),
                "sudo_password": self._config.get(section, "sudo_password", fallback=""),
            }
        return cases

    def get_case(self, name: str) -> Optional[dict]:
        # 预置产品用别名（USB），产品创建页按用例名大写（USB_CHECK）保存。
        for section in (CASE_TO_SECTION.get(name), name, name.upper()):
            if section in self._cases:
                return self._cases[section]
        return None

    def _command(self, case: dict) -> str:
        cmd = case["cmd"]
        return f"cd /data/{self.data_dir} && {cmd}" if cmd.startswith("./") else cmd

    @staticmethod
    def _result(case: dict, output: str, exit_code: int = 0) -> str:
        if exit_code != 0 or (case["fail_flag"] and case["fail_flag"] in output):
            return "fail"
        return "pass" if case["pass_flag"] and case["pass_flag"] in output else "fail"

    def run_serial(self, serial_client, case_name: str, timeout: int = None) -> dict:
        """通过串口执行测试用例

        Args:
            serial_client: SerialClient 实例
            case_name: 测试用例名称（script_cmd_cfg.ini 中的 section）
            timeout: 超时时间，默认从配置读取

        Returns:
            {result: "pass"/"fail", output: str, duration: float}
        """
        case = self.get_case(case_name)
        if not case:
            return {"result": "fail", "output": f"未找到测试用例: {case_name}", "duration": 0}

        cmd = self._command(case)
        timeout = timeout or case["timeout"]

        logger.info(f"执行测试用例 [{case_name}]: {cmd}")
        start = time.time()

        try:
            output = serial_client.send_cmd(cmd, timeout=timeout)
        except Exception as e:
            return {"result": "fail", "output": str(e), "duration": time.time() - start}

        duration = time.time() - start

        # 串口可能回显整条命令，其中的 echo 文本不能当作测试结果。
        first, _, rest = output.partition("\n")
        response = rest if first.rstrip().endswith(cmd) else output
        result = self._result(case, response)

        logger.info(f"测试用例 [{case_name}] 结果: {result}, 耗时: {duration:.1f}s")
        return {"result": result, "output": output, "duration": duration}

    def run_ssh(self, ssh_client, case_name: str, timeout: int = None) -> dict:
        """通过 SSH 执行测试用例

        Args:
            ssh_client: SSHClient 实例
            case_name: 测试用例名称
            timeout: 超时时间

        Returns:
            {result: "pass"/"fail", output: str, duration: float}
        """
        case = self.get_case(case_name)
        if not case:
            return {"result": "fail", "output": f"未找到测试用例: {case_name}", "duration": 0}

        cmd = self._command(case)
        timeout = timeout or case["timeout"]
        use_sudo = case.get("sudo", False)
        sudo_password = case.get("sudo_password", "")

        logger.info(f"SSH 执行测试用例 [{case_name}]: {cmd} (sudo={use_sudo})")
        start = time.time()

        try:
            stdout, stderr, exit_code = ssh_client.exec_cmd(
                cmd, timeout=timeout, sudo=use_sudo, sudo_password=sudo_password
            )
            output = stdout + "\n" + stderr
        except Exception as e:
            return {"result": "fail", "output": str(e), "duration": time.time() - start}

        duration = time.time() - start

        result = self._result(case, output, exit_code)
        if exit_code:
            output += f"\n命令退出码 {exit_code}"
        return {"result": result, "output": output, "duration": duration}
