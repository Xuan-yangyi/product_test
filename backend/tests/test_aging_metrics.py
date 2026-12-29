"""老化多指标采集（Phase 1）：解析 / 采样器 / API / 归档 / IDH 摘要。"""
import gzip
import json
import time
import zipfile
from pathlib import Path

import pytest

from backend.config import Config
from backend.services import aging_archive, aging_metrics, idh_service
from backend.services.aging_metrics import (
    MetricsSampler, build_sample_from_batch, cpu_util_from_stat,
    parse_bm_smi, parse_jpuinfo, parse_proc_stat, parse_vpuinfo,
    parse_thermal, query_metrics, metrics_summary_for_idh,
    MARK_THERMAL, MARK_FAN, MARK_CPUF, MARK_TPUF, MARK_VOLT,
    MARK_STAT, MARK_VPU, MARK_JPU, MARK_END,
)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    data = tmp_path / "data"
    log = tmp_path / "log"
    cfg = tmp_path / "cfg"
    for d in (data, log, cfg):
        d.mkdir()
    monkeypatch.setattr(Config, "DATA_DIR", data)
    monkeypatch.setattr(Config, "LOG_DIR", log)
    monkeypatch.setattr(Config, "CFG_DIR", cfg)
    monkeypatch.setattr(Config, "ATHENA2_ROOT", tmp_path)
    monkeypatch.setattr(aging_archive, "CONFIG_PATH", cfg / "aging_history.json")
    (cfg / "aging_history.json").write_text(json.dumps({
        "enabled": True, "archive_dir": "data/aging_archive",
        "min_free_mb": 0,
    }), encoding="utf-8")
    # 建表（web_test_records / aging_artifacts）
    from backend.services.result_service import ResultService
    ResultService()
    return tmp_path


VPU_SAMPLE = (
    '{"venc_coreid":0, "link_num":0, "usage(instant|long)":0%|0%, "fps":0, '
    '"hw_time_per_frame_avg":0, "hw_time_per_frame_cur":0, "status:IDLE", '
    '"ddr":"r=0.0 w=0.0 MB/s"}\n'
    '{"vdec_coreid":1, "link_num":0, "usage(instant|long)":0%|0%, "fps":0, '
    '"hw_time_per_frame_avg":0, "hw_time_per_frame_cur":0, "status:IDLE", '
    '"ddr":"r=0.0 w=0.0 MB/s"}\n'
    '{"vdec_coreid":2, "link_num":0, "usage(instant|long)":30%|20%, "fps":30, '
    '"hw_time_per_frame_avg":120, "hw_time_per_frame_cur":100, "status:ACTIVE", '
    '"ddr":"r=0.0 w=0.0 MB/s"}\n'
)

JPU_CORE = (
    '{"jpu_coreid":0, "instance_count":0, "usage(instant|long)":0%|0%, '
    '"ddr":"r=0.0 w=0.0 MB/s",\n'
    '{"jpu_coreid":1, "instance_count":0, "usage(instant|long)":0%|0%, '
    '"ddr":"r=0.0 w=0.0 MB/s",\n'
)

BM_SMI_SAMPLE = """Wed Nov 22 14:54:49 2023
+--------------------------------------------------------------------------------------------------+
| SDK Version:   0.4.16             Driver Version:  0.4.16                                        |
+---------------------------------------+----------------------------------------------------------+
|card  Name      Mode        SN         |TPU  boardT  chipT   TPU_P  TPU_V  ECC  CorrectN  Tpu-Util|
|12V_ATX  MaxP boardP Minclk Maxclk  Fan|Bus-ID      Status   Currclk   TPU_C   Ion-Usage          |
|                                       |        Vpp-Usage             Npu-Usage                   |
|=======================================+==========================================================|
| 0   84X6-SOC   SOC      N/A          | 0    N/A      0C     N/A     N/A  N/A    N/A          74% |
|   N/A   N/A   N/A   25M    2000M   N/A| N/A        Active   1900M       N/A     0MB/28414MB      |
|                                       |           0MB/ 4094MB            0MB/24320MB               |
+=======================================+==========================================================+
"""


def test_parse_vpuinfo():
    venc, vdec = parse_vpuinfo(VPU_SAMPLE)
    assert venc == {"fps": 0, "usage": 0, "hw_us": 0}
    assert vdec == [
        {"core": 1, "fps": 0, "usage": 0, "hw_us": 0},
        {"core": 2, "fps": 30, "usage": 30, "hw_us": 120},
    ]
    assert parse_vpuinfo("") == (None, None)


def test_parse_jpuinfo_empty_and_active():
    idle = parse_jpuinfo(JPU_CORE)
    assert idle == {"fps": 0, "dec_nr": 0, "usage": 0, "instances": 0}

    active = JPU_CORE + (
        '{"instance_id":0,"status":"DEC","res":"640x488","dec_nr":1110,'
        '"dec_err_nr":0,"fps":559}\n'
        '{"instance_id":1,"status":"IDLE","res":"0x0","dec_nr":0,'
        '"dec_err_nr":0,"fps":0}\n'
    )
    res = parse_jpuinfo(active)
    assert res["fps"] == 559
    assert res["dec_nr"] == 1110
    assert res["instances"] == 1
    assert parse_jpuinfo("") is None


def test_parse_bm_smi_tpu_util_last_snapshot():
    one = parse_bm_smi(BM_SMI_SAMPLE)
    assert one["tpu_util"] == 74
    assert one["currclk_mhz"] == 1900

    # 多快照取最后一个
    two = BM_SMI_SAMPLE.replace("74%", "12%") + BM_SMI_SAMPLE.replace("74%", "88%")
    assert parse_bm_smi(two)["tpu_util"] == 88
    # 无输出/解析失败 -> null
    assert parse_bm_smi("")["tpu_util"] is None
    assert parse_bm_smi("garbage")["tpu_util"] is None


def test_proc_stat_diff():
    prev = parse_proc_stat("cpu  100 0 100 800 0 0 0 0 0 0\ncpu0 1 2 3 4")
    cur = parse_proc_stat("cpu  150 0 150 850 0 0 0 0 0 0\ncpu0 1 2 3 4")
    assert prev == {"total": 1000, "idle": 800}
    assert cur == {"total": 1150, "idle": 850}
    assert cpu_util_from_stat(prev, cur) == 66.7
    assert cpu_util_from_stat(prev, prev) is None
    assert cpu_util_from_stat(None, cur) is None


def test_parse_thermal_and_missing_fallback():
    assert parse_thermal("53814\n52326\n49779\n") == [53.8, 52.3, 49.8]
    assert parse_thermal("53814\n") == [53.8, None, None]

    # 全空批处理：所有指标 null，missing 标记
    sample, cur = build_sample_from_batch("", elapsed_s=5)
    assert sample["thermal_c"] == [None, None, None]
    assert sample["fan_rpm"] is None
    assert sample["cpu_mhz"] is None
    assert sample["tpu_mhz"] is None
    assert sample["cpu_mv"] is None
    assert sample["tpu_mv"] is None
    assert sample["cpu_util"] is None
    assert sample["tpu_util"] is None
    assert sample["venc"] is None and sample["vdec"] is None and sample["jpu"] is None
    assert set(sample["missing"]) >= {
        "thermal_c", "fan_rpm", "cpu_mhz", "tpu_mhz", "cpu_mv",
        "tpu_mv", "cpu_util", "tpu_util", "venc", "vdec", "jpu"}
    assert cur is None


def _batch_text(thermal="53814\n52326\n49779", fan="2510", cpuf="2300",
                tpuf="1900", volt="930 mV (pmic=JWH63782)",
                stat="cpu  150 0 150 850 0 0 0 0 0 0",
                vpu=VPU_SAMPLE, jpu=JPU_CORE):
    return (f"{MARK_THERMAL}\n{thermal}\n{MARK_FAN}\n{fan}\n"
            f"{MARK_CPUF}\n{cpuf}\n{MARK_TPUF}\n{tpuf}\n"
            f"{MARK_VOLT}\n{volt}\n{MARK_STAT}\n{stat}\n"
            f"{MARK_VPU}\n{vpu}\n{MARK_JPU}\n{jpu}\n{MARK_END}\n")


def test_build_sample_full():
    text = _batch_text()
    prev = {"total": 1000, "idle": 800}
    sample, cur = build_sample_from_batch(
        text, elapsed_s=12, prev_stat=prev, tpu_util=74,
        ts="2026-12-29T08:00:00+08:00")
    assert sample["ts"] == "2026-12-29T08:00:00+08:00"
    assert sample["elapsed_s"] == 12
    assert sample["thermal_c"] == [53.8, 52.3, 49.8]
    assert sample["fan_rpm"] == 2510
    assert sample["cpu_mhz"] == 2300
    assert sample["tpu_mhz"] == 1900
    assert sample["cpu_mv"] == 930
    assert sample["tpu_mv"] == 930
    assert sample["cpu_util"] == 66.7
    assert sample["tpu_util"] == 74
    assert sample["venc"]["fps"] == 0
    assert sample["vdec"][1]["fps"] == 30
    assert sample["jpu"]["fps"] == 0
    assert sample["missing"] == []
    assert cur == {"total": 1150, "idle": 850}


def test_sampler_writes_jsonl_and_stops_on_ssh_error(env):
    class GoodSSH:
        def __init__(self):
            self.bm = 0

        def exec_cmd(self, cmd, timeout=30, sudo=False, sudo_password=""):
            if "bm-smi" in cmd:
                self.bm += 1
                return BM_SMI_SAMPLE, "", 0
            return _batch_text(), "", 0

    ssh = GoodSSH()
    s = MetricsSampler("t-sampler", ssh=ssh, log_dir=env / "log",
                       interval=0.5, bm_smi_interval=0.5)
    s.start()
    time.sleep(0.9)
    s.stop(timeout=1.0)
    rows = aging_metrics.load_samples("t-sampler", env / "log")
    assert len(rows) >= 1
    assert rows[0]["fan_rpm"] == 2510
    assert rows[0]["cpu_mhz"] == 2300
    assert rows[0]["tpu_util"] == 74
    assert not s.is_alive()

    # SSH 失败：跳过本轮，不抛异常
    class BadSSH:
        def exec_cmd(self, *a, **k):
            raise RuntimeError("ssh down")

    s2 = MetricsSampler("t-bad", ssh=BadSSH(), log_dir=env / "log",
                        interval=0.5)
    assert s2.sample_once() is None
    assert aging_metrics.load_samples("t-bad", env / "log") == []

    # SSH 返回空（超时）同样跳过
    class EmptySSH:
        def exec_cmd(self, *a, **k):
            return "", "timeout", -1

    s3 = MetricsSampler("t-empty", ssh=EmptySSH(), log_dir=env / "log")
    assert s3.sample_once() is None


def test_metrics_api_shape_and_downsample(client, env, monkeypatch):
    monkeypatch.setattr(Config, "LOG_DIR", env / "log")
    p = env / "log" / "aging_metrics_api1.jsonl"
    lines = []
    for i in range(5):
        lines.append(json.dumps({
            "ts": f"2026-12-29T08:00:0{i}+08:00",
            "elapsed_s": i * 5,
            "thermal_c": [50.0 + i, 49.0, 48.0],
            "fan_rpm": 2500 + i,
            "cpu_mhz": 2300, "tpu_mhz": 1900,
            "cpu_mv": 930, "tpu_mv": 930,
            "cpu_util": 10.0 + i,
            "tpu_util": 0 + i,
            "venc": {"fps": 0, "usage": 0, "hw_us": 0},
            "vdec": [{"core": 1, "fps": 30, "usage": 0, "hw_us": 0}],
            "jpu": {"fps": 559, "dec_nr": 1110, "usage": 52, "instances": 1},
            "missing": [],
        }, ensure_ascii=False))
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")

    r = client.get("/api/v1/tests/api1/metrics")
    assert r.status_code == 200
    body = r.json()
    assert body["test_id"] == "api1"
    assert body["count"] == 5
    assert len(body["data"]) == 5
    row = body["data"][0]
    for k in ("time", "thermal_c", "fan_rpm", "cpu_mhz", "tpu_mhz",
              "cpu_mv", "cpu_util", "tpu_util", "venc_fps", "vdec_fps",
              "jpu_fps"):
        assert k in row
    assert row["venc_fps"] == 0
    assert row["vdec_fps"] == 30.0
    assert row["jpu_fps"] == 559.0
    summ = body["summary"]
    assert summ["temp"]["max"] == 54.0
    assert summ["temp"]["last"] == 54.0
    assert summ["fan"]["min"] == 2500
    assert summ["cpu_mhz"] == {"min": 2300.0, "max": 2300.0}
    assert summ["tpu_mhz"] == {"min": 1900.0, "max": 1900.0}
    assert summ["cpu_util"]["max"] == 14.0
    assert summ["tpu_util"]["max"] == 4.0
    assert summ["vdec_fps"]["max"] == 30.0
    assert summ["jpu_fps"]["max"] == 559.0

    # 降采样：step 合并到桶；最多 1000 点
    r2 = client.get("/api/v1/tests/api1/metrics?step=10")
    b2 = r2.json()
    assert 1 <= b2["count"] <= 5
    r3 = client.get("/api/v1/tests/api1/metrics?from=2026-12-29T08:00:02%2B08:00")
    assert r3.json()["count"] == 3
    # 无文件 -> 空形状
    r4 = client.get("/api/v1/tests/nope/metrics")
    assert r4.status_code == 200
    assert r4.json()["data"] == [] and r4.json()["count"] == 0
    # 旧 /temperature 仍可用
    assert client.get("/api/v1/tests/api1/temperature").status_code == 200


def test_downsample_max_1000():
    samples = [{"ts": f"2026-12-29T08:00:{i:02d}+08:00"} for i in range(60)]
    out = aging_metrics._downsample(samples, None, max_points=10)
    assert len(out) == 10
    assert out[-1] is samples[-1]
    big = [{"i": i} for i in range(1500)]
    out2 = aging_metrics._downsample(big, None, max_points=1000)
    assert len(out2) <= 1000 and out2[-1] is big[-1]


def test_archive_includes_metrics_and_zip_summary(env):
    log = env / "log"
    (log / "aging_t9.log").write_text("AGING_PASS_ALL\nEND elapsed=60s\n",
                                      encoding="utf-8")
    (log / "aging_metrics_t9.jsonl").write_text(
        json.dumps({"ts": "2026-12-29T08:00:00+08:00", "thermal_c": [50.0],
                    "fan_rpm": 2510, "cpu_mhz": 2300, "tpu_mhz": 1900,
                    "cpu_mv": 930, "tpu_mv": 930, "cpu_util": 12.2,
                    "tpu_util": 74, "venc": {"fps": 30},
                    "vdec": [{"core": 1, "fps": 30}],
                    "jpu": {"fps": 559}, "missing": []}) + "\n",
        encoding="utf-8")
    res = aging_archive.archive_test("t9", task={
        "test_id": "t9", "status": "completed", "product_model": "SM13",
        "serial_number": "SN", "device_ip": "", "params": {
            "test_code": "AX4C35AZ", "wo_no": "WO1", "device_sn": "DSN1"}},
        device_ip="", full=False, upload_idh=False)
    assert res["state"] == "partial"  # 设备端采集失败（无 ssh）
    kinds = {a["kind"] for a in aging_archive.list_artifacts("t9")}
    assert "metrics" in kinds

    # zip summary 包含 metrics（aging_metrics.jsonl.gz）
    # 先建 record 并写入 archive_dir 到 DB 以便 zip_archive 找到
    from backend.services.result_service import ResultService
    rs = ResultService()
    rs.save_test_result({
        "test_id": "t9", "test_type": "se13_aging_test",
        "product_model": "SM13", "serial_number": "SN",
        "status": "completed", "params": {}, "device_ip": "",
    })
    aging_archive._update_record("t9", archive_dir=res["dir"])
    zp = aging_archive.zip_archive("t9", summary_only=True)
    try:
        with zipfile.ZipFile(zp) as zf:
            names = zf.namelist()
        assert any("aging_metrics" in n for n in names)
        assert any(n == "meta.json" for n in names)
    finally:
        zp.unlink(missing_ok=True)


def test_idh_body_includes_metrics_summary(monkeypatch, tmp_path):
    monkeypatch.setattr(idh_service.Config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(idh_service, "_load",
                        lambda: {"enabled": True, "base_url": "http://idh.test",
                                 "timeout": 5})
    archive_dir = tmp_path / "archive"
    archive_dir.mkdir()
    (archive_dir / "meta.json").write_text("{}", encoding="utf-8")
    metrics = tmp_path / "aging_metrics_t1.jsonl"
    metrics.write_text("\n".join(json.dumps({
        "ts": "2026-12-29T08:00:00+08:00",
        "thermal_c": [50.0, 55.0, 60.0],
        "fan_rpm": 3000,
        "cpu_mhz": 2300, "tpu_mhz": 1900,
        "cpu_util": 88.0, "tpu_util": 74.0,
        "venc": {"fps": 30}, "vdec": [{"core": 1, "fps": 60}],
        "jpu": {"fps": 559},
    }) for _ in range(3)) + "\n", encoding="utf-8")
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)

    detail = {
        "test_id": "t1", "test_code": "AX4C35AZ", "wo_no": "WO1",
        "serial_number": "SN1", "device_sn": "DSN1",
        "product_model": "SM13", "status": "completed",
        "module_summary": {"TPU": 9}, "fail_items": [],
        "ai_level": "PASS", "archive_state": "complete",
        "archive_dir": str(archive_dir),
    }
    monkeypatch.setattr(
        "backend.services.result_service.ResultService.get_test_detail",
        lambda self, tid: detail)
    monkeypatch.setattr(idh_service, "_aging_ai_summary", lambda tid: "")

    def fake_zip(test_id, summary_only=False):
        p = tmp_path / f"{test_id}.zip"
        p.write_bytes(b"PK")
        return p
    monkeypatch.setattr(aging_archive, "zip_archive", fake_zip)

    captured = {}

    def fake_request(cfg, method, path, body=None):
        captured["body"] = body
        return {"code": 0, "data": {"history_id": "h1"}}

    class FakeResp:
        status_code = 200
        text = ""

        def json(self):
            return {"code": 0, "data": {"url": "http://idh.test/u.zip"}}

    class FakeClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def post(self, *a, **k):
            return FakeResp()

    monkeypatch.setattr(idh_service, "_request", fake_request)
    monkeypatch.setattr(idh_service.httpx, "Client", FakeClient)
    res = idh_service.upload_aging_history("t1", full=False)
    assert res["ok"] is True
    ms = captured["body"]["module_summary"]
    assert ms["TPU"] == 9
    assert ms["metrics"] == {
        "samples": 3,
        "temp_max": 60.0,
        "fan_rpm_max": 3000.0,
        "cpu_mhz_max": 2300.0,
        "tpu_mhz_max": 1900.0,
        "cpu_util_max": 88.0,
        "tpu_util_max": 74.0,
        "venc_fps_max": 30.0,
        "vdec_fps_max": 60.0,
        "jpu_fps_max": 559.0,
    }


def test_metrics_summary_from_archive_when_log_missing(tmp_path):
    """log 已清理但归档内有 aging_metrics.jsonl.gz 时仍能生成摘要。"""
    archive = tmp_path / "arch"
    archive.mkdir()
    gz = archive / "aging_metrics.jsonl.gz"
    with gzip.open(gz, "wt", encoding="utf-8") as f:
        f.write(json.dumps({"thermal_c": [42.0], "fan_rpm": 2000,
                            "cpu_mhz": 2300, "tpu_mhz": 1900,
                            "cpu_util": 5.0, "tpu_util": 0,
                            "venc": {"fps": 0}, "vdec": [], "jpu": {"fps": 0}})
                + "\n")
    summ = metrics_summary_for_idh("missing-log", log_dir=tmp_path / "emptylog",
                                   archive_dir=str(archive))
    assert summ["samples"] == 1
    assert summ["temp_max"] == 42.0
    assert summ["fan_rpm_max"] == 2000.0
    assert summ["vdec_fps_max"] is None

def test_monitor_aging_starts_and_stops_sampler_before_archive(monkeypatch, tmp_path):
    """monitor_aging 启动 sampler；终态先 stop（flush）再 archive_test。"""
    monkeypatch.setattr(Config, "LOG_DIR", tmp_path)
    from backend.services.config_service import ConfigService
    from backend.services import config_service as cs

    events = []

    class FakeSampler:
        def __init__(self, test_id, ssh_getter=None, on_log=None, **kw):
            self.test_id = test_id
            events.append(("start", test_id))

        def start(self):
            pass

        def stop(self, timeout=2.0):
            events.append(("stop", self.test_id))

    class EndSSH:
        is_connected = True

        def exec_cmd(self, cmd, timeout=30, sudo=False, sudo_password=""):
            if "tail -c +" in cmd:
                return "AGING_PASS_ALL\nEND elapsed=60s\n", "", 0
            if "stat -c%s /data/aging.log" in cmd:
                return "0\n", "", 0
            return "", "", 0

    def fake_archive(test_id, task=None, ssh=None, device_ip="", full=False):
        events.append(("archive", test_id))
        return {"state": "complete"}

    monkeypatch.setattr(aging_metrics, "MetricsSampler", FakeSampler)
    monkeypatch.setattr(aging_archive, "archive_test", fake_archive)
    svc = ConfigService()
    task = {"test_type": "se13_aging_test", "product_model": "SM13",
            "params": {"aging_time": 60, "device_sn": "SN"}}
    step = next(s for s in svc.build_test_steps("se13_aging_test", "SM13", task)
                if s.name == "monitor_aging")
    context = {"ssh_client": EndSSH(), "device_ip": "192.168.1.9",
               "test_id": "t-order", "params": task["params"]}
    assert step.execute(context) is True
    names = [e[0] for e in events]
    assert names == ["start", "stop", "archive"]

