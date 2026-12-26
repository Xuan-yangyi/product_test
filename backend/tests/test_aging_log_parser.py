"""老化日志解析：SE13 温度/模块轮次。"""
from backend.services.log_parser import parse_loop_timing, parse_temperature


def test_temperature_parses_all_cr_separated_samples(tmp_path):
    samples = "\r".join(
        f"Aging: {i * 2}s  Temp: {36.0 + i * 0.1:.1f}°C" for i in range(26)
    )
    (tmp_path / "aging_t1.log").write_text(
        f"[2026-12-26T00:00:00] {samples}\r", encoding="utf-8")
    out = parse_temperature("t1", tmp_path)
    assert out["count"] == 26
    assert out["data"][0]["aging_sec"] == 0
    assert out["data"][-1]["aging_sec"] == 50


def test_loop_timing_exposes_se13_module_loops(tmp_path):
    (tmp_path / "aging_t2.log").write_text(
        "\x1b[32mAGING_PASS_TPU\x1b[0m: run loops: 3\n"
        "AGING_PASS_VPU_DECODER: run loops: 7\n"
        "AGING_PASS_ALL\n"
        "END elapsed=61s\n",
        encoding="utf-8")
    out = parse_loop_timing("t2", tmp_path)
    assert out["is_cv84x6"] is True
    assert out["module_loops"] == [
        {"module": "TPU", "loops": 3},
        {"module": "VPU_DECODER", "loops": 7},
    ]
    # SE13 暂无逐轮耗时，aging_loops 为空但模块轮次可用
    assert out["aging_loops"] == []


def test_loop_timing_parses_cpu_slash_hyphen_marker(tmp_path):
    (tmp_path / "aging_t3.log").write_text(
        "\x1b[32mAGING_PASS_cpu/stress-ng\x1b[0m: run loops: 5\n"
        "\x1b[32mAGING_PASS_TPU\x1b[0m: run loops: 3\n",
        encoding="utf-8")
    out = parse_loop_timing("t3", tmp_path)
    assert out["module_loops"] == [
        {"module": "TPU", "loops": 3},
        {"module": "cpu/stress-ng", "loops": 5},
    ]
