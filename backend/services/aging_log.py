"""Read the DUT's aging output without losing partial lines or UTF-8 bytes."""

_CHUNK = 64 * 1024
_PASS = (b"AGING_PASS_TEST", b"AGING_REBOOT_PASS", b"AGING_PASS_ALL")
# 模块级 AGING_FAIL_<MODULE> 由程序汇总，只有最终标记决定结果。
_FAIL = (b"AGING_FAIL_TEST", b"AGING_REBOOT_FAIL", b"AGING_FAIL:")


def log_size(ssh) -> int:
    raw, err, code = ssh.exec_cmd("stat -c%s /data/aging.log 2>/dev/null || echo 0",
                                  timeout=5, sudo=True, sudo_password="linaro")
    if code:
        raise RuntimeError(err or "无法读取老化日志大小")
    return int(raw.strip() or 0)


class AgingLogReader:
    def __init__(self, ssh, start=None):
        self.ssh = ssh
        self.offset = log_size(ssh) if start is None else start
        self.partial = b""
        self.passed = False

    def poll(self):
        """返回完整行、最终状态和是否需要立即继续读，避免一次拉取整份日志。"""
        raw, err, code = self.ssh.exec_cmd(
            f"tail -c +{self.offset + 1} /data/aging.log 2>/dev/null | head -c {_CHUNK}",
            timeout=10, sudo=True, sudo_password="linaro", raw_stdout=True)
        if code:
            raise RuntimeError(err or "读取老化日志失败")
        if not raw and self.offset and log_size(self.ssh) < self.offset:
            self.offset = 0
            self.partial = b""
            self.passed = False
            return [], None, True

        self.offset += len(raw)
        data = self.partial + (raw or b"")
        lines = data.split(b"\n")
        self.partial = lines.pop()
        more = len(raw) == _CHUNK
        # 结束标记可能在两次读取之间拆分，也可能没有尾换行。
        if not more and any(m in self.partial for m in _PASS + _FAIL):
            lines.append(self.partial)
            self.partial = b""
        elif len(self.partial) > _CHUNK:
            lines.append(self.partial[:-128])
            self.partial = self.partial[-128:]

        self.passed |= any(m in data for m in _PASS)
        result = None
        if any(m in data for m in _FAIL):
            result = False
        elif self.passed and not more:
            result = True
        return [line.decode(errors="replace").rstrip("\r") for line in lines if line.strip()], result, more
