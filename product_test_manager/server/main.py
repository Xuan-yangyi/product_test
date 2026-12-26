#!/usr/bin/env python3
"""产测工具管理平台（PTM）。

- 设备 Agent 注册/心跳，上报 SN、DEVICE_SN、MAC、产品信息和挂载 DUT 身份
- 管理端登录后查看在线设备、按 SN/MAC 查身份、下发远程命令并查看输出
- SQLite 单文件存储，浏览器端为同目录 index.html

部署：uvicorn 监听 127.0.0.1:18080，nginx 将 /ptm/ 反代到本服务。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import os
import posixpath
import secrets
import sqlite3
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

ROOT = Path(os.environ.get("PTM_ROOT", "/data/product_test_manager"))
DB_PATH = Path(os.environ.get("PTM_DB", str(ROOT / "manager.db")))
CONFIG_PATH = Path(os.environ.get("PTM_CONFIG", str(ROOT / "config.json")))
INDEX_PATH = Path(__file__).with_name("index.html")
STATIC_DIR = Path(__file__).with_name("static")
ONLINE_SECONDS = 90
COOKIE = "ptm_session"
SESSION_HOURS = 12

app = FastAPI(title="Product Test Manager", docs_url=None, redoc_url=None)
if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ---------------------------------------------------------------------------
# config / auth helpers
# ---------------------------------------------------------------------------
def load_config() -> dict:
    if not CONFIG_PATH.is_file():
        raise RuntimeError(f"缺少配置文件: {CONFIG_PATH}")
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def hash_password(password: str, salt: Optional[str] = None,
                  iterations: int = 240_000) -> str:
    salt = salt or secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), iterations)
    return f"pbkdf2_sha256${iterations}${salt}${h.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, it, salt, digest = stored.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        calc = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), int(it))
        return hmac.compare_digest(calc.hex(), digest)
    except Exception:
        return False


def sign_session(secret: str, exp: int) -> str:
    msg = f"admin:{exp}".encode()
    sig = hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()
    return f"{exp}.{sig}"


def valid_session(secret: str, value: str) -> bool:
    try:
        exp_s, sig = value.split(".", 1)
        exp = int(exp_s)
        if exp < int(time.time()):
            return False
        want = hmac.new(secret.encode(), f"admin:{exp}".encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig, want)
    except Exception:
        return False


def require_admin(request: Request) -> None:
    cfg = load_config()
    val = request.cookies.get(COOKIE) or ""
    auth = request.headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        val = auth[7:].strip()
    if not valid_session(cfg["secret"], val):
        raise HTTPException(status_code=401, detail="请先登录")


def require_agent(x_agent_token: str = Header(default="")) -> dict:
    if not x_agent_token:
        raise HTTPException(status_code=401, detail="缺少 Agent token")
    con = db()
    try:
        row = con.execute("SELECT * FROM agents WHERE token=?", (x_agent_token,)).fetchone()
    finally:
        con.close()
    if not row:
        raise HTTPException(status_code=401, detail="Agent token 无效")
    return dict(row)


# ---------------------------------------------------------------------------
# db
# ---------------------------------------------------------------------------
def db():
    con = sqlite3.connect(str(DB_PATH), timeout=20)
    con.row_factory = sqlite3.Row
    return con


def init_db() -> None:
    ROOT.mkdir(parents=True, exist_ok=True)
    con = db()
    try:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS agents (
            agent_id TEXT PRIMARY KEY,
            token TEXT UNIQUE NOT NULL,
            hostname TEXT,
            sn TEXT,
            device_sn TEXT,
            mac0 TEXT,
            mac1 TEXT,
            product TEXT,
            model TEXT,
            version TEXT,
            ip TEXT,
            remote_ip TEXT,
            last_seen TEXT,
            registered_at TEXT,
            payload_json TEXT
        );
        CREATE TABLE IF NOT EXISTS commands (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            agent_id TEXT NOT NULL,
            command TEXT NOT NULL,
            timeout INTEGER DEFAULT 60,
            status TEXT NOT NULL DEFAULT 'pending',
            output TEXT DEFAULT '',
            rc INTEGER,
            error TEXT DEFAULT '',
            created_at TEXT,
            started_at TEXT,
            finished_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_commands_agent_status
            ON commands(agent_id, status, id);
        CREATE TABLE IF NOT EXISTS bindings (
            sn TEXT PRIMARY KEY,
            agent_id TEXT NOT NULL,
            kind TEXT,
            identity_json TEXT,
            updated_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_bindings_agent ON bindings(agent_id);
        CREATE TABLE IF NOT EXISTS tunnels (
            agent_id TEXT PRIMARY KEY,
            status TEXT NOT NULL DEFAULT 'none',
            proxy_name TEXT,
            secret_key TEXT,
            local_port INTEGER,
            approved_at TEXT,
            expires_at TEXT,
            revoked_at TEXT,
            approved_by TEXT DEFAULT '',
            updated_at TEXT
        );
        CREATE TABLE IF NOT EXISTS device_credentials (
            agent_id TEXT PRIMARY KEY,
            ssh_user TEXT NOT NULL,
            public_key TEXT NOT NULL,
            key_path TEXT NOT NULL,
            key_fp TEXT NOT NULL,
            created_at TEXT,
            updated_at TEXT
        );
        CREATE TABLE IF NOT EXISTS command_whitelist (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            command TEXT NOT NULL UNIQUE,
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at TEXT,
            updated_at TEXT
        );
        CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            actor TEXT,
            action TEXT NOT NULL,
            agent_id TEXT,
            detail TEXT,
            ip TEXT,
            created_at TEXT
        );
        CREATE TABLE IF NOT EXISTS device_aliases (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            alias TEXT NOT NULL UNIQUE,
            agent_id TEXT,
            sn TEXT DEFAULT '',
            device_sn TEXT DEFAULT '',
            mac0 TEXT DEFAULT '',
            mac1 TEXT DEFAULT '',
            note TEXT DEFAULT '',
            created_at TEXT,
            updated_at TEXT
        );
        """)
        con.commit()
    finally:
        con.close()


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def is_online(last_seen: str) -> bool:
    try:
        dt = datetime.fromisoformat(last_seen)
        return (datetime.now() - dt).total_seconds() <= ONLINE_SECONDS
    except Exception:
        return False


def audit(action: str, agent_id: str = "", detail: object = "", actor: str = "admin",
          request: Request | None = None) -> None:
    ip = ""
    if request is not None and request.client:
        ip = request.client.host or ""
    try:
        con = db()
        try:
            con.execute(
                "INSERT INTO audit_log(actor,action,agent_id,detail,ip,created_at) "
                "VALUES(?,?,?,?,?,?)",
                (actor, action, agent_id or "",
                 json.dumps(detail, ensure_ascii=False) if not isinstance(detail, str) else detail,
                 ip, now_iso()))
            con.commit()
        finally:
            con.close()
    except Exception:
        pass


def _cred_dir() -> Path:
    return BASE_DIR / "ssh_keys"


def _load_or_create_cred(agent_id: str) -> dict:
    """每台设备一份独立 SSH 密钥（私钥只在服务器本机）。"""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519
    con = db()
    try:
        row = con.execute("SELECT * FROM device_credentials WHERE agent_id=?",
                          (agent_id,)).fetchone()
        if row:
            d = dict(row)
            if Path(d["key_path"]).is_file():
                return d
    finally:
        con.close()
    cdir = _cred_dir()
    cdir.mkdir(parents=True, exist_ok=True)
    os.chmod(cdir, 0o700)
    key = ed25519.Ed25519PrivateKey.generate()
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.OpenSSH,
        serialization.NoEncryption())
    pub = key.public_key().public_bytes(
        serialization.Encoding.OpenSSH,
        serialization.PublicFormat.OpenSSH).decode()
    agent_key = "".join(c if c.isalnum() or c in "-_" else "_" for c in agent_id)
    key_path = cdir / f"{agent_key}.key"
    key_path.write_bytes(pem)
    os.chmod(key_path, 0o600)
    fp = hashlib.sha256(pub.encode()).hexdigest()[:16]
    now = now_iso()
    con = db()
    try:
        con.execute(
            "INSERT INTO device_credentials(agent_id,ssh_user,public_key,key_path,key_fp,"
            "created_at,updated_at) VALUES(?,?,?,?,?,?,?) "
            "ON CONFLICT(agent_id) DO UPDATE SET ssh_user=excluded.ssh_user, "
            "public_key=excluded.public_key, key_path=excluded.key_path, "
            "key_fp=excluded.key_fp, updated_at=excluded.updated_at",
            (agent_id, "ptm", pub, str(key_path), fp, now, now))
        con.commit()
    finally:
        con.close()
    return {"agent_id": agent_id, "ssh_user": "ptm", "public_key": pub,
            "key_path": str(key_path), "key_fp": fp}


# ---------------------------------------------------------------------------
# models
# ---------------------------------------------------------------------------
class LoginReq(BaseModel):
    password: str


class RegisterReq(BaseModel):
    agent_id: str
    hostname: str = ""
    payload: dict = {}


class HeartbeatReq(BaseModel):
    payload: dict


class CommandReq(BaseModel):
    command: str
    timeout: int = 60


class CommandResultReq(BaseModel):
    rc: int
    output: str = ""
    error: str = ""


# ---------------------------------------------------------------------------
# startup / static
# ---------------------------------------------------------------------------
@app.on_event("startup")
def startup() -> None:
    init_db()


@app.get("/")
def index():
    return FileResponse(str(INDEX_PATH), media_type="text/html")


@app.get("/api/health")
def health():
    return {"status": "ok", "time": now_iso()}


# ---------------------------------------------------------------------------
# admin auth
# ---------------------------------------------------------------------------
@app.post("/api/login")
def login(req: LoginReq, response: Response):
    cfg = load_config()
    if not verify_password(req.password, cfg["admin_password_hash"]):
        raise HTTPException(status_code=401, detail="密码错误")
    exp = int(time.time()) + SESSION_HOURS * 3600
    token = sign_session(cfg["secret"], exp)
    response.set_cookie(COOKIE, token, httponly=True, samesite="lax",
                        max_age=SESSION_HOURS * 3600, path="/")
    return {"ok": True, "expires": exp}


@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@app.get("/api/me")
def me(_: None = Depends(require_admin)):
    return {"ok": True}


# ---------------------------------------------------------------------------
# agent API
# ---------------------------------------------------------------------------
def _agent_columns(payload: dict) -> dict:
    ident = payload.get("identity") or {}
    pt = payload.get("product_test") or {}
    return {
        "hostname": str(payload.get("hostname") or ""),
        "sn": str(ident.get("sn") or ""),
        "device_sn": str(ident.get("device_sn") or ""),
        "mac0": str(ident.get("mac0") or ""),
        "mac1": str(ident.get("mac1") or ""),
        "product": str(ident.get("product") or ""),
        "model": str(ident.get("module_type") or ""),
        "version": str(pt.get("version") or payload.get("agent_version") or ""),
        "ip": str(payload.get("ip") or ""),
    }


def _update_bindings(con, agent_id: str, payload: dict) -> None:
    now = now_iso()
    con.execute("DELETE FROM bindings WHERE agent_id=?", (agent_id,))
    items = []
    ident = payload.get("identity") or {}
    if ident:
        items.append(("agent", ident))
    for d in payload.get("bound_devices") or []:
        if isinstance(d, dict) and (d.get("sn") or d.get("device_sn")):
            items.append(("dut", d))
    for kind, item in items:
        for sn in (item.get("sn"), item.get("device_sn")):
            sn = str(sn or "").strip()
            if not sn:
                continue
            con.execute(
                "INSERT INTO bindings(sn,agent_id,kind,identity_json,updated_at) "
                "VALUES(?,?,?,?,?) ON CONFLICT(sn) DO UPDATE SET "
                "agent_id=excluded.agent_id, kind=excluded.kind, "
                "identity_json=excluded.identity_json, updated_at=excluded.updated_at",
                (sn, agent_id, kind, json.dumps(item, ensure_ascii=False), now))


@app.post("/api/agent/register")
def agent_register(req: RegisterReq, request: Request,
                   x_enroll_key: str = Header(default="")):
    cfg = load_config()
    if not hmac.compare_digest(x_enroll_key, cfg["enroll_key"]):
        raise HTTPException(status_code=401, detail="注册密钥错误")
    agent_id = (req.agent_id or req.hostname or "").strip()
    if not agent_id:
        raise HTTPException(status_code=400, detail="agent_id 不能为空")
    token = secrets.token_urlsafe(32)
    payload = req.payload or {}
    cols = _agent_columns(payload)
    now = now_iso()
    con = db()
    try:
        _update_bindings(con, agent_id, payload)
        con.execute("""
            INSERT INTO agents(agent_id,token,hostname,sn,device_sn,mac0,mac1,product,
                               model,version,ip,remote_ip,last_seen,registered_at,payload_json)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(agent_id) DO UPDATE SET
                token=excluded.token, hostname=excluded.hostname, sn=excluded.sn,
                device_sn=excluded.device_sn, mac0=excluded.mac0, mac1=excluded.mac1,
                product=excluded.product, model=excluded.model, version=excluded.version,
                ip=excluded.ip, remote_ip=excluded.remote_ip, last_seen=excluded.last_seen,
                payload_json=excluded.payload_json
        """, (agent_id, token, cols["hostname"], cols["sn"], cols["device_sn"],
              cols["mac0"], cols["mac1"], cols["product"], cols["model"], cols["version"],
              cols["ip"], request.client.host if request.client else "", now, now,
              json.dumps(payload, ensure_ascii=False)))
        _match_alias_for_agent(con, agent_id, payload)
        _consume_aliases_by_identity(con, agent_id, payload)
        con.commit()
    finally:
        con.close()
    return {"ok": True, "agent_id": agent_id, "token": token}


@app.post("/api/agent/heartbeat")
def agent_heartbeat(req: HeartbeatReq, request: Request, agent=Depends(require_agent)):
    payload = req.payload or {}
    cols = _agent_columns(payload)
    now = now_iso()
    con = db()
    try:
        _update_bindings(con, agent["agent_id"], payload)
        con.execute("""
            UPDATE agents SET hostname=?, sn=?, device_sn=?, mac0=?, mac1=?, product=?,
                model=?, version=?, ip=?, remote_ip=?, last_seen=?, payload_json=?
            WHERE agent_id=?
        """, (cols["hostname"], cols["sn"], cols["device_sn"], cols["mac0"], cols["mac1"],
              cols["product"], cols["model"], cols["version"], cols["ip"],
              request.client.host if request.client else "", now,
              json.dumps(payload, ensure_ascii=False), agent["agent_id"]))
        _match_alias_for_agent(con, agent["agent_id"], payload)
        _consume_aliases_by_identity(con, agent["agent_id"], payload)
        con.commit()
        tunnel = _tunnel_payload(agent["agent_id"], con)
    finally:
        con.close()
    con = db()
    try:
        wl = _whitelist_commands(con)
    finally:
        con.close()
    return {"ok": True, "server_time": now, "tunnel": tunnel, "whitelist": wl}


@app.post("/api/agent/commands/poll")
def agent_poll(agent=Depends(require_agent)):
    con = db()
    try:
        con.execute("BEGIN IMMEDIATE")
        rows = con.execute(
            "SELECT id,command,timeout FROM commands WHERE agent_id=? AND status='pending' "
            "ORDER BY id LIMIT 3", (agent["agent_id"],)).fetchall()
        if rows:
            marks = ",".join("?" for _ in rows)
            con.execute(f"UPDATE commands SET status='running', started_at=? "
                        f"WHERE id IN ({marks})", [now_iso()] + [r["id"] for r in rows])
        con.commit()
        return {"commands": [dict(r) for r in rows]}
    finally:
        con.close()


@app.post("/api/agent/commands/{cmd_id}/result")
def agent_result(cmd_id: int, req: CommandResultReq, agent=Depends(require_agent)):
    output = (req.output or "")[-200_000:]
    error = (req.error or "")[-20_000:]
    con = db()
    try:
        cur = con.execute(
            "UPDATE commands SET status='done', rc=?, output=?, error=?, finished_at=? "
            "WHERE id=? AND agent_id=?",
            (int(req.rc), output, error, now_iso(), cmd_id, agent["agent_id"]))
        con.commit()
        if cur.rowcount != 1:
            raise HTTPException(status_code=404, detail="命令不存在")
    finally:
        con.close()
    audit("command_result", agent["agent_id"], {"cmd_id": cmd_id, "rc": req.rc},
          actor=f"agent:{agent['agent_id']}")
    return {"ok": True}


# ---------------------------------------------------------------------------
# tunnel (dedicated frps + frpc visitor)
# ---------------------------------------------------------------------------
_frp_lock = threading.Lock()
_visitor_procs: dict[str, subprocess.Popen] = {}
BASE_DIR = Path(os.environ.get("PTM_ROOT", str(ROOT)))


def _frp_cfg() -> dict:
    cfg = load_config()
    frp = cfg.get("frp") or {}
    return {
        "server_addr": str(frp.get("server_addr") or "123.56.73.173"),
        "server_port": int(frp.get("server_port") or 443),
        "auth_token": str(frp.get("auth_token") or ""),
        "visitor_bin": str(frp.get("visitor_bin") or (BASE_DIR / "frp" / "frpc")),
        "port_base": int(frp.get("port_base") or 18200),
        "port_max": int(frp.get("port_max") or 18300),
        "config_dir": str(frp.get("config_dir") or (BASE_DIR / "frp" / "visitors")),
    }


def _proxy_name(agent_id: str) -> str:
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in agent_id)[:48]
    return f"ptm_{safe}_ssh"


def _free_port(base: int, top: int) -> int:
    import socket as _socket
    used = set()
    con = db()
    try:
        for r in con.execute("SELECT local_port FROM tunnels WHERE local_port IS NOT NULL"):
            used.add(int(r["local_port"]))
    finally:
        con.close()
    for port in range(base, top):
        if port in used:
            continue
        s = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
        try:
            s.setsockopt(_socket.SOL_SOCKET, _socket.SO_REUSEADDR, 1)
            s.bind(("127.0.0.1", port))
            return port
        except OSError:
            continue
        finally:
            s.close()
    raise RuntimeError("没有可用隧道端口")


def _kill_visitor(agent_id: str) -> None:
    proc = _visitor_procs.pop(agent_id, None)
    if proc is None:
        return
    try:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except Exception:
                proc.kill()
    except Exception:
        pass


def _start_visitor(agent_id: str, proxy_name: str, secret_key: str, local_port: int) -> None:
    _kill_visitor(agent_id)
    frp = _frp_cfg()
    cdir = Path(frp["config_dir"])
    cdir.mkdir(parents=True, exist_ok=True)
    cfg_path = cdir / f"{agent_id}.toml"
    content = (
        f'serverAddr = "{frp["server_addr"]}"\n'
        f'serverPort = {frp["server_port"]}\n'
        f'auth.token = "{frp["auth_token"]}"\n'
        f'log.to = "{cdir / (agent_id + ".log")}"\n'
        f'log.level = "warn"\n\n'
        f'[[visitors]]\n'
        f'name = "{proxy_name}_visitor"\n'
        f'type = "stcp"\n'
        f'serverName = "{proxy_name}"\n'
        f'secretKey = "{secret_key}"\n'
        f'bindAddr = "127.0.0.1"\n'
        f'bindPort = {local_port}\n'
    )
    cfg_path.write_text(content, encoding="utf-8")
    log_path = cdir / f"{agent_id}.out"
    with open(log_path, "ab") as lf:
        proc = subprocess.Popen([frp["visitor_bin"], "-c", str(cfg_path)],
                                stdout=lf, stderr=lf, stdin=subprocess.DEVNULL)
    _visitor_procs[agent_id] = proc


def _whitelist_commands(con) -> list[dict]:
    try:
        rows = con.execute(
            "SELECT id,name,command FROM command_whitelist WHERE enabled=1 ORDER BY id"
        ).fetchall()
        return [dict(r) for r in rows]
    except Exception:
        return []


def _tunnel_payload(agent_id: str, con=None) -> dict:
    own = con is None
    con = con or db()
    try:
        row = con.execute("SELECT * FROM tunnels WHERE agent_id=?", (agent_id,)).fetchone()
    finally:
        if own:
            con.close()
    if not row:
        return {"status": "none"}
    d = dict(row)
    status = d["status"]
    if status == "approved":
        try:
            if d.get("expires_at") and datetime.fromisoformat(d["expires_at"]) < datetime.now():
                status = "expired"
        except Exception:
            pass
    if status != "approved":
        return {"status": status}
    frp = _frp_cfg()
    try:
        cred = _load_or_create_cred(agent_id)
    except Exception:
        cred = {}
    return {
        "status": "approved",
        "proxy_name": d["proxy_name"],
        "secret_key": d["secret_key"],
        "local_port": 22,
        "server_addr": frp["server_addr"],
        "server_port": frp["server_port"],
        "auth_token": frp["auth_token"],
        "ssh_user": cred.get("ssh_user") or "ptm",
        "ssh_public_key": cred.get("public_key") or "",
        "whitelist": _whitelist_commands(con),
        "expires_at": d["expires_at"],
    }


def expire_tunnels() -> None:
    now = datetime.now()
    con = db()
    try:
        rows = con.execute("SELECT * FROM tunnels WHERE status='approved'").fetchall()
        for r in rows:
            try:
                if r["expires_at"] and datetime.fromisoformat(r["expires_at"]) < now:
                    con.execute("UPDATE tunnels SET status='expired', updated_at=? WHERE agent_id=?",
                                (now_iso(), r["agent_id"]))
                    con.commit()
                    _kill_visitor(r["agent_id"])
            except Exception:
                pass
    finally:
        con.close()


def _expiry_loop() -> None:
    while True:
        try:
            expire_tunnels()
        except Exception:
            pass
        time.sleep(10)


def _recover_visitors() -> None:
    """Manager 重启后，为仍有效的 approved 隧道恢复 visitor。"""
    con = db()
    try:
        rows = con.execute("SELECT * FROM tunnels WHERE status='approved'").fetchall()
    finally:
        con.close()
    for r in rows:
        try:
            if r["expires_at"] and datetime.fromisoformat(r["expires_at"]) < datetime.now():
                continue
            if r["proxy_name"] and r["secret_key"] and r["local_port"]:
                _start_visitor(r["agent_id"], r["proxy_name"], r["secret_key"],
                               int(r["local_port"]))
        except Exception:
            pass


@app.on_event("startup")
def _start_expiry():
    threading.Thread(target=_expiry_loop, daemon=True, name="ptm-tunnel-expiry").start()
    try:
        _recover_visitors()
    except Exception:
        pass


# ---------------------------------------------------------------------------
# admin API
# ---------------------------------------------------------------------------
def _alias_public(row: dict) -> dict:
    d = dict(row)
    return {
        "id": d["id"], "alias": d["alias"], "agent_id": d.get("agent_id") or "",
        "sn": d.get("sn") or "", "device_sn": d.get("device_sn") or "",
        "mac0": d.get("mac0") or "", "mac1": d.get("mac1") or "",
        "note": d.get("note") or "", "created_at": d.get("created_at") or "",
        "updated_at": d.get("updated_at") or "",
    }


def _norm(v) -> str:
    return str(v or "").strip().lower().replace(":", "").replace("-", "")


def _alias_matches_agent(alias: dict, agent_id: str, payload: dict) -> bool:
    """别名匹配：所有非空字段都必须匹配，空白字段视为通配。"""
    ident = payload.get("identity") or {}
    vals = {
        "sn": _norm(ident.get("sn")),
        "device_sn": _norm(ident.get("device_sn")),
        "mac0": _norm(ident.get("mac0")),
        "mac1": _norm(ident.get("mac1")),
    }
    have = []
    for key in ("sn", "device_sn", "mac0", "mac1"):
        want = _norm(alias.get(key))
        if not want:
            continue
        if vals[key] != want:
            return False
        have.append(key)
    aid = str(alias.get("agent_id") or "").strip()
    if aid:
        return aid == agent_id
    return bool(have)


def _match_alias_for_agent(con, agent_id: str, payload: dict) -> None:
    """把别名与刚注册/心跳的产测工具按 agent_id/身份字段匹配。"""
    aliases = con.execute("SELECT * FROM device_aliases").fetchall()
    for a in aliases:
        if _alias_matches_agent(dict(a), agent_id, payload):
            if a["agent_id"] != agent_id:
                con.execute("UPDATE device_aliases SET agent_id=?, updated_at=? WHERE id=?",
                            (agent_id, now_iso(), a["id"]))


def _alias_identity_mismatch(alias: dict, agent: dict) -> bool:
    """别名声明了身份字段但当前设备身份不一致时返回 True。"""
    ident = (agent.get("payload") or {}).get("identity") or {}
    check = {
        "sn": _norm(ident.get("sn") or agent.get("sn")),
        "device_sn": _norm(ident.get("device_sn") or agent.get("device_sn")),
        "mac0": _norm(ident.get("mac0") or agent.get("mac0")),
        "mac1": _norm(ident.get("mac1") or agent.get("mac1")),
    }
    for key in ("sn", "device_sn", "mac0", "mac1"):
        want = _norm(alias.get(key))
        if want and check[key] and check[key] != want:
            return True
    return False


def _consume_aliases_by_identity(con, agent_id: str, payload: dict) -> None:
    """创建别名时只填了身份字段（未绑定 agent_id）：设备上线后自动匹配并绑定。"""
    aliases = con.execute(
        "SELECT * FROM device_aliases WHERE agent_id IS NULL OR agent_id=''").fetchall()
    for a in aliases:
        if _alias_matches_agent(dict(a), agent_id, payload):
            con.execute("UPDATE device_aliases SET agent_id=?, updated_at=? WHERE id=?",
                        (agent_id, now_iso(), a["id"]))


def _alias_identity_status(alias: dict, agent: dict) -> str:
    """ok / mismatch / unverified。"""
    ident = (agent.get("payload") or {}).get("identity") or {}
    check = {
        "sn": _norm(ident.get("sn") or agent.get("sn")),
        "device_sn": _norm(ident.get("device_sn") or agent.get("device_sn")),
        "mac0": _norm(ident.get("mac0") or agent.get("mac0")),
        "mac1": _norm(ident.get("mac1") or agent.get("mac1")),
    }
    declared = False
    for key in ("sn", "device_sn", "mac0", "mac1"):
        want = _norm(alias.get(key))
        if not want:
            continue
        declared = True
        if check[key] and check[key] != want:
            return "mismatch"
        if not check[key]:
            return "unverified"
    return "ok" if declared else "unverified"


def _agent_public(row: dict) -> dict:
    try:
        payload = json.loads(row.get("payload_json") or "{}")
    except Exception:
        payload = {}
    return {
        "agent_id": row["agent_id"],
        "hostname": row.get("hostname") or "",
        "sn": row.get("sn") or "",
        "device_sn": row.get("device_sn") or "",
        "mac0": row.get("mac0") or "",
        "mac1": row.get("mac1") or "",
        "product": row.get("product") or "",
        "model": row.get("model") or "",
        "version": row.get("version") or "",
        "ip": row.get("ip") or "",
        "remote_ip": row.get("remote_ip") or "",
        "last_seen": row.get("last_seen") or "",
        "online": is_online(row.get("last_seen") or ""),
        "payload": payload,
    }


def _tunnel_summary(agent_id: str) -> dict:
    con = db()
    try:
        row = con.execute("SELECT status,local_port,expires_at FROM tunnels WHERE agent_id=?",
                          (agent_id,)).fetchone()
        if not row:
            return {"status": "none", "active": False}
        d = dict(row)
        d["active"] = bool(agent_id in _visitor_procs and
                           _visitor_procs[agent_id].poll() is None)
        return d
    finally:
        con.close()


def _alias_list_entry(alias: dict) -> dict:
    """未匹配到 agent 的别名也保留在设备列表中（离线占位）。"""
    return {
        "agent_id": alias.get("agent_id") or f"alias:{alias['id']}",
        "alias_id": alias["id"],
        "alias": alias.get("alias") or "",
        "hostname": alias.get("alias") or "",
        "sn": alias.get("sn") or "",
        "device_sn": alias.get("device_sn") or "",
        "mac0": alias.get("mac0") or "",
        "mac1": alias.get("mac1") or "",
        "product": "",
        "model": "",
        "version": "",
        "ip": "",
        "remote_ip": "",
        "last_seen": "",
        "online": False,
        "payload": {},
        "placeholder": True,
        "tunnel": {"status": "none", "active": False},
    }


@app.get("/api/agents")
def list_agents(_: None = Depends(require_admin)):
    con = db()
    try:
        rows = con.execute("SELECT * FROM agents ORDER BY last_seen DESC").fetchall()
        aliases = con.execute("SELECT * FROM device_aliases ORDER BY id").fetchall()
        by_agent: dict[str, list] = {}
        unbound: list = []
        for a in aliases:
            ad = _alias_public(dict(a))
            if ad.get("agent_id"):
                by_agent.setdefault(ad["agent_id"], []).append(ad)
            else:
                unbound.append(ad)
        items = []
        seen_agents = set()
        for r in rows:
            a = _agent_public(dict(r))
            seen_agents.add(a["agent_id"])
            al = by_agent.pop(a["agent_id"], [])
            a["aliases"] = al
            if al:
                a["alias"] = al[0]["alias"]
                a["alias_id"] = al[0]["id"]
                a["alias_status"] = _alias_identity_status(al[0], a)
                a["alias_mismatch"] = a["alias_status"] == "mismatch"
            a["tunnel"] = _tunnel_summary(a["agent_id"])
            items.append(a)
        # 别名已绑定 agent 但该 agent 暂时没有数据（理论上不会发生）
        for agent_id, al in by_agent.items():
            entry = _alias_list_entry(al[0])
            entry["agent_id"] = agent_id
            entry["aliases"] = al
            items.append(entry)
        # 未匹配任何 agent 的别名：永久保留在列表（离线占位）
        for ad in unbound:
            items.append(_alias_list_entry(ad))
        return {"items": items, "now": now_iso()}
    finally:
        con.close()


@app.get("/api/agents/{agent_id}")
def agent_detail(agent_id: str, _: None = Depends(require_admin)):
    con = db()
    try:
        row = con.execute("SELECT * FROM agents WHERE agent_id=?", (agent_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="设备不存在")
        cmds = con.execute(
            "SELECT id,command,status,rc,substr(output,1,200000) output,error,created_at,"
            "started_at,finished_at FROM commands WHERE agent_id=? ORDER BY id DESC LIMIT 30",
            (agent_id,)).fetchall()
        binds = con.execute("SELECT sn,kind,identity_json,updated_at FROM bindings "
                            "WHERE agent_id=? ORDER BY kind,sn", (agent_id,)).fetchall()
        aliases = con.execute("SELECT * FROM device_aliases WHERE agent_id=? ORDER BY id",
                              (agent_id,)).fetchall()
        return {"agent": _agent_public(dict(row)),
                "commands": [dict(r) for r in cmds],
                "aliases": [_alias_public(dict(x)) for x in aliases],
                "bindings": [{**dict(b), "identity": json.loads(b["identity_json"] or "{}")}
                             for b in binds]}
    finally:
        con.close()


@app.post("/api/agents/{agent_id}/commands")
def create_command(agent_id: str, req: CommandReq, request: Request = None,
                   _: None = Depends(require_admin)):
    command = (req.command or "").strip()
    if not command:
        raise HTTPException(status_code=400, detail="命令不能为空")
    timeout = max(1, min(int(req.timeout or 60), 600))
    con = db()
    try:
        if not con.execute("SELECT 1 FROM agents WHERE agent_id=?", (agent_id,)).fetchone():
            raise HTTPException(status_code=404, detail="设备不存在")
        # 只允许白名单中的命令，或通过 name/id 指定已启用项
        allowed = {r["command"] for r in con.execute(
            "SELECT command FROM command_whitelist WHERE enabled=1").fetchall()}
        matched = command if command in allowed else None
        if not matched:
            raise HTTPException(status_code=400,
                                detail="命令不在白名单中，请先在「命令白名单」中添加并启用")
        cur = con.execute(
            "INSERT INTO commands(agent_id,command,timeout,status,created_at) "
            "VALUES(?,?,?, 'pending', ?)", (agent_id, matched, timeout, now_iso()))
        con.commit()
        cid = cur.lastrowid
    finally:
        con.close()
    audit("command_create", agent_id, {"id": cid, "command": command, "timeout": timeout},
          request=request)
    return {"ok": True, "id": cid}


class TunnelApproveReq(BaseModel):
    ttl_minutes: int = 30


@app.get("/api/agents/{agent_id}/tunnel")
def get_tunnel(agent_id: str, _: None = Depends(require_admin)):
    con = db()
    try:
        row = con.execute("SELECT * FROM tunnels WHERE agent_id=?", (agent_id,)).fetchone()
        if not row:
            return {"status": "none"}
        d = dict(row)
        d.pop("secret_key", None)
        cred = con.execute("SELECT ssh_user,key_path,key_fp FROM device_credentials "
                           "WHERE agent_id=?", (agent_id,)).fetchone()
        if cred:
            d["ssh_user"] = cred["ssh_user"]
            d["key_path"] = cred["key_path"]
            d["key_fp"] = cred["key_fp"]
        d["active"] = bool(agent_id in _visitor_procs and
                           _visitor_procs[agent_id].poll() is None)
        return d
    finally:
        con.close()


@app.post("/api/agents/{agent_id}/tunnel/approve")
def approve_tunnel(agent_id: str, req: TunnelApproveReq = Body(default=TunnelApproveReq()),
                   request: Request = None,
                   _: None = Depends(require_admin)):
    ttl = max(1, min(int(req.ttl_minutes or 30), 24 * 60))
    con = db()
    try:
        if not con.execute("SELECT 1 FROM agents WHERE agent_id=?", (agent_id,)).fetchone():
            raise HTTPException(status_code=404, detail="设备不存在")
        old = con.execute("SELECT * FROM tunnels WHERE agent_id=?", (agent_id,)).fetchone()
        # 每次批准生成新的设备凭据（撤销后旧公钥被移除，旧密钥不再可用）
        old_cred = con.execute("SELECT key_path FROM device_credentials WHERE agent_id=?",
                               (agent_id,)).fetchone()
        con.execute("DELETE FROM device_credentials WHERE agent_id=?", (agent_id,))
        if old_cred and old_cred["key_path"]:
            try:
                Path(old_cred["key_path"]).unlink()
            except Exception:
                pass
        secret = secrets.token_urlsafe(24)
        proxy = _proxy_name(agent_id)
        port = old["local_port"] if old and old["local_port"] else _free_port(
            _frp_cfg()["port_base"], _frp_cfg()["port_max"])
        now = datetime.now()
        expires = now + timedelta(minutes=ttl)
        con.execute("""
            INSERT INTO tunnels(agent_id,status,proxy_name,secret_key,local_port,
                                approved_at,expires_at,revoked_at,approved_by,updated_at)
            VALUES(?, 'approved', ?, ?, ?, ?, ?, NULL, ?, ?)
            ON CONFLICT(agent_id) DO UPDATE SET
                status='approved', proxy_name=excluded.proxy_name,
                secret_key=excluded.secret_key, local_port=excluded.local_port,
                approved_at=excluded.approved_at, expires_at=excluded.expires_at,
                revoked_at=NULL, approved_by=excluded.approved_by,
                updated_at=excluded.updated_at
        """, (agent_id, proxy, secret, port, now.isoformat(timespec="seconds"),
              expires.isoformat(timespec="seconds"), "admin", now.isoformat(timespec="seconds")))
        con.commit()
    finally:
        con.close()
    _start_visitor(agent_id, proxy, secret, port)
    cred = _load_or_create_cred(agent_id)
    audit("tunnel_approve", agent_id,
          {"ttl_minutes": ttl, "local_port": port,
           "ssh_user": cred.get("ssh_user")}, request=request)
    return {"ok": True, "status": "approved", "local_port": port,
            "ssh_user": cred.get("ssh_user"),
            "ssh_command": f"ssh -i <manager_private_key> -p {port} ptm@127.0.0.1",
            "key_fp": cred.get("key_fp"),
            "hint": "设备在下次心跳（≤20 秒）后应用隧道配置",
            "expires_at": expires.isoformat(timespec="seconds")}


@app.post("/api/agents/{agent_id}/tunnel/revoke")
def revoke_tunnel(agent_id: str, request: Request = None,
                  _: None = Depends(require_admin)):
    now = now_iso()
    con = db()
    try:
        row = con.execute("SELECT * FROM tunnels WHERE agent_id=?", (agent_id,)).fetchone()
        if not row:
            return {"ok": True, "status": "none"}
        con.execute("UPDATE tunnels SET status='revoked', revoked_at=?, updated_at=? "
                    "WHERE agent_id=?", (now, now, agent_id))
        con.commit()
    finally:
        con.close()
    _kill_visitor(agent_id)
    audit("tunnel_revoke", agent_id, {"local_port": row["local_port"] if "local_port" in row.keys() else None}, request=request)
    return {"ok": True, "status": "revoked"}


# ---------------------------------------------------------------------------
# command whitelist
# ---------------------------------------------------------------------------
class WhitelistReq(BaseModel):
    name: str = ""
    command: str
    enabled: bool = True


@app.get("/api/whitelist")
def list_whitelist(_: None = Depends(require_admin)):
    con = db()
    try:
        rows = con.execute("SELECT * FROM command_whitelist ORDER BY id").fetchall()
        return {"items": [dict(r) for r in rows]}
    finally:
        con.close()


@app.post("/api/whitelist")
def add_whitelist(req: WhitelistReq, request: Request = None,
                  _: None = Depends(require_admin)):
    command = (req.command or "").strip()
    if not command:
        raise HTTPException(status_code=400, detail="命令不能为空")
    name = (req.name or command).strip()
    now = now_iso()
    con = db()
    try:
        try:
            con.execute(
                "INSERT INTO command_whitelist(name,command,enabled,created_at,updated_at) "
                "VALUES(?,?,?,?,?)", (name, command, 1 if req.enabled else 0, now, now))
        except sqlite3.IntegrityError:
            raise HTTPException(status_code=409, detail="该命令已存在")
        con.commit()
    finally:
        con.close()
    audit("whitelist_add", detail={"name": name, "command": command}, request=request)
    return {"ok": True}


@app.put("/api/whitelist/{item_id}")
def update_whitelist(item_id: int, req: WhitelistReq, request: Request = None,
                     _: None = Depends(require_admin)):
    con = db()
    try:
        cur = con.execute(
            "UPDATE command_whitelist SET name=?, command=?, enabled=?, updated_at=? "
            "WHERE id=?",
            ((req.name or req.command).strip(), req.command.strip(), 1 if req.enabled else 0,
             now_iso(), item_id))
        con.commit()
        if cur.rowcount != 1:
            raise HTTPException(status_code=404, detail="白名单项不存在")
    finally:
        con.close()
    audit("whitelist_update", detail={"id": item_id, "command": req.command}, request=request)
    return {"ok": True}


@app.delete("/api/whitelist/{item_id}")
def delete_whitelist(item_id: int, request: Request = None,
                     _: None = Depends(require_admin)):
    con = db()
    try:
        row = con.execute("SELECT * FROM command_whitelist WHERE id=?", (item_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="白名单项不存在")
        con.execute("DELETE FROM command_whitelist WHERE id=?", (item_id,))
        con.commit()
    finally:
        con.close()
    audit("whitelist_delete", detail={"id": item_id, "command": row["command"]},
          request=request)
    return {"ok": True}


@app.get("/api/audit")
def list_audit(limit: int = 200, _: None = Depends(require_admin)):
    con = db()
    try:
        rows = con.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?",
                           (max(1, min(int(limit or 200), 1000)),)).fetchall()
        return {"items": [dict(r) for r in rows]}
    finally:
        con.close()


# ---------------------------------------------------------------------------
# remote file browsing (over SSH tunnel, read-only)
# ---------------------------------------------------------------------------
def _tunnel_ssh_ctx(agent_id: str) -> dict:
    con = db()
    try:
        t = con.execute("SELECT * FROM tunnels WHERE agent_id=?", (agent_id,)).fetchone()
        cred = con.execute("SELECT * FROM device_credentials WHERE agent_id=?",
                           (agent_id,)).fetchone()
    finally:
        con.close()
    if not t or t["status"] != "approved":
        raise HTTPException(status_code=400, detail="SSH 隧道未批准")
    if not t["expires_at"] or datetime.fromisoformat(t["expires_at"]) < datetime.now():
        raise HTTPException(status_code=400, detail="SSH 隧道已过期")
    if not cred:
        raise HTTPException(status_code=400, detail="设备 SSH 凭据未生成，请先点击允许 SSH")
    if not (agent_id in _visitor_procs and _visitor_procs[agent_id].poll() is None):
        raise HTTPException(status_code=503, detail="visitor 未运行")
    return {"port": int(t["local_port"]), "ssh_user": cred["ssh_user"],
            "key_path": cred["key_path"]}


def _ssh_connect(ctx: dict, attempts: int = 6):
    """连接设备 SSH；新批准 / 设备心跳应用配置前可能短暂失败，自动重试。"""
    import paramiko
    last = None
    for i in range(max(1, attempts)):
        cli = paramiko.SSHClient()
        cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            key = paramiko.Ed25519Key.from_private_key_file(ctx["key_path"])
            cli.connect("127.0.0.1", port=ctx["port"], username=ctx["ssh_user"], pkey=key,
                        timeout=8, banner_timeout=8, auth_timeout=8,
                        look_for_keys=False, allow_agent=False)
            return cli
        except Exception as e:
            last = e
            try:
                cli.close()
            except Exception:
                pass
            if i + 1 < attempts:
                time.sleep(1.0)
    raise RuntimeError(f"SSH 隧道未就绪（设备可能尚未应用隧道配置，请 20 秒后重试）: {last}")


def _ssh_read(agent_id: str, path: str, max_bytes: int = 2 * 1024 * 1024) -> bytes:
    ctx = _tunnel_ssh_ctx(agent_id)
    cli = _ssh_connect(ctx)
    try:
        sftp = cli.open_sftp()
        try:
            with sftp.open(path, "rb") as f:
                data = f.read(max_bytes + 1)
        finally:
            sftp.close()
        return data[:max_bytes]
    finally:
        try:
            cli.close()
        except Exception:
            pass


ALLOWED_REMOTE_ROOTS = ("/data/product_test", "/factory/OEMconfig.ini")


def _safe_remote_path(path: str) -> str:
    raw = (path or "/data/product_test/log").strip()
    base = "/data/product_test"
    if not raw.startswith("/"):
        raw = posixpath.join(base, raw)
    norm = posixpath.normpath(raw)
    allowed = False
    for root in ALLOWED_REMOTE_ROOTS:
        if norm == root or norm.startswith(root.rstrip("/") + "/"):
            allowed = True
            break
    if not allowed:
        raise HTTPException(status_code=400,
                            detail="路径超出允许范围（/data/product_test 或 /factory/OEMconfig.ini）")
    return norm


def _ssh_list(agent_id: str, path: str) -> list[dict]:
    ctx = _tunnel_ssh_ctx(agent_id)
    cli = _ssh_connect(ctx)
    try:
        sftp = cli.open_sftp()
        try:
            out = []
            for a in sftp.listdir_attr(path):
                out.append({"name": a.filename, "size": a.st_size,
                            "mtime": datetime.fromtimestamp(a.st_mtime).isoformat(timespec="seconds"),
                            "dir": bool(a.st_mode & 0o040000)})
            out.sort(key=lambda x: (not x["dir"], x["name"].lower()))
            return out
        finally:
            sftp.close()
    finally:
        try:
            cli.close()
        except Exception:
            pass


@app.get("/api/agents/{agent_id}/files")
def list_files(agent_id: str, path: str = "/data/product_test/log",
               _: None = Depends(require_admin)):
    safe = _safe_remote_path(path)
    try:
        items = _ssh_list(agent_id, safe)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"目录不存在: {safe}")
    except Exception as e:
        raise HTTPException(status_code=503 if "隧道未就绪" in str(e) else 502,
                            detail=f"读取文件列表失败: {e}")
    return {"path": safe, "items": items}


@app.get("/api/agents/{agent_id}/files/read")
def read_file(agent_id: str, path: str, _: None = Depends(require_admin)):
    safe = _safe_remote_path(path)
    try:
        data = _ssh_read(agent_id, safe)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"文件不存在: {safe}")
    except Exception as e:
        raise HTTPException(status_code=503 if "隧道未就绪" in str(e) else 502,
                            detail=f"读取文件失败: {e}")
    try:
        text = data.decode("utf-8", errors="replace")
    except Exception:
        text = ""
    return {"path": safe, "size": len(data), "text": text}


@app.get("/api/agents/{agent_id}/files/download")
def download_file(agent_id: str, path: str, _: None = Depends(require_admin)):
    safe = _safe_remote_path(path)
    try:
        data = _ssh_read(agent_id, safe, max_bytes=20 * 1024 * 1024)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"文件不存在: {safe}")
    except Exception as e:
        raise HTTPException(status_code=503 if "隧道未就绪" in str(e) else 502,
                            detail=f"下载文件失败: {e}")
    return Response(content=data, media_type="application/octet-stream",
                    headers={"Content-Disposition":
                             f'attachment; filename="{posixpath.basename(safe)}"'})


# ---------------------------------------------------------------------------
# browser web terminal (xterm.js -> websocket -> paramiko shell via tunnel)
# ---------------------------------------------------------------------------
def _ws_session_ok(ws: WebSocket) -> bool:
    try:
        cfg = load_config()
        val = ws.cookies.get(COOKIE) or ""
        return valid_session(cfg["secret"], val)
    except Exception:
        return False


@app.websocket("/api/agents/{agent_id}/terminal/ws")
async def terminal_ws(ws: WebSocket, agent_id: str):
    if not _ws_session_ok(ws):
        await ws.close(code=4401)
        return
    try:
        ctx = _tunnel_ssh_ctx(agent_id)
    except HTTPException as e:
        await ws.accept()
        await ws.send_text(f"\r\n[错误] {e.detail}\r\n")
        await ws.close()
        return
    await ws.accept()
    import asyncio
    import paramiko

    loop = asyncio.get_running_loop()
    cli = paramiko.SSHClient()
    cli.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        key = paramiko.Ed25519Key.from_private_key_file(ctx["key_path"])
        def _connect():
            cli.connect("127.0.0.1", port=ctx["port"], username=ctx["ssh_user"], pkey=key,
                        timeout=10, banner_timeout=10, auth_timeout=10,
                        look_for_keys=False, allow_agent=False)
            ch = cli.invoke_shell(term="xterm-256color", width=120, height=32)
            ch.settimeout(0.2)
            return ch
        chan = await loop.run_in_executor(None, _connect)
    except Exception as e:
        await ws.send_text(f"\r\n[连接失败] {e}\r\n")
        try:
            await ws.close()
        except Exception:
            pass
        return

    async def reader():
        try:
            while True:
                if not _ws_session_ok(ws):
                    break
                try:
                    data = await loop.run_in_executor(None, lambda: chan.recv(4096))
                except Exception:
                    data = b""
                if data:
                    await ws.send_bytes(data)
                else:
                    if chan.closed or chan.exit_status_ready():
                        break
                    await asyncio.sleep(0.05)
        except Exception:
            pass
        finally:
            try:
                await ws.close()
            except Exception:
                pass

    task = asyncio.create_task(reader())
    try:
        while True:
            msg = await ws.receive()
            if msg.get("type") == "websocket.disconnect":
                break
            if msg.get("bytes") is not None:
                chan.send(msg["bytes"])
            elif msg.get("text"):
                text = msg["text"]
                if text.startswith("{"):
                    try:
                        j = json.loads(text)
                        if "resize" in j:
                            cols = int(j["resize"][0]); rows = int(j["resize"][1])
                            chan.resize_pty(width=cols, height=rows)
                            continue
                    except Exception:
                        pass
                chan.send(text.encode())
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        try:
            chan.close()
        except Exception:
            pass
        try:
            cli.close()
        except Exception:
            pass
        task.cancel()


# ---------------------------------------------------------------------------
# device aliases (名字/身份验证，创建后始终保留在设备列表)
# ---------------------------------------------------------------------------
class AliasReq(BaseModel):
    alias: str
    agent_id: str = ""
    sn: str = ""
    device_sn: str = ""
    mac0: str = ""
    mac1: str = ""
    note: str = ""


@app.get("/api/aliases/{alias_id}")
def get_alias(alias_id: int, _: None = Depends(require_admin)):
    con = db()
    try:
        row = con.execute("SELECT * FROM device_aliases WHERE id=?", (alias_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="别名不存在")
        return {"item": _alias_public(dict(row))}
    finally:
        con.close()


@app.get("/api/aliases")
def list_aliases(_: None = Depends(require_admin)):
    con = db()
    try:
        rows = con.execute("SELECT * FROM device_aliases ORDER BY id").fetchall()
        return {"items": [_alias_public(dict(r)) for r in rows]}
    finally:
        con.close()


@app.post("/api/aliases")
def create_alias(req: AliasReq, request: Request = None,
                 _: None = Depends(require_admin)):
    alias = (req.alias or "").strip()
    if not alias:
        raise HTTPException(status_code=400, detail="别名不能为空")
    now = now_iso()
    con = db()
    try:
        agent_id = req.agent_id.strip()
        sn, dsn = req.sn.strip(), req.device_sn.strip()
        mac0, mac1 = req.mac0.strip(), req.mac1.strip()
        if agent_id and not (sn or dsn or mac0 or mac1):
            arow = con.execute("SELECT * FROM agents WHERE agent_id=?", (agent_id,)).fetchone()
            if arow:
                a = _agent_public(dict(arow))
                ident = (a.get("payload") or {}).get("identity") or {}
                sn = ident.get("sn") or a.get("sn") or ""
                dsn = ident.get("device_sn") or a.get("device_sn") or ""
                mac0 = ident.get("mac0") or a.get("mac0") or ""
                mac1 = ident.get("mac1") or a.get("mac1") or ""
        if not (sn or dsn or mac0 or mac1):
            raise HTTPException(status_code=400,
                                detail="请填写至少一个身份字段（SN / Device SN / MAC0 / MAC1）")
        if not agent_id and (sn or dsn or mac0 or mac1):
            for arow in con.execute("SELECT * FROM agents").fetchall():
                a = _agent_public(dict(arow))
                payload = a.get("payload") or {}
                probe = {"sn": sn, "device_sn": dsn, "mac0": mac0, "mac1": mac1}
                if _alias_matches_agent(probe, a["agent_id"], payload):
                    agent_id = a["agent_id"]
                    break
        try:
            con.execute(
                "INSERT INTO device_aliases(alias,agent_id,sn,device_sn,mac0,mac1,note,"
                "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (alias, agent_id, sn, dsn, mac0, mac1, req.note.strip(), now, now))
        except sqlite3.IntegrityError:
            raise HTTPException(status_code=409, detail="别名已存在")
        con.commit()
        row = con.execute("SELECT * FROM device_aliases WHERE alias=?", (alias,)).fetchone()
    finally:
        con.close()
    audit("alias_create", req.agent_id.strip(),
          {"id": row["id"], "alias": alias, "sn": req.sn, "device_sn": req.device_sn},
          request=request)
    return {"ok": True, "item": _alias_public(dict(row))}


@app.put("/api/aliases/{alias_id}")
def update_alias(alias_id: int, req: AliasReq, request: Request = None,
                 _: None = Depends(require_admin)):
    alias = (req.alias or "").strip()
    if not alias:
        raise HTTPException(status_code=400, detail="别名不能为空")
    con = db()
    try:
        try:
            cur = con.execute(
                "UPDATE device_aliases SET alias=?, agent_id=?, sn=?, device_sn=?, "
                "mac0=?, mac1=?, note=?, updated_at=? WHERE id=?",
                (alias, req.agent_id.strip(), req.sn.strip(), req.device_sn.strip(),
                 req.mac0.strip(), req.mac1.strip(), req.note.strip(), now_iso(), alias_id))
        except sqlite3.IntegrityError:
            raise HTTPException(status_code=409, detail="别名已存在")
        con.commit()
        if cur.rowcount != 1:
            raise HTTPException(status_code=404, detail="别名不存在")
        row = con.execute("SELECT * FROM device_aliases WHERE id=?", (alias_id,)).fetchone()
    finally:
        con.close()
    audit("alias_update", req.agent_id.strip(), {"id": alias_id, "alias": alias},
          request=request)
    return {"ok": True, "item": _alias_public(dict(row))}


@app.delete("/api/aliases/{alias_id}")
def delete_alias(alias_id: int, request: Request = None,
                 _: None = Depends(require_admin)):
    con = db()
    try:
        row = con.execute("SELECT * FROM device_aliases WHERE id=?", (alias_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="别名不存在")
        con.execute("DELETE FROM device_aliases WHERE id=?", (alias_id,))
        con.commit()
    finally:
        con.close()
    audit("alias_delete", row["agent_id"] or "", {"id": alias_id, "alias": row["alias"]},
          request=request)
    return {"ok": True}


@app.get("/api/search")
def search(sn: str = "", _: None = Depends(require_admin)):
    q = (sn or "").strip()
    if not q:
        return {"items": []}
    con = db()
    try:
        rows = con.execute("""
            SELECT b.sn, b.kind, b.identity_json, b.updated_at,
                   a.agent_id, a.hostname, a.ip, a.last_seen, a.payload_json,
                   (SELECT al.alias FROM device_aliases al
                     WHERE al.agent_id=a.agent_id ORDER BY al.id LIMIT 1) AS alias
            FROM bindings b JOIN agents a ON a.agent_id=b.agent_id
            WHERE b.sn=? OR b.sn LIKE ?
               OR a.agent_id IN (SELECT agent_id FROM device_aliases
                                  WHERE alias LIKE ? AND agent_id IS NOT NULL AND agent_id != '')
            ORDER BY b.updated_at DESC LIMIT 50
        """, (q, f"%{q}%", f"%{q}%")).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                ident = json.loads(d.pop("identity_json") or "{}")
            except Exception:
                ident = {}
            try:
                payload = json.loads(d.pop("payload_json") or "{}")
            except Exception:
                payload = {}
            out.append({**d, "identity": ident,
                        "alias": d.get("alias") or "",
                        "online": is_online(d.get("last_seen") or ""),
                        "agent": {"hostname": d.get("hostname"), "ip": d.get("ip"),
                                  "alias": d.get("alias") or "",
                                  "product_test": payload.get("product_test")}})
        return {"items": out}
    finally:
        con.close()


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    return JSONResponse(status_code=500, content={"detail": f"服务器异常: {exc}"})
