#!/bin/sh
# 在产测工具盒上安装 PTM Agent
# 用法: install_agent.sh <server_base> <enroll_key> [agent_id]
#   server_base 例如 http://123.56.73.173/ptm
set -e

SERVER="${1:?用法: $0 <server_base> <enroll_key> [agent_id]}"
KEY="${2:?缺少 enroll_key}"
AGENT_ID="${3:-}"
HERE="$(cd "$(dirname "$0")" && pwd)"

[ "$(id -u)" -eq 0 ] || { echo "请用 root 执行" >&2; exit 1; }

install -d -m 755 /opt/ptm-agent /etc/ptm-agent /var/lib/ptm-agent
install -m 755 "$HERE/ptm_agent.py" /opt/ptm-agent/ptm_agent.py

python3 - "$SERVER" "$KEY" "$AGENT_ID" <<'PY'
import json, sys, uuid
from pathlib import Path
server, key, agent_id = sys.argv[1], sys.argv[2], sys.argv[3]
p = Path("/etc/ptm-agent/config.json")
data = {}
if p.exists():
    try:
        data = json.loads(p.read_text())
    except Exception:
        data = {}
data.update({"server": server.rstrip("/"), "enroll_key": key,
             "allow_exec": True})
if agent_id:
    data["agent_id"] = agent_id
elif not data.get("agent_id"):
    data["agent_id"] = str(uuid.uuid4())
p.write_text(json.dumps(data, ensure_ascii=False, indent=2))
p.chmod(0o600)
print("agent_id:", data["agent_id"])
PY

cat >/etc/systemd/system/ptm-agent.service <<EOF
[Unit]
Description=Product Test Manager Agent
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=root
Group=root
Environment=PYTHONUNBUFFERED=1
ExecStart=/usr/bin/python3 /opt/ptm-agent/ptm_agent.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now ptm-agent.service
sleep 2
systemctl is-active ptm-agent.service || true
root_dir=/data/product_test
[ -d "$root_dir" ] || root_dir=/data
echo "installed, logs: journalctl -u ptm-agent -f"
