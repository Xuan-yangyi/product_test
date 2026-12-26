#!/usr/bin/env bash
# Product Test 一键安装/部署脚本
#
# 用法（在 GitHub clone 下来的目录里）：
#   sudo ./install.sh
#   sudo ./install.sh --prefix /data/product_test
#   sudo ./install.sh --offline
#   sudo ./install.sh --check
#   sudo ./install.sh --with-console
#   sudo ./install.sh --with-kiosk
#   sudo ./install.sh --with-sn-monitor
#   sudo ./install.sh --force
#
# 默认行为：
#   - 安装目录 /data/product_test（可用 --prefix 改）
#   - 前置检查：发行版/systemd/Python/架构/端口/磁盘/离线资源
#   - 系统依赖 apt 安装（--skip-apt 跳过）
#   - Python venv + pip 依赖（--system-python / --skip-pip 可改）
#   - 前端使用仓库内 frontend/dist（缺失才尝试 npm build）
#   - MediaMTX v1.8.0 按架构安装到 /opt/mediamtx（--no-mediamtx 跳过）
#   - TFTP 默认用内置服务：停用系统 tftpd-hpa/dnsmasq，69 端口留给生产流程
#   - 安装 systemd：product-test.service、product-test-mediamtx.service
#
# 离线包：--offline 使用 deploy/wheels + deploy/mediamtx_v1.8.0_linux_*.tar.gz
set -euo pipefail

RED=$'\033[0;31m'; GREEN=$'\033[0;32m'; YELLOW=$'\033[1;33m'; NC=$'\033[0m'
info()  { echo -e "${GREEN}[install]${NC} $*"; }
warn()  { echo -e "${YELLOW}[warn]${NC} $*"; }
die()   { echo -e "${RED}[error]${NC} $*" >&2; exit 1; }

ROOT="$(cd "$(dirname "$0")" && pwd)"
SRC="$ROOT"
PREFIX="${PT_PREFIX:-/data/product_test}"
USE_VENV=1
WITH_MEDIAMTX=1
WITH_KIOSK=0
WITH_CONSOLE=0
WITH_SN_MONITOR=0
SKIP_APT=0
SKIP_PIP=0
OFFLINE=0
FORCE=0
CHECK_ONLY=0

usage() {
    sed -n '1,/^set -euo pipefail$/p' "$0" | sed '1d;$d;s/^# \{0,1\}//'
    exit 0
}

while [ $# -gt 0 ]; do
    case "$1" in
        --prefix) PREFIX="$2"; shift 2 ;;
        --system-python) USE_VENV=0; shift ;;
        --no-mediamtx) WITH_MEDIAMTX=0; shift ;;
        --with-console) WITH_CONSOLE=1; shift ;;
        --with-kiosk) WITH_KIOSK=1; shift ;;
        --with-sn-monitor) WITH_SN_MONITOR=1; shift ;;
        --skip-apt) SKIP_APT=1; shift ;;
        --skip-pip) SKIP_PIP=1; shift ;;
        --offline) OFFLINE=1; SKIP_APT=1; shift ;;
        --force) FORCE=1; shift ;;
        --check|--preflight-only) CHECK_ONLY=1; shift ;;
        -h|--help) usage ;;
        *) die "未知参数: $1（--help 查看用法）" ;;
    esac
done

if [ "$WITH_CONSOLE" -eq 1 ] && [ "$WITH_KIOSK" -eq 1 ]; then
    die "--with-console 和 --with-kiosk 只能选一个：两者都占用 HDMI"
fi

[ "$(id -u)" -eq 0 ] || exec sudo -E bash "$0" "$@"

# ---------------------------------------------------------------------------
# 0. 前置检查
# ---------------------------------------------------------------------------
preflight() {
    local errs=0
    info "前置检查"
    if [ -r /etc/os-release ]; then
        # shellcheck disable=SC1091
        . /etc/os-release
        case "${ID:-}" in
            ubuntu|debian|linuxmint|pop|raspbian) info "发行版: ${PRETTY_NAME:-$ID}" ;;
            *) warn "发行版 ${ID:-unknown} 未验证（脚本使用 apt）"
               [ "$FORCE" -eq 1 ] || errs=$((errs + 1)) ;;
        esac
    else
        warn "缺少 /etc/os-release，无法识别发行版"
        [ "$FORCE" -eq 1 ] || errs=$((errs + 1))
    fi

    if ! command -v systemctl >/dev/null 2>&1 || [ ! -d /run/systemd/system ]; then
        warn "未检测到 systemd"
        [ "$FORCE" -eq 1 ] || errs=$((errs + 1))
    fi

    if ! command -v python3 >/dev/null 2>&1; then
        warn "缺少 python3"
        errs=$((errs + 1))
    else
        local pv
        pv="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
        case "$pv" in
            3.8|3.9|3.10|3.11|3.12) info "Python $pv" ;;
            *) warn "Python $pv 未验证（建议 3.10）"
               [ "$FORCE" -eq 1 ] || errs=$((errs + 1)) ;;
        esac
    fi

    case "$(uname -m)" in
        aarch64|arm64|x86_64|amd64) ;;
        *) warn "架构 $(uname -m) 不支持"; errs=$((errs + 1)) ;;
    esac

    for f in backend/main.py backend/requirements.txt frontend/dist/index.html \
             deploy/systemd/product-test.service; do
        [ -e "$ROOT/$f" ] || { warn "缺少 $f"; errs=$((errs + 1)); }
    done
    [ -f "$ROOT/data/audio/tinyplay" ] || warn "缺少 data/audio/tinyplay（语音提示不可用）"

    for c in tar curl; do
        command -v "$c" >/dev/null 2>&1 || { warn "缺少命令 $c"; errs=$((errs + 1)); }
    done

    local parent avail
    parent="$(dirname "$PREFIX")"
    mkdir -p "$parent" 2>/dev/null || true
    avail="$(df -Pk "$parent" 2>/dev/null | awk 'NR==2{print $4}')"
    if [ -n "${avail:-}" ] && [ "$avail" -lt 2097152 ]; then
        warn "磁盘剩余不足 2GB（$((avail / 1024))MB）"
        [ "$FORCE" -eq 1 ] || errs=$((errs + 1))
    fi

    if command -v ss >/dev/null 2>&1; then
        for p in 8099 1935 8889; do
            if ss -tln 2>/dev/null | grep -q ":$p "; then
                if [ "$p" = 8099 ] && systemctl is-active --quiet product-test 2>/dev/null; then
                    info "端口 8099 由现有 product-test 占用，将重启"
                elif { [ "$p" = 1935 ] || [ "$p" = 8889 ]; } && \
                     systemctl is-active --quiet product-test-mediamtx 2>/dev/null; then
                    info "端口 $p 由现有 product-test-mediamtx 占用，将重启"
                else
                    warn "端口 $p 已被占用"
                    [ "$FORCE" -eq 1 ] || errs=$((errs + 1))
                fi
            fi
        done
        if ss -uln 2>/dev/null | grep -q ':69 '; then
            warn "UDP 69 已被占用（安装会尝试停用 tftpd-hpa/dnsmasq）"
        else
            info "UDP 69 空闲"
        fi
    else
        warn "缺少 ss，跳过端口检查"
    fi

    if [ "$OFFLINE" -eq 1 ]; then
        if [ "$SKIP_PIP" -eq 0 ] && [ ! -d "$ROOT/deploy/wheels" ]; then
            warn "离线模式缺少 deploy/wheels"; errs=$((errs + 1))
        fi
        if [ "$WITH_MEDIAMTX" -eq 1 ] && \
           ! compgen -G "$ROOT/deploy/mediamtx_v1.8.0_linux_*.tar.gz" >/dev/null; then
            warn "离线模式缺少 MediaMTX 本地包（deploy/mediamtx_v1.8.0_linux_*.tar.gz）"
            errs=$((errs + 1))
        fi
    fi

    [ "$errs" -eq 0 ] || die "前置检查失败（$errs 项），可加 --force 跳过"
    info "前置检查通过"
}

preflight
if [ "$CHECK_ONLY" -eq 1 ]; then
    info "仅执行前置检查，退出"
    exit 0
fi

info "安装目录: $PREFIX"

# ---------------------------------------------------------------------------
# 1. 系统依赖
# ---------------------------------------------------------------------------
if [ "$OFFLINE" -eq 0 ] && [ "$SKIP_APT" -eq 0 ]; then
    info "安装系统依赖（python3/venv/alsa-utils/curl/tar/gzip）"
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq || warn "apt-get update 失败，继续尝试安装"
    PKGS="python3 python3-pip python3-venv curl ca-certificates alsa-utils tar gzip"
    if [ "$WITH_KIOSK" -eq 1 ]; then
        PKGS="$PKGS libqt5webenginewidgets5 libgl1-mesa-dri fonts-noto-cjk"
    fi
    if [ "$WITH_CONSOLE" -eq 1 ]; then
        PKGS="$PKGS libqt5widgets5 libqt5network5 libdrm2 fonts-noto-cjk"
    fi
    # shellcheck disable=SC2086
    apt-get install -y --no-install-recommends $PKGS || \
        warn "部分系统包装失败，请检查网络/源"
else
    info "跳过 apt（--offline/--skip-apt）"
fi

# ---------------------------------------------------------------------------
# 2. 同步到安装目录（保留现场配置）
# ---------------------------------------------------------------------------
if [ "$ROOT" != "$PREFIX" ]; then
    info "同步代码到 $PREFIX（保留已有现场配置）"
    mkdir -p "$PREFIX"
    tar -C "$ROOT" \
        --exclude=.git --exclude=node_modules --exclude=.venv \
        --exclude=cfg/production_config.json --exclude=cfg/idh_config.json \
        --exclude=cfg/station_config.json --exclude=cfg/webserver.env \
        --exclude=cfg/ai_config.json --exclude=cfg/mariadb.cfg --exclude=cfg/mes.cfg \
        -cf - . | tar -C "$PREFIX" -xf -
    ROOT="$PREFIX"
fi
cd "$ROOT"

# 现场缺失的配置补默认值
[ -f cfg/production_config.json ] || cp -a "$SRC/cfg/production_config.json" cfg/ 2>/dev/null || true
[ -f cfg/station_config.json ] || echo '{"stations": []}' > cfg/station_config.json

mkdir -p data/Firmware/cv84x6/tftp data/production log/production data/audio /data/tftp
info "目录已准备: data/Firmware/cv84x6/tftp, data/production, log/production, data/audio, /data/tftp"

# ---------------------------------------------------------------------------
# 3. Python 依赖
# ---------------------------------------------------------------------------
PIP_ARGS=()
if [ "$OFFLINE" -eq 1 ]; then
    PIP_ARGS+=(--no-index --find-links "$ROOT/deploy/wheels")
fi

if [ "$USE_VENV" -eq 1 ] && [ ! -x "$ROOT/.venv/bin/python" ] && [ "$SKIP_PIP" -eq 0 ]; then
    info "创建 venv: $ROOT/.venv"
    if ! python3 -m venv "$ROOT/.venv"; then
        warn "venv 创建失败（可能缺 python3-venv），改用系统 python"
        USE_VENV=0
    fi
fi
if [ "$USE_VENV" -eq 1 ] && [ -x "$ROOT/.venv/bin/python" ]; then
    PY="$ROOT/.venv/bin/python"
else
    PY="$(command -v python3)"
fi

if [ "$SKIP_PIP" -eq 0 ]; then
    info "安装 Python 依赖（$([ "$OFFLINE" -eq 1 ] && echo "离线 wheels" || echo "在线 pip")）"
    if [ "$OFFLINE" -eq 0 ]; then
        "$PY" -m pip install -q --upgrade pip || warn "pip upgrade 失败，继续"
    fi
    if ! "$PY" -m pip install -q ${PIP_ARGS[@]+"${PIP_ARGS[@]}"} -r backend/requirements.txt; then
        if [ "$OFFLINE" -eq 1 ]; then
            die "离线依赖安装失败（检查 deploy/wheels 是否包含 cp310 aarch64 wheels）"
        fi
        warn "pip 安装失败（PEP668？）；建议改用 venv 或 --skip-pip"
    fi
fi
info "Python: $PY"

# ---------------------------------------------------------------------------
# 4. 前端 dist
# ---------------------------------------------------------------------------
if [ -f frontend/dist/index.html ]; then
    info "使用仓库内前端构建产物 frontend/dist"
elif command -v npm >/dev/null 2>&1; then
    info "frontend/dist 缺失，使用 npm 构建"
    (cd frontend && npm ci && npm run build)
else
    die "frontend/dist 缺失且未安装 node/npm；请从 release 提供 dist 或安装 node"
fi

# ---------------------------------------------------------------------------
# 5. MediaMTX（按架构）
# ---------------------------------------------------------------------------
if [ "$WITH_MEDIAMTX" -eq 1 ]; then
    if [ -x /opt/mediamtx/mediamtx ]; then
        info "MediaMTX 已存在: /opt/mediamtx/mediamtx"
    else
        case "$(uname -m)" in
            aarch64|arm64) MTX_ARCH=arm64v8 ;;
            x86_64|amd64)  MTX_ARCH=amd64 ;;
            *) die "不支持的架构: $(uname -m)" ;;
        esac
        MTX_VER=v1.8.0
        LOCAL_TGZ="$ROOT/deploy/mediamtx_${MTX_VER}_linux_${MTX_ARCH}.tar.gz"
        TGZ="/tmp/mediamtx_${MTX_VER}_${MTX_ARCH}.tar.gz"
        if [ -f "$LOCAL_TGZ" ]; then
            info "使用本地 MediaMTX 包: $LOCAL_TGZ"
            TGZ="$LOCAL_TGZ"
        else
            if [ "$OFFLINE" -eq 1 ]; then
                die "离线模式需要本地 MediaMTX 包: $LOCAL_TGZ"
            fi
            URL="https://github.com/bluenviron/mediamtx/releases/download/${MTX_VER}/mediamtx_${MTX_VER}_linux_${MTX_ARCH}.tar.gz"
            info "下载 MediaMTX: $URL"
            curl -fL --retry 3 -o "$TGZ" "$URL" || die "MediaMTX 下载失败（离线可放到 deploy/ 下）"
        fi
        TMP="$(mktemp -d)"
        tar -xzf "$TGZ" -C "$TMP"
        mkdir -p /opt/mediamtx
        install -m 0755 "$TMP/mediamtx" /opt/mediamtx/mediamtx
        rm -rf "$TMP"
        info "MediaMTX 已安装: /opt/mediamtx/mediamtx"
    fi

    # ffmpeg 路径：优先 sophon-ffmpeg-latest，其次任意 sophon-ffmpeg_*
    FF=""
    if [ -x /opt/sophon/sophon-ffmpeg-latest/bin/ffmpeg ]; then
        FF=/opt/sophon/sophon-ffmpeg-latest/bin/ffmpeg
    else
        FF="$(ls -1 /opt/sophon/sophon-ffmpeg_*/bin/ffmpeg 2>/dev/null | sort -V | tail -1 || true)"
    fi
    if [ -n "$FF" ]; then
        cp -a mediamtx.yml "mediamtx.yml.bak-$(date +%Y%m%d-%H%M%S)" 2>/dev/null || true
        sed -i -E "s#/opt/sophon/sophon-ffmpeg_[0-9.]+/bin/ffmpeg#${FF}#g" mediamtx.yml
        # 后端 screen_snapshot/screen_check 也依赖 ffmpeg；root 服务 PATH 不可靠，
        # 安装时补 /usr/local/bin 软链（代码仍优先绝对路径）。
        ln -sfn "$FF" /usr/local/bin/ffmpeg 2>/dev/null || true
        FFP="$(dirname "$FF")/ffprobe"
        [ -x "$FFP" ] && ln -sfn "$FFP" /usr/local/bin/ffprobe 2>/dev/null || true
        info "mediamtx.yml ffmpeg -> $FF；/usr/local/bin/ffmpeg 软链已更新"
    else
        warn "未找到 Sophon ffmpeg，cam_screen 转码可能不可用"
    fi
fi

# 相机地址统一：mediamtx + systemd drop-in 从 cfg/camera_config.json 生成
if [ -f sn_monitor/deploy/apply_camera_config.py ]; then
    python3 sn_monitor/deploy/apply_camera_config.py --systemd || \
        warn "apply_camera_config.py 执行失败（检查 cfg/camera_config.json）"
fi

# ---------------------------------------------------------------------------
# 6. TFTP：默认内置，释放 69 端口
# ---------------------------------------------------------------------------
info "配置 TFTP（默认内置服务）"
systemctl disable --now tftpd-hpa 2>/dev/null || true
if systemctl is-active --quiet dnsmasq 2>/dev/null; then
    if grep -qE '^[[:space:]]*enable-tftp' /etc/dnsmasq.conf /etc/dnsmasq.d/* 2>/dev/null; then
        if ! grep -qE '^[[:space:]]*dhcp-range' /etc/dnsmasq.conf /etc/dnsmasq.d/* 2>/dev/null; then
            info "dnsmasq 仅用于 TFTP，停用并禁用"
            systemctl disable --now dnsmasq 2>/dev/null || true
        else
            warn "dnsmasq 同时提供 DHCP，未自动停用；请手动关闭其 TFTP 或改用外部 TFTP"
        fi
    fi
fi
if ss -ulnp 2>/dev/null | grep -q ':69 '; then
    warn "UDP 69 仍被占用；内置 TFTP 会在生产流程启动时绑定，可能失败"
    ss -ulnp 2>/dev/null | grep ':69 ' || true
else
    info "UDP 69 空闲，内置 TFTP 可用（流程启动时监听）"
fi

# 合并生产配置的 TFTP 默认值（不覆盖现场已有值）
"$PY" - <<'PY'
import json
from pathlib import Path
p = Path("cfg/production_config.json")
try:
    d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
except Exception:
    d = {}
t = d.setdefault("tftp", {})
t.setdefault("bind", "0.0.0.0")
t.setdefault("port", 69)
t.setdefault("blocksize", 1468)
t.setdefault("windowsize", 16)
t.setdefault("external", False)
t.setdefault("root", "")
a = d.setdefault("audio", {})
a.setdefault("enabled", True)
a.setdefault("dir", "data/audio")
a.setdefault("devices", ["hw:1,1"])
a.setdefault("tinyplay", {"bin": "data/audio/tinyplay", "card": 1,
                         "device": 1, "period": 320, "periods": 4})
f = d.setdefault("firmware", {})
f.setdefault("dir", "data/Firmware/cv84x6")
f.setdefault("file", "tftp")
p.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
PY
info "production_config.json TFTP/音频默认值已合并"

# ---------------------------------------------------------------------------
# 7. systemd 单元
# ---------------------------------------------------------------------------
install_unit() {
    local src="$1" dst="$2"
    sed -e "s|@ROOT@|$ROOT|g" -e "s|@PYTHON@|$PY|g" "$src" > "/etc/systemd/system/$dst"
}
info "安装 systemd 单元"
install_unit deploy/systemd/product-test.service product-test.service
systemctl daemon-reload
systemctl enable product-test

if [ "$WITH_MEDIAMTX" -eq 1 ] && [ -x /opt/mediamtx/mediamtx ]; then
    install_unit deploy/systemd/product-test-mediamtx.service product-test-mediamtx.service
    systemctl daemon-reload
    systemctl enable product-test-mediamtx
    systemctl restart product-test-mediamtx
    info "product-test-mediamtx 已启动"
fi

if [ "$WITH_SN_MONITOR" -eq 1 ]; then
    info "安装 SN 识别监控（已并入本仓库）"
    if ! /usr/bin/python3 -c "import cv2, numpy" 2>/dev/null; then
        warn "系统 python 缺少 opencv/numpy，尝试安装 opencv-python-headless"
        /usr/bin/python3 -m pip install opencv-python-headless || warn "opencv 安装失败，SN 监控可能无法启动"
    fi
    if ! /usr/bin/python3 -c "import flask" 2>/dev/null; then
        /usr/bin/python3 -m pip install flask || warn "flask 安装失败，调机预览将不可用（识别不受影响）"
    fi
    if ! /usr/bin/python3 -c "import zxingcpp" 2>/dev/null; then
        ZX_SITE="$(/usr/bin/python3 -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')"
        mkdir -p "$ZX_SITE"
        cp -r "$ROOT/sn_monitor/third_party/zxingcpp" "$ZX_SITE/" || warn "zxing-cpp 复制失败（QR 识别可能不可用）"
        info "zxing-cpp 已从仓库 third_party 安装到 $ZX_SITE"
    fi
    mkdir -p "$ROOT/sn_monitor/data/sn_results" "$ROOT/sn_monitor/data/debug"
    for u in sn-monitor sn-monitor-big sn-uploader sn-preview-ffmpeg; do
        systemctl disable --now "$u.service" 2>/dev/null || true
    done
    install_unit deploy/systemd/product-test-sn-monitor.service product-test-sn-monitor.service
    install_unit deploy/systemd/product-test-sn-uploader.service product-test-sn-uploader.service
    install_unit deploy/systemd/product-test-sn-preview.service product-test-sn-preview.service
    systemctl daemon-reload
    systemctl enable --now product-test-sn-monitor.service product-test-sn-uploader.service product-test-sn-preview.service
    info "SN 监控已启动：journalctl -u product-test-sn-monitor -f"
fi

if [ "$WITH_CONSOLE" -eq 1 ]; then
    CONSOLE_BIN=""
    for cand in qt_console/dist/product-test-console \
                qt_console/dist-bmcv/product-test-console \
                qt_console/build/product-test-console; do
        if [ -x "$cand" ]; then
            CONSOLE_BIN="$cand"
            break
        fi
    done
    if [ -z "$CONSOLE_BIN" ]; then
        warn "未找到 Qt console 预编译二进制（qt_console/dist/product-test-console），跳过原生控制台"
    else
        mkdir -p qt_console/build
        install -m 0755 "$CONSOLE_BIN" qt_console/build/product-test-console
        MISSING="$(ldd qt_console/build/product-test-console 2>/dev/null | grep 'not found' || true)"
        if [ -n "$MISSING" ]; then
            warn "Qt console 依赖库缺失，暂不启用:"
            echo "$MISSING" | sed 's/^/    /'
        else
            sed -e "s|/data/product_test|$ROOT|g" qt_console/product-test-console.service \
                > /etc/systemd/system/product-test-console.service
            id linaro >/dev/null 2>&1 && usermod -aG input linaro || true
            systemctl daemon-reload
            # 原生控制台与 kiosk/SophonHDMI 互斥，必须释放 HDMI
            systemctl disable --now product-test-ui SophonHDMI 2>/dev/null || true
            systemctl enable product-test-console
            systemctl restart product-test-console
            info "product-test-console（原生 Qt 控制台）已启动"
        fi
    fi
fi

if [ "$WITH_KIOSK" -eq 1 ]; then
    KIOSK_BIN=""
    if [ -x qt_kiosk/prebuilt/product-test-ui ]; then
        KIOSK_BIN=qt_kiosk/prebuilt/product-test-ui
        mkdir -p qt_kiosk/build
        install -m 0755 "$KIOSK_BIN" qt_kiosk/build/product-test-ui
    elif [ -x qt_kiosk/build/product-test-ui ]; then
        KIOSK_BIN=qt_kiosk/build/product-test-ui
    fi
    if [ -z "$KIOSK_BIN" ]; then
        warn "未找到 qt_kiosk 预编译二进制，跳过 kiosk"
    else
        MISSING="$(ldd qt_kiosk/build/product-test-ui 2>/dev/null | grep 'not found' || true)"
        if [ -n "$MISSING" ]; then
            warn "kiosk 依赖库缺失，暂不启用（保留 SophonHDMI）:"
            echo "$MISSING" | sed 's/^/    /'
            if [ "$OFFLINE" -eq 0 ] && [ "$SKIP_APT" -eq 0 ]; then
                DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
                    libqt5webenginewidgets5 libgl1-mesa-dri fonts-noto-cjk || true
                MISSING="$(ldd qt_kiosk/build/product-test-ui 2>/dev/null | grep 'not found' || true)"
            fi
        fi
        if [ -n "$MISSING" ]; then
            warn "仍缺少 Qt WebEngine 运行库，跳过 kiosk；可先安装 libqt5webenginewidgets5"
        else
            sed -e "s|/data/product_test|$ROOT|g" qt_kiosk/product-test-ui.service \
                > /etc/systemd/system/product-test-ui.service
            if [ -f qt_kiosk/99-cjk-fonts.conf ]; then
                install -m 0644 qt_kiosk/99-cjk-fonts.conf /etc/fonts/conf.d/99-cjk-fonts.conf
                fc-cache -f >/dev/null 2>&1 || true
            fi
            id linaro >/dev/null 2>&1 && usermod -aG input linaro || true
            systemctl daemon-reload
            systemctl disable --now SophonHDMI 2>/dev/null || true
            systemctl enable product-test-ui
            systemctl restart product-test-ui
            info "product-test-ui（HDMI kiosk）已启动"
        fi
    fi
fi

systemctl restart product-test
if [ "$WITH_CONSOLE" -eq 1 ] && systemctl is-active --quiet product-test-console; then
    # product-test 重启后让控制台重新连一次 API/健康状态
    systemctl restart product-test-console
fi

# ---------------------------------------------------------------------------
# 8. 校验
# ---------------------------------------------------------------------------
info "等待服务启动..."
OK=0
for _ in $(seq 1 30); do
    if curl -fsS --max-time 2 http://127.0.0.1:8099/api/health > /tmp/pt_health.$$ 2>/dev/null; then
        OK=1
        break
    fi
    sleep 1
done
if [ "$OK" -ne 1 ]; then
    systemctl --no-pager status product-test 2>/dev/null | tail -20 || true
    die "健康检查失败（等待 30s），查看 journalctl -u product-test"
fi
info "健康检查: $(cat /tmp/pt_health.$$)"
rm -f /tmp/pt_health.$$
CODE="$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 http://127.0.0.1:8099/ || true)"
[ "$CODE" = "200" ] && info "前端页面: HTTP 200" || warn "前端页面 HTTP $CODE"

if [ "$WITH_MEDIAMTX" -eq 1 ] && systemctl is-active --quiet product-test-mediamtx; then
    ss -tlnp 2>/dev/null | grep -E ':(1935|8889) ' >/dev/null && info "MediaMTX 端口 1935/8889 已监听" || warn "MediaMTX 端口未监听"
fi

cat <<EOF

============================================
  安装完成
  目录:      $ROOT
  Python:    $PY
  后端:      systemctl status product-test
  TFTP:      内置服务（流程启动时绑定 UDP 69）
  语音:      $ROOT/data/audio（tinyplay）
  前端:      $ROOT/frontend/dist
============================================
下一步：
  1. 访问 http://<本机IP>:8099
  2. 在“生产测试 → 工位配置”里填写工位号与固定 IP
  3. 在“IDH 工单”里填写工单号/产测码，拉取并导入
  4. 固件包放到 $ROOT/data/Firmware/cv84x6/tftp/
EOF
