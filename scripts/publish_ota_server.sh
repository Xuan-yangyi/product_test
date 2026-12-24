#!/usr/bin/env bash
# 在 OTA 发布服务器上归档一个升级包并原子更新版本清单。
#
# 用法：
#   publish_ota_server.sh <version> <package.tar.gz> [notes] [commit]
#
# 环境变量：
#   OTA_ROOT         默认 /data/product_test_ota
#   OTA_PUBLIC_BASE  默认 http://123.56.73.173/product-test-ota
#   OTA_WEB_LINK     nginx 暴露目录，默认 /var/www/html/product-test-ota
#   OTA_FORCE=1      允许同版本重复发布（sha 不同）
set -euo pipefail

VERSION="${1:?用法: $0 <version> <package.tar.gz> [notes] [commit]}"
SRC="${2:?缺少安装包路径}"
NOTES="${3:-产测平台软件升级}"
COMMIT="${4:-}"
ROOT="${OTA_ROOT:-/data/product_test_ota}"
BASE="${OTA_PUBLIC_BASE:-http://123.56.73.173/product-test-ota}"
WEB_LINK="${OTA_WEB_LINK:-/var/www/html/product-test-ota}"
WWW="$ROOT/www"
REL="$ROOT/releases/$VERSION"
NAME="$(basename "$SRC")"

[ -f "$SRC" ] || { echo "安装包不存在: $SRC" >&2; exit 1; }
case "$NAME" in
    *.tar.gz) ;;
    *) echo "安装包必须是 .tar.gz: $NAME" >&2; exit 1 ;;
esac
[[ "$VERSION" =~ ^[0-9]+(\.[0-9]+){0,3}([._-][A-Za-z0-9]+)*$ ]] || {
    echo "版本号非法: $VERSION" >&2; exit 1
}

mkdir -p "$WWW" "$REL" "$ROOT/incoming" "$ROOT/bin"
SHA="$(sha256sum "$SRC" | awk '{print $1}')"
SIZE="$(stat -c %s "$SRC")"

if [ -f "$REL/$NAME" ] && [ "$(sha256sum "$REL/$NAME" | awk '{print $1}')" != "$SHA" ] \
        && [ "${OTA_FORCE:-0}" != "1" ]; then
    echo "版本 $VERSION 已存在且 sha 不同；如确需覆盖用 OTA_FORCE=1" >&2
    exit 2
fi

# 归档 + 发布目录用硬链接，避免同一大包占两份空间（同一 vda3 文件系统）
# 先写临时文件再 rename，force 覆盖时不会让正在下载的旧包读到半截内容
TMP="$REL/.$NAME.tmp"
cp -af "$SRC" "$TMP"
chmod 644 "$TMP"
mv -f "$TMP" "$REL/$NAME"
ln -f "$REL/$NAME" "$WWW/$NAME"

VERSION="$VERSION" NAME="$NAME" BASE="$BASE" SHA="$SHA" SIZE="$SIZE" \
NOTES="$NOTES" COMMIT="$COMMIT" ROOT="$ROOT" python3 - <<'PY'
import json, os
from datetime import date
from pathlib import Path

root = Path(os.environ["ROOT"])
rel = root / "releases" / os.environ["VERSION"]
www = root / "www"
rel.mkdir(parents=True, exist_ok=True)
www.mkdir(parents=True, exist_ok=True)
m = {
    "version": os.environ["VERSION"],
    "url": f"{os.environ['BASE'].rstrip('/')}/{os.environ['NAME']}",
    "sha256": os.environ["SHA"],
    "size": int(os.environ["SIZE"]),
    "notes": os.environ["NOTES"],
    "released_at": date.today().isoformat(),
}
if os.environ.get("COMMIT"):
    m["commit"] = os.environ["COMMIT"]
text = json.dumps(m, ensure_ascii=False, indent=2) + "\n"

# 每个版本留一份自己的清单
(rel / "product_test_update.json").write_text(text, encoding="utf-8")
tmp = www / ".product_test_update.json.tmp"
tmp.write_text(text, encoding="utf-8")
os.replace(tmp, www / "product_test_update.json")

def vt(v):
    import re
    return tuple(int(x) for x in re.findall(r"\d+", v)[:4]) or (0,)

versions = []
for p in sorted((root / "releases").glob("*/product_test_update.json")):
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        continue
    versions.append({
        "version": str(d.get("version") or p.parent.name),
        "released_at": d.get("released_at", ""),
        "sha256": d.get("sha256", ""),
        "size": d.get("size", 0),
        "notes": d.get("notes", ""),
        "url": d.get("url", ""),
    })
versions.sort(key=lambda x: vt(x["version"]), reverse=True)
# 当前清单始终指向最高版本，避免后补发旧包把线上版本降级
if versions:
    latest_manifest = root / "releases" / versions[0]["version"] / "product_test_update.json"
    tmp = www / ".product_test_update.json.tmp"
    tmp.write_text(latest_manifest.read_text(encoding="utf-8"), encoding="utf-8")
    os.replace(tmp, www / "product_test_update.json")
index = {"latest": versions[0]["version"] if versions else "",
         "updated_at": date.today().isoformat(), "releases": versions}
tmp = www / ".versions.json.tmp"
tmp.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
os.replace(tmp, www / "versions.json")

rows = "\n".join(
    f'<tr><td>{v["version"]}</td><td>{v["released_at"]}</td>'
    f'<td><a href="{v["url"].rsplit("/",1)[-1]}">{v["url"].rsplit("/",1)[-1]}</a></td>'
    f'<td>{v["size"]}</td><td>{v["notes"]}</td></tr>' for v in versions)
(www / "index.html").write_text(
    "<!doctype html><meta charset='utf-8'><title>product_test OTA</title>"
    "<h2>product_test OTA releases</h2>"
    "<p>manifest: <a href='product_test_update.json'>product_test_update.json</a> · "
    "<a href='versions.json'>versions.json</a></p>"
    "<table border='1' cellpadding='6'><tr><th>Version</th><th>Released</th>"
    f"<th>Package</th><th>Size</th><th>Notes</th></tr>{rows}</table>",
    encoding="utf-8")
PY

chmod 755 "$ROOT" "$ROOT/releases" "$REL" "$WWW"
chmod 644 "$WWW/product_test_update.json" "$WWW/versions.json" "$WWW/index.html"
# 不暴露归档目录；只把 www 挂到 nginx 默认站点下
mkdir -p "$(dirname "$WEB_LINK")"
ln -sfn "$WWW" "$WEB_LINK"
echo "published $VERSION"
echo "manifest: ${BASE%/}/product_test_update.json"
echo "package : ${BASE%/}/$NAME"
echo "sha256  : $SHA"
ls -lh "$REL/$NAME"
