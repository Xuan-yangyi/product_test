"""老化结构化分析：结论分级与证据。"""
from backend.services.aging_analysis import analyze_aging

CLEAN_LOG = """\
Aging: 10s  Temp: 36.2°C
AGING_PASS_TPU: run loops: 10
Aging: 20s  Temp: 37.0°C
AGING_PASS_VPU_DECODER: run loops: 20
AGING_PASS_VPU_ENCODER: run loops: 20
AGING_PASS_JPU: run loops: 20
AGING_PASS_VPSS_CSC: run loops: 20
AGING_PASS_VPSS_CONVERTTO: run loops: 20
Aging: 30s  Temp: 37.8°C
AGING_PASS_CPU: run loops: 20
AGING_PASS_ALL
END elapsed=600s
"""


def _write(tmp_path, test_id, text):
    (tmp_path / f"aging_{test_id}.log").write_text(text, encoding="utf-8")


def _task(status="completed", aging_time=600, steps=None):
    return {
        "status": status,
        "device_ip": "10.80.40.55",
        "product_model": "SE13",
        "serial_number": "HQDZTE0BFABBE0000",
        "params": {"aging_time": aging_time},
        "steps": steps or [
            {"step_name": "monitor_aging", "result": "pass"},
            {"step_name": "remove_aging_files", "result": "pass"},
        ],
    }


def test_clean_pass(tmp_path):
    _write(tmp_path, "t1", CLEAN_LOG)
    res = analyze_aging("t1", log_dir=tmp_path, task=_task())
    assert res["level"] == "PASS"
    assert res["facts"]["pass_all"] is True
    assert res["facts"]["temperature"]["max"] == 37.8
    assert len(res["facts"]["module_passes"]) == 7
    assert res["facts"]["missing_modules"] == []


def test_pass_all_with_result_integrity_errors_is_risk(tmp_path):
    log = ("Aging: 10s Temp: 36.0°C\n"
           "mkdir: cannot create directory 'results': No such file or directory\n"
           "results/0/tpu/bmrt_test.log: No such file or directory\n"
           "AGING_PASS_VPU_DECODER: run loops: 2\n"
           "AGING_PASS_ALL\nEND elapsed=62s\n")
    _write(tmp_path, "t2", log)
    res = analyze_aging("t2", log_dir=tmp_path, task=_task(aging_time=300))
    assert res["level"] == "PASS_WITH_RISK"
    assert res["facts"]["integrity_errors"]
    assert any("PASS_ALL" in h and "不能完全信任" in h for h in res["hints"])


def test_fail_marker_is_fail(tmp_path):
    log = ("Aging: 10s Temp: 40.0°C\n"
           "AGING_FAIL_VPU: loop failed\n"
           "END elapsed=120s\n")
    _write(tmp_path, "t3", log)
    res = analyze_aging("t3", log_dir=tmp_path,
                        task=_task(status="failed", aging_time=300))
    assert res["level"] == "FAIL"
    assert "VPU" in ",".join(res["facts"]["module_fail_markers"])


def test_high_temperature_downgrades_pass(tmp_path):
    log = CLEAN_LOG.replace("37.8", "80.1")
    _write(tmp_path, "t4", log)
    res = analyze_aging("t4", log_dir=tmp_path, task=_task())
    assert res["level"] == "PASS_WITH_RISK"
    assert any("高温" in h for h in res["hints"])


def test_completed_without_pass_all_is_inconclusive(tmp_path):
    _write(tmp_path, "t5", "Aging: 10s Temp: 36.0°C\n")
    res = analyze_aging("t5", log_dir=tmp_path, task=_task())
    assert res["level"] == "INCONCLUSIVE"


def test_cleanup_failed_after_pass_all_is_risk(tmp_path):
    _write(tmp_path, "t6", CLEAN_LOG)
    task = _task(status="failed", steps=[
        {"step_name": "monitor_aging", "result": "pass"},
        {"step_name": "remove_aging_files", "result": "fail"},
    ])
    res = analyze_aging("t6", log_dir=tmp_path, task=task)
    assert res["level"] == "PASS_WITH_RISK"
    assert "remove_aging_files" in res["facts"]["failed_steps"]
    assert any("不是老化程序失败" in h for h in res["hints"])


def test_missing_log_is_inconclusive(tmp_path):
    res = analyze_aging("t7", log_dir=tmp_path, task=_task())
    assert res["level"] == "INCONCLUSIVE"
    assert res["facts"]["aging_log_exists"] is False


def test_pass_all_with_missing_modules_is_not_pass(tmp_path):
    # 4889c9f2-0fe 实测：60s 只完成 TPU/VPU_DECODER/VPU_ENCODER
    log = ("Aging: 2s Temp: 36.4°C\r"
           "AGING_PASS_VPU_DECODER: run loops: 1\r"
           "AGING_PASS_TPU: run loops: 1\r"
           "AGING_PASS_VPU_ENCODER: run loops: 1\r"
           "AGING_PASS_ALL\rEND elapsed=61s\r")
    _write(tmp_path, "t8", log)
    res = analyze_aging("t8", log_dir=tmp_path, task=_task(aging_time=60))
    assert res["level"] == "INCONCLUSIVE"
    assert set(res["facts"]["missing_modules"]) >= {
        "cpu/stress-ng", "vpss/test_vpss_random_thread",
        "vpss/test_vpss_convert_to_thread", "jpu/jpumulti",
    }
    assert any("缺少期望模块" in h for h in res["hints"])
    assert any("aging_time=60s" in h for h in res["hints"])


def test_short_aging_time_downgrades_pass(tmp_path):
    _write(tmp_path, "t9", CLEAN_LOG)
    res = analyze_aging("t9", log_dir=tmp_path, task=_task(aging_time=60))
    assert res["level"] == "PASS_WITH_RISK"
    assert any("低于 cv84x6 建议下限" in h for h in res["hints"])


def test_cpu_slash_hyphen_marker_counts_as_cpu(tmp_path):
    log = CLEAN_LOG.replace("AGING_PASS_CPU: run loops: 20",
                            "AGING_PASS_cpu/stress-ng: run loops: 20")
    _write(tmp_path, "t10", log)
    res = analyze_aging("t10", log_dir=tmp_path, task=_task())
    assert res["level"] == "PASS"
    assert res["facts"]["missing_modules"] == []
    assert "cpu/stress-ng" in res["facts"]["module_passes"]


def test_pass_all_full_modules_short_elapsed_is_risk(tmp_path):
    """PASS_ALL + 7 模块，但 END elapsed 远小于 aging_time → 风险。"""
    log = CLEAN_LOG.replace("END elapsed=600s", "END elapsed=200s")
    _write(tmp_path, "t-short", log)

    res = analyze_aging("t-short", log_dir=tmp_path,
                        task=_task(aging_time=600))

    assert res["level"] == "PASS_WITH_RISK"
    assert any("小于配置 aging_time" in h for h in res["hints"])


def test_pass_all_with_oom_kill_is_risk(tmp_path):
    """PASS_ALL 但日志含 OOM Killed process → 风险，不是 PASS。"""
    log = CLEAN_LOG.replace(
        "AGING_PASS_ALL",
        "Out of memory: Killed process 1234 (bmrt_test) total-vm:1024kB\n"
        "AGING_PASS_ALL")
    _write(tmp_path, "t-oom", log)

    res = analyze_aging("t-oom", log_dir=tmp_path, task=_task(aging_time=300))

    assert res["level"] == "PASS_WITH_RISK"
    assert any("Out of memory" in h or "严重错误" in h for h in res["hints"])


def test_appended_normal_runs_still_pass(tmp_path):
    """多次追加正常 run 不能误判为风险。"""
    normal = CLEAN_LOG.replace("END elapsed=600s", "END elapsed=600s")
    log = normal + "\n" + normal
    _write(tmp_path, "t-append", log)

    res = analyze_aging("t-append", log_dir=tmp_path,
                        task=_task(aging_time=600))

    assert res["level"] == "PASS"
    assert res["facts"]["end_elapsed_seconds"] == 600
