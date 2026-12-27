"""返工功能开关（``rework.enabled``）。

设计文档第 11 节：返工功能默认关闭，验证后由现场在
``cfg/rework_config.json`` 写 ``{"enabled": true}`` 开启；关闭时平台拒绝
创建返工任务，现场仍按生产流程运行，DB 新列保留但不影响旧逻辑。

只做“创建入口”级开关：已存在的任务不受影响，避免开关切换把在测板子
中途停掉；回滚时先停任务再关开关。
"""
from __future__ import annotations

import json
import logging

from ..config import Config

logger = logging.getLogger(__name__)

CONFIG_PATH = Config.CFG_DIR / "rework_config.json"


def rework_enabled() -> bool:
    """返工开关；文件缺失/非法/读失败均按关闭处理（fail-closed）。"""
    try:
        raw = CONFIG_PATH.read_text(encoding="utf-8")
    except FileNotFoundError:
        return False
    except OSError as exc:
        logger.warning("读取返工开关失败，按关闭处理：%s", exc)
        return False
    try:
        data = json.loads(raw or "{}")
    except json.JSONDecodeError:
        logger.warning("返工开关 JSON 非法，按关闭处理：%s", CONFIG_PATH)
        return False
    return isinstance(data, dict) and data.get("enabled") is True
