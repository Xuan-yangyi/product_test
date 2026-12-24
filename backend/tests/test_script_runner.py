"""ScriptRunner：测试目录缺失时给出明确失败原因。"""
from backend.engine.script_runner import ScriptRunner


class _FakeSSH:
    def __init__(self):
        self.cmd = ""

    def exec_cmd(self, cmd, timeout=None, sudo=False, sudo_password=""):
        self.cmd = cmd
        return "", "QA_FAIL_PHOENIX: 测试目录 /data/SE13_test_files 不存在", 1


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
    ssh = _FakeSSH()

    res = runner.run_ssh(ssh, "phoenix_check")

    assert res["result"] == "fail"
    # 命令必须先检查目录，并提示 upload_test_files
    assert "[ ! -d /data/SE13_test_files ]" in ssh.cmd
    assert "upload_test_files 未执行或失败" in ssh.cmd
    assert "cd /data/SE13_test_files && ./test_phoenix.sh" in ssh.cmd
