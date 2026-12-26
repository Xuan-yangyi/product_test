"""模块日志路径按芯片分流。"""
from backend.api.cluster_api import (
    CV84X6_MODULE_LOGS,
    _is_cv84x6_task,
    _module_log_path,
)


def test_cv84x6_module_paths():
    assert _module_log_path("tpu", "cv84x6") == \
        "/data/cv84x6_soc_aging/results/0/tpu/bmrt_test.log"
    assert _module_log_path("vpu_dec", "cv84x6") == \
        "/data/cv84x6_soc_aging/results/0/vpu/bm_test.log"
    assert _module_log_path("vpss_csc", "cv84x6") == \
        "/data/cv84x6_soc_aging/results/0/vpss/test_vpss_random_thread.log"
    assert _module_log_path("cpu", "cv84x6") == \
        "/data/cv84x6_soc_aging/results/0/cpu/stress-ng.log"
    assert set(CV84X6_MODULE_LOGS) >= {
        "cpu", "tpu", "vpu_dec", "vpu_enc", "jpu",
        "vpss_convertto", "vpss_csc",
    }


def test_se9_module_path_kept():
    assert _module_log_path("tpu", "") == "/data/soc_aging/result/aging_tpu.log"


def test_cv84x6_task_detection():
    assert _is_cv84x6_task({"product_model": "SE13"}) is True
    assert _is_cv84x6_task({"product_model": "SM13"}) is True
    assert _is_cv84x6_task({"params": {"chip_model": "cv84x6"}}) is True
    assert _is_cv84x6_task({"product_model": "SE9"}) is False
