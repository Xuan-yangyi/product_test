"""芯片型号检测必须以 bm_version 为准，避免 SE13 的 show_ddr 误报 bm1688。"""
import backend.services.test_manager as tm


class FakeSSH:
    def __init__(self, bm_version: str, show_ddr: str):
        self.bm_version = bm_version
        self.show_ddr = show_ddr
        self.calls = []

    def exec_cmd(self, cmd, timeout=10, sudo=False, sudo_password=""):
        self.calls.append(cmd)
        if cmd.startswith("bm_version"):
            return (self.bm_version, "", 0)
        if cmd.startswith("show_ddr"):
            return (self.show_ddr, "", 0)
        return ("", "", 0)


def _manager():
    mgr = tm.TestManager.__new__(tm.TestManager)
    mgr._tests = {}
    return mgr


def _run(bm_version: str, show_ddr: str):
    mgr = _manager()
    task = {"serial_number": "SN1", "params": {"chip_model": "bm1688"},
            "extra_info": {}}
    mgr._tests["t1"] = task
    ssh = FakeSSH(bm_version, show_ddr)
    ctx = {"params": task["params"], "ssh_client": ssh, "serial_client": None}
    mgr._collect_device_info("t1", ctx)
    return task, ssh


def test_se13_bm_version_wins_over_show_ddr_misreport():
    task, ssh = _run("SophonSDK(CV84X6) 2.4\nsophon-soc-libsophon : 0.4.16\n",
                     "LP4 2R 2S  CHIP:bm1688  SIZE:0GB  DDR_WIDTH:64bit\n")
    assert task["params"]["chip_model"] == "cv84x6"
    assert task["extra_info"]["chip_model"] == "cv84x6"
    # 已经用 bm_version 识别，无需再跑 show_ddr
    assert not any(c.startswith("show_ddr") for c in ssh.calls)


def test_bm1688_detected_from_bm_version():
    task, _ = _run("SophonSDK(BM1688) 2.2\nsophon-soc-libsophon : 0.4.14\n",
                   "CHIP:bm1688\n")
    assert task["params"]["chip_model"] == "bm1688"


def test_show_ddr_fallback_when_bm_version_unknown():
    task, ssh = _run("unknown\n", "CHIP:cv186ah\n")
    assert task["params"]["chip_model"] == "cv186ah"
    assert any(c.startswith("show_ddr") for c in ssh.calls)
