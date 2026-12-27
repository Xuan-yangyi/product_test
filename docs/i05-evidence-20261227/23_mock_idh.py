"""I-05 isolated mock IDH on 127.0.0.1:18096 (never contacts real IDH)."""
import copy, json, re, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOG = "/tmp/i05_platform/mock_requests.log"
DEV = "HQDZTE0BFABBF0200"

BASE = {
    "wo_id": "wo-i05-keep",
    "wo_no": "WO-20261227-I05",
    "test_code": "AATEKHP8RW1",
    "order_type": "rework",
    "allow_retest": True,
    "rework_of_test_code": "AATEKHP8",
    "rework_of_test_code_source": "explicit",
    "origin_wo_nos": ["HQSN20261226001-ZB"],
    "origin_wo_no": None,
    "inherited_from_wo_no": "HQSN20261226001-ZB",
    "product_model": "SE13(S64-A0-A3-10)",
    "product_line": "SE13",
    "sn_required": False,
    "mac_required": False,
    "ready": True,
    "reason": None,
    "blocked_count": 0,
    "sn_total": 1,
    "sn_count": 1,
    "sn_list": [DEV],
    "test_items": [
        {"id": "interface_test.chip_type_check", "code": "chip_type_check",
         "name": "芯片型号检查", "group": "interface_test", "enabled": True},
    ],
    "oem_config": {
        "product_type": "0x01", "module_type": "S64-A0-A3-10",
        "vender": "SOPHGO", "dts_type": "cv84x6_se13v1_32G",
        "hw_version": "V1.0", "product": "SE13", "chip": "CV84X6",
    },
    "items": [{
        "sn": "", "device_sn": DEV, "mac0": "", "mac1": "",
        "identity_key": DEV, "claim_identity": DEV,
        "status": "ready", "reason": None,
        "source_wo_no": "HQSN20261226001-ZB",
        "source_wo_id": "src-i05", "source_status": "passed",
        "identity_policy": "keep", "action": "retest",
        "new_device_sn": None, "replaced_by": None, "allow_retest": True,
    }],
}


def order_for(code):
    data = copy.deepcopy(BASE)
    data["test_code"] = code
    return data


class H(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _log(self, line):
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%H:%M:%S"), line))

    def _send(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        try:
            m = re.match(r"^/api/public/test/(?:[^/]+/)?([0-9A-Za-z]+)$", self.path)
            self._log("GET " + self.path)
            if m:
                self._send({"code": 0, "message": "success",
                            "data": order_for(m.group(1))})
            else:
                self._send({"code": 0, "message": "ok", "data": {}})
        except Exception as e:
            self._log("ERR %s %r" % (self.path, e))

    def do_POST(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n) if n else b""
            self._log("POST %s %s" % (self.path, raw.decode("utf-8", "ignore")[:400]))
            self._send({"code": 0, "message": "ok",
                        "data": {"updated": 1, "deduped": 0}})
        except Exception as e:
            self._log("ERR %s %r" % (self.path, e))


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 18096), H).serve_forever()
