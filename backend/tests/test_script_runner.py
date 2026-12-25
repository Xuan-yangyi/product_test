"""ScriptRunner：测试目录缺失、SD 卡判定等回归测试。"""
from backend.engine.script_runner import ScriptRunner


class _FakeSSH:
    def __init__(self, output="", stderr="", code=0):
        self.cmd = ""
        self.output = output
        self.stderr = stderr
        self.code = code

    def exec_cmd(self, cmd, timeout=None, sudo=False, sudo_password=""):
        self.cmd = cmd
        return self.output, self.stderr, self.code


def test_missing_data_dir_has_explicit_error(mocker):
    runner = ScriptRunner("se13_interface_test")
    mocker.patch.object(runner, "get_test_cases", return_value={
        "PHOENIX": {
            "cmd": "./test_phoenix.sh",
            "pass_flag": "QA_PASS_PHOENIX",
            "fail_flag": "QA_FAIL_PHOENIX",
            "timeout": 30,
            "sudo": False,
            "sudo_password": "",
        }
    })
    ssh = _FakeSSH(stderr="QA_FAIL_PHOENIX: 测试目录 /data/SE13_test_files 不存在", code=1)

    res = runner.run_ssh(ssh, "phoenix_check")

    assert res["result"] == "fail"
    # 命令必须先检查目录，并提示 upload_test_files
    assert "[ ! -d /data/SE13_test_files ]" in ssh.cmd
    assert "upload_test_files 未执行或失败" in ssh.cmd
    assert "cd /data/SE13_test_files && ./test_phoenix.sh" in ssh.cmd


def test_se13_sdcard_uses_unique_pass_fail_flags():
    """SD 卡不能用通用 OK/FAIL，否则任意 OK 输出都会假通过。"""
    case = ScriptRunner("se13_interface_test").get_test_cases()["SDCARD"]
    assert case["pass_flag"] == "QA_PASS_SDCARD"
    assert case["fail_flag"] == "QA_FAIL_SDCARD"


def test_se13_sdcard_generic_ok_does_not_pass():
    """脚本只输出 raw read OK（未做写入/回读）时必须判失败。"""
    runner = ScriptRunner("se13_interface_test")
    ssh = _FakeSSH(output="card: /dev/mmcblk1 size=30436MB\nraw read 1MB: OK\n")

    res = runner.run_ssh(ssh, "sdcard_check")

    assert res["result"] == "fail"
    assert "QA_PASS_SDCARD" not in ssh.output


def test_se13_chip_uses_0x27102090_zero_check():
    """SE13 CV84X6 判据：0x27102090 == 0，且必须使用唯一 PASS/FAIL 标志。"""
    case = ScriptRunner("se13_interface_test").get_test_cases()["chip_type_check"]
    assert "0x27102090" in case["cmd"]
    assert "0x27102014" not in case["cmd"]
    assert case["pass_flag"] == "QA_PASS_CHIP"
    assert case["fail_flag"] == "QA_FAIL_CHIP"


def test_se13_chip_pass_and_fail_outputs():
    runner = ScriptRunner("se13_interface_test")
    ok = runner.run_ssh(_FakeSSH(output="CHIP_ID=0x00000000\nCV84X6\nQA_PASS_CHIP\n"),
                        "chip_type_check")
    bad = runner.run_ssh(_FakeSSH(output="CHIP_ID=0x00000001\nQA_FAIL_CHIP\n"),
                         "chip_type_check")
    assert ok["result"] == "pass"
    assert bad["result"] == "fail"
