"""测试任务管理器

管理测试任务的创建、启动、停止和状态查询。
支持多任务并行调度。
"""
import asyncio
import json
import logging
import re
import threading
import time
import uuid
from datetime import datetime
from typing import Dict, Optional
from . import station_lease
from .test_executor import TestExecutor
from .resource_pool import ResourcePool
from .config_service import ConfigService
from .result_service import ResultService

logger = logging.getLogger(__name__)


def pick_serial_number(sn: str, device_sn: str, batch_sn0: str = "",
                       prefer_device_sn: bool = False) -> str:
    """选择用于测试记录/IDH 回填的 SN。

    SE13 Device-SN-only 工单的号池 sn0 就是 DEVICE_SN；同时下发 SN 和 Device SN
    的工单 sn0 是 SN。优先采用号池里该批次实际的 sn0（batch_sn0），没有批次
    信息时才按产品线偏好兜底。
    """
    sn = str(sn or "").strip()
    device_sn = str(device_sn or "").strip()
    batch_sn0 = str(batch_sn0 or "").strip()
    if batch_sn0:
        return batch_sn0
    if prefer_device_sn:
        return device_sn or sn
    return sn or device_sn


class TestManager:
    """测试任务管理器"""

    _INTERFACE_TEST_DIRS = {
        "se13_interface_test": "/data/SE13_test_files",
        "sm13_interface_test": "/data/SM13_test_files",
        "se9_interface_test": "/data/SE9_test_files",
        "evb_interface_test": "/data/EVB_test_files",
    }
    # 测试终态：一旦进入终态，stop_test 不得改写 status/stop_reason/finished_at
    # （例如接口循环 PASS 进入 waiting_unplug 后操作员点「停止」）。
    TERMINAL_STATUSES = ("completed", "failed", "stopped", "interrupted")

    def __init__(self, resource_pool: ResourcePool, config_service: ConfigService,
                 result_service: ResultService):
        self.executor = TestExecutor()
        self.resource_pool = resource_pool
        self.config_service = config_service
        self.result_service = result_service
        self._tests: Dict[str, dict] = {}
        self._tasks: Dict[str, asyncio.Task] = {}
        self._starting: set = set()  # 启动中的 test_id，防止并发 start 双执行
        self._loop = None  # 主事件循环引用，由 start_test 延迟设置
        self._pending_interactions: Dict[str, dict] = {}  # test_id -> 待人工确认请求
        # test_id -> 最近日志（供 Qt/前端 HTTP 增量拉取；WebSocket 只在连接时可见）
        self._log_buffers: Dict[str, list] = {}
        # test_id -> {resources, kind, owner}；手动/集群测试也占 station:<ip>
        self._test_leases: Dict[str, dict] = {}
        self._lease_thread: Optional[threading.Thread] = None
        self._lease_thread_lock = threading.Lock()
        self._lease_ttl = 120
        # P1-10：服务重启后，DB 里残留的 running/pending/paused 记录没有
        # 对应的内存任务，启动时统一标 interrupted，避免页面永远显示运行中。
        try:
            cleaned = self.result_service.clean_stale_running_records(set())
            if cleaned:
                logger.warning(f"服务启动清理残留测试记录: {cleaned} 条 -> interrupted")
        except Exception as e:
            logger.warning(f"服务启动清理残留测试记录失败（忽略）: {e}")
        # manual/cluster 没有后台循环补登记；启动时清掉重启前遗留的租约
        try:
            station_lease.purge_kinds(["manual", "cluster"])
        except Exception as e:
            logger.warning(f"服务启动清理残留租约失败（忽略）: {e}")

    # ------------------------------------------------------------------ 租约
    @staticmethod
    def _lease_owner(test_id: str, cluster_id: str = "") -> tuple[str, str, str]:
        """返回 (owner_id, kind, 描述)。集群用 cluster:<id>，手动用 manual:<id>。"""
        if cluster_id:
            return f"cluster:{cluster_id}", "cluster", f"集群 {cluster_id}"
        return f"manual:{test_id}", "manual", f"手动测试 {test_id}"

    def _acquire_test_lease(self, test_id: str, device_ip: str,
                            cluster_id: str = "", action: str = "创建") -> None:
        ip = str(device_ip or "").strip()
        if not ip:
            return
        owner, kind, _desc = self._lease_owner(test_id, cluster_id)
        try:
            res = station_lease.acquire(
                [f"station:{ip}"], kind, owner,
                ttl=self._lease_ttl, device_ip=ip)
        except Exception as e:
            # 租约异常 fail-open，不能把建测试拦死
            logger.warning(f"[{test_id}] 工位租约登记异常（忽略）: {e}")
            return
        if not res.get("ok"):
            raise ValueError(
                f"工位 {ip} 已被 {station_lease.owner_text(res)} 占用，"
                f"测试 {test_id} 未{action}")
        self._test_leases[test_id] = {
            "resources": [f"station:{ip}"], "kind": kind, "owner": owner,
        }
        self._start_lease_keeper()

    def _release_test_lease(self, test_id: str) -> None:
        info = self._test_leases.pop(test_id, None)
        if not info:
            return
        try:
            station_lease.release(info["resources"], info["kind"], info["owner"])
        except Exception as e:
            logger.warning(f"[{test_id}] 工位租约释放异常（忽略）: {e}")

    def _start_lease_keeper(self) -> None:
        with self._lease_thread_lock:
            if self._lease_thread and self._lease_thread.is_alive():
                return
            ttl = self._lease_ttl

            def _loop():
                while True:
                    time.sleep(max(10, ttl // 3))
                    for info in list(self._test_leases.values()):
                        try:
                            station_lease.heartbeat(
                                info["resources"], info["kind"],
                                info["owner"], ttl=ttl)
                        except Exception:
                            pass

            self._lease_thread = threading.Thread(
                target=_loop, daemon=True, name="test-lease-keeper")
            self._lease_thread.start()

    def _find_active_device_test(self, device_ip: str,
                                 exclude_test_id: str = "") -> Optional[dict]:
        """同一 DUT 只允许一个未结束的测试任务。"""
        ip = str(device_ip or "").strip()
        if not ip:
            return None
        for tid, item in self._tests.items():
            if tid == exclude_test_id:
                continue
            if str(item.get("device_ip") or "").strip() != ip:
                continue
            active_task = (getattr(self, "_tasks", {}) or {}).get(tid)
            still_running = bool(active_task is not None and not active_task.done())
            if item.get("status") in ("pending", "running", "paused") or still_running:
                return item
        return None

    async def create_test(self, test_type: str, product_model: str,
                          serial_port: str = None, device_ip: str = None,
                          device_count: int = 1, params: dict = None,
                          cluster_id: str = None) -> dict:
        """创建测试任务"""
        test_id = str(uuid.uuid4())[:12]

        # 设备级互斥：手动单测/集群/工位循环都可能指向同一 DUT。
        # 同一 device_ip 同时只允许一个 pending/running/paused 任务，
        # 否则两个测试会同时抢脚本目录、串口和接口标志。
        conflict = self._find_active_device_test(device_ip)
        if conflict:
            raise ValueError(
                f"设备 {device_ip} 已有测试 {conflict.get('test_id')}"
                f"（{conflict.get('status')}），请先停止或等待完成")

        # 跨入口互斥：手动/集群测试与生产/接口循环共用 station:<ip> 租约。
        # 生产和接口循环自己已持有 station:<ip>，其子测试只跑在该租约内，
        # 不能再按 manual:<test_id> 抢一次，否则会把自己的父任务顶掉。
        _src = str((params or {}).get("source") or "")
        if _src not in ("production", "interface_loop"):
            self._acquire_test_lease(test_id, device_ip, cluster_id or "")

        # 产品型号按 test_type 归一化，避免调用方漏传/传错（如 se13 记为 SE9）
        _tt = (test_type or "").lower()
        if _tt.startswith("se13"):
            product_model = "SE13"
        elif _tt.startswith("sm13"):
            product_model = "SM13"
        elif _tt.startswith("evb"):
            product_model = "EVB"
        elif _tt.startswith("se9"):
            product_model = "SE9"
        elif not product_model:
            product_model = ""

        task = {
            "test_id": test_id,
            "test_type": test_type,
            "product_model": product_model,
            "serial_port": serial_port,
            "device_ip": device_ip,
            "device_count": device_count,
            "params": params or {},
            "cluster_id": cluster_id or "",
            "status": "pending",
            "created_at": datetime.now(),
            "current_step": 0,
            "total_steps": 0,
            # 结构化进度：目前用于老化包上传（upload 段），后续可扩展其它步骤。
            # 每台设备的测试任务独立，集群并行时互不干扰。
            "progress": {},
        }
        # 调用方已知设备 SN 时（接口循环按工位读取 DEVICE_SN）直接沿用，
        # 避免启动阶段再从板上 grep 到 SN/MAC 表中的其他字段。
        preset_sn = str((params or {}).get("serial_number") or "").strip()
        if preset_sn:
            task["serial_number"] = preset_sn

        # 老化只借号：占用这块板自己的 SN，避免与产测同时测同一块板；
        # 结果不改 used/unused，测试结束后释放（方案：SN 使用与回收 §4.6）
        if "aging" in _tt:
            _code = str((params or {}).get("test_code") or "").strip()
            _sn = preset_sn or str((params or {}).get("device_sn") or "").strip()
            if _code and _sn:
                try:
                    from . import idh_service
                    info = idh_service.sn_pool_borrow(_code, _sn, task_id=test_id)
                    task["params"]["aging_borrow_token"] = info.get("reserve_token", "")
                    task["params"]["aging_borrow_code"] = _code
                    logger.info(f"[{test_id}] 老化借号成功: {_sn}")
                except Exception as e:
                    logger.warning(f"[{test_id}] 老化借号失败（继续测试）: {e}")

        self._tests[test_id] = task
        # P1-10：pending 状态也立即落库，服务重启后能审计到“建过但没跑”的任务
        try:
            self.result_service.save_test_result(task)
        except Exception as e:
            logger.warning(f"[{test_id}] 保存 pending 测试记录失败（忽略）: {e}")
        # 烧录发生在建测试之前（选号弹窗先烧再启动），这里把本次绑定关联到 test_id，
        # 供结果页按批次筛选与 IDH 回填使用；关联失败不影响测试主流程
        try:
            from .oem_service import get_oem_service
            linked = get_oem_service().link_pending_binding(device_ip, test_id)
            if linked:
                logger.info(f"已关联烧录绑定到测试 {test_id}: {device_ip}")
        except Exception as e:
            logger.warning(f"关联烧录绑定失败（忽略）: {e}")
        logger.info(f"测试任务已创建: {test_id} ({test_type})")
        return task

    async def start_test(self, test_id: str):
        """启动测试任务"""
        task = self._tests.get(test_id)
        if not task:
            raise ValueError(f"测试任务不存在: {test_id}")

        # 终态任务不允许再次启动，否则会重新 acquire 租约并泄漏
        _st = str(task.get("status") or "")
        if _st in ("completed", "failed", "stopped", "interrupted"):
            raise ValueError(f"测试已结束（{_st}），请新建任务")

        # 幂等守卫：已在运行的任务不允许重复启动
        existing_task = self._tasks.get(test_id)
        if existing_task is not None and not existing_task.done():
            raise ValueError("测试已在运行")
        # 启动窗口守卫：SSH/身份校验/采集设备信息可能耗时数十秒，
        # 这期间 _tasks 还未建立，必须用 _starting 阻止第二个 start。
        starting = getattr(self, "_starting", None)
        if starting is None:
            starting = self._starting = set()
        if test_id in starting:
            raise ValueError("测试已在运行")

        # 启动前再查一次设备级冲突：任务创建时可能还没确定 device_ip，
        # 或服务升级前遗留的 pending 任务，不能绕过创建时的 409。
        conflict = self._find_active_device_test(
            str(task.get("device_ip") or ""), exclude_test_id=test_id)
        if conflict:
            raise ValueError(
                f"设备 {task.get('device_ip')} 已有测试 "
                f"{conflict.get('test_id')}（{conflict.get('status')}），"
                f"请先停止或等待完成")

        starting.add(test_id)

        # 启动前续租；pending 期间租约可能已过期，被别的入口拿走时直接 409。
        # 生产/接口循环的子测试不单独持租，父循环已经持有 station:<ip>。
        _src = str((task.get("params") or {}).get("source") or "")
        if _src not in ("production", "interface_loop"):
            self._acquire_test_lease(
                test_id, str(task.get("device_ip") or ""),
                str(task.get("cluster_id") or ""), action="启动")

        # 保存主事件循环引用（供线程中的日志回调使用）
        import asyncio
        self._loop = asyncio.get_running_loop()

        test_type = task["test_type"]
        product_model = task["product_model"]

        # 构建测试步骤
        steps = self.config_service.build_test_steps(test_type, product_model, task)
        task["total_steps"] = len(steps)

        # 构建执行上下文
        context = {
            "test_id": test_id,
            "test_type": test_type,
            "product_model": product_model,
            "serial_port": task["serial_port"],
            "device_ip": task["device_ip"],
            "params": task["params"],
            "resource_pool": self.resource_pool,
            "_on_log_callback": self._on_log_sync_helper,
            "_on_progress_callback": self._set_progress,
            "_start_syslog_monitor": self._start_syslog_monitor,
            "_update_device_ip": lambda ip: self._update_task_device_ip(test_id, ip),
            # 有 SKIP 时是否禁止设置接口标志（默认 false；PM 预留配置项）
            "_skip_blocks_flag": self.config_service.get_skip_blocks_flag(),
        }

        # 设置 SSH 连接（网络测试，如老化测试）
        if task["device_ip"]:
            import asyncio as _asyncio
            from ..engine.ssh_client import SSHClient
            ssh_client = SSHClient()
            # SE9 设备使用 linaro 用户；放线程池执行，避免阻塞事件循环。
            # ★ 单次连接不够：设备刚开机/刚刷完机时，sshd 和 eth0 地址还在收敛，
            #   11 秒前探测"SSH 就绪"、下一次新连接却瞬间失败（409 无法连接）是
            #   现场真实故障。这里做 6 次、间隔 2s 的重试，吸收启动期瞬态。
            _ssh_ok = False
            _ssh_attempts = 6
            for _attempt in range(1, _ssh_attempts + 1):
                if await _asyncio.to_thread(
                    ssh_client.connect, task["device_ip"], user="linaro",
                    password="linaro", timeout=5,
                ):
                    _ssh_ok = True
                    break
                logger.warning(
                    f"SSH 连接失败({_attempt}/{_ssh_attempts}): {task['device_ip']}"
                    + ("，2s 后重试" if _attempt < _ssh_attempts else "")
                )
                if _attempt < _ssh_attempts:
                    await _asyncio.sleep(2)
            if _ssh_ok:
                logger.info(f"SSH 连接成功: {task['device_ip']}")
                context["ssh_client"] = ssh_client
                # SSH 连接建立后立即启动 syslog 监控（独立于测试步骤）
                # 监控内部会建连接/起线程，放线程池避免阻塞事件循环
                try:
                    await _asyncio.to_thread(
                        self._start_syslog_monitor, test_id, ssh_client, task["device_ip"]
                    )
                except BaseException:
                    # 监控启动失败：关闭已建立的 SSH，避免连接泄漏
                    try:
                        ssh_client.close()
                    except Exception:
                        pass
                    raise
            else:
                logger.error(f"SSH 连接失败: {task['device_ip']}")
                getattr(self, "_starting", set()).discard(test_id)
                raise ValueError(f"无法连接到设备 {task['device_ip']}")

        # 设置串口连接（串口测试）
        if task["serial_port"]:
            try:
                serial_client = await self.resource_pool.acquire_serial(task["serial_port"])
            except BaseException:
                # 串口获取异常：关闭已建立的 SSH，避免连接泄漏
                _ssh = context.get("ssh_client")
                if _ssh:
                    try:
                        _ssh.close()
                    except Exception:
                        pass
                raise
            if serial_client:
                context["serial_client"] = serial_client
            else:
                # 串口获取失败：关闭已建立的 SSH，避免连接泄漏
                _ssh = context.get("ssh_client")
                if _ssh:
                    try:
                        _ssh.close()
                    except Exception:
                        pass
                getattr(self, "_starting", set()).discard(test_id)
                raise ValueError(f"无法获取串口 {task['serial_port']}")

        # 采集设备信息（SN、主板SN、芯片类型）；串行 SSH 命令，移入线程池
        import asyncio as _asyncio
        try:
            # 集群/手动接口测试没有 claim：启动前校验设备 OEM 身份，避免测错板/回填错 SN
            await _asyncio.to_thread(self._validate_device_identity, task, context)
            # 本次会执行 set_interface_flag 时，启动前先把旧标志清 0；失败/停止
            # 后保持 0，避免复测失败但板上仍残留上一次的 INTERFACE_FLAG=0x01。
            if any(getattr(s, "name", "") == "set_interface_flag" for s in steps):
                await _asyncio.to_thread(
                    self._clear_interface_flag, task, context)
            await _asyncio.to_thread(self._collect_device_info, test_id, context)

            # 注册回调
            self.executor.register_callbacks(test_id, {
                "on_step_start": self._on_step_start,
                "on_step_complete": self._on_step_complete,
                "on_status_change": self._on_status_change,
                "on_log": self._on_log,
                "on_interaction_required": self._on_interaction,
            })

            # 异步执行
            self._tests[test_id]["status"] = "running"
            self._tests[test_id]["_context"] = context  # 保存上下文用于清理
            # 立即持久化到 SQLite，使测试结果页面能看到运行中的测试
            self.result_service.save_test_result(self._tests[test_id])
            task = asyncio.create_task(self.executor.run(test_id, steps, context))
            self._tasks[test_id] = task
            getattr(self, "_starting", set()).discard(test_id)
            # 任务结束后统一清理并处理异常，避免 _tasks 泄漏/状态卡在 running
            task.add_done_callback(
                lambda t, tid=test_id: self._task_done_callback(tid, t)
            )
        except BaseException:
            # 启动阶段失败/取消：释放已占用的串口与 SSH，避免串口锁永久占用
            getattr(self, "_starting", set()).discard(test_id)
            current = self._tests.get(test_id) or {}
            if current.get("serial_port"):
                self.resource_pool.release_serial(current["serial_port"])
            if current.get("_identity_claimed"):
                try:
                    from . import idh_service
                    idh_service.release_work_order_sn_claim(
                        str(current.get("_claim_code") or ""),
                        str(current.get("claimed_sn") or ""), test_id)
                except Exception as e:
                    logger.warning(f"[{test_id}] 启动失败释放 SN claim 异常: {e}")
            ssh_client = context.get("ssh_client")
            if ssh_client:
                try:
                    ssh_client.close()
                except Exception:
                    pass
            raise

    def _task_done_callback(self, test_id: str, exec_task: asyncio.Task):
        """任务结束统一清理：移除 _tasks，异常时标记失败并广播"""
        self._tasks.pop(test_id, None)
        try:
            exc = exec_task.exception()
        except asyncio.CancelledError:
            # 被取消也算终态，避免内存中一直停留在 running
            task = self._tests.get(test_id)
            if task and task.get("status") not in ("completed", "failed", "stopped"):
                task["status"] = "stopped"
            return
        if exc is None:
            return
        logger.error(f"测试任务异常退出 [{test_id}]: {exc}")
        try:
            self.mark_test_failed(test_id, f"{type(exc).__name__}: {exc}")
        except Exception as e:
            logger.error(f"标记测试失败异常 [{test_id}]: {e}")
        # 广播失败状态（回调为同步函数，调度到事件循环执行）
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self._broadcast_task_failure(test_id, str(exc)))
        except RuntimeError:
            pass

    async def _broadcast_task_failure(self, test_id: str, message: str):
        """广播任务异常退出状态，让前端即时看到失败"""
        try:
            from ..api.ws import broadcast_to_test
            await broadcast_to_test(test_id, "status_change", {
                "old": "running", "new": "failed",
            })
            await broadcast_to_test(test_id, "log", {
                "level": "ERROR", "source": "executor", "message": message,
                "timestamp": datetime.now().isoformat(),
            })
        except Exception as e:
            logger.warning(f"广播测试失败状态异常 [{test_id}]: {e}")

    def _update_task_device_ip(self, test_id: str, new_ip: str) -> None:
        """设备 DHCP 换了 IP 后，同步任务、集群节点和数据库里的 device_ip。"""
        task = self._tests.get(test_id)
        if not task:
            return
        new_ip = str(new_ip or "").strip()
        old = str(task.get("device_ip") or "").strip()
        if not new_ip or new_ip == old:
            return
        task["device_ip"] = new_ip
        cluster_id = str(task.get("cluster_id") or "")
        if cluster_id:
            try:
                from ..api.cluster_api import get_cluster_manager
                cm = get_cluster_manager()
                cluster = getattr(cm, "_clusters", {}).get(cluster_id)
                for sub in (cluster or {}).get("sub_tests") or []:
                    if str(sub.get("device_ip") or "") == old:
                        sub["device_ip"] = new_ip
                if cluster:
                    cm._save_to_disk()
            except Exception as e:
                logger.warning(f"[{test_id}] 更新集群节点 IP 失败: {e}")
        try:
            self.result_service.save_test_result(task)
        except Exception as e:
            logger.warning(f"[{test_id}] 保存更新后的 device_ip 失败: {e}")
        logger.info(f"[{test_id}] 设备 IP 已更新: {old} -> {new_ip}")

    def _start_syslog_monitor(self, test_id: str, ssh_client, device_ip: str):
        """SSH 连接建立后立即启动 syslog 后台监控线程

        syslog 在 SE9 上电后持续运行，不需要等待老化测试开始。
        使用 journalctl 读取系统日志（/var/log/syslog 可能因 journald 配置问题不更新）。
        独立 SSH 连接 + 独立线程，写入本地文件并通过 WebSocket 推送。
        自动过滤测试框架自身的 sudo/SSH 会话噪音。
        """
        # 防重复启动
        task = self._tests.get(test_id)
        if task and task.get("_syslog_monitor_started"):
            return
        if task:
            task["_syslog_monitor_started"] = True

        import threading
        import time
        import re
        import json as _json
        from ..config import Config
        from ..engine.ssh_client import SSHClient

        # 噪音过滤器：排除测试框架自身的 sudo/SSH 会话日志
        _SYSLOG_NOISE_RE = re.compile(
            r'pam_unix\((sudo|sshd):session\): session (opened|closed)'
            r'|sshd\[\d+\]: Accepted password for '
            r'|sshd\[\d+\]: pam_unix\(sshd:session\): session (opened|closed)'
            r'|systemd-logind\[\d+\]: (New|Removed) session \S+ of user'
            r'|systemd\[\d+\]: (Started|Removed) [Ss]ession \S+ of [Uu]ser'
            r'|sudo\[\d+\]:\s+\S+\s+:\s+PWD=.*;\s*USER=root\s*;\s*COMMAND='
            r'|sudo\[\d+\]:\s+pam_unix\(sudo:session\):'
        )

        def _filter_noise(lines):
            """过滤掉测试框架自身产生的 syslog 噪音"""
            return [l for l in lines if not _SYSLOG_NOISE_RE.search(l)]

        # 在主线程中创建独立的 SSH 连接（避免线程中 connect 挂起）
        monitor_ssh = SSHClient()
        if not monitor_ssh.connect(device_ip, user="linaro", password="linaro", timeout=10):
            logger.error(f"[{test_id}] syslog 监控: 无法建立独立 SSH 连接")
            return

        logger.info(f"[{test_id}] syslog 监控线程启动 (journalctl), 设备: {device_ip}")

        log_dir = Config.LOG_DIR
        log_dir.mkdir(parents=True, exist_ok=True)
        local_path = log_dir / f"syslog_{test_id}.log"
        last_ts = 0.0       # 最后一条日志的 __REALTIME_TIMESTAMP (秒)
        last_line = ""      # 最后一条日志的原文，用于去重
        initialized = False

        def _monitor_loop():
            nonlocal last_ts, last_line, initialized
            while True:
                task = self._tests.get(test_id)
                if not task or task.get("status") in ("completed", "failed", "stopped"):
                    logger.info(f"[{test_id}] syslog 监控线程退出")
                    break

                try:
                    if not initialized:
                        # 首次：读取最后 100 条 journal 日志
                        stdout, stderr, code = monitor_ssh.exec_cmd(
                            "journalctl -n 100 --no-pager 2>/dev/null || echo ''",
                            timeout=30, sudo=True, sudo_password="linaro"
                        )
                        if stdout.strip():
                            # 获取最后一条的时间戳（微秒精度）
                            json_out, _, _ = monitor_ssh.exec_cmd(
                                "journalctl -n 1 -o json --no-pager 2>/dev/null || echo ''",
                                timeout=10, sudo=True, sudo_password="linaro"
                            )
                            try:
                                entry = _json.loads(json_out.strip().split("\n")[-1])
                                last_ts = int(entry.get("__REALTIME_TIMESTAMP", 0)) / 1_000_000.0
                            except Exception:
                                last_ts = time.time()
                            # 过滤噪音并写入文件
                            lines = [l.strip() for l in stdout.split("\n") if l.strip()]
                            lines = _filter_noise(lines)
                            last_line = lines[-1] if lines else ""
                            with open(local_path, "w") as f:
                                for line in lines:
                                    f.write(line + "\n")
                            initialized = True
                            logger.info(f"[{test_id}] syslog 初始加载完成: {len(lines)} 条, ts={last_ts}")
                            # 推送初始日志
                            for line in lines:
                                self._on_log_sync_helper(test_id, "INFO", "syslog", line)
                        else:
                            initialized = True
                            last_ts = time.time()
                    else:
                        # 后续：用 --since 追踪增量（秒级精度 + 行去重）
                        since_sec = int(last_ts)
                        stdout, stderr, code = monitor_ssh.exec_cmd(
                            f"journalctl --since=@{since_sec} --no-pager 2>/dev/null || echo ''",
                            timeout=30, sudo=True, sudo_password="linaro"
                        )
                        new_content = stdout.strip()
                        if new_content:
                            new_lines = [l.strip() for l in new_content.split("\n") if l.strip()]
                            # 去重：跳过 last_line 及其之前的行
                            filtered = []
                            found_last = False
                            for line in new_lines:
                                if not found_last:
                                    if line == last_line:
                                        found_last = True
                                    continue
                                filtered.append(line)

                            if filtered:
                                # 过滤框架自身噪音
                                filtered = _filter_noise(filtered)
                            if filtered:
                                with open(local_path, "a") as f:
                                    for line in filtered:
                                        f.write(line + "\n")
                                last_line = filtered[-1]
                                # 更新 last_ts：从最后一条新日志获取时间戳
                                json_out, _, _ = monitor_ssh.exec_cmd(
                                    "journalctl -n 1 -o json --no-pager 2>/dev/null || echo ''",
                                    timeout=10, sudo=True, sudo_password="linaro"
                                )
                                try:
                                    entry = _json.loads(json_out.strip().split("\n")[-1])
                                    last_ts = int(entry.get("__REALTIME_TIMESTAMP", 0)) / 1_000_000.0
                                except Exception:
                                    last_ts = time.time()
                                for line in filtered:
                                    self._on_log_sync_helper(test_id, "INFO", "syslog", line)

                    time.sleep(2)
                except Exception as e:
                    logger.error(f"[{test_id}] syslog 监控读取异常: {e}")
                    time.sleep(5)

            monitor_ssh.close()

        thread = threading.Thread(target=_monitor_loop, daemon=True, name=f"syslog-monitor-{test_id}")
        thread.start()
        if test_id in self._tests:
            self._tests[test_id].setdefault("_monitor_threads", []).append(thread)

    def _clear_interface_flag(self, task: dict, context: dict) -> None:
        """启动前把 boot1 的 INTERFACE_FLAG 清 0。

        直接写 boot1 offset 0x80（128）一个 0 字节，然后 read_oem.sh 刷新
        /factory/OEMconfig.ini 并回读校验。写失败会重新上锁 force_ro。
        """
        tt = str(task.get("test_type") or "").lower()
        if not (tt.startswith("se13_interface") or tt.startswith("sm13_interface")):
            return
        ssh = context.get("ssh_client")
        if ssh is None:
            raise ValueError("无法清除 INTERFACE_FLAG：没有 SSH 连接")
        cmd = (
            "bash -c 'echo 0 > /sys/block/mmcblk0boot1/force_ro || exit 1; "
            "dd if=/dev/zero of=/dev/mmcblk0boot1 bs=1 count=1 seek=128; rc=$?; "
            "echo 1 > /sys/block/mmcblk0boot1/force_ro; "
            "[ $rc -eq 0 ] || exit $rc; "
            "/usr/sbin/read_oem.sh >/dev/null 2>&1; "
            "grep -w INTERFACE_FLAG /factory/OEMconfig.ini'"
        )
        try:
            # 首次启动偶发 sudo/输出采集瞬态（如 stderr 只回 "[sudo] password"），
            # 一次失败就拒绝会误停产线；最多 3 次（首次 + 2 次重试），间隔 1s。
            last_detail = ""
            attempts = 3
            for attempt in range(1, attempts + 1):
                try:
                    out, err, code = ssh.exec_cmd(
                        cmd, timeout=20, sudo=True, sudo_password="linaro")
                except Exception as e:
                    last_detail = str(e)
                else:
                    # 兼容 read_oem.sh 的空格格式：INTERFACE_FLAG = 0x00
                    if code == 0 and "0x00" in (out or "").lower():
                        task["_interface_flag_cleared"] = True
                        logger.info(
                            f"[{task.get('test_id')}] 启动前 INTERFACE_FLAG 已清 0"
                            f"（attempt {attempt}/{attempts}）")
                        return
                    last_detail = (err or out or "回读不是 0x00")[:200]
                if attempt < attempts:
                    logger.warning(
                        f"[{task.get('test_id')}] 清除 INTERFACE_FLAG 第 "
                        f"{attempt}/{attempts} 次失败，1s 后重试: {last_detail}")
                    time.sleep(1)
            raise ValueError(
                f"无法清除 INTERFACE_FLAG，拒绝启动测试: {last_detail}")
        except ValueError:
            raise
        except Exception as e:
            raise ValueError(f"无法清除 INTERFACE_FLAG，拒绝启动测试: {e}")

    def _validate_device_identity(self, task: dict, context: dict) -> None:
        """集群/手动 SE13/SM13 接口测试启动前校验 OEM 身份。

        接口循环和生产 flow 已经各自做过 SN/OEM 校验（source 明确），这里
        只兜住集群/手动/IDH 非循环路径：设备必须能读到 DEVICE_SN；如果
        任务/工单声明了期望 SN，则必须一致，且 SN 必须在工单快照里。
        """
        tt = str(task.get("test_type") or "").lower()
        if not (tt.startswith("se13_interface") or tt.startswith("sm13_interface")):
            return
        params = task.get("params") or {}
        source = str(params.get("source") or "").lower()
        if source in ("interface_loop", "production"):
            return
        ip = str(task.get("device_ip") or "").strip()
        if not ip:
            return

        from .oem_service import get_oem_service
        try:
            oem = get_oem_service().read_device_oem(
                ip, timeout=5, require_fields=True)
        except Exception as e:
            raise ValueError(f"无法读取设备 {ip} 的 OEM 身份，拒绝启动测试: {e}")
        ds = str(oem.get("sn1") or oem.get("sn0") or "").strip()
        if not ds:
            raise ValueError(f"设备 {ip} 没有 DEVICE_SN，拒绝启动测试")

        expected = str(params.get("device_sn")
                       or params.get("serial_number")
                       or params.get("sn1")
                       or params.get("sn0")
                       or params.get("sn") or "").strip()
        if expected and expected != ds:
            raise ValueError(
                f"设备 DEVICE_SN 不一致：设备={ds} 任务期望={expected}")

        code = str(params.get("test_code") or "").strip()
        wo = str(params.get("wo_no") or "").strip()
        if code or wo:
            from . import idh_service
            belongs = idh_service.device_sn_in_work_order(code, wo, ds)
            if belongs is False:
                raise ValueError(
                    f"设备 DEVICE_SN={ds} 不属于工单 {wo or code}，拒绝启动测试")
            if belongs is None:
                logger.warning(
                    f"[{task.get('test_id')}] 工单 {wo or code} 无快照，"
                    f"跳过 DEVICE_SN={ds} 的归属校验")
            elif code:
                # 集群/手动路径补 claim：按板上实际 DEVICE_SN 认领，防止同一
                # SN 被两个任务重复测试；passed/使用中的 SN 直接拒绝。
                ok, reason = idh_service.claim_work_order_sn_value(
                    code, wo, ds, str(task.get("test_id") or ""))
                if not ok:
                    reason_text = {
                        "already_passed": "该 Device SN 已有通过记录",
                        "in_use": "该 Device SN 正在其他任务中使用",
                        "defective": "该 Device SN 已标记不良",
                        "not_in_work_order": "该 Device SN 不属于工单",
                        "bad_status": "该 Device SN 状态异常",
                    }.get(reason, f"无法认领（{reason}）")
                    raise ValueError(f"{reason_text}: {ds}")
                task["_identity_claimed"] = True
                task["_claim_code"] = code
                task["claimed_sn"] = ds

        task["device_sn"] = ds
        task.setdefault("extra_info", {})["device_sn"] = ds
        logger.info(f"[{task.get('test_id')}] 启动前身份校验通过: DEVICE_SN={ds}")

    def _collect_device_info(self, test_id: str, context: dict):
        """采集设备信息（SN、主板SN、芯片类型），写入 task 字典"""
        task = self._tests.get(test_id)
        if not task:
            return

        serial_client = context.get("serial_client")
        ssh_client = context.get("ssh_client")

        # 芯片型号：优先 bm_version（权威），show_ddr 只作兜底。
        # SE13 的 show_ddr 会误报 CHIP:bm1688（实测），不能再让它覆盖 cv84x6。
        if ssh_client:
            detected_chip = ""
            try:
                sdk_out, _, _ = ssh_client.exec_cmd("bm_version 2>/dev/null", timeout=10)
                sdk_lower = sdk_out.strip().lower()
                if "cv84x6" in sdk_lower:
                    detected_chip = "cv84x6"
                elif "cv186ah" in sdk_lower:
                    detected_chip = "cv186ah"
                elif "bm1688" in sdk_lower:
                    detected_chip = "bm1688"
            except Exception as e:
                logger.warning(f"[{test_id}] bm_version 检测芯片失败: {e}")
            if not detected_chip:
                try:
                    stdout, _, _ = ssh_client.exec_cmd(
                        "show_ddr 2>/dev/null", timeout=10, sudo=True, sudo_password="linaro"
                    )
                    out_lower = stdout.strip().lower()
                    if "cv84x6" in out_lower:
                        detected_chip = "cv84x6"
                    elif "cv186ah" in out_lower:
                        detected_chip = "cv186ah"
                    elif "bm1688" in out_lower:
                        detected_chip = "bm1688"
                except Exception as e:
                    logger.warning(f"[{test_id}] show_ddr 检测芯片失败: {e}")
            if detected_chip:
                context.setdefault("params", {})["chip_model"] = detected_chip
                task.setdefault("extra_info", {})["chip_model"] = detected_chip
                logger.info(f"[{test_id}] 检测到芯片型号: {detected_chip}")

        if serial_client:
            try:
                from ..engine.device_ops import DeviceOps
                ops = DeviceOps(serial_client)
                sn = ops.get_device_sn()
                board_sn = ops.get_board_sn()
                chip_type = ops.get_chip_type()
                if sn and not task.get("serial_number"):
                    task["serial_number"] = sn
                    logger.info(f"[{test_id}] 设备 SN: {sn}")
                if board_sn:
                    task["board_sn"] = board_sn
                    logger.info(f"[{test_id}] 主板 SN: {board_sn}")
                task.setdefault("extra_info", {})["chip_type"] = chip_type
            except Exception as e:
                logger.warning(f"[{test_id}] 串口采集设备信息失败: {e}")

        if ssh_client and not task.get("serial_number"):
            try:
                import re
                import sqlite3
                from ..config import Config

                # 优先读 OEM 区：SE13 的 DEVICE_SN 与 SN 不同，必须和工单号池
                # 的 sn0 对齐，否则 IDH 自动回填匹配不到。
                oem_out, _, _ = ssh_client.exec_cmd(
                    "cat /factory/OEMconfig.ini 2>/dev/null || echo ''",
                    timeout=10, sudo=True, sudo_password="linaro")
                fields = {}
                for line in (oem_out or "").splitlines():
                    m = re.match(r"^\s*(\w+)\s*=\s*(.*)$", line)
                    if m:
                        fields[m.group(1)] = m.group(2).strip()
                sn = (fields.get("SN") or fields.get("SERIAL_NUMBER")
                      or fields.get("SERIAL") or "").strip()
                device_sn = (fields.get("DEVICE_SN") or "").strip()

                batch_sn0 = ""
                params = task.get("params") or {}
                wo = str(params.get("wo_no") or params.get("test_code") or "").strip()
                if wo and (sn or device_sn):
                    try:
                        con = sqlite3.connect(
                            str(Config.DATA_DIR / "results.db"), timeout=10)
                        try:
                            row = con.execute(
                                "SELECT sn0 FROM oem_sn_pool WHERE batch=? AND "
                                "(sn0=? OR sn1=? OR sn0=? OR sn1=?) LIMIT 1",
                                (f"IDH-{wo}", sn, sn, device_sn, device_sn)).fetchone()
                            if row:
                                batch_sn0 = str(row[0] or "")
                        finally:
                            con.close()
                    except Exception as e:
                        logger.warning(f"[{test_id}] 查询工单号池失败（忽略）: {e}")

                prefer_ds = ("se13" in str(task.get("test_type") or "").lower()
                             or str(task.get("product_model") or "").upper() == "SE13")
                picked = pick_serial_number(sn, device_sn, batch_sn0, prefer_ds)
                if picked:
                    task["serial_number"] = picked
                    logger.info(f"[{test_id}] 设备 SN (OEMconfig): {picked} "
                                f"(SN={sn!r}, DEVICE_SN={device_sn!r}, batch_sn0={batch_sn0!r})")

                # 老设备 OEMconfig 没有 SN 时回退 fw_printenv
                if not task.get("serial_number"):
                    stdout, stderr, code = ssh_client.exec_cmd(
                        "fw_printenv serial_number 2>/dev/null", timeout=10,
                        sudo=True, sudo_password="linaro")
                    logger.info(f"[{test_id}] fw_printenv serial_number: "
                                f"stdout={stdout.strip()!r}, stderr={stderr.strip()!r}")
                    match = re.search(r"serial_number[= ](\S+)", stdout)
                    if match:
                        task["serial_number"] = match.group(1).strip()
                        logger.info(f"[{test_id}] 设备 SN (fw_printenv): {task['serial_number']}")

                # 主板 SN
                stdout3, _, _ = ssh_client.exec_cmd(
                    "fw_printenv board_sn 2>/dev/null", timeout=10,
                    sudo=True, sudo_password="linaro"
                )
                match2 = re.search(r"board_sn[= ](\S+)", stdout3)
                if match2:
                    task["board_sn"] = match2.group(1).strip()
                    logger.info(f"[{test_id}] 主板 SN: {task['board_sn']}")

                if not task.get("serial_number"):
                    logger.warning(f"[{test_id}] 未能获取设备 SN，fw_printenv 和 OEMconfig 均未找到")
            except Exception as e:
                logger.warning(f"[{test_id}] SSH 采集设备信息失败: {e}")

    def _settle_identity_claim(self, test_id: str, status: str) -> None:
        """集群/手动路径的 SN claim 随测试终态收敛。"""
        task = self._tests.get(test_id) or {}
        if not task.get("_identity_claimed") or not task.get("claimed_sn"):
            return
        try:
            from . import idh_service
            idh_service.set_work_order_sn_claim(
                str(task.get("_claim_code") or ""),
                str(task.get("claimed_sn")), test_id, status)
            task["_identity_claimed"] = False
        except Exception as e:
            logger.warning(f"[{test_id}] 更新 SN claim 状态失败: {e}")

    async def stop_test(self, test_id: str, reason: str = ""):
        """停止测试：立即中止当前 SSH/串口长脚本，再等 executor 收尾。

        reason="timeout" 表示是等待超时被动停止，IDH 日志原因应记为 timeout。
        已进入终态（completed/failed/stopped/interrupted）的任务直接 no-op：
        接口循环 PASS 后进入 waiting_unplug 再点「停止」时，不能把 completed
        结果覆盖成 stopped/aborted，也不能改写 finished_at。
        """
        task = self._tests.get(test_id)
        if isinstance(task, dict) and str(task.get("status") or "") in self.TERMINAL_STATUSES:
            logger.info(
                f"[{test_id}] 停止忽略：测试已处于终态 {task.get('status')}"
                f"（reason={reason!r}）")
            return
        self.executor.stop(test_id)
        pending = getattr(self, "_pending_interactions", None)
        if pending is not None:
            pending.pop(test_id, None)
        if test_id in self._tests:
            task = self._tests[test_id]
            if reason:
                task["stop_reason"] = str(reason)
                if (str(reason).lower() == "timeout"
                        and not task.get("error_message")):
                    task["error_message"] = "接口测试超时（已停止）"
            context = task.get("_context")
            if context is None:
                context = {}
                task["_context"] = context
            # 用户主动 stop：任何步骤的失败都按“停止”处理，不记 FAIL
            context["_stopped"] = True
            ssh = context.get("ssh_client")
            if ssh is not None:
                try:
                    # 关闭当前 channel，让正在跑的远端脚本/上传立即失败退出；
                    # abort 同时禁止 exec_cmd 自动重连继续脚本。
                    ssh.abort()
                except Exception as e:
                    logger.warning(f"[{test_id}] 停止时中止 SSH 失败: {e}")
            serial = context.get("serial_client")
            if serial is not None:
                try:
                    serial.close()
                except Exception:
                    pass
            # 等 executor 把在途步骤补记为 skip（monitor/upload 长步骤），
            # 再把最新 steps 写进任务；否则 stop 保存时看不到最后一个 skip。
            import asyncio as _aio
            for _ in range(10):
                await _aio.sleep(0.2)
                _st = self.executor.get_status(test_id)
                if isinstance(_st, dict) and _st.get("status") in (
                        "stopped", "failed", "completed"):
                    break
            _st = self.executor.get_status(test_id)
            if isinstance(_st, dict) and _st.get("results"):
                self._tests[test_id]["steps"] = _st["results"]
            self._tests[test_id]["status"] = "stopped"
            self._tests[test_id]["finished_at"] = datetime.now()
            self._apply_task_stats(self._tests[test_id], "stopped")
            # C-08：老化中途人工 stop 不会走到 monitor 的正常归档；这里补一次
            # partial 归档（平台日志仍在，设备日志可能因 SSH abort 失败→partial）。
            if "aging_test" in str(
                    self._tests[test_id].get("test_type") or "").lower():
                try:
                    await self._archive_aging_if_missing(
                        self._tests[test_id], test_id, ssh)
                except Exception as e:
                    logger.warning(f"[{test_id}] 停止后补归档失败（忽略）: {e}")
            self._settle_identity_claim(test_id, "failed")
            try:
                self.result_service.save_test_result(self._tests[test_id])
            except Exception as e:
                logger.warning(f"停止后保存测试记录失败: {e}")
            self._release_test_lease(test_id)

    def fail_start(self, test_id: str, error_message: str) -> None:
        """启动阶段失败：标 failed 并释放租约，避免 pending 卡死（E-02）。"""
        getattr(self, "_starting", set()).discard(test_id)
        task = self._tests.get(test_id)
        if not task:
            return
        if task.get("status") not in ("pending", "running", "pausing"):
            # 已终态但仍可能残留本次 start 重新 acquire 的租约
            self._release_test_lease(test_id)
            return
        self.mark_test_failed(test_id, error_message)

    def mark_test_failed(self, test_id: str, error_message: str):
        """标记测试为失败（用于启动失败等无法进入执行器流程的场景）"""
        if test_id in self._tests:
            self._tests[test_id]["status"] = "failed"
            self._tests[test_id]["error_message"] = error_message
            self._tests[test_id]["finished_at"] = datetime.now()
            self._apply_task_stats(self._tests[test_id], "failed")
            self._settle_identity_claim(test_id, "failed")
            # 持久化到 SQLite，使测试结果页面可以看到
            self.result_service.save_test_result(self._tests[test_id])
            self._release_test_lease(test_id)
            logger.info(f"测试标记为失败: {test_id}, 原因: {error_message}")

    async def pause_test(self, test_id: str):
        """暂停测试"""
        self.executor.pause(test_id)
        if test_id in self._tests:
            self._tests[test_id]["status"] = "paused"

    async def resume_test(self, test_id: str):
        """恢复测试"""
        self.executor.resume(test_id)

    async def resolve_interaction(self, test_id: str, response: dict):
        """解析交互响应"""
        self._pending_interactions.pop(test_id, None)
        self.executor.resolve_interaction(test_id, response)

    @staticmethod
    def _apply_task_stats(task: dict, status: str = "", steps: list = None,
                          now: datetime = None) -> dict:
        """补齐 TestInfo 的结果汇总字段。

        IDH/生产 flow 通过 GET /tests/{id} 轮询，只认 passed/failed/
        duration_seconds/error；这些字段不能只存在 SQLite 的记录里，
        必须在内存任务上也始终可读。
        """
        status = str(status or task.get("status") or "")
        if steps is None:
            steps = task.get("steps") or []
        if steps:
            task["passed"] = sum(
                1 for r in steps if str(r.get("result") or "") == "pass")
            task["failed"] = sum(
                1 for r in steps if str(r.get("result") or "") == "fail")
            task["skipped"] = sum(
                1 for r in steps if str(r.get("result") or "") == "skip")
        else:
            task.setdefault("passed", 0)
            task.setdefault("failed", 0)
            task.setdefault("skipped", 0)

        # 跳过项必须全程可见：整机标签带「含跳过 N 项」，并提供结构化列表
        # 供结果页/AI/IDH 直接展示，避免 skip 被当成静默 PASS。
        task["skipped_items"] = [
            {
                "step_name": str(r.get("step_name") or ""),
                "step_label": str(r.get("step_label") or r.get("step_name") or ""),
                "message": str(r.get("message") or ""),
            }
            for r in steps
            if isinstance(r, dict) and str(r.get("result") or "") == "skip"
        ]
        n_skip = len(task["skipped_items"])
        if status == "completed":
            task["result_label"] = (f"PASS（含跳过 {n_skip} 项）"
                                    if n_skip else "PASS")
        elif status == "failed":
            task["result_label"] = "FAIL"
        elif status == "stopped":
            task["result_label"] = "STOP"
        else:
            task.setdefault("result_label", "")

        # 兼容两种调用方：IDH 历史字段用 error，页面对外展示用 error_message。
        err = task.get("error_message") or task.get("error")
        if not err and status == "failed" and steps:
            # 普通步骤失败没有 error_message：用失败步骤生成一个顶层摘要，
            # 避免 IDH/flow 只看到 status=failed 却拿不到失败原因。
            fails = []
            for r in steps:
                if str(r.get("result") or "") != "fail":
                    continue
                label = str(r.get("step_label") or r.get("step_name") or "步骤")
                msg = str(r.get("message") or "失败")
                fails.append(f"{label}: {msg}")
            if fails:
                err = "; ".join(fails)[:2000]
        if err:
            task["error"] = str(err)
            task["error_message"] = str(err)

        terminal = status in ("completed", "failed", "stopped")
        created = task.get("created_at")
        finished = task.get("finished_at")
        if terminal and not finished:
            finished = now or datetime.now()
            task["finished_at"] = finished
        if terminal:
            end = finished
        else:
            end = now or datetime.now()
        if isinstance(created, datetime) and isinstance(end, datetime):
            task["duration_seconds"] = round(
                max(0.0, (end - created).total_seconds()), 3)
        else:
            task.setdefault("duration_seconds", 0.0)
        return task

    def get_test(self, test_id: str) -> Optional[dict]:
        """获取测试详情（返回副本，避免调用方意外修改内存状态）"""
        task = self._tests.get(test_id)
        if not task:
            return None
        # 浅拷贝，附加 executor 最新状态
        result = dict(task)
        exec_status = self.executor.get_status(test_id)
        if exec_status:
            result["current_step"] = exec_status["current_step"]
            exec_steps = exec_status.get("results") or []
            if exec_steps:
                result["steps"] = exec_steps
            # 运行中完整步骤快照：已完成 + 进行中(running) + 待执行(pending)，
            # 详情页/当前步骤据此显示每个测试项进展，而不是只看到已完成项。
            all_steps = exec_status.get("all_steps")
            if all_steps:
                result["all_steps"] = all_steps
            if exec_status.get("current_step_label"):
                result["current_step_label"] = exec_status.get("current_step_label")
            elif exec_status.get("current_step_name"):
                result["current_step_name"] = exec_status.get("current_step_name")
            # stop_test 会先把任务置为 stopped，executor 线程可能还没退出；
            # 不能让迟到的 running 把终态覆盖回去，否则 IDH/flow 会一直等。
            task_status = str(task.get("status") or "")
            exec_ns = str(exec_status.get("status") or "")
            terminal = ("completed", "failed", "stopped")
            if task_status not in terminal or exec_ns == task_status:
                result["status"] = exec_ns
        result.setdefault("current_step_name", task.get("_current_step_name", ""))
        result.setdefault("current_step_label", task.get("_current_step_label", ""))
        self._apply_task_stats(
            result, status=result.get("status"),
            steps=result.get("steps") if exec_status else None)
        return result

    def _clean_task(self, task: dict) -> dict:
        """过滤 task 中的内部字段，返回可序列化的副本"""
        return {k: v for k, v in task.items() if not k.startswith("_")}

    def sync_running_to_db(self):
        """将所有运行中的测试同步到 SQLite 数据库。

        用于确保在部署修复后，已存在的运行中测试也能出现在测试结果页面。
        仅在测试状态为 running 时调用 save_test_result（upsert 操作，安全幂等）。
        """
        count = 0
        for test_id, task in self._tests.items():
            if task.get("status") == "running":
                try:
                    self.result_service.save_test_result(task)
                    count += 1
                except Exception as e:
                    logger.warning(f"同步测试 {test_id} 到数据库失败: {e}")
        if count > 0:
            logger.info(f"已将 {count} 个运行中的测试同步到数据库")

    def get_all_tests(self) -> list:
        """获取所有测试"""
        return [
            self._clean_task(self.get_test(tid)) for tid in self._tests
        ]

    # === 回调处理 ===
    async def _on_step_start(self, test_id, step_index, step_name):
        from ..api.ws import broadcast_to_test
        step_label = ""
        try:
            step_label = self._step_label_of(test_id, step_name)
        except Exception:
            step_label = ""
        await broadcast_to_test(test_id, "step_update", {
            "step_index": step_index,
            "step_name": step_name,
            "step_label": step_label,
            "result": "running",
            "duration_ms": 0,
            "message": "执行中",
        })
        # 更新 current_step 和当前步骤名
        if test_id in self._tests:
            task = self._tests[test_id]
            task["current_step"] = step_index + 1
            task["_current_step_name"] = step_name
            if step_label:
                task["_current_step_label"] = step_label
            task.setdefault("_step_names", {})[step_index] = step_name
            task.setdefault("_step_labels", {})[step_index] = step_label or step_name
            # 步骤开始时先给一个 pending/running 占位，/tests/{id} 立即能看到当前项进展
            prog = task.setdefault("progress", {})
            prog["current_step"] = {
                "step_index": step_index,
                "step_name": step_name,
                "step_label": step_label or step_name,
                "result": "running",
            }
            # 上传步骤开始时重置上传进度，避免显示上一次任务的残留值
            if step_name in ("upload_aging_files", "upload_test_files"):
                prog["upload"] = {
                    "percent": 0, "sent": 0, "total": 0,
                    "attempt": 1, "phase": "transfer",
                }

    def _step_label_of(self, test_id: str, step_name: str) -> str:
        """从 executor 的步骤计划里取中文展示名（运行中用于当前步骤显示）。"""
        ex = getattr(self, "executor", None)
        labels = getattr(ex, "_step_labels", None) if ex is not None else None
        if isinstance(labels, dict):
            got = (labels.get(test_id) or {}).get(step_name)
            if got:
                return str(got)
        task = self._tests.get(test_id) or {}
        for idx, name in (task.get("_step_names") or {}).items():
            if name == step_name:
                lab = (task.get("_step_labels") or {}).get(idx)
                if lab:
                    return str(lab)
        return ""

    async def _on_step_complete(self, test_id, step_index, result, message, duration,
                                step_label="", notes=""):
        # 并行步骤下 _current_step_name 可能被后启动的步骤覆盖；
        # 用 step_index -> step_name 映射，保证写库的 step_name 正确
        task = self._tests.get(test_id, {})
        step_name = (task.get("_step_names") or {}).get(
            step_index, task.get("_current_step_name", ""))
        self.result_service.save_step_result(
            test_id, step_index, step_name, result, message, duration,
            step_label=step_label or step_name, notes=notes or ""
        )
        from ..api.ws import broadcast_to_test
        await broadcast_to_test(test_id, "step_update", {
            "step_index": step_index,
            "step_name": step_name,
            # step_label 是展示名（如「USB检测」），message 才是结果说明；
            # 历史版本把 message 塞进 step_label，前端会显示整句消息。
            "step_label": step_label or step_name,
            "message": message,
            "notes": notes or "",
            "result": result,
            "duration_ms": duration,
        })
        # 更新 current_step
        if test_id in self._tests:
            task = self._tests[test_id]
            task["current_step"] = step_index + 1
            # 上传步骤结束（成功/失败）后标记为终态，前端据此隐藏进度条
            if step_name == "upload_aging_files":
                upload = (task.get("progress") or {}).get("upload")
                if isinstance(upload, dict):
                    if result == "pass":
                        upload["percent"] = 100
                    upload["phase"] = "done"
            # 同步 steps 列表
            status = self.executor.get_status(test_id)
            if status:
                task["steps"] = status.get("results", [])

    @staticmethod
    def _needs_netplan_restore(task: dict) -> bool:
        """SE13 接口测试 / SM13 生产(接口)测试结束后恢复网络配置。"""
        tt = str(task.get("test_type") or "").lower()
        return tt.startswith("se13_interface") or tt.startswith("sm13_interface")

    async def _archive_aging_if_missing(self, task: dict, test_id: str,
                                        ssh_client=None) -> None:
        """失败/中断在 monitor 之前结束时，补一个老化归档占位。

        monitor_aging 正常结束会自己归档；上传失败、启动失败或人工停止时
        还没走到 monitor，告警页面只能看到步骤失败，没有 aging 日志/归档。
        这里只在 context 没有 _archive_state 时补归档，避免重复。
        """
        tt = str(task.get("test_type") or "").lower()
        if "aging_test" not in tt:
            return
        context = task.get("_context")
        if context is None:
            context = {}
            task["_context"] = context
        if context.get("_archive_state"):
            return
        try:
            from .aging_archive import archive_test
            res = await asyncio.to_thread(
                archive_test, test_id, task=task, ssh=ssh_client,
                device_ip=str(task.get("device_ip") or ""),
                full=True, upload_idh=True)
            context["_archive_state"] = res.get("state")
            context["_archive_ok"] = res.get("state") in ("complete", "partial")
            logger.info(f"[{test_id}] 老化失败/中断补归档: {res.get('state')} "
                        f"{res.get('error') or ''}")
        except Exception as e:
            logger.warning(f"[{test_id}] 老化失败/中断补归档失败: {e}")

    async def _restore_netplan_backup(self, task: dict, test_id: str,
                                      ssh_client=None) -> None:
        """把 /etc/netplan 下最新的 .bak 覆盖回原文件，不执行 netplan apply。

        机器测试后会重启；重启时 netplan 自然读取恢复后的配置。这里只恢复文件，
        避免 apply 过程中把当前 SSH/产测网络断开。
        """
        ip = str(task.get("device_ip") or "").strip()
        if not ip:
            return
        import shlex
        inner = (
            "for f in /etc/netplan/*.yaml; do "
            "  [ -e \"$f\" ] || continue; "
            "  bak=$(ls -1t \"$f\".bak* 2>/dev/null | head -1); "
            "  [ -n \"$bak\" ] && cp -a \"$bak\" \"$f\"; "
            "done; "
            "ls -l /etc/netplan/*.yaml 2>/dev/null | head -5"
        )
        # sudo -S 后不能直接跟 shell 关键字 for；显式交给 bash -c
        cmd = "bash -c " + shlex.quote(inner)
        try:
            ssh = ssh_client
            if ssh is None:
                from ..engine.ssh_client import SSHClient
                ssh = SSHClient()
                if not ssh.connect(ip, user="linaro", password="linaro", timeout=10):
                    raise RuntimeError(f"SSH 连接 {ip} 失败")
            out, err, code = ssh.exec_cmd(
                cmd, timeout=30, sudo=True, sudo_password="linaro")
            if code == 0:
                await self._on_log(test_id, "INFO", "network",
                                   "已从 /etc/netplan/*.bak 恢复网络配置（未执行 netplan apply，重启后生效）")
                logger.info(f"[{test_id}] netplan 已从备份恢复: {out.strip()[:200]}")
            else:
                logger.warning(f"[{test_id}] netplan 恢复失败: {err or out}")
        except Exception as e:
            logger.warning(f"[{test_id}] netplan 恢复异常（忽略）: {e}")

    def _cleanup_stopped_interface_files(self, task: dict, test_id: str,
                                         ssh_client) -> None:
        """手动停止/异常停止后的兜底清理：删 DUT 上传目录，防止下一轮用旧脚本。

        只删接口测试上传目录，不碰 /data/product_test（平台自身安装目录）。
        """
        tt = str(task.get("test_type") or "").lower()
        remote_dir = self._INTERFACE_TEST_DIRS.get(tt)
        if not remote_dir:
            return
        ssh = ssh_client
        own_ssh = False
        try:
            if ssh is None or getattr(ssh, "is_aborted", False) is True:
                from ..engine.ssh_client import SSHClient
                ip = str(task.get("device_ip") or "").strip()
                if not ip:
                    return
                ssh = SSHClient()
                if not ssh.connect(ip, user="linaro", password="linaro", timeout=5):
                    logger.warning(f"[{test_id}] 停止后清理 {remote_dir} 失败: SSH 不通")
                    return
                own_ssh = True
            out, err, code = ssh.exec_cmd(
                f"rm -rf {remote_dir} && rm -f /tmp/pt_test_files_*.tar.gz",
                timeout=15, sudo=True, sudo_password="linaro")
            if code == 0:
                logger.info(f"[{test_id}] 停止后已清理 DUT 测试目录 {remote_dir}")
            else:
                logger.warning(
                    f"[{test_id}] 停止后清理 DUT 测试目录失败: {err or out}")
        except Exception as e:
            logger.warning(f"[{test_id}] 停止后清理 DUT 测试目录异常: {e}")
        finally:
            if own_ssh:
                try:
                    ssh.close()
                except Exception:
                    pass

    async def _on_status_change(self, test_id, old_status, new_status):
        if test_id in self._tests:
            self._tests[test_id]["status"] = new_status
        from ..api.ws import broadcast_to_test
        await broadcast_to_test(test_id, "status_change", {
            "old": old_status,
            "new": new_status,
        })
        # 保存到 SQLite（running 状态也需要持久化，以便测试结果页面显示运行中的测试）
        task = self._tests.get(test_id, {})
        if task:
            self.result_service.save_test_result(task)
        if new_status in ("completed", "failed", "stopped"):
            # 终态后不再有人工交互：清掉待确认请求，否则停止后前端轮询
            # /tests/interactions/pending 仍会弹出一个永远无法成功的弹窗。
            pending = getattr(self, "_pending_interactions", None)
            if pending is not None:
                pending.pop(test_id, None)
            if task:
                task["finished_at"] = datetime.now()
                # 统计 passed/failed/skipped，并写入 duration_seconds/error，
                # 供 IDH/生产 flow 通过 TestInfo 直接读取。
                status = self.executor.get_status(test_id)
                results = status.get("results", []) if status else None
                if results:
                    task["steps"] = results
                self._apply_task_stats(task, new_status, results or None)
                # 记录 log 文件路径
                task.setdefault("extra_info", {})["aging_log"] = f"log/aging_{test_id}.log"
                task.setdefault("extra_info", {})["syslog_log"] = f"log/syslog_{test_id}.log"
                # 集群/手动路径的 SN claim 随测试结果收敛
                self._settle_identity_claim(
                    test_id, "passed" if new_status == "completed" else "failed")
                # 老化借号释放：只清 borrow_*，不改 SN 状态
                _tok = str((task.get("params") or {}).get("aging_borrow_token") or "")
                if _tok:
                    try:
                        from . import idh_service
                        idh_service.sn_pool_release(
                            str((task.get("params") or {}).get("aging_borrow_code") or ""),
                            str(task.get("serial_number") or ""),
                            _tok, reason="aging_done", test_type="aging")
                        logger.info(f"[{test_id}] 老化借号已释放")
                    except Exception as e:
                        logger.warning(f"[{test_id}] 老化借号释放失败（忽略）: {e}")
                    task.get("params", {}).pop("aging_borrow_token", None)
            self.result_service.save_test_result(task)
            # 额外落一份结果文件到「数据保存位置」（换机/清库后仍可带走）
            try:
                from .result_export import save_test_result as _export
                _export(task, self.executor.get_status(test_id))
            except Exception as _e:
                logger.warning(f"测试结果落盘失败: {_e}")
            # 清理 SSH/串口连接
            task = self._tests.get(test_id, {})
            context = task.get("_context", {})
            ssh_client = context.get("ssh_client")
            # 老化上传/启动失败或人工中断时可能还没到 monitor_aging，
            # 在释放 SSH 前补一次归档占位，保留步骤日志和现场。
            if task and new_status in ("failed", "stopped"):
                await self._archive_aging_if_missing(task, test_id, ssh_client)
            # SM13 生产 / SE13 接口测试结束（成功、失败、停止）恢复网络配置
            if task and self._needs_netplan_restore(task):
                netplan_ssh = ssh_client
                if netplan_ssh is not None and getattr(netplan_ssh, "is_aborted", False) is True:
                    netplan_ssh = None
                await self._restore_netplan_backup(task, test_id, netplan_ssh)
            if new_status == "stopped":
                await asyncio.to_thread(
                    self._cleanup_stopped_interface_files,
                    task, test_id, ssh_client)
            if ssh_client:
                # 不再用厂商 .bak 覆盖 netplan：SD 卡 sd-net-config 服务会在启动时
                # 根据 config.txt 生成 eth0 静态 IP，测试脚本只临时改 eth1 并自行恢复。
                # 用 .bak（DHCP 原厂配置）覆盖会导致 eth0 重新 DHCP，IP 变成 .55 等。
                ssh_client.close()
            if task.get("serial_port"):
                self.resource_pool.release_serial(task["serial_port"])
            # 归档/网络恢复/设备清理完成后才释放租约，避免清理期间被新测试抢占
            self._release_test_lease(test_id)
            # IDH 协同平台自动回填（可选）：先释放连接再后台执行，
            # 避免平台不可达时把资源释放拖到超时之后
            try:
                from .idh_service import auto_fill_on_complete
                # 生产流程（flow_manager）完成后会带任务级工单/产测码自行回填，
                # 这里跳过，避免同一结果在 IDH 历史里重复两条。
                if (task.get("params") or {}).get("source") == "production":
                    logger.info(f"[{test_id}] 生产流程任务，跳过 IDH 自动回填")
                else:
                    asyncio.create_task(asyncio.to_thread(auto_fill_on_complete, task))
            except Exception as _e:
                logger.warning(f"IDH 自动回填调度失败: {_e}")

    async def _on_log(self, test_id, level, source, message):
        # 先落内存环形缓冲：WebSocket 只推给当时已连接的客户端，Qt 控制台
        # 是轮询模式，需要能按 seq 增量补拉历史日志。
        buf = self._log_buffers.setdefault(test_id, [])
        seq = (buf[-1]["seq"] + 1) if buf else 1
        entry = {
            "seq": seq,
            "level": level,
            "source": source,
            "message": message,
            "timestamp": datetime.now().isoformat(),
        }
        buf.append(entry)
        if len(buf) > self.LOG_BUFFER_MAX:
            del buf[:len(buf) - self.LOG_BUFFER_MAX]

        # 落盘：服务重启或页面晚打开时仍能补拉历史日志
        try:
            with open(self._run_log_path(test_id), "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception as e:
            logger.warning(f"[{test_id}] 日志落盘失败: {e}")

        from ..api.ws import broadcast_to_test
        await broadcast_to_test(test_id, "log", {
            "level": level,
            "source": source,
            "message": message,
            "timestamp": entry["timestamp"],
        })

    # 每任务保留的日志条数上限，够覆盖一次接口测试全过程
    LOG_BUFFER_MAX = 2000
    _LOG_FILE_UNSAFE = re.compile(r"[^A-Za-z0-9_.-]+")

    def _run_log_path(self, test_id: str):
        from ..config import Config
        safe = self._LOG_FILE_UNSAFE.sub("_", str(test_id))[:120] or "test"
        Config.LOG_DIR.mkdir(parents=True, exist_ok=True)
        return Config.LOG_DIR / f"run_{safe}.jsonl"

    def _load_run_log_file(self, test_id: str) -> list[dict]:
        try:
            path = self._run_log_path(test_id)
            if not path.exists():
                return []
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except Exception as e:
            logger.warning(f"[{test_id}] 读取日志文件失败: {e}")
            return []
        out = []
        for line in lines[-self.LOG_BUFFER_MAX:]:
            try:
                item = json.loads(line)
            except Exception:
                continue
            if isinstance(item, dict) and "seq" in item:
                out.append(item)
        return out

    def get_logs(self, test_id: str, after_seq: int = 0, limit: int = 500):
        """按序号增量取日志，返回 (entries, 最新 seq)。

        内存缓冲优先（seq 连续）；页面首次打开/服务重启后缓冲为空时，
        回退到落盘的 run_<test_id>.jsonl 历史。
        """
        buf = self._log_buffers.get(test_id) or []
        disk = self._load_run_log_file(test_id) if (not buf or after_seq <= 0) else []
        pool = buf or disk
        latest = max(
            buf[-1]["seq"] if buf else 0,
            disk[-1]["seq"] if disk else 0,
        )
        if after_seq <= 0:
            entries = pool[-limit:]
        else:
            entries = [e for e in pool if int(e.get("seq") or 0) > after_seq][:limit]
            if not entries and disk and buf:
                entries = [e for e in disk
                           if int(e.get("seq") or 0) > after_seq][:limit]
        return entries, latest

    def _set_progress(self, test_id: str, data: dict):
        """更新测试任务的结构化进度（线程安全，可从步骤执行线程调用）。

        data 形如 {"upload": {"percent": 42, "sent": ..., "total": ...,
                              "attempt": 2, "phase": "transfer"}}；
        嵌套 dict 按段合并，避免覆盖同一段里的其它字段。
        每台设备的任务各自持有 progress，多设备并行互不影响。
        """
        task = self._tests.get(test_id)
        if not task or not isinstance(data, dict):
            return
        prog = task.setdefault("progress", {})
        for section, value in data.items():
            if isinstance(value, dict):
                current = prog.get(section)
                if isinstance(current, dict):
                    current.update(value)
                else:
                    prog[section] = dict(value)
            else:
                prog[section] = value

    def _on_log_sync_helper(self, test_id, level, source, message):
        """同步版本的日志回调（供线程池中的阻塞步骤使用）

        使用 asyncio.run_coroutine_threadsafe 将日志推送到 WebSocket，
        确保从任意线程都能安全地调度到主事件循环。
        """
        if self._loop is None:
            return
        asyncio.run_coroutine_threadsafe(
            self._on_log(test_id, level, source, message), self._loop
        )

    async def _on_interaction(self, test_id, step_name, message, dialog_type, timeout):
        """记录待人工确认请求，并推送 WebSocket（前端会轮询/推送后弹窗）"""
        payload = {
            "test_id": test_id,
            "step_name": step_name,
            "message": message,
            "dialog_type": dialog_type,
            "timeout": timeout,
            "created_at": datetime.now().isoformat(),
        }
        self._pending_interactions[test_id] = payload
        try:
            from ..api.ws import broadcast_to_test
            await broadcast_to_test(test_id, "interaction", payload)
        except Exception:
            pass

    def get_pending_interactions(self) -> list:
        """返回所有待人工确认请求"""
        return list(self._pending_interactions.values())
