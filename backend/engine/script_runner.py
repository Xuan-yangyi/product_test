"""测试脚本执行器

读取 script_cmd_cfg.ini 配置，通过串口或 SSH 执行测试脚本命令，
并解析输出中的 PASS/FAIL 标志。
"""
import configparser
import logging
import re
from pathlib import Path
from typing import Optional, Dict
from ..config import Config

logger = logging.getLogger(__name__)

# 测试类型 → 脚本子目录映射
TEST_TYPE_TO_CFG_SUBDIR = {
    "se9_interface_test": "SE9_cfg",
    "se9_aging_test": "SE9_cfg",
    "se9_mac_check": "SE9_cfg",
    "evb_interface_test": "EVB_cfg",
    "evb_aging_test": "EVB_cfg",
    "se13_interface_test": "SE13_cfg",
    "se13_aging_test": "SE13_cfg",
    "sm13_interface_test": "SM13_cfg",
    "sm13_aging_test": "SM13_cfg",
}
# case_name (test_case_config.ini key) → section_name (script_cmd_cfg.ini [section])
# 旧 PyQt5 代码在 _run() 中手动映射，Web 端需要此表统一转换
# test_type → DUT 测试文件目录名（/data/{name}/）
TEST_TYPE_TO_DATA_SUBDIR = {
    "se9_interface_test": "SE9_test_files",
    "se9_aging_test": "SE9_test_files",
    "se9_mac_check": "SE9_test_files",
    "evb_interface_test": "EVB_test_files",
    "evb_aging_test": "EVB_test_files",
    "se13_interface_test": "SE13_test_files",
    "se13_aging_test": "SE13_test_files",
    "sm13_interface_test": "SM13_test_files",
    "sm13_aging_test": "SM13_test_files",
}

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
    # 双板 RS485：默认关闭，profile/test_options 打开后跑 test_rs485.sh --batch
    # （需另一块板当 server，接线见 data/SE13_test_files/README.md）
    "rs485_dual_board_check": "RS485_DUAL",
    "io_check": "IO",
    "4g_check": "4G",
    "wifi_check": "WIFI",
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
        self._test_type = test_type
        self._config = self._load_config(test_type)

    def _load_config(self, test_type: str = None) -> configparser.ConfigParser:
        """加载脚本命令配置

        根据测试类型从对应的子目录读取 script_cmd_cfg.ini。
        SE9 → SE9_cfg/, EVB → EVB_cfg/
        """
        if test_type:
            subdir = TEST_TYPE_TO_CFG_SUBDIR.get(test_type, "SE9_cfg")
            cfg_path = Config.CFG_DIR / subdir / "script_cmd_cfg.ini"
        else:
            cfg_path = Config.CFG_DIR / "script_cmd_cfg.ini"

        parser = configparser.ConfigParser()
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
            cases[section] = {
                "cmd": self._config.get(section, "exec_cmd", fallback="").strip('"'),
                "pass_flag": self._config.get(section, "pass_flag", fallback="PASS"),
                "fail_flag": self._config.get(section, "fail_flag", fallback="FAIL"),
                "timeout": self._config.getint(section, "case_timeout", fallback=30),
                "sudo": self._config.getboolean(section, "sudo", fallback=False),
                "sudo_password": self._config.get(section, "sudo_password", fallback=""),
            }
        return cases

    def _augment_cmd(self, section_name: str, cmd: str) -> str:
        """按平台配置给脚本补参数（目前只有 ETH 的 --eth1-ip）。

        现场要求：eth1 回环 IP 以平台配置 `eth.eth1_ip` 为准（可按产品线
        覆盖），不再依赖 SD 卡 config.txt；配置缺失/为空时不加参数，由脚本
        回退读 SD config.txt。配置非法直接报错，必须让这一项明确失败。
        """
        if section_name != "ETH":
            return cmd
        from ..services.production.flow_manager import eth1_ip_for_test_type
        ip = eth1_ip_for_test_type(self._test_type or "")
        if not ip:
            return cmd
        import shlex
        return f"{cmd} --eth1-ip {shlex.quote(ip)}"

    def run_serial(self, serial_client, case_name: str, timeout: int = None) -> dict:
        """通过串口执行测试用例

        Args:
            serial_client: SerialClient 实例
            case_name: 测试用例名称（script_cmd_cfg.ini 中的 section）
            timeout: 超时时间，默认从配置读取

        Returns:
            {result: "pass"/"fail", output: str, duration: float}
        """
        import time

        section_name = CASE_TO_SECTION.get(case_name, case_name)
        case = self.get_test_cases().get(section_name)
        if not case:
            return {"result": "fail", "output": f"未找到测试用例: {case_name} (section={section_name})", "duration": 0}

        cmd = case["cmd"]
        timeout = timeout or case["timeout"]
        pass_flag = case["pass_flag"]
        fail_flag = case["fail_flag"] or "QA_FAIL_SCRIPT"
        if cmd.startswith("./"):
            data_dir = TEST_TYPE_TO_DATA_SUBDIR.get(self._test_type, "SE9_test_files")
            # 目录由 upload_test_files 创建并填充；缺失时给明确原因，
            # 避免 cd 失败后脚本不执行却被误判为 CAN/232 等硬件失败。
            guard = (f"if [ ! -d /data/{data_dir} ]; then "
                     f"echo '{fail_flag}: 测试目录 /data/{data_dir} 不存在"
                     f"（upload_test_files 未执行或失败）'; exit 1; fi; ")
            cmd = f"{guard}cd /data/{data_dir} && {cmd}"
        try:
            cmd = self._augment_cmd(section_name, cmd)
        except ValueError as e:
            return {"result": "fail", "output": str(e), "duration": 0}

        logger.info(f"执行测试用例 [{case_name}]: {cmd}")
        start = time.time()

        try:
            output = serial_client.send_cmd(cmd, timeout=timeout)
        except Exception as e:
            return {"result": "fail", "output": str(e), "duration": time.time() - start}

        duration = time.time() - start

        if pass_flag in output:
            result = "pass"
        elif fail_flag in output:
            result = "fail"
        else:
            result = "fail"  # 超时或无标志，默认失败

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
        import time

        section_name = CASE_TO_SECTION.get(case_name, case_name)
        case = self.get_test_cases().get(section_name)
        if not case:
            return {"result": "fail", "output": f"未找到测试用例: {case_name} (section={section_name})", "duration": 0}

        cmd = case["cmd"]
        timeout = timeout or case["timeout"]
        pass_flag = case["pass_flag"]
        fail_flag = case["fail_flag"] or "QA_FAIL_SCRIPT"
        if cmd.startswith("./"):
            data_dir = TEST_TYPE_TO_DATA_SUBDIR.get(self._test_type, "SE9_test_files")
            guard = (f"if [ ! -d /data/{data_dir} ]; then "
                     f"echo '{fail_flag}: 测试目录 /data/{data_dir} 不存在"
                     f"（upload_test_files 未执行或失败）'; exit 1; fi; ")
            cmd = f"{guard}cd /data/{data_dir} && {cmd}"
        try:
            cmd = self._augment_cmd(section_name, cmd)
        except ValueError as e:
            return {"result": "fail", "output": str(e), "duration": 0}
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

        if pass_flag in output:
            result = "pass"
        elif fail_flag in output:
            result = "fail"
        else:
            result = "fail"

        return {"result": result, "output": output, "duration": duration}
