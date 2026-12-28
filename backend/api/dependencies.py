"""共享依赖注入

提供全局单例，确保所有 API 模块使用同一个 TestManager 实例。
"""
from threading import Lock

from ..services.test_manager import TestManager
from ..services.resource_pool import ResourcePool
from ..services.config_service import ConfigService
from ..services.result_service import ResultService

_test_manager: TestManager = None
_manager_lock = Lock()


def get_test_manager() -> TestManager:
    """获取全局唯一的 TestManager 实例"""
    global _test_manager
    with _manager_lock:
        if _test_manager is None:
            _test_manager = TestManager(ResourcePool(), ConfigService(), ResultService())
        return _test_manager
