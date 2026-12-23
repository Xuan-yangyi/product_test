#!/usr/bin/env bash
# Post-deploy verification for an SE9 product-test station.
#
# It checks the pieces that caused the "preview stutters / drops" regression:
#   1. backend and native Qt console services are active;
#   2. /api/health answers;
#   3. /api/v1/camera/status returns HTTP 200 with a camera list, even when the
#      local preview service (127.0.0.1:8091) is missing;
#   4. the console log does not show the old "board marked offline" behaviour.
#
# Usage:
#   scripts/verify_deploy.sh [host] [user]
#   PT_PASS=... scripts/verify_deploy.sh 10.80.40.30 linaro
#
# Exit code 0 = all mandatory checks passed.
set -u

HOST=${1:-10.80.40.30}
USER=${2:-linaro}
PASS=${PT_PASS:-linaro}
API=${PT_API_BASE:-http://127.0.0.1:8099}

SSH=(sshpass -p "$PASS" ssh -o StrictHostKeyChecking=no -o ConnectTimeout=8
     "$USER@$HOST")
remote() { "${SSH[@]}" "$1"; }

fail=0
ok() { printf '  ok    %s\n' "$1"; }
bad() { printf '  FAIL  %s\n' "$1"; fail=1; }
warn() { printf '  warn  %s\n' "$1"; }

echo "== verify $USER@$HOST =="

mode=$(remote '/data/product_test/scripts/desktop_mode.sh status 2>/dev/null' || true)
echo "  info  desktop mode: ${mode:-unknown}"

for svc in product-test product-test-console; do
  state=$(remote "systemctl is-active $svc" 2>/dev/null || true)
  if [ "$state" = active ]; then
    ok "$svc active"
  else
    bad "$svc is ${state:-unknown} (native mode needs both services)"
  fi
done

health=$(remote "curl -fsS -m 5 $API/api/health" 2>/dev/null || true)
case "$health" in
  *'"status":"ok"'*) ok "backend health: $health" ;;
  *) bad "backend health: ${health:-no response}" ;;
esac

resp=$(remote "curl -s -m 5 -w '\\n%{http_code}' $API/api/v1/camera/status" 2>/dev/null || true)
code=${resp##*$'\n'}
body=${resp%$'\n'*}
if [ "$code" = "200" ]; then
  ok "camera/status HTTP 200"
else
  bad "camera/status HTTP ${code:-none}: ${body:0:200}"
fi
case "$body" in
  *'"cameras"'*) ok "camera/status returns a camera list" ;;
  *) bad "camera/status body: ${body:0:200}" ;;
esac
case "$body" in
  *'"preview_online"'*) ok "camera/status has preview_online" ;;
  *) warn "camera/status lacks preview_online (old backend?)" ;;
esac

log=/data/product_test/log/product-test-console.log
tail=$(remote "tail -n 300 $log" 2>/dev/null || true)
# Only judge the current console session: the log is truncated on service
# start, but old lines can still be inside the tail window during a restart.
session=$(printf '%s\n' "$tail" |
  awk '/run_console: panel/ { buf = "" } { buf = buf $0 "\n" } END { printf "%s", buf }')
case "$tail" in
  *"run_console: panel"*) ok "console launcher log present" ;;
  *) warn "console launcher log missing" ;;
esac
case "$session" in
  *"board marked offline"*)
    bad "console still uses the old offline behaviour (kills screen RTSP)" ;;
  *"status API unavailable"*)
    warn "status API is degraded; screen RTSP is kept alive, open 调机预览 to confirm" ;;
  *"live fps"*)
    ok "console is reporting preview fps" ;;
  *)
    warn "no live fps in this session; open 调机预览 and run this check again" ;;
esac

bin_md5=$(remote 'md5sum /data/product_test/qt_console/build/product-test-console 2>/dev/null | cut -d" " -f1' || true)
echo "  info  console md5: ${bin_md5:-unknown}"
echo "  info  backend: $(remote "curl -s -m 5 $API/api/v1/system/version" 2>/dev/null || true)"

if [ "$fail" -ne 0 ]; then
  echo "RESULT: FAIL"
  exit 1
fi
echo "RESULT: PASS"
