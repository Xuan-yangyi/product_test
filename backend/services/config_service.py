"""配置服务

读取现有 cfg/ 目录下的配置文件，提供测试类型、测试用例、产品型号等配置信息。
解析逻辑与原有 QT 代码保持一致。
"""
import configparser
import hashlib
import json
import logging
import os
import re
import shlex
import tarfile
from pathlib import Path
from typing import List, Dict
from ..config import Config
from ..models.test_case import TestCaseConfig

logger = logging.getLogger(__name__)

# 拼入 shell 的字段名 / 芯片型号白名单，防止命令注入
_SHELL_KEY_RE = re.compile(r"^[A-Za-z0-9_]+$")
_CHIP_TYPE_RE = re.compile(r"^[A-Za-z0-9_.\-]+$")

# 老化包上传：每次传输后都校验远端 md5，不一致则重传（最多 5 次）
AGING_UPLOAD_MAX_ATTEMPTS = 5

_AGING_VERSION_CACHE: dict[tuple[str, int, int], str] = {}


def consume_complete_log_lines(partial: str, chunk: str) -> tuple[list[str], int, str]:
    """从增量日志中只消费已完整结束的行，返回 (lines, consumed_bytes, partial)。

    日志可能以 ``\\n`` 或 ``\\r`` 结尾（SE13 温度行用 ``\\r``），也可能在一行
    中间被 ``tail -c`` 截断。这里只消费带行结束符的段；最后半行原样留到下一轮
    拼接到新内容前，保证字节位置不会多算或漏算。空行同样消费字节，但不返回
    给调用方写日志。
    """
    text = (partial or "") + (chunk or "")
    consumed_text = ""
    lines: list[str] = []
    for segment in text.splitlines(keepends=True):
        if not segment.endswith(("\n", "\r")):
            break
        consumed_text += segment
        line = segment.rstrip("\r\n")
        if line:
            lines.append(line)
    remainder = text[len(consumed_text):]
    return lines, len(consumed_text.encode("utf-8")), remainder


def aging_package_version(local_tgz: str) -> str:
    """读取老化包版本号（优先包内 ``version``，避免从文件名误匹配 cv84x6）。"""
    path = Path(local_tgz)
    try:
        st = path.stat()
        key = (str(path), int(st.st_mtime), int(st.st_size))
    except OSError:
        return "unknown"
    if key in _AGING_VERSION_CACHE:
        return _AGING_VERSION_CACHE[key]
    version = ""
    # 同目录 sidecar：允许发布时把版本单独放一个文件
    for name in ("version", "VERSION", f"{path.stem}.version"):
        p = path.with_name(name)
        if p.is_file():
            try:
                version = p.read_text(encoding="utf-8", errors="ignore").strip()
                if version:
                    break
            except Exception:
                pass
    if not version:
        try:
            with tarfile.open(path, "r|gz") as tf:
                for member in tf:
                    if member.isfile() and (
                            member.name == "version" or
                            member.name.endswith("/version")):
                        f = tf.extractfile(member)
                        if f:
                            version = f.read().decode("utf-8", errors="ignore").strip()
                        break
        except Exception as e:
            logger.warning(f"读取老化包版本失败 {path}: {e}")
    if not version:
        # 只接受 _v<4位以上> 形式；cv84x6_soc_aging.tgz 里的 v84 不应被识别成版本
        m = re.search(r"(?:^|[_-])v(\d{4,}[_\d]*)", path.name)
        version = m.group(1).replace("_", ".") if m else "unknown"
    _AGING_VERSION_CACHE[key] = version or "unknown"
    return _AGING_VERSION_CACHE[key]


def _file_md5(path: str) -> str:
    """分块计算本地文件 MD5（老化包较大，避免一次性读入内存）"""
    digest = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(64 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _remote_file_md5(ssh, remote_path: str, timeout: int = 120) -> str:
    """读取远端文件 MD5，失败返回空串"""
    stdout, stderr, code = ssh.exec_cmd(
        f"md5sum {shlex.quote(remote_path)}", timeout=timeout
    )
    if code != 0:
        logger.error(f"读取远端 MD5 失败 [{remote_path}]: {stderr[:200]}")
        return ""
    parts = stdout.strip().split()
    return parts[0].lower() if parts else ""


def upload_aging_package(ssh, local_tgz: str, local_md5: str, aging_dir: str,
                         remote_tgz: str, push_log, on_progress=None,
                         timeout: int = 900, on_phase=None,
                         reconnect=None) -> bool:
    """上传老化包并校验远端 MD5，不一致时重传（最多 5 次）。

    on_progress(sent, total, attempt)：本次传输已发送/总字节数，attempt 为当前第几次。
    on_phase(phase, attempt)：阶段切换，phase ∈ transfer/verify/extract/done。
    reconnect(attempt)：每次重传前调用，可检查网络/按 SN 重新定位设备；
    返回新的 ssh 对象则用新连接继续，返回 None 表示沿用原连接。
    只有远端 md5 与本地一致才解压并写 .deploy_md5；任何失败都会删除
    远端临时 tgz，避免占用设备空间。
    """
    def _phase(name, attempt):
        if on_phase:
            try:
                on_phase(name, attempt)
            except Exception:
                pass

    attempts = AGING_UPLOAD_MAX_ATTEMPTS
    uploaded = False
    for attempt in range(1, attempts + 1):
        # 重传前先检查网络；设备 IP 变了就按 SN 重新扫描并重连
        if attempt > 1 and reconnect is not None:
            try:
                new_ssh = reconnect(attempt)
                if new_ssh is not None:
                    ssh = new_ssh
            except Exception as e:
                push_log(f"第 {attempt} 次上传前网络检查/重连异常: {e}")
        push_log(f"上传老化包 (第 {attempt}/{attempts} 次)...")
        # 每次（重）传都从 0% 重新计算进度
        _phase("transfer", attempt)

        def _progress(sent, total, _attempt=attempt):
            if on_progress:
                on_progress(sent, total, _attempt)

        try:
            ssh.exec_cmd(f"rm -f {shlex.quote(remote_tgz)}", timeout=10)
            _, stderr, code = ssh.pipe_file_to_cmd(
                local_tgz,
                f"cat > {shlex.quote(remote_tgz)}",
                timeout=timeout,
                on_progress=_progress,
            )
            if code != 0:
                push_log(f"第 {attempt} 次上传失败 (exit={code}): {stderr[:200]}")
            else:
                _phase("verify", attempt)
                remote_md5 = _remote_file_md5(ssh, remote_tgz)
                if remote_md5 == local_md5:
                    push_log(f"远端 MD5 校验通过: {remote_md5}")
                    uploaded = True
                    break
                push_log(
                    f"第 {attempt} 次 MD5 不一致: 本地 {local_md5} / 远端 "
                    f"{remote_md5 or '读取失败'}，准备重传"
                )
        except Exception as e:
            push_log(f"第 {attempt} 次上传异常: {e}")
        # 失败/不一致时清理临时包
        try:
            ssh.exec_cmd(f"rm -f {shlex.quote(remote_tgz)}", timeout=10)
        except Exception:
            pass

    if not uploaded:
        push_log(f"老化包上传失败：{attempts} 次 MD5 校验均未通过")
        try:
            ssh.exec_cmd(f"rm -f {shlex.quote(remote_tgz)}", timeout=10)
        except Exception:
            pass
        return False

    # 校验通过后才解压
    push_log("校验通过，开始解压老化包...")
    # 旧目录可能是 root 属主（上轮异常/清理失败），先删掉再解压，避免 tar 权限拒绝。
    # 2.4GB 包解压后的目录可能很大，rm 超时不能只给 60s。
    try:
        _, rm_err, rm_code = ssh.exec_cmd(
            f"rm -rf /data/{aging_dir}", timeout=300, sudo=True,
            sudo_password="linaro")
    except Exception as e:
        rm_err, rm_code = str(e), -1
    if rm_code != 0:
        push_log(f"清理旧老化目录失败 (exit={rm_code}): {rm_err[:200]}")
        try:
            ssh.exec_cmd(f"rm -f {shlex.quote(remote_tgz)}", timeout=10)
        except Exception:
            pass
        return False
    push_log("旧老化目录已清理")
    _phase("extract", attempt)
    # 统一用 root 解压：旧目录/结果目录可能是 root 属主；--no-same-owner
    # 避免包内 uid/gid 污染现场，解压后再统一 chown 给 linaro。
    _, stderr, code = ssh.exec_cmd(
        f"tar -xzf {shlex.quote(remote_tgz)} -C /data --no-same-owner",
        timeout=max(timeout, 1800), sudo=True, sudo_password="linaro",
    )
    if code != 0:
        push_log(f"解压失败 (exit={code}): {stderr[:200]}")
        try:
            ssh.exec_cmd(f"rm -f {shlex.quote(remote_tgz)}", timeout=10)
        except Exception:
            pass
        return False
    push_log("老化包解压完成")

    # 解压后统一属主，避免平台侧读取 results/logs 时 Permission denied。
    _, stderr, code = ssh.exec_cmd(
        f"chown -R linaro:linaro /data/{aging_dir}",
        timeout=300, sudo=True, sudo_password="linaro",
    )
    if code != 0:
        push_log(f"设置老化目录属主失败: {stderr[:200]}")
        try:
            ssh.exec_cmd(f"rm -f {shlex.quote(remote_tgz)}", timeout=10)
        except Exception:
            pass
        return False

    # 解压成功后才写部署标记，供下次幂等跳过
    push_log("写入部署标记...")
    _, stderr, code = ssh.exec_cmd(
        f"mkdir -p /data/{aging_dir} && echo '{local_md5}' > "
        f"/data/{aging_dir}/.deploy_md5",
        timeout=10, sudo=True, sudo_password="linaro",
    )
    if code != 0:
        push_log(f"写入部署标记失败: {stderr}")
        try:
            ssh.exec_cmd(f"rm -f {shlex.quote(remote_tgz)}", timeout=10)
        except Exception:
            pass
        return False

    # 解压成功后设置权限，再删除远端临时 tgz
    push_log("设置文件权限...")
    _, stderr, code = ssh.exec_cmd(
        f"chmod -R 755 /data/{aging_dir}",
        timeout=120, sudo=True, sudo_password="linaro",
    )
    if code != 0:
        push_log(f"权限设置失败: {stderr}")
        try:
            ssh.exec_cmd(f"rm -f {shlex.quote(remote_tgz)}", timeout=10)
        except Exception:
            pass
        return False

    try:
        ssh.exec_cmd(f"rm -f {shlex.quote(remote_tgz)}", timeout=10)
    except Exception:
        pass
    _phase("done", attempt)
    return True



def aging_process_alive(ssh):
    """检查 DUT 上 cv84x6_soc_aging 进程是否存活。

    Returns True/False；SSH 查询失败返回 None（不能误判为进程已死）。
    """
    try:
        # 用 [c] 避免 pgrep -f 匹配到执行这条命令的 shell 自身
        # （shell 的 cmdline 含同样的字符串，不加括号会恒返回 0）。
        out, _, _ = ssh.exec_cmd(
            "pgrep -f '[c]v84x6_soc_aging --aging_time' >/dev/null 2>&1; echo $?",
            timeout=5)
        lines = [x.strip() for x in str(out or "").splitlines() if x.strip()]
        if not lines:
            return None
        return lines[-1] == "0"
    except Exception:
        return None


def aging_kill_processes(ssh, timeout=15) -> bool:
    """SIGKILL 老化主进程及其模块子进程，返回是否已无残留。

    kill 主进程不会带走 vpss/stress-ng 等子进程；它们会继续跑并重建
    /data/cv84x6_soc_aging，导致清理步骤假成功、下一次测试被 CPU 占用。
    所有 pkill -f 模式都用 '[x]' 写法，避免匹配到执行命令的 shell 自身。
    SSH 已 abort 时返回 False，由调用方决定是否重连后再杀。
    """
    cmd = (
        "pkill -9 -f '[c]v84x6_soc_aging' 2>/dev/null; "
        "pkill -9 -f '[t]est.sh --chip cv84x6 --chip_mode soc' 2>/dev/null; "
        "pkill -9 -f '[t]est_vpss' 2>/dev/null; "
        "pkill -9 -f '[t]est_vpu' 2>/dev/null; "
        "pkill -9 -f '[t]est_jpu' 2>/dev/null; "
        "pkill -9 -f '[t]est_tpu' 2>/dev/null; "
        "pkill -9 -f '[j]pumulti' 2>/dev/null; "
        "pkill -9 -f '[b]mrt_test' 2>/dev/null; "
        "pkill -9 -f '[b]m_test' 2>/dev/null; "
        "pkill -9 -f '[b]mvpuenc' 2>/dev/null; "
        "pkill -9 -f '[s]tress-ng' 2>/dev/null; "
        "sleep 1; "
        "pgrep -f '[c]v84x6_soc_aging --aging_time' >/dev/null "
        "&& echo ALIVE || echo CLEAN"
    )
    try:
        out, _, _ = ssh.exec_cmd(cmd, timeout=timeout, sudo=True,
                                 sudo_password="linaro")
        return "CLEAN" in str(out or "")
    except Exception:
        return False


# 测试类型 → test_case_config.ini section 名称映射
# ui_config.ini [test_case] 中的 key 是 snaked_lowercase，
# 但 test_case_config.ini 中的 section 是 PascalCase 混合格式
TEST_TYPE_TO_SECTION = {
    "se9_interface_test": "SE9_interface_test",
    "evb_interface_test": "EVB_interface_test",
    "se13_interface_test": "SE13_interface_test",
    "se9_aging_test": "SoC_aging_test",
    "evb_aging_test": "SoC_aging_test",
    "se13_aging_test": "SE13_aging_test",
    "sm13_interface_test": "SM13_interface_test",
    "sm13_aging_test": "SM13_aging_test",
}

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


class ConfigService:
    """配置服务"""

    def get_skip_blocks_flag(self) -> bool:
        """有 SKIP 时是否禁止设置接口标志（默认 false，客户可按需开启）。"""
        try:
            cfg = self._read_ini("test_case_config.ini")
            raw = str(cfg.get("Global", "skip_blocks_flag", fallback="0")).strip()
            return raw.lower() in ("1", "true", "yes", "on")
        except Exception:
            return False

    def get_test_types(self) -> list:
        """获取可用的测试类型列表

        读取 ui_config.ini 中 [test_case] 和 [other_case] 的配置项。
        与 QT 代码 get_test_items('test') 逻辑一致。
        """
        ui_cfg = self._read_ini("ui_config.ini")
        types = []

        for section in ("test_case", "other_case"):
            if section in ui_cfg:
                for key, value in ui_cfg[section].items():
                    if value.strip() == "1":
                        types.append({
                            "type": key,
                            "label": self._get_type_label(key),
                            "description": self._get_type_description(key),
                            "product": self._get_product_type(key),
                            "requires_serial": False,
                            "requires_network": True,
                        })
        return types

    def get_test_cases(self, test_type: str) -> list:
        """获取测试用例列表

        读取 test_case_config.ini 中对应测试类型的用例配置。
        处理 test_type key 与 section name 的大小写不一致。
        """
        test_cfg = self._read_ini("test_case_config.ini")
        cases = []

        # 查找匹配的 section（大小写不敏感，并处理 aging → SoC 映射）
        section_name = TEST_TYPE_TO_SECTION.get(test_type, test_type)
        matched_section = None

        for sec in test_cfg.sections():
            if sec.lower() == section_name.lower():
                matched_section = sec
                break

        if matched_section:
            # SE13 接口测试以「配置管理」的分组目录为唯一展示来源：
            # ini 里残留的废弃键（hdmi_resolution_check 等）不再返回，
            # 目录外的兼容键也不在接口测试页展示（执行仍按 ini/profile）。
            from .case_catalog import is_se13_interface, se13_cases
            if is_se13_interface(test_type):
                # ★ 只返回 SE13 段真实存在的用例：分组目录是跨产品线共用的，
                # 里面包含 SM13 专属项（pcie/sdcard/fan/i2c 回环等），直接照搬会把
                # SM13 脚本混进 SE13 的接口测试和配置管理。
                available = set(test_cfg[matched_section].keys())
                for item in se13_cases():
                    if item["name"] not in available:
                        continue
                    value = test_cfg[matched_section][item["name"]]
                    cases.append({
                        "name": item["name"],
                        "label": item["label"],
                        "group": item["group"],
                        "enabled": str(value).strip() == "1",
                    })
                return cases
            for name, value in test_cfg[matched_section].items():
                cases.append({
                    "name": name,
                    "label": self._get_case_label(name),
                    "enabled": value.strip() == "1",
                })

        return cases

    def update_test_case_enabled(self, test_type: str, case_name: str, enabled: bool) -> dict:
        """更新测试用例的启用/禁用状态

        直接写入 test_case_config.ini 文件。

        Args:
            test_type: 测试类型 key，如 se9_interface_test
            case_name: 用例名称，如 4g_check
            enabled: True 启用 / False 禁用

        Returns:
            {"case_name": "...", "enabled": True/False, "test_type": "..."}

        Raises:
            ValueError: section 或 case 不存在
        """
        section_name = TEST_TYPE_TO_SECTION.get(test_type, test_type)
        cfg_path = Config.CFG_DIR / "test_case_config.ini"

        parser = configparser.ConfigParser()
        parser.optionxform = str
        if cfg_path.exists():
            parser.read(str(cfg_path), encoding="utf-8")
        else:
            raise ValueError(f"配置文件不存在: {cfg_path}")

        # 查找匹配的 section
        matched_section = None
        for sec in parser.sections():
            if sec.lower() == section_name.lower():
                matched_section = sec
                break

        if not matched_section:
            raise ValueError(f"测试类型不存在: {test_type} (section={section_name})")

        if case_name not in parser[matched_section]:
            raise ValueError(f"测试用例不存在: {case_name} (section={matched_section})")

        new_value = "1" if enabled else "0"
        # HDMI 自动识别(hdmi_camera_check)和人工检查(hdmi_check)是独立测试项
        parser.set(matched_section, case_name, new_value)

        with open(cfg_path, "w", encoding="utf-8") as f:
            parser.write(f)

        logger.info(f"更新测试用例: [{matched_section}] {case_name} = {new_value}")
        return {"case_name": case_name, "enabled": enabled, "test_type": test_type}

    def get_product_models(self) -> list:
        """获取产品型号列表

        从测试类型中提取产品型号（SE9, EVB）。
        与 QT 代码中 self.product = self.test_type.split("_")[0].upper() 一致。
        """
        test_types = self.get_test_types()
        seen = set()
        models = []
        for t in test_types:
            product = t.get("product", "")
            if product and product not in seen:
                seen.add(product)
                models.append({"model": product, "label": product})
        return models

    def get_show_config(self) -> dict:
        """获取 UI 控件显示配置"""
        return dict(self._read_ini("show_config.ini"))

    def get_script_cmd_config(self, test_type: str = None) -> dict:
        """获取脚本命令配置

        根据测试类型从对应的子目录读取 script_cmd_cfg.ini。
        SE9 → SE9_cfg/script_cmd_cfg.ini
        EVB → EVB_cfg/script_cmd_cfg.ini
        """
        if test_type:
            subdir = TEST_TYPE_TO_CFG_SUBDIR.get(test_type, "SE9_cfg")
            cfg_path = Config.CFG_DIR / subdir / "script_cmd_cfg.ini"
        else:
            cfg_path = Config.CFG_DIR / "script_cmd_cfg.ini"

        parser = configparser.ConfigParser()
        if cfg_path.exists():
            parser.read(str(cfg_path), encoding="utf-8")

        result = {}
        for section in parser.sections():
            result[section] = dict(parser[section])
        return result

    def get_fw_version_config(self, test_type: str = None) -> dict:
        """获取固件版本配置

        根据测试类型从对应的子目录读取 fw_version_cfg.ini。
        """
        if test_type:
            subdir = TEST_TYPE_TO_CFG_SUBDIR.get(test_type, "SE9_cfg")
            cfg_path = Config.CFG_DIR / subdir / "fw_version_cfg.ini"
        else:
            cfg_path = Config.CFG_DIR / "fw_version_cfg.ini"

        parser = configparser.ConfigParser()
        if cfg_path.exists():
            parser.read(str(cfg_path), encoding="utf-8")

        result = {}
        for section in parser.sections():
            result[section] = dict(parser[section])
        return result

    def build_test_steps(self, test_type: str, product_model: str, task: dict) -> list:
        """构建测试步骤列表

        根据 test_type 和 test_case_config.ini 构建 TestStep 序列。
        这是核心方法，将配置文件中的用例定义转化为可执行的步骤序列。
        """
        from ..models.test_case import TestStep
        from ..engine.script_runner import ScriptRunner
        from ..engine.device_ops import DeviceOps
        import logging
        logger = logging.getLogger(__name__)

        script_runner = ScriptRunner(test_type=test_type)
        test_cases = self.get_test_cases(test_type)

        # 配置管理里保存的「测试选项」是 profile 级模板：按 profile 覆盖 ini 的启停，
        # 否则页面手动取消某个用例（如 usb_check）后，运行时仍会按 ini 执行
        _params = task.get("params") or {}
        # 生产流程用 profile；接口测试（cluster）用 oem_profile，两者都当模板处理
        profile_name = (_params.get("profile") or _params.get("oem_profile") or "").strip()
        if profile_name:
            try:
                opts = (self.get_profile(profile_name) or {}).get("test_options") or {}
                if opts:
                    for c in test_cases:
                        if c["name"] in opts:
                            c["enabled"] = bool(opts[c["name"]])
                    logger.info(f"按 profile「{profile_name}」覆盖测试选项: "
                                f"{sum(1 for c in test_cases if c['enabled'])} 项启用")
            except Exception as e:
                logger.warning(f"读取 profile「{profile_name}」测试选项失败（沿用 ini）: {e}")

        # 任务级测试选项（来自产测码接口）优先级最高
        task_opts = _params.get("test_options") or {}
        if isinstance(task_opts, str):
            try:
                task_opts = json.loads(task_opts)
            except Exception:
                task_opts = {}
        if isinstance(task_opts, dict) and task_opts:
            for c in test_cases:
                if c["name"] in task_opts:
                    c["enabled"] = bool(task_opts[c["name"]])
            logger.info(f"按任务 test_options 覆盖: "
                        f"{sum(1 for c in test_cases if c['enabled'])} 项启用")

        # 接口循环无人值守：即使 profile 或工单选项打开了人工检查项，也强制关闭，
        # 避免测试卡在 interaction 上 900 秒。
        if str(_params.get("source") or "") == "interface_loop":
            _auto_manual = {"led_check", "hdmi_check", "power_key_check",
                            "reset_key_check", "rtc_cell_check"}
            for c in test_cases:
                if c["name"] in _auto_manual:
                    c["enabled"] = False

        enabled_cases = [c for c in test_cases if c["enabled"]]

        # 如果启用了任何需要脚本的测试项，自动注入 upload_test_files 作为前置步骤
        has_script = False
        has_upload = False
        from ..engine.script_runner import CASE_TO_SECTION, TEST_TYPE_TO_DATA_SUBDIR
        data_dir_name = TEST_TYPE_TO_DATA_SUBDIR.get(test_type, "SE9_test_files")
        for c in enabled_cases:
            if c["name"] == "upload_test_files":
                has_upload = True
            section = CASE_TO_SECTION.get(c["name"], c["name"])
            # 检查是否是需要 cd 到 /data/xxx 执行的脚本测试
            if section not in ("chip_type_check", "firmware_version_check",
                               "ddr_size_check", "check_inter_flag"):
                has_script = True
        # 确保清理类步骤始终在最后执行（清理在所有测试完成后）
        for _rm_name in ("remove_aging_files", "remove_test_files"):
            rm_idx = None
            for idx, c in enumerate(enabled_cases):
                if c["name"] == _rm_name:
                    rm_idx = idx
                    break
            if rm_idx is not None:
                rm_case = enabled_cases.pop(rm_idx)
                enabled_cases.append(rm_case)

        if has_script and not has_upload:
            # 注入 upload_test_files 到最前面
            enabled_cases.insert(0, {"name": "upload_test_files", "label": "上传测试文件",
                                     "enabled": True, "_auto_injected": True})
            import logging
            logging.getLogger(__name__).info(f"自动注入 upload_test_files (目标目录: /data/{data_dir_name}/)")

        _MANUAL_HINTS = {
            "led_check": "请检查设备的 LED 指示灯是否正常",
            "hdmi_check": "请检查 HDMI 是否正常显示画面",
            "power_key_check": "请按下电源键，检查开关机功能是否正常",
            "reset_key_check": "请按下复位键，检查复位功能是否正常",
            "rtc_cell_check": "请检查 RTC 电池是否正常（测试前请断开端子跳线）",
        }

        # 凤凰端子合并：CAN/RS232/RS485 任一启用 -> 只执行一次 test_phoenix.sh
        _PHOENIX_TRIGGERS = {"can_check", "rs232_check", "rs485_check"}
        _case_names = {c["name"] for c in enabled_cases}
        _need_phoenix = ("phoenix_check" in _case_names) or bool(_case_names & _PHOENIX_TRIGGERS)
        if _need_phoenix:
            enabled_cases = [c for c in enabled_cases
                             if c["name"] not in _PHOENIX_TRIGGERS and c["name"] != "phoenix_check"]
            _ph = {"name": "phoenix_check", "label": "凤凰端子检查", "enabled": True}
            _usb_idx = next((i for i, c in enumerate(enabled_cases) if c["name"] == "usb_check"), None)
            if _usb_idx is not None:
                enabled_cases.insert(_usb_idx + 1, _ph)
            else:
                enabled_cases.append(_ph)
            logger.info(f"凤凰端子合并执行：CAN/RS232/RS485 由 test_phoenix.sh 统一验证")

        # 按执行阶段排序（同阶段内保持配置顺序）：
        # 0 上传 → 1 烧录 → 2 自动测试 → 3 人工确认 → 4 接口标志 → 5 清理
        _MANUAL_CASES = {"led_check", "power_key_check", "reset_key_check", "rtc_cell_check", "hdmi_check"}

        def _phase(n: str) -> int:
            if n == "upload_test_files":
                return 0
            if n.startswith("burn_"):
                return 1
            if n in _MANUAL_CASES:
                return 3
            if n == "set_interface_flag":
                return 4
            if n in ("remove_test_files", "remove_aging_files"):
                return 5
            return 2

        enabled_cases.sort(key=lambda _c: _phase(_c["name"]))

        steps = []
        for i, case in enumerate(enabled_cases):
            name = case["name"]
            step = None      # 每个用例独立构建，避免沿用上一轮残留对象

            # SE13: SN/MAC 由 burn_oem.sh 一次性写入（同一脚本覆盖 OEM/SN/MAC），
            # 独立执行会因缺少 <name> <value> 参数而误报 QA_FAIL_OEM，故跳过
            if name in ("burn_sn", "burn_mac"):
                logger.info(f"[{test_type}] {name} 由「烧录OEM」统一写入，跳过独立执行")
                continue

            # OEM 写入：只有用户明确要求时才执行
            if name == "burn_oem":
                if str(test_type).startswith(("se13", "sm13")):
                    logger.info("SE13/SM13 使用「OEM 烧录」弹窗（SN/MAC 动态），跳过旧写入OEM流程")
                    continue
                if not task.get("params", {}).get("write_oem"):
                    logger.info(f"跳过 OEM 写入（未启用）")
                    continue

                oem_profile_name = task.get("params", {}).get("oem_profile", "")
                if not oem_profile_name:
                    logger.warning(f"未指定 oem_profile，跳过 OEM 写入")
                    continue

                def make_burn_oem_execute(case_name, profile_name):
                    def execute(context):
                        import os as _os4
                        import re as _re4
                        import shlex as _shlex
                        from ..config import Config as _Config4

                        test_id = context.get("test_id", "")
                        on_log = context.get("_on_log_callback")
                        ssh = context.get("ssh_client")
                        if not ssh:
                            logger.error(f"[{test_id}] burn_oem: 无 SSH 连接")
                            return False

                        _syslog_path = str(_Config4.LOG_DIR / f"syslog_{test_id}.log")

                        def _push_log(msg):
                            ts = __import__("datetime").datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                            logger.info(f"[{test_id}] {msg}")
                            if on_log:
                                on_log(test_id, "INFO", "syslog", msg)
                            try:
                                _os4.makedirs(_os4.path.dirname(_syslog_path), exist_ok=True)
                                with open(_syslog_path, "a") as _lf:
                                    _lf.write(f"[{ts}] {msg}\n")
                            except Exception:
                                pass

                        # 读取 profile 的 OEMconfig.ini
                        oem_path = _Config4.CFG_DIR / "profiles" / profile_name / "OEMconfig.ini"
                        if not oem_path.exists():
                            _push_log(f"OEM 配置文件不存在: {oem_path}")
                            return False

                        with open(oem_path, "r", encoding="utf-8") as _f:
                            oem_content = _f.read()

                        # 解析 key=value 对（跳过 [section] 头和空行/注释）
                        pairs = []
                        for line in oem_content.splitlines():
                            line = line.strip()
                            if not line or line.startswith("#") or line.startswith("["):
                                continue
                            m = _re4.match(r'^(\w+)\s*=\s*(.+)$', line)
                            if m:
                                pairs.append((m.group(1), m.group(2).strip()))

                        if not pairs:
                            _push_log("OEM 配置文件中未找到有效的键值对")
                            return False

                        _push_log(f"开始 OEM 烧录（profile={profile_name}），共 {len(pairs)} 项")
                        all_ok = True
                        for key, value in pairs:
                            # key 必须为字母/数字/下划线；value 统一 shell 引用，防命令注入
                            if not _SHELL_KEY_RE.fullmatch(key or ""):
                                _push_log(f"跳过非法字段名: {key!r}")
                                all_ok = False
                                continue
                            cmd = f"./burn_oem.sh {key} {_shlex.quote(value)}"
                            _push_log(f"执行: {cmd}")
                            try:
                                stdout, stderr, code = ssh.exec_cmd(
                                    cmd, timeout=120, sudo=True, sudo_password="linaro"
                                )
                                output = stdout + "\n" + stderr
                                if "QA_PASS_OEM" in output:
                                    _push_log(f"OEM 烧录成功: {key}={value}")
                                elif "QA_FAIL_OEM" in output:
                                    _push_log(f"OEM 烧录失败: {key}={value}")
                                    all_ok = False
                                else:
                                    _push_log(f"OEM 烧录结果未知: {key}={value}, output={output[:200]}")
                                    all_ok = False
                            except Exception as e:
                                _push_log(f"OEM 烧录异常: {key}={value}, {e}")
                                all_ok = False

                        if all_ok:
                            _push_log("OEM 烧录全部完成")
                        else:
                            _push_log("OEM 烧录部分失败")
                        return all_ok
                    return execute

                burn_oem_step = TestStep(
                    name="burn_oem",
                    label="烧录OEM",
                    execute=make_burn_oem_execute("burn_oem", oem_profile_name),
                    timeout=600,
                    required=True,
                )
                steps.append(burn_oem_step)
                continue

            # 上传步骤：管道传输 tgz 到设备并解压（幂等：已存在且完整则跳过）
            elif name == "upload_aging_files":
                def make_upload_execute(case_name):
                    def execute(context):
                        ssh = context.get("ssh_client")
                        if not ssh:
                            return False
                        _params = context.get("params") or {}
                        _device_sn = str(_params.get("device_sn")
                                         or _params.get("sn")
                                         or context.get("serial_number")
                                         or "").strip()
                        _scan_start = str(_params.get("scan_start_ip") or "").strip()
                        _scan_end = str(_params.get("scan_end_ip") or "").strip()
                        # 实时执行 bm_version 检测芯片型号（比 params 更可靠）
                        chip_model = ""
                        try:
                            sdk_out, _, _ = ssh.exec_cmd("bm_version 2>/dev/null", timeout=10)
                            sdk_lower = sdk_out.lower()
                            if "cv84x6" in sdk_lower:
                                chip_model = "cv84x6"
                            elif "bm1688" in sdk_lower:
                                chip_model = "bm1688"
                            elif "cv186ah" in sdk_lower:
                                chip_model = "cv186ah"
                        except Exception:
                            pass
                        if not chip_model:
                            chip_model = context.get("params", {}).get("chip_model", "bm1688")
                        if chip_model in ("cv84x6",):
                            local_tgz = str(Config.ATHENA2_ROOT / "data" / "AGING_test_files" / "se13_aging" / "cv84x6_soc_aging.tgz")
                        else:
                            local_tgz = str(Config.ATHENA2_ROOT / "data" / "AGING_test_files" / "soc_aging" / "athena2_soc_aging_v1_2_5.tgz")
                        import os as _os
                        if not _os.path.exists(local_tgz):
                            logger.error(f"本地 tgz 文件不存在: {local_tgz}")
                            return False

                        test_id = context.get("test_id", "")
                        on_log = context.get("_on_log_callback")
                        import os as _os2

                        # 日志文件路径（仅写入系统日志，老化日志只显示老化程序输出）
                        from ..config import Config as _Config
                        _syslog_path = str(_Config.LOG_DIR / f"syslog_{test_id}.log")

                        def _push_log(msg):
                            """推送日志到 WebSocket 并写入系统日志文件"""
                            ts = __import__("datetime").datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                            line = f"[{ts}] {msg}"
                            logger.info(msg)
                            if on_log:
                                on_log(test_id, "INFO", "syslog", msg)
                            try:
                                _os2.makedirs(_os2.path.dirname(_syslog_path), exist_ok=True)
                                with open(_syslog_path, "a") as _lf:
                                    _lf.write(line + "\n")
                            except Exception:
                                pass

                        # 提取老化包版本号：读包内 version，不能从
                        # cv84x6_soc_aging.tgz 文件名误匹配成 v84。
                        _tgz_basename = _os.path.basename(local_tgz)
                        _pkg_total = _os.path.getsize(local_tgz)
                        _aging_version = aging_package_version(local_tgz)
                        _push_log(f"老化测试版本: {_aging_version}")

                        # 结构化上传进度（写入当前测试任务的 progress.upload，
                        # 供 /tests/{id} 与集群状态接口返回，Web/Qt 显示进度条）
                        _on_prog = context.get("_on_progress_callback")

                        def _set_upload_progress(percent, sent, total, attempt, phase):
                            if not _on_prog:
                                return
                            try:
                                _on_prog(test_id, {"upload": {
                                    "percent": int(percent),
                                    "sent": int(sent),
                                    "total": int(total),
                                    "attempt": int(attempt),
                                    "phase": phase,
                                }})
                            except Exception:
                                pass

                        # SE13(cv84x6) vs SE9(bm1688/cv186ah) 不同老化目录
                        _aging_dir = "cv84x6_soc_aging" if chip_model in ("cv84x6",) else "soc_aging"

                        # 1. 幂等性检查：比对本地 tgz 的 MD5 与设备上的部署标记文件
                        _push_log("检查设备上是否已有老化文件...")
                        import hashlib as _hashlib
                        _push_log("计算本地老化包 MD5...")
                        _local_md5 = ""
                        with open(local_tgz, "rb") as _f:
                            _m = _hashlib.md5()
                            _chunk_size = 64 * 1024 * 1024  # 64MB 块读
                            _total_read = 0
                            while True:
                                _chunk = _f.read(_chunk_size)
                                if not _chunk:
                                    break
                                _m.update(_chunk)
                                _total_read += len(_chunk)
                            _local_md5 = _m.hexdigest()
                        _push_log(f"本地老化包 MD5: {_local_md5}")

                        # 检查设备上的部署标记文件
                        stdout, _, _ = ssh.exec_cmd(
                            f"cat /data/{_aging_dir}/.deploy_md5 2>/dev/null || echo NOT_FOUND",
                            timeout=10, sudo=True, sudo_password="linaro"
                        )
                        _remote_md5 = stdout.strip()
                        if _remote_md5 and _remote_md5 != "NOT_FOUND":
                            if _remote_md5 == _local_md5:
                                _push_log("设备上老化文件完整且与本地一致，跳过上传（已就绪）")
                                _set_upload_progress(100, _pkg_total, _pkg_total, 1, "done")
                                return True
                            else:
                                _push_log(f"设备上老化文件版本不匹配，将重新部署")
                        else:
                            _push_log("设备上尚无老化文件，开始部署")

                        # 2. 先把 tgz 传到 /data，远端 md5 校验通过后再解压
                        total_size = _pkg_total
                        file_size_mb = total_size / 1024**2
                        remote_tgz = f"/data/{_tgz_basename}"

                        # 上传前检查远端 /data 可用空间（tgz + 解压约 2×）
                        try:
                            df_out, _, _ = ssh.exec_cmd("df -k /data", timeout=10)
                            df_lines = [l for l in df_out.splitlines() if l.strip()]
                            avail_kb = None
                            if len(df_lines) >= 2:
                                parts = df_lines[-1].split()
                                if len(parts) >= 4:
                                    avail_kb = int(parts[3])
                            if avail_kb is not None:
                                need_kb = int(total_size / 1024 * 2)
                                if avail_kb < need_kb:
                                    _push_log(
                                        f"设备 /data 空间不足: 可用 {avail_kb // 1024} MB，"
                                        f"预计需要 {need_kb // 1024} MB")
                                    return False
                        except Exception as e:
                            _push_log(f"检查 /data 空间失败（继续上传）: {e}")

                        _push_log(f"开始上传老化包 ({file_size_mb:.0f} MB)...")

                        def on_progress(sent, total, attempt=1):
                            pct = int(sent / total * 100) if total else 0
                            _push_log(f"上传进度: {pct}% ({sent / 1024**2:.0f} / {total / 1024**2:.0f} MB)")
                            _set_upload_progress(pct, sent, total, attempt, "transfer")

                        def on_phase(phase, attempt=1):
                            if phase == "transfer":
                                # 重传时进度从 0 重新计算，并带上新的 attempt
                                _set_upload_progress(0, 0, _pkg_total, attempt, "transfer")
                            elif phase in ("verify", "extract", "done"):
                                _set_upload_progress(100, _pkg_total, _pkg_total,
                                                     attempt, phase)

                        def _reconnect(attempt):
                            """重传前检查网络；设备 IP 变了就按 Device SN 重新扫描并重连。"""
                            from ..engine.ssh_client import SSHClient as _SSH
                            from . import aging_discovery as _ad
                            ip = str(context.get("device_ip") or "")
                            if ip and _SSH.is_ip_alive(ip, timeout=3) \
                                    and _SSH.is_ssh_alive(ip, timeout=3):
                                return None
                            _push_log(f"第 {attempt} 次重传前检查：{ip or '当前 IP'} "
                                      f"不可达，确认是否 IP 变化…")
                            if not _device_sn:
                                _push_log("缺少 device_sn，无法按 SN 重新定位设备")
                                return None
                            new_ip = _ad.find_by_device_sn(
                                _device_sn, interface="eth0",
                                start_ip=_scan_start, end_ip=_scan_end,
                                timeout=2)
                            if not new_ip:
                                _push_log(f"重新扫描未找到 Device SN={_device_sn} 的设备")
                                return None
                            _push_log(f"按 Device SN 找到设备新 IP：{ip or '-'} → {new_ip}")
                            old = context.get("ssh_client")
                            if old:
                                try:
                                    old.close()
                                except Exception:
                                    pass
                            new_ssh = _SSH()
                            try:
                                if not new_ssh.connect(new_ip, user="linaro",
                                                       password="linaro", timeout=10):
                                    _push_log(f"连接新 IP {new_ip} 失败")
                                    try:
                                        new_ssh.close()
                                    except Exception:
                                        pass
                                    return None
                            except Exception as e:
                                _push_log(f"重连 {new_ip} 异常: {e}")
                                return None
                            context["device_ip"] = new_ip
                            context["ssh_client"] = new_ssh
                            updater = context.get("_update_device_ip")
                            if updater:
                                try:
                                    updater(new_ip)
                                except Exception as e:
                                    _push_log(f"更新任务 IP 失败（忽略）: {e}")
                            _push_log(f"已重连新 IP {new_ip}，继续上传")
                            return new_ssh

                        if not upload_aging_package(
                            ssh, local_tgz, _local_md5, _aging_dir, remote_tgz,
                            _push_log, on_progress, on_phase=on_phase,
                            reconnect=_reconnect,
                        ):
                            return False

                        _push_log("老化文件部署完成")
                        return True
                    return execute

                step = TestStep(
                    name=name,
                    label=case["label"],
                    execute=make_upload_execute(name),
                    timeout=2700,
                    required=True,
                )
            elif name == "run_aging_test":
                # 使用 aging.sh 启动老化测试，支持 loop/reboot 参数
                def make_run_aging(case_name):
                    def execute(context):
                        ssh = context.get("ssh_client")
                        if not ssh:
                            return False
                        params = context.get("params", {})
                        loop = params.get("loop", 0)
                        reboot = params.get("reboot", 0)
                        # 实时检测芯片型号（params 可能为空）
                        chip_type = ""
                        try:
                            _sdk_out, _, _ = ssh.exec_cmd("bm_version 2>/dev/null", timeout=10)
                            _sdk_l = _sdk_out.lower()
                            if "cv84x6" in _sdk_l:
                                chip_type = "cv84x6"
                            elif "bm1688" in _sdk_l:
                                chip_type = "bm1688"
                            elif "cv186ah" in _sdk_l:
                                chip_type = "cv186ah"
                        except Exception:
                            pass
                        if not chip_type:
                            chip_type = params.get("chip_model", "bm1688")
                        test_id = context.get("test_id", "")
                        on_log = context.get("_on_log_callback")

                        import os as _os3
                        from ..config import Config as _Config2
                        _syslog_path = str(_Config2.LOG_DIR / f"syslog_{test_id}.log")

                        def _push_syslog(msg):
                            """推送日志到系统日志（老化日志只显示老化程序输出）"""
                            ts = __import__("datetime").datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                            line = f"[{ts}] {msg}"
                            logger.info(msg)
                            if on_log:
                                on_log(test_id, "INFO", "syslog", msg)
                            try:
                                _os3.makedirs(_os3.path.dirname(_syslog_path), exist_ok=True)
                                with open(_syslog_path, "a") as _lf:
                                    _lf.write(line + "\n")
                            except Exception:
                                pass

                        # 参数强校验：类型/范围非法直接拒绝，绝不拼进 shell
                        if not _CHIP_TYPE_RE.fullmatch(str(chip_type or "")):
                            _push_syslog(f"chip_type 非法: {chip_type!r}")
                            return False
                        if chip_type == "cv84x6":
                            try:
                                _aging_time = int(params.get("aging_time", 86400))
                            except (TypeError, ValueError):
                                _push_syslog(f"aging_time 非法: {params.get('aging_time')!r}")
                                return False
                            if _aging_time <= 0:
                                _push_syslog(f"aging_time 必须 > 0，当前 {_aging_time}")
                                return False
                            if _aging_time < 600:
                                _push_syslog(
                                    f"警告：aging_time={_aging_time}s 低于 cv84x6 建议下限 600s，"
                                    "VPSS/JPU/CPU 等模块可能无法完成首轮，结果仅作冒烟参考")

                        else:
                            try:
                                loop = int(loop)
                                reboot = int(reboot)
                            except (TypeError, ValueError):
                                _push_syslog(f"loop/reboot 非法: loop={loop!r}, reboot={reboot!r}")
                                return False
                            if loop < 1 or reboot < 1:
                                _push_syslog(f"loop/reboot 必须 >= 1，当前 loop={loop}, reboot={reboot}")
                                return False

                        _push_syslog(f"启动老化测试: loop={loop}, reboot={reboot}, chip_type={chip_type}")

                        if chip_type == "cv84x6":
                            # SE13 老化脚本仅支持 --aging_time（不支持 --loop/--reboot）

                            # 启动前先停掉旧实例，避免并发运行（重启/恢复场景）
                            # 注意：exec_cmd 的 sudo 包装是 echo pw | sudo -S {cmd}，
                            # 管道只作用于第一条命令。必须用 sh -c '...' 把整段包起来，
                            # 否则 kill/pkill 以 linaro 身份运行，杀不掉 root 的老化进程。
                            _kill_inner = (
                                "cd /data/cv84x6_soc_aging 2>/dev/null || exit 0; "
                                "if [ -f .aging.pid ]; then "
                                "kill -TERM $(cat .aging.pid) 2>/dev/null; sleep 3; "
                                "kill -9 $(cat .aging.pid) 2>/dev/null; rm -f .aging.pid; "
                                "fi; "
                                "pkill -9 -f \"[c]v84x6_soc_aging --aging_time\" 2>/dev/null; sleep 1; "
                                # 2023 残留的 .pgid 可能指向已被复用的进程组；只杀 comm
                                # 明确是 cv84x6_soc_aging 的组，绝不盲目 kill 任意 pgid。
                                "for f in results/*/*.pgid; do "
                                "[ -e \"$f\" ] || continue; "
                                "pgid=$(head -n 1 \"$f\" 2>/dev/null); "
                                "case \"$pgid\" in \"\"|*[!0-9]*) rm -f \"$f\"; continue;; esac; "
                                "comm=$(ps -o comm= -p \"$pgid\" 2>/dev/null | tr -d \" \"); "
                                "case \"$comm\" in *cv84x6_soc_aging*) kill -9 -\"$pgid\" 2>/dev/null;; esac; "
                                "rm -f \"$f\"; "
                                "done; "
                                # 启动前清理旧 results/logs/aging.log，避免 root 属主和旧日志影响本轮
                                "rm -rf results logs; rm -f .aging.pid .aging.pgid /data/aging.log; "
                                "mkdir -p results logs; "
                                "chown -R linaro:linaro results logs 2>/dev/null || true; "
                                "echo CLEANED"
                            )
                            _kill_cmd = "sh -c '" + _kill_inner + "'"
                            _clean_out, _clean_err, _clean_code = ssh.exec_cmd(
                                _kill_cmd, timeout=90, sudo=True,
                                sudo_password="linaro")
                            if _clean_code != 0 or "CLEANED" not in (_clean_out or ""):
                                _push_syslog(
                                    f"启动前清理失败 (exit={_clean_code}): "
                                    f"{(_clean_err or _clean_out)[:200]}")
                                return False
                            _push_syslog("已清理旧 results/logs/aging.log/.pid/.pgid")

                            cmd = (
                                f"sh -c 'cd /data/cv84x6_soc_aging && "
                                f"nohup ./cv84x6_soc_aging --aging_time {_aging_time} "
                                f"--chip cv84x6 --chip_mode soc "
                                f"> /data/aging.log 2>&1 & echo $! > .aging.pid; echo AGING_STARTED'"
                            )
                        else:
                            cmd = (
                                f"sh -c 'cd /data/soc_aging && "
                                f"nohup ./aging.sh --chip_type {chip_type} "
                                f"--loop {loop} --reboot {reboot} "
                                f"> /dev/null 2>&1 & echo AGING_STARTED'"
                            )
                        stdout, stderr, code = ssh.exec_cmd(
                            cmd, timeout=30, sudo=True, sudo_password="linaro"
                        )
                        if "AGING_STARTED" in stdout:
                            _push_syslog("老化测试已成功启动，等待日志输出...")
                            return True
                        _push_syslog(f"老化测试启动失败: {stderr[:200]}")
                        return False
                    return execute

                step = TestStep(
                    name=name,
                    label=case["label"],
                    execute=make_run_aging(name),
                    timeout=30,
                    required=True,
                )
            elif name == "monitor_aging":
                # 监控老化日志：实时读取 /data/aging.log
                # 推送 WebSocket，保存到本地，支持 SSH 断线重连、设备重启后恢复
                # syslog 监控优先由 TestManager 在 SSH 连接时启动，
                # 此处作为 fallback 确保旧测试也能获得 syslog 监控
                def make_monitor_aging(case_name):
                    def execute(context):
                        import time
                        from datetime import datetime
                        from ..engine.ssh_client import SSHClient

                        ssh = context.get("ssh_client")
                        device_ip = context.get("device_ip", "")
                        test_id = context.get("test_id", "unknown")
                        _params = context.get("params") or {}
                        _device_sn = str(_params.get("device_sn")
                                         or _params.get("sn")
                                         or context.get("serial_number")
                                         or "").strip()
                        _scan_start = str(_params.get("scan_start_ip") or "").strip()
                        _scan_end = str(_params.get("scan_end_ip") or "").strip()

                        on_log = context.get("_on_log_callback")
                        if on_log:
                            on_log(test_id, "INFO", "syslog", f"[自定义] Monitor Aging 开始监控 (ssh={bool(ssh)}, ip={device_ip})")

                        if not ssh or not device_ip:
                            if on_log:
                                on_log(test_id, "ERROR", "syslog", f"[自定义] Monitor Aging 失败: ssh={bool(ssh)}, ip={bool(device_ip)}")
                            return False

                        # 本地日志文件路径
                        aging_log_file = str(Config.LOG_DIR / f"aging_{test_id}.log")
                        syslog_file = str(Config.LOG_DIR / f"syslog_{test_id}.log")
                        os.makedirs(os.path.dirname(aging_log_file), exist_ok=True)

                        on_log = context.get("_on_log_callback")

                        # fallback: 如果 syslog 监控尚未启动（旧测试），在此启动
                        start_syslog_monitor = context.get("_start_syslog_monitor")
                        if start_syslog_monitor:
                            start_syslog_monitor(test_id, ssh, device_ip)

                        logger.info(f"开始监控日志: aging={aging_log_file}")

                        # 多指标采集：与 monitor_aging 同生命周期，daemon 线程；
                        # 终态/_archive 前先 stop+flush，再归档，避免漏最后一段样本。
                        metrics_sampler = None
                        try:
                            from .aging_metrics import MetricsSampler
                            metrics_sampler = MetricsSampler(
                                test_id, ssh_getter=lambda: ssh,
                                on_log=on_log)
                            metrics_sampler.start()
                        except Exception as _me:
                            logger.warning(f"启动老化指标采集失败（忽略）: {_me}")
                            metrics_sampler = None

                        def _stop_metrics():
                            nonlocal metrics_sampler
                            s_obj = metrics_sampler
                            metrics_sampler = None
                            if s_obj is None:
                                return
                            try:
                                s_obj.stop(timeout=2.0)
                            except Exception as _se:
                                logger.warning(f"停止老化指标采集异常（忽略）: {_se}")

                        aging_pos = 0
                        prev_aging_pos = -1
                        idle_count = 0
                        # E-10：进程消失需连续 2 次确认（间隔 >=30s），
                        # 避免用例切换/短暂重启时 pgrep 恰逢空窗误判。
                        dead_probe = {"count": 0, "since": 0.0, "pos": -1}
                        max_idle = 120  # 10 分钟无新日志视为异常
                        start_time = time.time()
                        max_duration = 86400 * 3  # 最长 3 天

                        # 跳到 /data/aging.log 当前末尾，跳过旧测试的残留日志
                        # 注意：不能使用 < 重定向，因为在 sudo 模式下
                        # cmd 会被包装为 echo 'linaro' | sudo -S {cmd}，
                        # < 重定向会应用到 echo 而非 wc
                        try:
                            chk, _, _ = ssh.exec_cmd(
                                "stat -c%s /data/aging.log 2>/dev/null || echo 0", timeout=5,
                                sudo=True, sudo_password="linaro"
                            )
                            remote_size = int(chk.strip())
                            if remote_size > 0:
                                aging_pos = remote_size
                                if on_log:
                                    on_log(test_id, "INFO", "aging",
                                           f"跳过旧日志 {remote_size} 字节，从末尾开始监控")
                        except (ValueError, Exception):
                            pass

                        # 每个日志源保留上一轮未以 \n/\r 结束的半行；下次从
                        # 同一个 last_pos 重新读取并拼接，避免半行丢字节或重复。
                        partials: dict[str, str] = {}

                        def read_remote_log(remote_path, last_pos, source, local_file, sudo=False):
                            """读取远程日志增量，返回 (new_pos, has_pass, has_fail, has_end)"""
                            if last_pos <= 0:
                                partials[source] = ""
                            if sudo:
                                stdout, stderr, code = ssh.exec_cmd(
                                    f"tail -c +{last_pos + 1} {remote_path} 2>/dev/null || true",
                                    timeout=10, sudo=True, sudo_password="linaro"
                                )
                            else:
                                stdout, stderr, code = ssh.exec_cmd(
                                    f"tail -c +{last_pos + 1} {remote_path} 2>/dev/null || true",
                                    timeout=10
                                )
                            new_content = stdout or ""
                            has_pass = False
                            has_fail = False
                            has_end = False

                            lines, consumed, rest = consume_complete_log_lines(
                                partials.get(source, ""), new_content)
                            partials[source] = rest
                            new_pos = last_pos + consumed
                            for line in lines:
                                ts = datetime.now().isoformat()
                                try:
                                    with open(local_file, "a") as f:
                                        f.write(f"[{ts}] {line}\n")
                                except Exception:
                                    pass
                                if on_log:
                                    on_log(test_id, "INFO", source, line)

                                if source == "aging":
                                    # SE9: AGING_PASS_TEST / AGING_REBOOT_PASS
                                    # SE13: AGING_PASS_ALL / AGING_FAIL:
                                    if ("AGING_PASS_TEST" in line or "AGING_REBOOT_PASS" in line
                                            or "AGING_PASS_ALL" in line):
                                        has_pass = True
                                    # 注意：模块级 AGING_FAIL_<MODULE> 不算整体失败，只认最终 "AGING_FAIL:"
                                    if ("AGING_FAIL_TEST" in line or "AGING_REBOOT_FAIL" in line
                                            or "AGING_FAIL:" in line):
                                        has_fail = True
                                    # END 是正常收尾标记：即使没有 PASS_ALL，
                                    # 也不能当成“进程被 kill 未产生结果”。
                                    if "END" in line and "elapsed=" in line:
                                        has_end = True

                            return new_pos, has_pass, has_fail, has_end

                        def check_truncated(remote_path, last_pos, sudo=False):
                            """检查远程文件是否被截断"""
                            try:
                                if sudo:
                                    chk, _, _ = ssh.exec_cmd(
                                        f"stat -c%s {remote_path} 2>/dev/null || echo 0", timeout=5,
                                        sudo=True, sudo_password="linaro"
                                    )
                                else:
                                    chk, _, _ = ssh.exec_cmd(
                                        f"stat -c%s {remote_path} 2>/dev/null || echo 0", timeout=5
                                    )
                                return int(chk.strip()) < last_pos
                            except (ValueError, Exception):
                                return False

                        def reconnect_ssh():
                            """尝试重新连接 SSH；设备 IP 变了就按 Device SN 重新定位。"""
                            nonlocal ssh, device_ip
                            if not SSHClient.is_ip_alive(device_ip, timeout=3) \
                                    and _device_sn:
                                from . import aging_discovery as _ad
                                new_ip = _ad.find_by_device_sn(
                                    _device_sn, interface="eth0",
                                    start_ip=_scan_start, end_ip=_scan_end,
                                    timeout=2)
                                if new_ip and new_ip != device_ip:
                                    if on_log:
                                        on_log(test_id, "INFO", "aging",
                                               f"按 Device SN {_device_sn} 找到新 IP："
                                               f"{device_ip or '-'} → {new_ip}")
                                    try:
                                        ssh.close()
                                    except Exception:
                                        pass
                                    device_ip = new_ip
                                    context["device_ip"] = new_ip
                                    if ssh.connect(device_ip, user="linaro",
                                                   password="linaro", timeout=10):
                                        context["ssh_client"] = ssh
                                        updater = context.get("_update_device_ip")
                                        if updater:
                                            try:
                                                updater(new_ip)
                                            except Exception as e:
                                                logger.warning(
                                                    f"更新监控任务 IP 失败（忽略）: {e}")
                                        if on_log:
                                            on_log(test_id, "INFO", "aging",
                                                   "已按 SN 重定位并恢复 SSH 连接")
                                        return True
                                    if on_log:
                                        on_log(test_id, "WARN", "aging",
                                               f"重定位到 {new_ip} 但 SSH 连接失败")
                            if not SSHClient.is_ip_alive(device_ip, timeout=3):
                                if on_log:
                                    on_log(test_id, "INFO", "aging", f"设备 {device_ip} 离线，等待恢复...")
                                wait_deadline = time.time() + 30 * 60  # 最多等 30 分钟
                                while not SSHClient.is_ip_alive(device_ip, timeout=3):
                                    if time.time() > wait_deadline:
                                        if on_log:
                                            on_log(test_id, "ERROR", "aging",
                                                   f"设备 {device_ip} 离线超过 30 分钟，本轮等待结束，稍后重试")
                                        return False
                                    time.sleep(10)
                                if on_log:
                                    on_log(test_id, "INFO", "aging", f"设备 {device_ip} 恢复在线，等待 SSH 就绪...")
                                time.sleep(15)
                            if ssh.connect(device_ip, user="linaro", password="linaro", timeout=10):
                                if on_log:
                                    on_log(test_id, "INFO", "aging", "SSH 重新连接成功")
                                return True
                            else:
                                if on_log:
                                    on_log(test_id, "WARN", "aging", "SSH 重新连接失败")
                                return False

                        def _archive(full, reason):
                            """老化结束/失败/超时：先归档结果，再进入清理步骤。"""
                            # 设计顺序：终态先停 sampler + flush JSONL，再归档，
                            # 否则归档会漏最后一段样本。
                            _stop_metrics()
                            try:
                                from .aging_archive import archive_test
                                task = {
                                    "test_id": test_id,
                                    "status": "failed" if full else "completed",
                                    "product_model": context.get("product_model", ""),
                                    "serial_number": context.get("serial_number", ""),
                                    "device_ip": device_ip,
                                    "params": context.get("params") or {},
                                }
                                res = archive_test(test_id, task=task, ssh=ssh,
                                                   device_ip=device_ip, full=full)
                                state = res.get("state")
                                context["_archive_state"] = state
                                context["_archive_ok"] = state in ("complete", "partial")
                                if on_log:
                                    on_log(test_id, "INFO", "syslog",
                                           f"老化归档（{reason}，"
                                           f"{'full' if full else 'summary'}）："
                                           f"{state} {res.get('error') or ''}".strip())
                            except Exception as e:
                                context["_archive_ok"] = False
                                logger.warning(f"老化归档失败 [{test_id}]: {e}")
                                if on_log:
                                    on_log(test_id, "ERROR", "syslog",
                                           f"老化归档失败: {e}")

                        while True:
                            # 用户主动 stop 后立即退出监控，避免监控线程继续
                            # 重连/等待，导致 _tasks 存活并挡住同一 DUT 的下一次测试。
                            if context.get("_stopped"):
                                # stop 时主进程可能仍在 DUT 上跑；先杀主进程和
                                # 模块子进程，再退出监控，避免残留进程抢 CPU/VPSS，
                                # 也避免监控线程继续重连挡住下一次测试。
                                if not aging_kill_processes(ssh):
                                    try:
                                        _k = SSHClient()
                                        if _k.connect(device_ip, user="linaro",
                                                      password="linaro", timeout=8):
                                            aging_kill_processes(_k)
                                            _k.close()
                                    except Exception:
                                        pass
                                _stop_metrics()
                                if on_log:
                                    on_log(test_id, "INFO", "aging", "测试已停止，退出老化监控")
                                return False

                            if time.time() - start_time > max_duration:
                                logger.error("老化测试监控超时（3天）")
                                if on_log:
                                    on_log(test_id, "ERROR", "aging", "老化测试监控超时（72小时）")
                                _archive(True, "timeout")
                                return False

                            try:
                                # 读取 aging.log
                                aging_pos, has_pass, has_fail, has_end = read_remote_log(
                                    "/data/aging.log", aging_pos, "aging", aging_log_file, sudo=True
                                )
                                if has_pass:
                                    logger.info("老化测试完成: PASS")
                                    if on_log:
                                        on_log(test_id, "INFO", "aging", "老化测试完成: PASS")
                                    _archive(False, "pass")
                                    return True
                                if has_fail:
                                    logger.error("老化测试失败")
                                    if on_log:
                                        on_log(test_id, "ERROR", "aging", "老化测试失败")
                                    _archive(True, "fail")
                                    return False

                                # END 是老化脚本正常收尾；此时进程退出是预期行为，
                                # 不按 E-10 的“进程消失未产生结果”判 FAIL。
                                if has_end:
                                    if on_log:
                                        on_log(test_id, "INFO", "aging",
                                               "老化日志出现 END，正常结束监控")
                                    _archive(False, "end")
                                    return True

                                # 空闲检测
                                if aging_pos == prev_aging_pos:
                                    idle_count += 1
                                else:
                                    idle_count = 0
                                    dead_probe.update(count=0, since=0.0, pos=-1)

                                prev_aging_pos = aging_pos

                                # E-10：老化进程被 kill 后日志不再更新，必须
                                # 主动查 pgrep；否则 monitor 会一直等到 3 天超时。
                                # 连续 2 次（间隔 >=30s）确认进程仍不存在才判 FAIL，
                                # 避免模块切换时短暂重启造成误判。
                                if idle_count >= 6:
                                    _alive = aging_process_alive(ssh)
                                    if _alive is True:
                                        dead_probe.update(count=0, since=0.0, pos=-1)
                                    elif _alive is False:
                                        _now = time.time()
                                        if (dead_probe["count"] == 0
                                                or aging_pos != dead_probe["pos"]):
                                            dead_probe.update(
                                                count=1, since=_now, pos=aging_pos)
                                            if on_log:
                                                on_log(test_id, "WARN", "aging",
                                                       "老化进程暂未检测到，30s 后复核")
                                        elif _now - dead_probe["since"] >= 30:
                                            detail = ("老化进程已不存在（被 kill/崩溃）；"
                                                      "老化进程已退出但未产生结果")
                                            context.setdefault(
                                                "_step_details", {})[case_name] = detail
                                            if on_log:
                                                on_log(test_id, "ERROR", "aging", detail)
                                            # 主进程被杀后模块子进程仍会继续跑，
                                            # 先全部 SIGKILL，再归档/清理。
                                            aging_kill_processes(ssh)
                                            _archive(True, "process_killed")
                                            return False

                                if idle_count > max_idle:
                                    logger.warning("日志长时间无更新")
                                    if on_log:
                                        on_log(test_id, "WARN", "aging", "日志长时间无更新，检查设备状态...")

                                    if reconnect_ssh():
                                        if check_truncated("/data/aging.log", aging_pos):
                                            if on_log:
                                                on_log(test_id, "INFO", "aging", "aging.log 已重置，从头读取")
                                            aging_pos = 0
                                        idle_count = 0

                                time.sleep(5)

                            except Exception as e:
                                logger.error(f"监控日志异常: {e}")
                                if on_log:
                                    on_log(test_id, "WARN", "aging", f"监控异常: {e}，等待重试...")

                                if not ssh.is_connected:
                                    if on_log:
                                        on_log(test_id, "INFO", "aging", "SSH 断开，尝试重新连接...")
                                    if reconnect_ssh():
                                        if check_truncated("/data/aging.log", aging_pos):
                                            aging_pos = 0

                                idle_count += 1
                                time.sleep(10)

                        _stop_metrics()
                        return False
                    return execute

                step = TestStep(
                    name=name,
                    label="监控老化日志",
                    execute=make_monitor_aging(name),
                    timeout=86400 * 3,  # 最长 3 天
                    required=True,
                )
            elif name == "remove_aging_files":
                # 归档成功（或归档关闭）后才允许清理设备端目录；否则保留现场
                def make_remove_aging(context):
                    try:
                        from .aging_archive import load_config as _hist_cfg
                        hcfg = _hist_cfg()
                    except Exception:
                        hcfg = {"enabled": False}
                    state = context.get("_archive_state")
                    if hcfg.get("enabled", True) and state not in (
                            "complete", "disabled"):
                        msg = (f"归档未完成（state={state or 'none'}），"
                               f"跳过清理设备目录，保留现场")
                        logger.warning(msg)
                        cb = context.get("_on_log_callback")
                        if cb:
                            cb(context.get("test_id", ""), "WARN", "syslog", msg)
                        return True
                    ssh = context.get("ssh_client")
                    if not ssh:
                        return False
                    # 先杀残留模块进程，否则它们会继续往目录里写，rm -rf 后
                    # 目录又被重建（E-10 kill 主进程后实测）。
                    aging_kill_processes(ssh)
                    cmd = ("rm -rf /data/cv84x6_soc_aging /data/soc_aging "
                           "2>/dev/null; "
                           "if [ -e /data/cv84x6_soc_aging ]; then echo LEFTOVER; "
                           "else echo PASS; fi")
                    stdout, stderr, code = ssh.exec_cmd(
                        cmd, timeout=60, sudo=True, sudo_password="linaro")
                    ok = (code == 0 and "PASS" in (stdout or "")
                          and "LEFTOVER" not in (stdout or ""))
                    if not ok:
                        detail = "老化目录清理失败（仍存在），请检查残留进程"
                        context.setdefault("_step_details", {})[name] = detail
                    cb = context.get("_on_log_callback")
                    if cb:
                        cb(context.get("test_id", ""), "INFO", "syslog",
                           "清理老化目录: " + ("完成" if ok
                                            else f"失败 {stderr[:200]}"))
                    return ok
                step = TestStep(
                    name=name,
                    label=case["label"],
                    execute=make_remove_aging,
                    timeout=90,
                    required=True,
                )
            elif name == "hdmi_check":
                # 外设人工检查：HDMI 人工确认，执行到这里弹窗
                step = TestStep(
                    name=name,
                    label=case["label"],
                    execute=(lambda _ctx: True),
                    timeout=900,
                    required=False,
                    interaction={
                        "message": _MANUAL_HINTS.get(name, f"请检查设备：{case['label']} 是否正常")
                                   + "（确认=正常 / 取消=异常）",
                        "dialog_type": "confirm",
                        "timeout": 900,
                    },
                )
            elif name == "hdmi_camera_check":
                # 外设自动检查：优先自动识别；相机不可达/抓帧失败/等待超时
                # 不直接判失败，转人工确认屏幕画面，避免相机工装故障误判产品。
                def make_hdmi_camera(case_name):
                    def execute(context):
                        from .hdmi_camera_service import (
                            wait_for_screen, check_once,
                            load_config as _hdmi_cfg, probe_camera, camera_host)
                        test_id = context.get("test_id", "")
                        on_log = context.get("_on_log_callback")
                        import os as _os_hdmi
                        from ..config import Config as _Config_hdmi
                        _syslog_path = str(_Config_hdmi.LOG_DIR / f"syslog_{test_id}.log")

                        def _push_log(msg):
                            ts = __import__("datetime").datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                            if on_log:
                                on_log(test_id, "INFO", "syslog", msg)
                            try:
                                _os_hdmi.makedirs(_os_hdmi.path.dirname(_syslog_path), exist_ok=True)
                                with open(_syslog_path, "a") as _lf:
                                    _lf.write(f"[{ts}] {msg}\n")
                            except Exception:
                                pass

                        # 接口循环无人值守：SE13/SM13 都实际执行 HDMI 自动检测；
                        # 基础设施故障记 SKIP，屏幕无画面记 FAIL，永不弹人工确认。
                        _source = str(_params.get("source") or "")
                        _unattended = (_source == "interface_loop")

                        def _fail(reason: str, timeout: int = 900):
                            """自动识别不可用时返回哨兵。

                            人工工位转一次人工确认；SE13 接口循环无人值守时
                            基础设施故障记 SKIP，不弹窗、不判整机失败。
                            """
                            _push_log(f"HDMI自动识别失败: {reason}")
                            context.setdefault("_step_details", {})[case_name] = reason
                            if _unattended:
                                return {"_skip": True,
                                        "message": f"HDMI 自动识别跳过：{reason}"}
                            return {
                                "_manual_confirm": True,
                                "message": (
                                    f"HDMI 自动识别失败：{reason}。"
                                    f"请人工确认屏幕画面是否正常"
                                    f"（确认=正常 / 取消=异常）"
                                ),
                                "timeout": timeout,
                            }

                        try:
                            cfg = _hdmi_cfg()["screen"]
                        except Exception as e:
                            return _fail(f"读取相机配置失败({e})")
                        rtsp = (cfg.get("rtsp") or "").strip()
                        if not rtsp:
                            return _fail("未配置屏幕相机")
                        host = camera_host(rtsp)
                        _push_log(f"HDMI自动识别：屏幕相机 {rtsp}，先 ping 探活 {host}（最多 5 次）")
                        if not probe_camera(rtsp, attempts=5):
                            return _fail(f"屏幕相机 {host} ping 5 次不可达")
                        _push_log(f"HDMI自动识别：相机 {host} 可达，开始抓帧判屏")
                        try:
                            first = check_once()
                        except Exception as e:
                            return _fail(f"抓帧失败({e})")
                        if first.get("pass"):
                            _push_log(f"HDMI自动识别通过: max={first.get('max')} "
                                      f"ratio={float(first.get('bright_ratio', 0)) * 100:.2f}%")
                            return True
                        _push_log(f"HDMI自动识别：相机正常但屏幕暂未出现画面（max={first.get('max')} "
                                  f"ratio={float(first.get('bright_ratio', 0)) * 100:.2f}%），继续等待...")
                        try:
                            res = wait_for_screen(log=_push_log)
                        except Exception as e:
                            return _fail(f"抓帧异常({e})")
                        if res.get("pass"):
                            _push_log(f"HDMI自动识别通过: max={res.get('max')} "
                                      f"ratio={float(res.get('bright_ratio', 0)) * 100:.2f}%")
                            return True
                        if "error" in res:
                            return _fail(f"抓帧失败({res['error']})")
                        _tries = res.get("attempts", 0)
                        _why = ("连续检测次数已达上限" if res.get("reason") == "max_attempts"
                                else "累计等待已达上限")
                        _detail = (
                            f"{_why}（{_tries} 次未检测到画面），"
                            f"最后 max={res.get('max')} "
                            f"ratio={float(res.get('bright_ratio', 0)) * 100:.2f}%")
                        if _unattended:
                            # 相机正常但屏幕始终无画面属于产品/装配问题，
                            # 无人值守也必须判 FAIL，不能弹人工确认。
                            context.setdefault("_step_details", {})[case_name] = _detail
                            _push_log(f"HDMI自动识别失败: {_detail}")
                            return False
                        return _fail(_detail)
                    return execute

                step = TestStep(
                    name=name,
                    label=case["label"],
                    execute=make_hdmi_camera(name),
                    # 手动工位需要给操作员留足确认时间（min(900, step.timeout)
                    # 取 900）；自动识别自身仍受 hdmi_camera timeout_seconds 限制。
                    # interface_loop 在 execute 入口直接 SKIP，不受此影响。
                    timeout=900,
                    required=False,
                )
            elif name in ("led_check", "power_key_check", "reset_key_check", "rtc_cell_check"):
                # 人工检查：由执行器发起 interaction，前端为每一项单独弹窗确认
                step = TestStep(
                    name=name,
                    label=case["label"],
                    execute=(lambda _ctx: True),
                    timeout=900,
                    required=False,
                    interaction={
                        "message": _MANUAL_HINTS.get(name, f"请检查设备：{case['label']} 是否正常") + "（确认=正常 / 取消=异常）",
                        "dialog_type": "confirm",
                        "timeout": 900,
                    },
                )
            elif name == "upload_test_files":
                # SCP 上传测试文件到 DUT + md5sum 校验
                def make_upload_execute(case_name):
                    def execute(context):
                        import os as _os_up
                        import hashlib as _hashlib
                        from ..config import Config as _Config_up
                        ssh = context.get("ssh_client")
                        test_id = context.get("test_id", "")
                        on_log = context.get("_on_log_callback")
                        _syslog_path = str(_Config_up.LOG_DIR / f"syslog_{test_id}.log")

                        def _push_log(msg):
                            ts = __import__("datetime").datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                            if on_log:
                                on_log(test_id, "INFO", "syslog", msg)
                            try:
                                _os_up.makedirs(_os_up.path.dirname(_syslog_path), exist_ok=True)
                                with open(_syslog_path, "a") as _lf:
                                    _lf.write(f"[{ts}] {msg}\n")
                            except Exception:
                                pass

                        # 结构化进度（阶段 + 百分比）：详情页「当前步骤」显示
                        # 打包/上传/解压/校验各阶段，避免只看到“上传测试文件”不动。
                        _on_prog = context.get("_on_progress_callback")

                        def _set_progress(percent, phase, detail=""):
                            if not _on_prog:
                                return
                            try:
                                _on_prog(test_id, {"upload_test_files": {
                                    "percent": int(percent),
                                    "phase": phase,
                                    "detail": str(detail or "")[:200],
                                }})
                            except Exception:
                                pass

                        if not ssh:
                            _push_log("上传测试文件失败: 无 SSH 连接")
                            _set_progress(100, "error", "无 SSH 连接")
                            context.setdefault("_step_details", {})[case_name] = (
                                "无 SSH 连接，无法上传测试文件")
                            return False

                        local_dir = _Config_up.DATA_DIR / {
                            "se9_interface_test": "SE9_test_files",
                            "se9_aging_test": "SE9_test_files",
                            "se9_mac_check": "SE9_test_files",
                            "evb_interface_test": "EVB_test_files",
                            "evb_aging_test": "EVB_test_files",
                            "se13_interface_test": "SE13_test_files",
                            "se13_aging_test": "SE13_test_files",
                            "sm13_interface_test": "SM13_test_files",
                            "sm13_aging_test": "SM13_test_files",
                        }.get(context.get("test_type", ""), "SE9_test_files")
                        if not local_dir.exists():
                            _push_log(f"上传测试文件失败: 本地目录不存在 {local_dir}")
                            _set_progress(100, "error", f"本地目录不存在 {local_dir}")
                            context.setdefault("_step_details", {})[case_name] = (
                                f"本地目录不存在 {local_dir}")
                            return False

                        _push_log("开始上传测试文件到设备...")
                        _set_progress(5, "prepare", "创建设备目录")
                        try:
                            # 创建远程目录
                            # 根据 test_type 确定 DUT 上测试文件目录
                            _test_type = context.get("test_type", "")
                            _remote_dir = {
                                "se9_interface_test": "/data/SE9_test_files",
                                "se9_aging_test": "/data/SE9_test_files",
                                "se9_mac_check": "/data/SE9_test_files",
                                "evb_interface_test": "/data/EVB_test_files",
                                "evb_aging_test": "/data/EVB_test_files",
                                "se13_interface_test": "/data/SE13_test_files",
                                "se13_aging_test": "/data/SE13_test_files",
                                "sm13_interface_test": "/data/SM13_test_files",
                                "sm13_aging_test": "/data/SM13_test_files",
                            }.get(_test_type, "/data/SE9_test_files")
                            # 合并成一个 SSH 通道执行，减少设备端 channel 占用。
                            # 注意必须 bash -c 包住整条 && 链：否则 sudo 只作用于
                            # 第一个命令，后面的 chown/chmod 仍以 linaro 运行，
                            # 历史 root 文件不会被改属主，解压就会 Permission denied。
                            import shlex as _shlex_up
                            _prep = (
                                f"rm -rf {_remote_dir} && "
                                f"mkdir -p {_remote_dir} && "
                                f"chown -R linaro:linaro {_remote_dir} && "
                                f"chmod -R u+rwX {_remote_dir}")
                            ssh.exec_cmd(
                                "bash -c " + _shlex_up.quote(_prep),
                                timeout=20, sudo=True, sudo_password="linaro")

                            # 打包上传：先传一个 tar.gz，再在设备解压。
                            # 几十个 SFTP 小文件逐个传，遇到网络抖动/权限问题会
                            # 部分失败且难定位；单包传输失败可直接重试整个包。
                            import os as _os_up2
                            import tarfile as _tarfile
                            import tempfile as _tempfile
                            all_ok = False
                            tar_local = None
                            _safe_id = "".join(
                                ch for ch in str(test_id or "")
                                if ch.isalnum() or ch in "-_") or "upload"
                            remote_tar = f"/tmp/pt_test_files_{_safe_id}.tar.gz"
                            try:
                                fd, tar_local = _tempfile.mkstemp(
                                    prefix="pt_test_files_", suffix=".tar.gz")
                                _os_up2.close(fd)
                                packed = 0
                                with _tarfile.open(tar_local, "w:gz") as _tf:
                                    for root, _dirs, files in _os_up2.walk(str(local_dir)):
                                        for fname in files:
                                            if fname.endswith(".md5"):
                                                continue
                                            lpath = _os_up2.path.join(root, fname)
                                            arcname = _os_up2.path.relpath(
                                                lpath, str(local_dir))
                                            _tf.add(lpath, arcname=arcname)
                                            packed += 1
                                size_mb = _os_up2.path.getsize(tar_local) / 1024.0 / 1024.0
                                _push_log(f"  打包 {packed} 个文件（{size_mb:.2f} MB），"
                                          f"上传 {remote_tar}")
                                _set_progress(25, "pack", f"已打包 {packed} 个文件 {size_mb:.2f}MB")
                                import time as _time_up
                                _ip = str(context.get("device_ip") or "")
                                ok = False
                                for _attempt in range(1, 4):
                                    _set_progress(30, "transfer",
                                                  f"上传中（第 {_attempt}/3 次）{size_mb:.2f}MB")
                                    ok = ssh.upload_file(tar_local, remote_tar)
                                    if ok:
                                        break
                                    _push_log(f"  压缩包上传失败（第 {_attempt}/3 次）")
                                    if _attempt >= 3:
                                        break
                                    # 设备端可能重置了 SSH 通道：重连后再传
                                    try:
                                        ssh.close()
                                        if _ip and ssh.connect(
                                                _ip, user="linaro",
                                                password="linaro", timeout=10):
                                            _push_log("  已重连设备，2s 后重试上传")
                                        else:
                                            _push_log("  重连设备失败，2s 后重试")
                                    except Exception as _re:
                                        _push_log(f"  重连设备异常: {_re}")
                                    _time_up.sleep(2)
                                if ok:
                                    # 以 root 解压：目标目录里可能有历史 root 文件；
                                    # 解压后再 chown 回 linaro，保证后续脚本可执行。
                                    _set_progress(55, "extract", "设备端解压中")
                                    _extract = (
                                        f"tar -xzf {remote_tar} -C {_remote_dir} && "
                                        f"rm -f {remote_tar} && "
                                        f"chown -R linaro:linaro {_remote_dir} && "
                                        f"chmod -R u+rwX {_remote_dir} && "
                                        f"chmod +x {_remote_dir}/*.sh")
                                    _out, _err, _code = ssh.exec_cmd(
                                        "bash -c " + _shlex_up.quote(_extract),
                                        timeout=120, sudo=True,
                                        sudo_password="linaro")
                                    if _code == 0:
                                        _push_log("测试文件打包上传并解压完成")
                                        all_ok = True
                                    else:
                                        _push_log(f"  解压失败: {(_err or _out or '')[:200]}")
                                else:
                                    _push_log("  压缩包上传失败")
                            except Exception as _e:
                                _push_log(f"  打包上传异常: {_e}")
                            finally:
                                if tar_local:
                                    try:
                                        _os_up2.unlink(tar_local)
                                    except Exception:
                                        pass
                            if all_ok:
                                ssh.exec_cmd(f"chmod +x {_remote_dir}/*.sh", timeout=10,
                                            sudo=True, sudo_password="linaro")
                                _push_log("测试文件上传完成，开始 md5sum 校验...")
                                _set_progress(70, "verify", "本地 MD5 计算中")
                                # 本地实际文件 MD5（递归，不含 .md5 清单文件）
                                local_map = {}
                                for lroot, _ldirs, lfiles in _os_up2.walk(str(local_dir)):
                                    for lfname in lfiles:
                                        if lfname.endswith(".md5"):
                                            continue
                                        lpath = _os_up2.path.join(lroot, lfname)
                                        lrel = _os_up2.path.relpath(lpath, str(local_dir)).replace(
                                            _os_up2.sep, "/")
                                        _h = _hashlib.md5()
                                        try:
                                            with open(lpath, "rb") as _lf:
                                                for _chunk in iter(lambda: _lf.read(1024 * 1024), b""):
                                                    _h.update(_chunk)
                                            local_map[lrel] = _h.hexdigest()
                                        except Exception as e:
                                            _push_log(f"  本地 MD5 计算失败: {lrel} ({e})")
                                            all_ok = False

                                # 远端实际文件 MD5（递归，包含子目录）
                                # 注意：不能带 sudo——exec_cmd 的 sudo 包装是
                                # `echo pwd | sudo -S <cmd>`，`cd` 会在子进程里失效，
                                # find 跑到错误目录导致全部误报“远端缺失”。
                                stdout, _, _ = ssh.exec_cmd(
                                    f"cd {_remote_dir} && find . -type f -exec md5sum {{}} + 2>/dev/null",
                                    timeout=60
                                )
                                remote_map = {}
                                for line in stdout.split("\n"):
                                    line = line.strip()
                                    if not line:
                                        continue
                                    parts = line.split(None, 1)
                                    if len(parts) < 2:
                                        continue
                                    rrel = parts[1].strip()
                                    if rrel.startswith("./"):
                                        rrel = rrel[2:]
                                    if not rrel or rrel.endswith(".md5"):
                                        continue
                                    remote_map[rrel] = parts[0]

                                missing = sorted(set(local_map) - set(remote_map))
                                extra = sorted(set(remote_map) - set(local_map))
                                # 设备端测试脚本自己生成的文件，不属于上传文件集合；
                                # SE13 的音频回环测试会把录音写到 audio_test/ref/。
                                _KNOWN_REMOTE_EXTRA = {"DTS_TYPE.txt",
                                                       "audio_test/ref/test_v218.wav"}
                                for fname in [f for f in extra if f in _KNOWN_REMOTE_EXTRA]:
                                    _push_log(f"  忽略远端生成文件: {fname}")
                                extra = [f for f in extra if f not in _KNOWN_REMOTE_EXTRA]
                                mismatch = sorted(
                                    f for f in set(local_map) & set(remote_map)
                                    if local_map[f] != remote_map[f]
                                )
                                for fname in missing:
                                    _push_log(f"  远端缺失: {fname}")
                                    all_ok = False
                                for fname in extra:
                                    # 多余文件不影响测试（多数是上一轮脚本生成的），
                                    # 只告警；缺失/MD5 不匹配仍然失败。
                                    _push_log(f"  远端多余（忽略）: {fname}")
                                for fname in mismatch:
                                    _push_log(f"  MD5 不匹配: {fname} (期望={local_map[fname][:8]}..., "
                                              f"实际={remote_map[fname][:8]}...)")
                                    all_ok = False
                                if not (missing or extra or mismatch):
                                    _push_log(f"MD5 校验通过（{len(local_map)} 个文件）")

                            if all_ok:
                                _push_log("测试文件上传完成且校验通过")
                                _set_progress(100, "done", "上传并校验完成")
                            else:
                                _push_log("测试文件上传或校验存在问题")
                                _set_progress(100, "error", "上传或校验失败")
                                context.setdefault("_step_details", {})[case_name] = (
                                    "测试文件上传或 MD5 校验失败（详见 syslog）")
                            return all_ok
                        except Exception as e:
                            _push_log(f"上传测试文件异常: {e}")
                            _set_progress(100, "error", f"上传异常: {e}")
                            context.setdefault("_step_details", {})[case_name] = (
                                f"上传测试文件异常: {e}")
                            return False
                    return execute

                step = TestStep(
                    name=name,
                    label=case["label"],
                    execute=make_upload_execute(name),
                    timeout=300,
                    required=True,
                )
            elif name == "remove_test_files":
                # 清理 DUT 上的测试文件
                def make_remove_execute(case_name):
                    def execute(context):
                        import os as _os_rm
                        from ..config import Config as _Config_rm
                        ssh = context.get("ssh_client")
                        test_id = context.get("test_id", "")
                        on_log = context.get("_on_log_callback")
                        _syslog_path = str(_Config_rm.LOG_DIR / f"syslog_{test_id}.log")

                        def _push_log(msg):
                            ts = __import__("datetime").datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                            if on_log:
                                on_log(test_id, "INFO", "syslog", msg)
                            try:
                                _os_rm.makedirs(_os_rm.path.dirname(_syslog_path), exist_ok=True)
                                with open(_syslog_path, "a") as _lf:
                                    _lf.write(f"[{ts}] {msg}\n")
                            except Exception:
                                pass

                        if not ssh:
                            _push_log("清理测试文件失败: 无 SSH 连接")
                            return False

                        _push_log("清理设备上的测试文件...")
                        try:
                            _test_type_rm = context.get("test_type", "")
                            _remote_dir_rm = {
                                "se9_interface_test": "/data/SE9_test_files",
                                "se9_aging_test": "/data/SE9_test_files",
                                "se9_mac_check": "/data/SE9_test_files",
                                "evb_interface_test": "/data/EVB_test_files",
                                "evb_aging_test": "/data/EVB_test_files",
                                "se13_interface_test": "/data/SE13_test_files",
                                "se13_aging_test": "/data/SE13_test_files",
                                "sm13_interface_test": "/data/SM13_test_files",
                                "sm13_aging_test": "/data/SM13_test_files",
                            }.get(_test_type_rm, "/data/SE9_test_files")
                            ssh.exec_cmd(f"rm -rf {_remote_dir_rm}", timeout=10,
                                        sudo=True, sudo_password="linaro")
                            _push_log("测试文件清理完成")
                            return True
                        except Exception as e:
                            _push_log(f"清理测试文件异常: {e}")
                            return False
                    return execute

                step = TestStep(
                    name=name,
                    label=case["label"],
                    execute=make_remove_execute(name),
                    timeout=30,
                    required=False,
                )
            elif name == "firmware_version_check" and "se13" in str(test_type).lower():
                # 按固件包内的 fw_version.json 精确比对 bm_version。
                # U-Boot/Kernel 精确到 commit，BL2/BL31 不判断。
                def make_firmware_check(case_name):
                    def execute(context):
                        import os as _os_fw
                        from ..config import Config as _Config_fw
                        from . import firmware_version as _fwv

                        test_id = context.get("test_id", "")
                        on_log = context.get("_on_log_callback")
                        _syslog_path = str(_Config_fw.LOG_DIR / f"syslog_{test_id}.log")

                        def _push_log(msg):
                            ts = __import__("datetime").datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                            if on_log:
                                on_log(test_id, "INFO", "syslog", msg)
                            try:
                                _os_fw.makedirs(_os_fw.path.dirname(_syslog_path), exist_ok=True)
                                with open(_syslog_path, "a") as _lf:
                                    _lf.write(f"[{ts}] {msg}\n")
                            except Exception:
                                pass

                        ssh = context.get("ssh_client")
                        if not ssh:
                            _push_log("固件版本检查失败: 无 SSH 连接")
                            return False
                        _push_log("固件版本检查: 执行 bm_version")
                        try:
                            out, err, _code = ssh.exec_cmd("bm_version", timeout=30)
                            if not (out or "").strip():
                                # 兼容需要提权的旧固件
                                out, err, _code = ssh.exec_cmd(
                                    "bm_version", timeout=30, sudo=True,
                                    sudo_password="linaro")
                        except Exception as e:
                            _push_log(f"固件版本检查失败: 执行 bm_version 异常: {e}")
                            return False

                        text = (out or "") + "\n" + (err or "")
                        _tt = (str(context.get("test_type") or "") + " " +
                               str(context.get("product_model") or "")).lower()
                        line = "SE13" if "se13" in _tt else ("SM13" if "sm13" in _tt else "")
                        try:
                            manifest = _fwv.find_manifest(line, context.get("params") or {})
                            ok, detail = _fwv.check_text(text, manifest)
                        except Exception as e:
                            ok, detail = False, f"固件版本检查失败: {e}"
                        for _line in str(detail).splitlines():
                            if _line.strip():
                                _push_log(_line)
                        if not ok:
                            context.setdefault("_step_details", {})[case_name] = \
                                str(detail).replace("\n", "; ")[:800]
                        return ok
                    return execute

                step = TestStep(
                    name=name,
                    label=case["label"],
                    execute=make_firmware_check(name),
                    timeout=30,
                    required=False,
                )
            elif name == "ddr_size_check":
                def make_ddr_check_execute(case_name):
                    def execute(context):
                        import re as _re_ddr
                        ssh = context.get("ssh_client")
                        test_id = context.get("test_id", "")
                        on_log = context.get("_on_log_callback")
                        import os as _os_ddr
                        from ..config import Config as _Config_ddr
                        _syslog_path = str(_Config_ddr.LOG_DIR / f"syslog_{test_id}.log")
                        def _push_log(msg):
                            ts = __import__("datetime").datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                            if on_log:
                                on_log(test_id, "INFO", "syslog", msg)
                            try:
                                _os_ddr.makedirs(_os_ddr.path.dirname(_syslog_path), exist_ok=True)
                                with open(_syslog_path, "a") as _lf:
                                    line = f"[{ts}] {msg}"
                                    _lf.write(line + "\n")
                            except Exception:
                                pass
                        if not ssh:
                            _push_log("DDR检查失败: 无 SSH 连接")
                            return False
                        _push_log("DDR检查: 读取 show_ddr...")
                        try:
                            stdout, stderr, code = ssh.exec_cmd(
                                "show_ddr 2>/dev/null", timeout=10,
                                sudo=True, sudo_password="linaro"
                            )
                        except Exception as e:
                            _push_log(f"DDR检查失败: show_ddr 执行异常: {e}")
                            return False
                        output = stdout + "\n" + stderr
                        m = _re_ddr.search(r"SIZE\s*:\s*(\d+)\s*(MB|GB)", output, _re_ddr.IGNORECASE)
                        actual_gb = 0
                        from_meminfo = False
                        if m:
                            actual_gb = int(m.group(1))
                            if m.group(2).upper() == "MB":
                                actual_gb = -(-int(m.group(1)) // 1024)
                        # 部分板卡（如 SM13/SE13）show_ddr 返回 SIZE:0GB。
                        # 首选设备树 memory 节点：DDR 总量（含 TPU/CMA 保留内存），
                        # 且不受 dmesg 环形缓冲轮转影响（长稳后段 boot 日志会被冲掉，
                        # 2026-12-27 SE13 cycle55 即因 dmesg 无 "Memory:" 误判 FAIL）。
                        if actual_gb <= 0:
                            try:
                                dt_out, _, _ = ssh.exec_cmd(
                                    "for f in /proc/device-tree/memory*/reg; "
                                    "do od -An -tx8 --endian=big -v \"$f\" 2>/dev/null; done",
                                    timeout=10, sudo=True, sudo_password="linaro"
                                )
                                toks = _re_ddr.findall(
                                    r"\b[0-9a-fA-F]{8,16}\b", dt_out or "")
                                # 每个 memory 节点按 (base, size) 交替输出
                                total_b = sum(int(t, 16) for t in toks[1::2])
                                if total_b > 0:
                                    actual_gb = int(round(total_b / (1024 ** 3)))
                                    _push_log(
                                        f"DDR检查: 设备树 DRAM 总量 = {total_b} B"
                                        f"（含保留内存）")
                            except Exception as e:
                                _push_log(f"DDR检查: 读取设备树 DRAM 总量异常: {e}")
                        if actual_gb <= 0:
                            _push_log(f"DDR检查: show_ddr 未给出有效容量（{output.strip()[:120]}），回退读内核 DRAM 总量")
                            try:
                                dm_out, _, _ = ssh.exec_cmd(
                                    "dmesg 2>/dev/null | grep -m1 'Memory:'",
                                    timeout=10, sudo=True, sudo_password="linaro"
                                )
                                dm = _re_ddr.search(
                                    r"Memory:\s*\d+K/(\d+)K", dm_out or "")
                                if dm:
                                    total_kb = int(dm.group(1))
                                    actual_gb = int(round(total_kb / (1024 * 1024)))
                                    _push_log(
                                        f"DDR检查: dmesg DRAM 总量 = {total_kb} kB"
                                        f"（含保留内存）")
                            except Exception as e:
                                _push_log(f"DDR检查: 读取 dmesg DRAM 总量异常: {e}")
                        if actual_gb <= 0:
                            _push_log("DDR检查: 内核 DRAM 总量不可用，回退读 /proc/meminfo")
                            try:
                                mi_out, _, _ = ssh.exec_cmd(
                                    "grep MemTotal /proc/meminfo", timeout=10,
                                    sudo=True, sudo_password="linaro"
                                )
                                mi = _re_ddr.search(r"MemTotal:\s*(\d+)\s*kB", mi_out)
                                if mi:
                                    # MemTotal 是可用内存（DDR 有一部分被 CMA/保留占用），向上取整还原标称容量
                                    mi_kb = int(mi.group(1))
                                    actual_gb = -(-mi_kb // (1024 * 1024))
                                    from_meminfo = True
                                    _push_log(f"DDR检查: /proc/meminfo MemTotal = {mi_kb} kB")
                            except Exception as e:
                                _push_log(f"DDR检查失败: 读取 /proc/meminfo 异常: {e}")
                                return False
                        if actual_gb <= 0:
                            _push_log("DDR检查失败: 无法获取 DDR 容量（show_ddr 与 /proc/meminfo 均无有效值）")
                            return False
                        _push_log(f"DDR检查: 实际 DDR = {actual_gb}GB")
                        try:
                            stdout2, _, _ = ssh.exec_cmd(
                                "cat /factory/OEMconfig.ini 2>/dev/null", timeout=10,
                                sudo=True, sudo_password="linaro"
                            )
                        except Exception as e:
                            _push_log(f"DDR检查失败: 读取 OEMconfig.ini 异常: {e}")
                            return False
                        m2 = _re_ddr.search(r"DTS_TYPE\s*=\s*(\S+)", stdout2)
                        if not m2:
                            _push_log("DDR检查失败: OEMconfig.ini 中未找到 DTS_TYPE")
                            return False
                        dts_type = m2.group(1).strip()
                        _push_log(f"DDR检查: DTS_TYPE = {dts_type}")
                        m3 = _re_ddr.search(r"_(\d+)G", dts_type, _re_ddr.IGNORECASE)
                        if not m3:
                            _push_log(f"DDR检查失败: DTS_TYPE 中未解析到容量 (_XG), dts_type={dts_type}")
                            return False
                        expected_gb = int(m3.group(1))
                        _push_log(f"DDR检查: 期望 DDR = {expected_gb}GB")
                        # dmesg 总量含保留内存，但内核可用段比标称少 1~2GB；
                        # meminfo 只含可用内存，向下偏差可能很大（32G 板只剩 2.5G），
                        # 所以两种来源都允许 2GB 向下偏差，向上只允许 1GB（取整误差）。
                        if expected_gb - 2 <= actual_gb <= expected_gb + 1:
                            _push_log(f"DDR检查通过: 实际 {actual_gb}GB ≈ 期望 {expected_gb}GB")
                            return True
                        else:
                            if from_meminfo:
                                # MemTotal 只含内核可用内存（32G 板可能仅 2.6G），
                                # 与标称容量不可比；数据源不足时按 SKIP 处理，不得误判 FAIL。
                                detail = (
                                    f"DDR检查无法判定: 设备树/dmesg 均无总量，"
                                    f"MemTotal={actual_gb}GB 不可与期望 {expected_gb}GB 比较")
                                _push_log(detail)
                                return {"_skip": detail}
                            _push_log(f"DDR检查失败: 实际 {actual_gb}GB 不在期望 {expected_gb}GB"
                                      f"（允许 -2GB/+1GB）范围内 (DTS_TYPE={dts_type})")
                            return False
                    return execute
                step = TestStep(
                    name=name,
                    label=case["label"],
                    execute=make_ddr_check_execute(name),
                    timeout=30,
                    required=True,
                )
            else:
                def make_execute(case_name, sr, _case=case):
                    def execute(context):
                        test_id = context.get("test_id", "")
                        on_log = context.get("_on_log_callback")
                        label = _case.get("label", case_name)

                        import os as _os3
                        from ..config import Config as _Config3
                        _syslog_path = str(_Config3.LOG_DIR / f"syslog_{test_id}.log")

                        def _push_log(msg):
                            """推送日志到系统日志（老化日志只显示老化程序输出）"""
                            ts = __import__("datetime").datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                            line = f"[{ts}] {msg}"
                            if on_log:
                                on_log(test_id, "INFO", "syslog", msg)
                            try:
                                _os3.makedirs(_os3.path.dirname(_syslog_path), exist_ok=True)
                                with open(_syslog_path, "a") as _lf:
                                    _lf.write(line + "\n")
                            except Exception:
                                pass

                        _push_log(f"开始执行: {label}")
                        serial = context.get("serial_client")
                        ssh = context.get("ssh_client")
                        if serial:
                            result = sr.run_serial(serial, case_name)
                        elif ssh:
                            result = sr.run_ssh(ssh, case_name)
                        else:
                            _push_log(f"失败: {label} — 无可用连接")
                            return False
                        ok = result["result"] == "pass"
                        if ok:
                            # 脚本通过也可能有 SKIP 子项（如 phoenix 的板端 RS485），
                            # 必须作为备注带进步骤消息，不能静默 PASS。
                            _out = result.get("output") or ""
                            _skips = [ln.strip() for ln in _out.split("\n")
                                      if "[SKIP]" in ln]
                            if _skips:
                                _note = "；".join(_skips)
                                # 步骤详情限长，避免把整个脚本输出塞进结果页/IDH
                                if len(_note) > 500:
                                    _note = _note[:500] + "…"
                                context.setdefault(
                                    "_step_details", {})[case_name] = _note
                                _push_log(f"注意: {label} — {_note}")
                            _push_log(f"完成: {label} — 通过 (耗时 {result.get('duration', 0):.1f}s)")
                        else:
                            output = result.get("output", "")
                            # 提取关键错误信息：优先 QA_FAIL 行，其次最后几行非空输出
                            lines = [l.strip() for l in output.split("\n") if l.strip()]
                            fail_lines = [l for l in lines if "QA_FAIL" in l or "fail" in l.lower() or "error" in l.lower() or "not found" in l.lower() or "No such" in l.lower()]
                            if fail_lines:
                                detail = "; ".join(fail_lines[-3:])
                            elif lines:
                                detail = "; ".join(lines[-3:])
                            else:
                                detail = "(无输出，可能是硬件未连接或脚本立即退出)"
                            try:
                                # 必须用当前步骤的 case_name；闭包里的外层 name
                                # 在循环结束后会变成最后一个用例，导致失败详情挂错 key。
                                context.setdefault("_step_details", {})[case_name] = detail
                            except Exception:
                                pass
                            _push_log(f"失败: {label} — {detail}")
                        return ok
                    return execute

                # 脚本步骤必须用 script_cmd_cfg.ini 的 case_timeout，
                # 不能统一写死 30s（SD 卡 120s、USB/HDMI 180s 会被提前杀掉）
                _section = CASE_TO_SECTION.get(name, name)
                try:
                    _cfg_timeout = int(
                        (script_runner.get_test_cases().get(_section) or {})
                        .get("timeout") or 30)
                except Exception:
                    _cfg_timeout = 30
                step = TestStep(
                    name=name,
                    label=case["label"],
                    execute=make_execute(name, script_runner),
                    timeout=_cfg_timeout,
                    required=False,
                )
            if step is not None:
                steps.append(step)

        return steps

    def validate_oem_file(self, file_path: str) -> dict:
        """校验 OEM 配置文件"""
        try:
            parser = configparser.ConfigParser()
            parser.read(file_path, encoding="utf-8")
            product_model = ""
            if "common" in parser:
                product_model = parser.get("common", "product_model", fallback="")
            return {"valid": bool(product_model), "product_model": product_model, "message": "OK"}
        except Exception as e:
            return {"valid": False, "product_model": "", "message": str(e)}

    def create_product_model(self, data: dict) -> dict:
        """创建新的产品型号

        写入 ui_config.ini、test_case_config.ini、script_cmd_cfg.ini。
        所有校验通过后才执行写入操作。

        Args:
            data: {
                "product_name": "SE10",
                "display_label": "SE10接口测试",
                "test_types": [
                    {
                        "type_key": "se10_interface_test",
                        "label": "SE10 接口测试",
                        "category": "test",
                        "test_cases": [
                            {
                                "name": "chip_type_check",
                                "enabled": true,
                                "script_cmd": {
                                    "exec_cmd": "./test_chip.sh",
                                    "pass_flag": "QA_PASS_CHIP",
                                    "fail_flag": "QA_FAIL_CHIP",
                                    "case_timeout": 120
                                }
                            }
                        ]
                    }
                ]
            }

        Returns:
            {"success": True, "product_name": "SE10", "message": "..."}

        Raises:
            ValueError: 校验失败
        """
        errors = self._validate_product_model(data)
        if errors:
            raise ValueError("; ".join(errors))

        product_name = data["product_name"]
        display_label = data["display_label"]
        test_types = data["test_types"]

        # 1. 写入 ui_config.ini
        #    - [PRODUCT_NAME] section: display_label = 1
        #    - [test_case] / [other_case]: type_key = 1
        self._append_ini_section(
            Config.CFG_DIR / "ui_config.ini",
            product_name,
            {display_label: "1"},
            comment=f"# {product_name} 产品"
        )
        for tt in test_types:
            target_section = "test_case" if tt["category"] == "test" else "other_case"
            self._append_ini_section(
                Config.CFG_DIR / "ui_config.ini",
                target_section,
                {tt["type_key"]: "1"},
            )

        # 2. 写入 test_case_config.ini
        #    section 名格式: {PRODUCT}_{test_suffix}
        #    如 se10_interface_test → SE10_interface_test
        for tt in test_types:
            section_name = TEST_TYPE_TO_SECTION.get(tt["type_key"])
            if not section_name:
                # 约定：type_key = {product}_{suffix}，section = {PRODUCT}_{suffix}
                parts = tt["type_key"].split("_", 1)
                if len(parts) == 2:
                    section_name = f"{parts[0].upper()}_{parts[1]}"
                else:
                    section_name = tt["type_key"].upper()
            enabled_cases = {c["name"]: "1" for c in tt["test_cases"] if c.get("enabled", True)}
            disabled_cases = {c["name"]: "0" for c in tt["test_cases"] if not c.get("enabled", True)}
            items = {**enabled_cases, **disabled_cases}
            self._append_ini_section(
                Config.CFG_DIR / "test_case_config.ini",
                section_name,
                items,
            )

        # 3. 创建 <PRODUCT>_cfg/script_cmd_cfg.ini
        subdir = Config.CFG_DIR / f"{product_name}_cfg"
        os.makedirs(subdir, exist_ok=True)
        script_cfg_path = subdir / "script_cmd_cfg.ini"

        for tt in test_types:
            for tc in tt["test_cases"]:
                if not tc.get("enabled", True):
                    continue
                cmd = tc.get("script_cmd", {})
                if cmd:
                    self._append_ini_section(
                        script_cfg_path,
                        tc["name"].upper(),
                        {
                            "exec_cmd": cmd.get("exec_cmd", ""),
                            "pass_flag": cmd.get("pass_flag", "PASS"),
                            "fail_flag": cmd.get("fail_flag", "FAIL"),
                            "case_timeout": str(cmd.get("case_timeout", 120)),
                        },
                    )

        # 4. 创建 <PRODUCT>_cfg/fw_version_cfg.ini（空模板）
        fw_cfg_path = subdir / "fw_version_cfg.ini"
        if not fw_cfg_path.exists():
            fw_cfg_path.write_text(
                f"# {product_name} 固件版本配置\n"
                f"# [{product_name}_v1_0]\n"
                f"# KernelVersion = ''\n"
                f"# MCUVersion = ''\n",
                encoding="utf-8",
            )

        logger.info("Product model created: %s", product_name)
        return {"success": True, "product_name": product_name, "message": f"产品型号 {product_name} 创建成功"}

    def _validate_product_model(self, data: dict) -> list:
        """校验产品型号数据，返回错误列表"""
        errors = []

        product_name = data.get("product_name", "").strip()
        if not product_name:
            errors.append("产品名称不能为空")
        elif not re.match(r'^[A-Za-z0-9_]+$', product_name):
            errors.append("产品名称只能包含字母、数字和下划线")

        if not data.get("display_label", "").strip():
            errors.append("显示标签不能为空")

        test_types = data.get("test_types", [])
        if not test_types:
            errors.append("至少需要一个测试类型")
        else:
            for i, tt in enumerate(test_types):
                prefix = f"测试类型[{i+1}]"
                if not tt.get("type_key", "").strip():
                    errors.append(f"{prefix}: type_key 不能为空")
                if not tt.get("label", "").strip():
                    errors.append(f"{prefix}: label 不能为空")

                test_cases = tt.get("test_cases", [])
                enabled_cases = [c for c in test_cases if c.get("enabled", True)]
                if not enabled_cases:
                    errors.append(f"{prefix}: 至少需要一个启用的测试用例")
                else:
                    for j, tc in enumerate(enabled_cases):
                        tc_prefix = f"{prefix} 用例[{j+1}]"
                        if not tc.get("name", "").strip():
                            errors.append(f"{tc_prefix}: 用例名称不能为空")
                        cmd = tc.get("script_cmd", {})
                        if not cmd:
                            errors.append(f"{tc_prefix}: 脚本命令不能为空")
                        else:
                            if not cmd.get("exec_cmd", "").strip():
                                errors.append(f"{tc_prefix}: exec_cmd 不能为空")
                            if not cmd.get("pass_flag", "").strip():
                                errors.append(f"{tc_prefix}: pass_flag 不能为空")
                            if not cmd.get("fail_flag", "").strip():
                                errors.append(f"{tc_prefix}: fail_flag 不能为空")

        return errors

    def _append_ini_section(self, filepath, section: str, items: dict, comment: str = None):
        """向 ini 文件追加 section

        如果 section 已存在，追加 items 到该 section 末尾（不覆盖已有 key）。
        如果 section 不存在，在文件末尾新建。

        Args:
            filepath: ini 文件路径
            section: section 名称
            items: {key: value} 字典
            comment: 可选注释（仅新建 section 时添加）
        """
        parser = configparser.ConfigParser()
        parser.optionxform = str
        if filepath.exists():
            parser.read(str(filepath), encoding="utf-8")

        if section not in parser:
            parser.add_section(section)

        for key, value in items.items():
            if value is not None:
                parser.set(section, key, str(value))

        with open(filepath, "w", encoding="utf-8") as f:
            parser.write(f)

    def get_product_templates(self) -> dict:
        """获取创建产品型号时可用的模板数据

        返回所有已知测试用例名称、脚本命令模板和测试类型后缀。
        """
        # 收集所有已有测试用例名称
        test_cfg = self._read_ini("test_case_config.ini")
        all_case_names = set()
        for section in test_cfg.sections():
            for name in test_cfg[section]:
                all_case_names.add(name)

        # 收集脚本命令模板（从所有现有产品的 script_cmd_cfg.ini）
        script_templates = {}
        cfg_dir = Config.CFG_DIR
        for subdir_name in os.listdir(str(cfg_dir)):
            subdir = cfg_dir / subdir_name
            if subdir.is_dir() and subdir_name.endswith("_cfg"):
                script_path = subdir / "script_cmd_cfg.ini"
                if script_path.exists():
                    parser = configparser.ConfigParser()
                    parser.optionxform = str
                    parser.read(str(script_path), encoding="utf-8")
                    for section in parser.sections():
                        if section.lower() not in script_templates:
                            script_templates[section.lower()] = {
                                "exec_cmd": parser.get(section, "exec_cmd", fallback=""),
                                "pass_flag": parser.get(section, "pass_flag", fallback="PASS"),
                                "fail_flag": parser.get(section, "fail_flag", fallback="FAIL"),
                                "case_timeout": parser.getint(section, "case_timeout", fallback=120),
                            }

        return {
            "test_case_names": sorted(all_case_names),
            "test_type_suffixes": [
                {"key": "interface_test", "label": "接口测试"},
                {"key": "aging_test", "label": "老化测试"},
                {"key": "mac_check", "label": "MAC地址校验"},
            ],
            "script_cmd_templates": script_templates,
        }

    def _get_product_type(self, test_type_key: str) -> str:
        """从测试类型 key 提取产品类型（SE9, EVB, SE10, ...）

        se9_interface_test → SE9
        evb_aging_test → EVB
        se10_interface_test → SE10
        """
        # 已知映射优先
        if test_type_key in TEST_TYPE_TO_CFG_SUBDIR:
            return TEST_TYPE_TO_CFG_SUBDIR[test_type_key].replace("_cfg", "")
        # 通用规则：取第一个下划线前的部分，转大写
        parts = test_type_key.split("_", 1)
        return parts[0].upper()

    def _read_ini(self, filename: str) -> configparser.ConfigParser:
        parser = configparser.ConfigParser()
        parser.optionxform = str  # 保留 key 原始大小写
        cfg_path = Config.CFG_DIR / filename
        if cfg_path.exists():
            # E-12：坏 ini（缺 section 头、重复 section、坏插值、缺 =）不能让接口 500，
            # 返回空配置并记录明确错误，其他用例不受影响。
            try:
                parser.read(str(cfg_path), encoding="utf-8")
            except configparser.Error as e:
                logger.error("配置文件解析失败（按空配置处理）%s: %s", cfg_path, e)
                parser = configparser.ConfigParser()
                parser.optionxform = str
        else:
            logger.warning("Config file not found: %s", cfg_path)
        return parser

    def check_config_files(self) -> List[Dict[str, str]]:
        """E-12：扫描 cfg 下的 ini 与 profile 配置，返回无法解析的文件清单。"""
        problems: List[Dict[str, str]] = []
        candidates = sorted(Config.CFG_DIR.glob("*.ini"))
        profiles = Config.CFG_DIR / "profiles"
        if profiles.is_dir():
            candidates += sorted(profiles.glob("*/OEMconfig.ini"))
            candidates += sorted(profiles.glob("*/*.ini"))
        for path in candidates:
            parser = configparser.ConfigParser()
            parser.optionxform = str
            try:
                parser.read(str(path), encoding="utf-8")
                # 触发一次插值，捕获坏 % 写法
                for section in parser.sections():
                    for key in parser[section]:
                        parser[section][key]
            except configparser.Error as e:
                problems.append({"file": str(path), "error": f"{type(e).__name__}: {e}"})
        return problems

    def _get_type_label(self, type_key: str) -> str:
        """获取测试类型的中文标签

        优先使用硬编码标签，再通过产品 section 查找，
        最后回退到 type_key 格式化。
        """
        # 优先：硬编码标签
        labels = {
            "se9_interface_test": "SE9-整机接口测试",
            "se9_aging_test": "SE9-整机老化测试",
            "evb_interface_test": "EVB接口测试",
            "evb_aging_test": "EVB老化测试",
            "se9_mac_check": "SE9-MAC地址校验",
            "se13_interface_test": "SE13-整机接口测试",
            "se13_aging_test": "SE13-整机老化测试",
            "sm13_interface_test": "SM13-整机接口测试",
            "sm13_aging_test": "SM13-整机老化测试",
        }
        if type_key in labels:
            return labels[type_key]

        # 从产品 section 查找：提取产品名，读 [PRODUCT] section 第一个 key 作为标签
        product = self._get_product_type(type_key)
        ui_cfg = self._read_ini("ui_config.ini")
        if product in ui_cfg:
            for key, value in ui_cfg[product].items():
                if value.strip() == "1":
                    return f"{product}-{key.upper()}"

        # 最终回退
        return type_key.replace("_", " ").title()

    def _get_type_description(self, type_key: str) -> str:
        descriptions = {
            "se9_interface_test": "SE9 整机接口功能测试，包含芯片、DDR、固件、LED、HDMI、USB、网络等",
            "se9_aging_test": "SE9 整机老化测试，长时间运行稳定性验证",
            "evb_interface_test": "EVB 开发板接口功能测试",
            "evb_aging_test": "EVB 开发板老化测试",
            "se9_mac_check": "SE9 MAC 地址校验",
            "se13_interface_test": "SE13 整机接口功能测试",
            "se13_aging_test": "SE13 整机老化测试，长时间运行稳定性验证",
            "sm13_interface_test": "SM13 整机接口功能测试（烧录、基础检查、以太网、USB）",
            "sm13_aging_test": "SM13 整机老化测试，复用 cv84x6 老化包",
        }
        return descriptions.get(type_key, "")

    def _get_case_label(self, case_name: str) -> str:
        # 已知标签映射（与前端 caseLabelMap 对齐）
        _label_map = {
            "drive_check": "SSD/硬盘检测",
            "4g_check": "4G模块检测",
            "wifi_check": "WiFi检测",
            "eth_check": "以太网检测",
            "usb_check": "USB检测",
            "emmc_check": "eMMC检测",
            "can_check": "CAN检测",
            "ssd_check": "SSD检测",
            "io_check": "IO检测",
            "rs232_check": "RS232检测",
            "rs485_check": "RS485检测",
            "rs485_dual_board_check": "RS485双板通信检查",
            "phoenix_check": "凤凰端子检查",
            "chip_type_check": "芯片型号检查",
            "firmware_version_check": "固件版本检查",
            "audio_check": "音频检查",
            "ddr_size_check": "DDR容量检查",
            "led_check": "LED检查",
            "hdmi_check": "HDMI检查",
            "hdmi_camera_check": "HDMI自动识别",
            "i2c_pmbus_check": "I2C回环（PMBus）",
            "i2c_rtc_check": "I2C回环（RTC）",
            "uart_loopback_check": "UART1自回环",
            "can_loopback_check": "CAN回环",
            "fan_tach_check": "风扇转速",
            "sdcard_check": "SD卡检测",
            "pcie_loopback_check": "PCIE回环",
            "usb1_uart0_loopback_check": "USB1+UART0回环",
            "usb0_rtc_uart_loopback_check": "USB0+RTC UART回环",
            "audio_digital_loopback_check": "音频数字回环",
            "power_key_check": "电源键检查",
            "reset_key_check": "复位键检查",
            "rtc_cell_check": "RTC电池检查",
            "burn_oem": "烧录OEM",
            "burn_sn": "烧录SN",
            "burn_mac": "烧录MAC",
            "upload_test_files": "上传测试文件",
            "remove_test_files": "清理测试文件",
            "remove_aging_files": "清理老化文件",
        }
        if case_name in _label_map:
            return _label_map[case_name]
        return case_name.replace("_", " ").title()

    # ============================================================
    #  Profile 管理（OEM 配置文件持久化）
    # ============================================================

    @property
    def profiles_dir(self):
        from ..config import Config
        return Config.CFG_DIR / "profiles"

    def _ensure_profiles_dir(self):
        """确保 profiles 目录和 index.json 存在"""
        import os as _os
        _os.makedirs(self.profiles_dir, exist_ok=True)
        index_path = self.profiles_dir / "index.json"
        if not index_path.exists():
            # 目录里已有 profile 时留给 _load_profiles_index 重建，避免把列表写成空
            has_profiles = any(d.is_dir() for d in self.profiles_dir.iterdir())
            if not has_profiles:
                with open(index_path, "w") as f:
                    __import__("json").dump([], f)

    def _load_profiles_index(self) -> list:
        """加载 profile 索引；文件损坏时从各 profile 目录重建，避免全部接口 500"""
        self._ensure_profiles_dir()
        import json as _json
        index_path = self.profiles_dir / "index.json"
        try:
            with open(index_path, "r", encoding="utf-8") as f:
                data = _json.load(f)
            return data if isinstance(data, list) else []
        except Exception as e:
            logger.error(f"读取 profiles/index.json 失败，尝试从目录重建: {e}")
            rebuilt = []
            try:
                for d in sorted(self.profiles_dir.iterdir()):
                    if not d.is_dir():
                        continue
                    has_profile_json = (d / "profile.json").exists()
                    has_oem = (d / "OEMconfig.ini").exists()
                    if not (has_profile_json or has_oem):
                        continue
                    info = self._read_profile_json(d.name)
                    product_model = info.get("product_model", "")
                    if not product_model and has_oem:
                        import re as _re
                        content = (d / "OEMconfig.ini").read_text(encoding="utf-8", errors="ignore")
                        m = _re.search(r"PRODUCT\s*=\s*(\S+)", content)
                        if m:
                            product_model = m.group(1)
                    rebuilt.append({
                        "name": d.name,
                        "product_model": product_model,
                        "created_at": info.get("created_at", ""),
                        "updated_at": info.get("updated_at", ""),
                        "test_options": info.get("test_options", {}),
                    })
            except Exception as re_err:
                logger.error(f"重建 profiles 索引失败: {re_err}")
            return rebuilt

    def _save_profiles_index(self, profiles: list):
        """保存 profile 索引（临时文件 + 原子替换）"""
        self._ensure_profiles_dir()
        import json as _json
        import os as _os
        index_path = self.profiles_dir / "index.json"
        tmp = index_path.with_name(index_path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            _json.dump(profiles, f, indent=2, ensure_ascii=False)
        _os.replace(tmp, index_path)

    def _profile_json_path(self, name: str):
        return self.profiles_dir / name / "profile.json"

    def _read_profile_json(self, name: str) -> dict:
        """安全读取 profile.json：文件缺失/损坏时返回空 dict，避免接口 500"""
        path = self._profile_json_path(name)
        if not path.exists():
            return {}
        try:
            import json as _json
            with open(path, "r", encoding="utf-8") as f:
                data = _json.load(f)
            return data if isinstance(data, dict) else {}
        except Exception as e:
            logger.warning(f"读取 profile.json 失败: {name}: {e}")
            return {}

    def _write_profile_json(self, name: str, data: dict):
        """原子写入 profile.json，防止中断留下半截文件"""
        import json as _json
        import os as _os
        path = self._profile_json_path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            _json.dump(data, f, indent=2, ensure_ascii=False)
        _os.replace(tmp, path)

    def list_profiles(self) -> list:
        """列出所有 profile"""
        return self._load_profiles_index()

    def create_profile(self, name: str, oem_content: str) -> dict:
        """创建新的 profile

        Args:
            name: profile 名称（如 SE9-16-BP1-18）
            oem_content: OEMconfig.ini 文件内容（文本）
        """
        import os as _os
        import re as _re
        from datetime import datetime

        if not name or not _re.match(r'^[A-Za-z0-9_\-]+$', name):
            raise ValueError(f"无效的 profile 名称: {name}，仅支持字母、数字、下划线、连字符")
        if not oem_content or not oem_content.strip():
            raise ValueError("OEM 配置文件内容不能为空")

        profiles = self._load_profiles_index()
        for p in profiles:
            if p["name"] == name:
                raise ValueError(f"Profile '{name}' 已存在")

        profile_dir = self.profiles_dir / name
        _os.makedirs(profile_dir, exist_ok=True)
        oem_path = profile_dir / "OEMconfig.ini"
        with open(oem_path, "w", encoding="utf-8") as f:
            f.write(oem_content)

        product_model = ""
        m = _re.search(r'PRODUCT\s*=\s*(\S+)', oem_content)
        if m:
            product_model = m.group(1)

        now = datetime.now().isoformat()
        entry = {
            "name": name,
            "product_model": product_model or (name.split("-")[0] if "-" in name else ""),
            "created_at": now,
            "updated_at": now,
            "oem_size": len(oem_content.encode("utf-8")),
        }
        profiles.append(entry)
        self._save_profiles_index(profiles)
        logger.info(f"创建 Profile: {name}, product_model={product_model}")
        return entry

    def get_profile(self, name: str) -> dict:
        """获取 profile 详情（含 OEM 文件内容 + test_options）"""
        import os as _os

        profiles = self._load_profiles_index()
        for p in profiles:
            if p["name"] == name:
                oem_path = self.profiles_dir / name / "OEMconfig.ini"
                oem_content = ""
                if oem_path.exists():
                    with open(oem_path, "r", encoding="utf-8") as f:
                        oem_content = f.read()
                result = {**p, "oem_content": oem_content}
                # profile.json 提供 test_type 等元数据；读取失败不影响接口
                pdata = self._read_profile_json(name)
                if pdata:
                    result["test_type"] = pdata.get("test_type", "")
                    result["product_model"] = pdata.get("product_model", p.get("product_model", ""))
                    result["module_type"] = pdata.get("module_type", "")
                    result["product_type"] = pdata.get("product_type", "")

                # test_options 可能被历史版本写进 index.json 或 profile.json 任一处，
                # 按 updated_at 取较新的那份，避免旧数据覆盖用户刚保存的配置
                idx_opts = p.get("test_options") or {}
                pj_opts = pdata.get("test_options") or {}
                idx_time = p.get("updated_at", "")
                pj_time = pdata.get("updated_at", "")
                if idx_opts and (not pj_opts or idx_time > pj_time):
                    result["test_options"] = idx_opts
                else:
                    result["test_options"] = pj_opts or idx_opts

                # 供静态自动模式自动切换 DTS
                import re as _re_dts
                _m = _re_dts.search(r"^\s*DTS_TYPE\s*=\s*(\S+)", oem_content or "", _re_dts.M | _re_dts.I)
                result["dts_type"] = _m.group(1) if _m else ""
                return result
        raise ValueError(f"Profile '{name}' 不存在")

    def update_profile_oem(self, name: str, oem_content: str) -> dict:
        """更新 profile 的 OEM 配置文件"""
        import os as _os
        import re as _re
        from datetime import datetime

        if not oem_content or not oem_content.strip():
            raise ValueError("OEM 配置文件内容不能为空")

        profiles = self._load_profiles_index()
        for p in profiles:
            if p["name"] == name:
                profile_dir = self.profiles_dir / name
                if not profile_dir.exists():
                    raise ValueError(f"Profile 目录不存在: {name}")
                oem_path = profile_dir / "OEMconfig.ini"
                with open(oem_path, "w", encoding="utf-8") as f:
                    f.write(oem_content)

                m = _re.search(r'PRODUCT\s*=\s*(\S+)', oem_content)
                if m:
                    p["product_model"] = m.group(1)
                p["updated_at"] = datetime.now().isoformat()
                p["oem_size"] = len(oem_content.encode("utf-8"))
                self._save_profiles_index(profiles)
                logger.info(f"更新 Profile OEM: {name}")
                return p
        raise ValueError(f"Profile '{name}' 不存在")

    def delete_profile(self, name: str):
        """删除 profile"""
        import shutil
        import os as _os

        profiles = self._load_profiles_index()
        new_profiles = [p for p in profiles if p["name"] != name]
        if len(new_profiles) == len(profiles):
            raise ValueError(f"Profile '{name}' 不存在")
        self._save_profiles_index(new_profiles)

        profile_dir = self.profiles_dir / name
        if profile_dir.exists():
            shutil.rmtree(profile_dir, ignore_errors=True)

        logger.info(f"删除 Profile: {name}")

    def update_profile_dts(self, name: str, dts_type: str) -> dict:
        """更新 Profile 的 DTS_TYPE（同步 OEMconfig.ini 与 profile.json）"""
        import re as _re
        from datetime import datetime

        dts_type = (dts_type or "").strip()
        if not dts_type:
            raise ValueError("DTS_TYPE 不能为空")

        profiles = self._load_profiles_index()
        for p in profiles:
            if p["name"] != name:
                continue
            profile_dir = self.profiles_dir / name
            if not profile_dir.exists():
                raise ValueError(f"Profile 目录不存在: {name}")
            oem_path = profile_dir / "OEMconfig.ini"
            content = oem_path.read_text(encoding="utf-8") if oem_path.exists() else "[base]\n"
            if _re.search(r"^\s*DTS_TYPE\s*=", content, _re.M | _re.I):
                content = _re.sub(r"^\s*DTS_TYPE\s*=.*$", f"DTS_TYPE = {dts_type}", content,
                                  count=1, flags=_re.M | _re.I)
            else:
                content = content.rstrip() + f"\nDTS_TYPE = {dts_type}\n"
            oem_path.write_text(content, encoding="utf-8")

            now = datetime.now().isoformat()
            pdata = self._read_profile_json(name)
            pdata.setdefault("name", name)
            pdata["dts_type"] = dts_type
            pdata["updated_at"] = now
            self._write_profile_json(name, pdata)

            p["updated_at"] = now
            self._save_profiles_index(profiles)
            logger.info(f"更新 Profile DTS: {name} -> {dts_type}")
            return self.get_profile(name)
        raise ValueError(f"Profile '{name}' 不存在")

    def update_profile_test_options(self, name: str, test_options: dict) -> dict:
        """更新 profile 的测试选项

        Args:
            name: profile 名称
            test_options: 测试选项字典，如 {"burn_emmc": True, "chip_type_check": False}
        """
        from datetime import datetime

        profiles = self._load_profiles_index()
        for p in profiles:
            if p["name"] == name:
                now = datetime.now().isoformat()
                p["test_options"] = test_options
                p["updated_at"] = now
                self._save_profiles_index(profiles)

                # 同步写 profile.json：get_profile 以它为元数据来源，
                # 只写 index.json 会导致刷新后配置回退（v2.0.6 修复）
                pj_path = self._profile_json_path(name)
                pdata = self._read_profile_json(name)
                if pj_path.exists() and not pdata:
                    # 文件存在但解析失败：跳过同步，避免覆盖掉 test_type 等元数据
                    logger.warning(f"profile.json 读取失败，跳过同步（index.json 已更新）: {name}")
                else:
                    pdata.setdefault("name", name)
                    pdata["test_options"] = test_options
                    pdata["updated_at"] = now
                    self._write_profile_json(name, pdata)

                    # 同步到 test_case_config.ini：生产流程/接口测试实际读取的是
                    # 这里的 enabled 状态，只保存 profile 不会影响执行。
                    test_type = pdata.get("test_type") or p.get("test_type")
                    if test_type:
                        synced = 0
                        for case_name, enabled in (test_options or {}).items():
                            try:
                                self.update_test_case_enabled(
                                    test_type, case_name, bool(enabled))
                                synced += 1
                            except ValueError:
                                # profile 里有、但当前测试类型配置里没有的项，跳过
                                pass
                            except Exception as e:
                                logger.warning(
                                    f"同步测试项 {case_name} 失败: {e}")
                        logger.info(
                            f"Profile {name} 测试选项已同步到 {test_type}: {synced} 项")

                logger.info(f"更新 Profile 测试选项: {name}, options={len(test_options)}")
                return p
        raise ValueError(f"Profile '{name}' 不存在")
