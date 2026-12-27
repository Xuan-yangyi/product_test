"""集群老化管理器

管理集群老化测试：一个集群包含多台设备，每台设备独立的子测试。
支持创建、启动、停止、查询集群状态，以及持久化。
"""
import asyncio
import json
import logging
import shutil
import uuid
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Dict, Optional, List
from ..config import Config
from . import log_parser

logger = logging.getLogger(__name__)

# 持久化文件路径
RUNTIME_DIR = Config.CFG_DIR / "runtime"

# 日志尾部读取上限（与 ai_service 保持一致）
LOG_TAIL_BYTES = 64 * 1024
_TERMINAL = {"completed", "failed", "stopped"}


def _read_tail_lines(path, max_bytes: int = LOG_TAIL_BYTES) -> list:
    """只读取文件尾部 max_bytes 并按行返回，避免大日志整个读入内存"""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - max_bytes))
            data = f.read()
        text = data.decode("utf-8", errors="ignore")
        lines = text.splitlines()
        # 从中间截断时首行可能不完整，丢弃
        if size > max_bytes and lines:
            lines = lines[1:]
        return lines
    except Exception:
        return []


class ClusterManager:
    """集群老化管理器

    管理多个设备的集群老化测试。
    每个设备独立的 SSH 连接、独立的测试步骤、独立的日志。
    支持持久化到磁盘，后端重启后可恢复。
    """

    def __init__(self, test_manager):
        self._test_manager = test_manager
        self._clusters: Dict[str, dict] = {}
        self._load_from_disk()
        # 将内存中已有的运行中测试同步到 SQLite（确保测试结果页面能看到）
        self._test_manager.sync_running_to_db()
        # 清理 SQLite 中残留的 running 记录（测试已不在内存中 → 标记为 interrupted）
        active_ids = set(self._test_manager._tests.keys())
        self._test_manager.result_service.clean_stale_running_records(active_ids)

    async def create_cluster(self, test_type: str, product_model: str,
                             devices: List[dict], write_oem: bool = False,
                             oem_profile: str = None) -> dict:
        """创建集群老化测试

        Args:
            test_type: 测试类型（如 se9_aging_test）
            product_model: 产品型号
            devices: 设备列表 [{"ip": "10.80.40.36", "params": {"loop": 10, "reboot": 3}}]
            write_oem: 是否写入 OEM 信息

        Returns:
            cluster 信息字典
        """
        # 重复检测：检查是否有设备已在运行中或中断的集群中
        devices = [dict(d, ip=str(d.get("ip") or "").strip()) for d in devices]
        new_ips = {d["ip"] for d in devices}
        if not new_ips or "" in new_ips or len(new_ips) != len(devices):
            raise ValueError("设备列表不能为空，设备地址不能为空或重复")
        conflicts = self._find_conflicts(new_ips)
        if conflicts:
            conflict_ips = [c[0] for c in conflicts]
            raise ValueError(f"以下设备已有进行中的测试，请先停止或删除: {', '.join(conflict_ips)}")

        cluster_id = str(uuid.uuid4())[:12]
        sub_tests = []

        for device in devices:
            device_params = dict(device.get("params") or {})
            logger.info(f"创建集群节点: ip={device.get('ip')}, params={device_params}")
            if write_oem:
                device_params["write_oem"] = True
            if oem_profile:
                device_params["oem_profile"] = oem_profile

            task = await self._test_manager.create_test(
                test_type=test_type,
                product_model=product_model,
                device_ip=device["ip"],
                device_count=1,
                params=device_params,
                cluster_id=cluster_id,
            )
            sub_tests.append({
                "test_id": task["test_id"],
                "device_ip": device["ip"],
                "params": device_params,
            })

        self._clusters[cluster_id] = {
            "cluster_id": cluster_id,
            "test_type": test_type,
            "product_model": product_model,
            "status": "pending",
            "sub_tests": sub_tests,
            "created_at": datetime.now().isoformat(),
        }

        logger.info(f"创建集群: {cluster_id}, {len(sub_tests)} 台设备")
        self._save_to_disk()
        return self._clusters[cluster_id]

    async def start_cluster(self, cluster_id: str):
        """启动集群中所有子测试"""
        cluster = self._clusters.get(cluster_id)
        if not cluster:
            raise ValueError(f"集群不存在: {cluster_id}")

        if cluster["status"] != "pending":
            raise ValueError(f"只能启动待执行的集群，当前状态: {cluster['status']}")
        await self._start_nodes(cluster, resume=False)

    async def _start_nodes(self, cluster: dict, resume: bool):
        cid = cluster["cluster_id"]
        aging = "aging" in cluster["test_type"]
        pending = [n for n in cluster["sub_tests"] if n.get("status") not in _TERMINAL]
        if resume and aging and any(not n.get("monitor_source") for n in pending):
            raise ValueError("缺少老化启动成功记录，无法恢复监控。请核对设备后清除中断集群")
        cluster["status"] = "running"
        self._save_to_disk()

        for sub in pending:
            # 连接期间可能收到停止或删除，不能继续启动下一台。
            if self._clusters.get(cid) is not cluster or cluster["status"] != "running":
                return
            try:
                if resume:
                    task = await self._test_manager.create_test(
                        test_type=cluster["test_type"], product_model=cluster["product_model"],
                        device_ip=sub["device_ip"], params=dict(sub.get("params") or {}),
                        cluster_id=cid, resume_aging=aging)
                    if aging:
                        task["_aging_log_start"] = sub.get("aging_log_start")
                    sub["test_id"] = task["test_id"]
                    sub.pop("error_message", None)
                    sub["status"] = "pending"
                    self._save_to_disk()
                await self._test_manager.start_test(sub["test_id"])
                logger.info(f"集群节点启动: {sub['device_ip']} -> {sub['test_id']}")
            except Exception as e:
                if self._clusters.get(cid) is not cluster or cluster["status"] != "running":
                    return
                logger.error(f"集群节点启动失败 {sub['device_ip']}: {e}")
                sub.update(status="failed", error_message=str(e))
                self._test_manager.mark_test_failed(sub["test_id"], str(e))

        if self._clusters.get(cid) is cluster:
            self.get_cluster_status(cid)

    async def stop_cluster(self, cluster_id: str):
        """停止集群中所有子测试"""
        cluster = self._clusters.get(cluster_id)
        if not cluster:
            raise ValueError(f"集群不存在: {cluster_id}")

        if cluster["status"] in _TERMINAL:
            return
        cluster["status"] = "stopped"
        for sub in cluster["sub_tests"]:
            try:
                await self._test_manager.stop_test(sub["test_id"])
            except Exception as e:
                logger.error(f"停止节点失败 {sub['device_ip']}: {e}")

        self._save_to_disk()

    def get_cluster(self, cluster_id: str) -> Optional[dict]:
        """获取集群信息"""
        return self._clusters.get(cluster_id)

    async def delete_cluster(self, cluster_id: str):
        """删除集群及其所有子测试"""
        cluster = self._clusters.pop(cluster_id, None)
        if not cluster:
            raise ValueError(f"集群不存在: {cluster_id}")
        for sub in cluster.get("sub_tests", []):
            try:
                await self._test_manager.stop_test(sub["test_id"])
            except Exception as e:
                logger.warning(f"停止子测试失败 {sub.get('test_id')}: {e}")
        logger.info(f"集群已删除: {cluster_id}")
        self._save_to_disk()

    def get_cluster_status(self, cluster_id: str) -> dict:
        """获取集群状态，聚合所有子测试进度"""
        cluster = self._clusters.get(cluster_id)
        if not cluster:
            raise ValueError(f"集群不存在: {cluster_id}")

        nodes = []
        completed_count = failed_count = running_count = stopped_count = 0

        for sub in cluster["sub_tests"]:
            task = self._test_manager.get_test(sub["test_id"]) or {}
            status = task.get("status") or sub.get("status", "interrupted")
            if cluster["status"] == "stopped" and status not in _TERMINAL:
                status = "stopped"

            if status in ("running", "paused"):
                running_count += 1
            elif status == "completed":
                completed_count += 1
            elif status == "failed":
                failed_count += 1
            elif status == "stopped":
                stopped_count += 1

            loop_completed = 0
            try:
                total_loop = int(sub.get("params", {}).get("loop") or 0)
            except (TypeError, ValueError):
                total_loop = 0
            current_temp = None
            # 不依赖步骤完成回调，长时间运行的监控也需要展示实时温度。
            if "aging" in cluster["test_type"]:
                log_file = Config.LOG_DIR / f"aging_{sub['test_id']}.log"
                for line in reversed(_read_tail_lines(log_file)):
                    line = log_parser.RE_ANSI.sub("", line)
                    if current_temp is None:
                        if match := log_parser.RE_TEMP_LINE_SE13.search(line):
                            current_temp = float(match.group(2))
                        elif match := re.search(r"chip temp: (\d+)", line):
                            current_temp = round(int(match.group(1)) / 1000.0, 1)
                    if not loop_completed:
                        match = log_parser.RE_LOOP_DONE.search(line) or log_parser.RE_LOOP_PASS.search(line)
                        if match:
                            loop_completed = int(match.group(1))
                    if current_temp is not None and (loop_completed or not total_loop):
                        break
            loop_progress = min(100, loop_completed * 100 // total_loop) if total_loop > 0 else 0

            nodes.append({
                "test_id": sub["test_id"],
                "device_ip": sub["device_ip"],
                "status": status,
                "error_message": sub.get("error_message", "") or task.get("error_message", ""),
                "current_step": task.get("current_step", 0),
                "total_steps": task.get("total_steps", 0),
                "params": sub.get("params", {}),
                "steps": task.get("steps", []),
                "loop_progress": loop_progress,
                "loop_completed": loop_completed,
                "current_temp": current_temp,
            })

        # 更新集群整体状态
        total = len(cluster["sub_tests"])
        old_status = cluster.get("status")
        if old_status not in _TERMINAL and completed_count + failed_count + stopped_count == total:
            if failed_count:
                cluster["status"] = "failed"
            elif stopped_count:
                cluster["status"] = "stopped"
            else:
                cluster["status"] = "completed"

        # 状态变更时持久化并记录日志
        if cluster["status"] != old_status:
            logger.info(
                f"集群状态变更: {cluster_id} {old_status} -> {cluster['status']} "
                f"(运行:{running_count} 完成:{completed_count} 失败:{failed_count}/{total})"
            )
            if cluster["status"] in ("completed", "failed"):
                logger.info(f"集群已结束: {cluster_id} -> {cluster['status']}")
            self._save_to_disk()

        return {
            "cluster_id": cluster_id,
            "test_type": cluster["test_type"],
            "product_model": cluster["product_model"],
            "status": cluster["status"],
            "created_at": cluster["created_at"],
            "nodes": nodes,
            "summary": {
                "total": total,
                "completed": completed_count,
                "failed": failed_count,
                "running": running_count,
                "stopped": stopped_count,
            },
        }

    def get_all_clusters(self) -> list:
        """获取所有集群列表（按创建时间倒序）"""
        clusters = [
            {
                "cluster_id": cid,
                "test_type": c["test_type"],
                "product_model": c["product_model"],
                "status": c["status"],
                "node_count": len(c.get("sub_tests", [])),
                "created_at": c["created_at"],
            }
            for cid, c in self._clusters.items()
        ]
        clusters.sort(key=lambda x: x["created_at"], reverse=True)
        return clusters

    async def resume_cluster(self, cluster_id: str):
        """老化仅接回监控，接口测试重新执行未结束的节点。"""
        cluster = self._clusters.get(cluster_id)
        if not cluster:
            raise ValueError(f"集群不存在: {cluster_id}")
        if cluster["status"] != "interrupted":
            raise ValueError(f"只能恢复「中断」状态的集群，当前状态: {cluster['status']}")
        await self._start_nodes(cluster, resume=True)

    def _find_conflicts(self, new_ips: set) -> list:
        """查找与给定 IP 冲突的正在运行/中断的集群设备"""
        conflicts = []
        for cid, c in self._clusters.items():
            # 没有客户端轮询时，集群可能还没汇总最后一个节点的终态。
            if c["status"] == "running" and any(
                    n.get("device_ip") in new_ips for n in c.get("sub_tests", [])):
                self.get_cluster_status(cid)
            if c["status"] in ("running", "interrupted", "pending"):
                for sub in c.get("sub_tests", []):
                    ip = sub.get("device_ip", "")
                    if ip and ip in new_ips:
                        conflicts.append((ip, cid, c["status"]))
        return conflicts

    def _save_to_disk(self):
        """将集群状态持久化到磁盘"""
        try:
            os.makedirs(RUNTIME_DIR, exist_ok=True)
            persistable = []
            for cid, c in self._clusters.items():
                # 只持久化 running 和 interrupted 状态的集群
                if c["status"] in ("running", "interrupted", "pending"):
                    persistable.append({
                        "cluster_id": cid,
                        "test_type": c["test_type"],
                        "product_model": c["product_model"],
                        "status": c["status"],
                        "sub_tests": c.get("sub_tests", []),
                        "created_at": c["created_at"],
                    })
            file_path = RUNTIME_DIR / "clusters.json"
            if persistable:
                # 原子写入：先写临时文件，保留 .bak，再 os.replace 替换
                tmp_path = Path(str(file_path) + ".tmp")
                with open(tmp_path, "w") as f:
                    json.dump(persistable, f, indent=2, ensure_ascii=False)
                    f.flush()
                    try:
                        os.fsync(f.fileno())
                    except OSError:
                        pass
                if file_path.exists():
                    try:
                        shutil.copy2(str(file_path), str(file_path) + ".bak")
                    except Exception as e:
                        logger.warning(f"备份 clusters.json 失败: {e}")
                os.replace(str(tmp_path), str(file_path))
                logger.debug(f"集群状态已持久化: {len(persistable)} 个集群")
            else:
                # 无活跃集群时删除文件
                if file_path.exists():
                    file_path.unlink()
        except Exception as e:
            logger.error(f"集群持久化失败: {e}")

    def _load_from_disk(self):
        """从磁盘恢复集群状态（后端重启时调用）"""
        file_path = RUNTIME_DIR / "clusters.json"
        if not file_path.exists():
            return

        try:
            with open(file_path, "r") as f:
                data = json.load(f)
            for c in data:
                # SSH 连接和 executor 线程已随进程终止而断开，标记为 interrupted
                c["status"] = "interrupted"
                for sub in c.get("sub_tests", []):
                    record = self._test_manager.result_service.get_test_detail(sub["test_id"]) or {}
                    state = record.get("status") or sub.get("status")
                    sub["status"] = state if state in _TERMINAL else "interrupted"
                    steps = record.get("steps") or []
                    if any(s["result"] == "fail" for s in steps):
                        sub.pop("monitor_source", None)
                    elif any(s["step_name"] == "run_aging_test" and s["result"] == "pass" for s in steps):
                        sub["monitor_source"] = sub["test_id"]
                        sub["aging_log_start"] = (record.get("extra_info") or {}).get("aging_log_start")
                self._clusters[c["cluster_id"]] = c
            logger.info(f"从磁盘恢复 {len(data)} 个集群（状态已标记为 interrupted）")
        except Exception as e:
            logger.warning(f"集群恢复失败: {e}")
