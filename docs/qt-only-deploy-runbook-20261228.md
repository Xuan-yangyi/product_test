# Qt-only 部署 runbook（native console 单文件替换，2026-12-28）

> 适用：按钮反馈改造（B1/B2/B3，仅 native Qt console）上线。**只替换
> `/data/product_test/qt_console/build/product-test-console` 一个文件**；
> 不动 backend / frontend / cfg / data / run_console.sh / runtime-libs。
> **不重启 `product-test.service`（后端）**，避免影响正在跑的工位/接口循环任务。
> 状态：仅 runbook，未部署。

## 0. 现状基线（SE9 10.80.40.34，2026-12-28 只读记录）

| 项 | 值 |
|---|---|
| console 二进制 | `/data/product_test/qt_console/build/product-test-console`（root:root 0755） |
| 现网 sha256 | `61e58cababcfbb310d2087efdd26239f2086a882f7706b55a905f31588b162e0`（hf7，2928248 B） |
| console 服务 | `product-test-console.service`（`User=linaro`，`ExecStart=/data/product_test/qt_console/run_console.sh`，`Restart=always`，`RestartSec=3`，`StartLimitIntervalSec=0`） |
| run_console.sh | `BIN="${PT_CONSOLE_BIN:-$HERE/build/product-test-console}"`，最后 `exec "$BIN" "$@"`（只换 build 下的二进制即可生效，脚本不改） |
| 后端服务 | `product-test.service`（**不动**）；记录 `MainPID`/`ActiveEnterTimestamp`/`NRestarts` 作为未重启证据 |
| 日志 | `/data/product_test/log/product-test-console.log`；systemd 日志 `journalctl -u product-test-console.service` |

> `Restart=always`：若新二进制秒退，systemd 会每 3 秒重启一次；`NRestarts` 会持续增加。
> 部署后先看 `NRestarts` 与 `ActiveEnterTimestamp`，异常立即回滚（见 §5）。

## 1. 产物与前置校验

1. 新 aarch64 二进制由 product_test 构建（hf7-wt + 按钮反馈提交）并给出 **sha256**；
   建议命名 `product-test-console_<VERSION>_<commit>_aarch64`（例：`product-test-console_2.2.27-hf7_<sha>_aarch64`）。
2. 构建机（10.80.40.57）上传到 SE9 `/tmp`：

```bash
scp /path/to/product-test-console_<...>_aarch64 linaro@10.80.40.34:/tmp/product-test-console.new
sshpass -p linaro ssh linaro@10.80.40.34 'sha256sum /tmp/product-test-console.new'
# 必须与 product_test 给出的 sha256 逐字节一致；不一致立即停止
```

3. 进部署前只读确认（SE9 上）：

```bash
systemctl is-active product-test-console.service product-test.service   # 期望均 active
sha256sum /data/product_test/qt_console/build/product-test-console       # 记录旧值（hf7=61e58cab…）
systemctl show product-test -p MainPID -p ActiveEnterTimestamp -p NRestarts    # 记下，用于证明后端未重启
ps -eo pid,etime,args | grep 'qt_console/build/product-test-console' | grep -v grep
```

> 选择无人操作 HDMI 的窗口：`systemctl restart product-test-console.service` 只影响 Qt 界面进程，
> **不会中断** 后端 `product-test.service` 里已启动的工位/接口循环任务（任务在后端执行），
> 但界面会短暂黑屏/重建约数秒。

## 2. 备份（命名规则 `.bak-prebtn-<ts>` + sha256 校验）

```bash
TS=$(date +%Y%m%d-%H%M%S)
echo "$TS" | sudo tee /data/product_test/.last-prebtn-backup-ts
sudo cp -a /data/product_test/qt_console/build/product-test-console \
           /data/product_test/qt_console/build/product-test-console.bak-prebtn-$TS
test -f /data/product_test/qt_console/build/product-test-console.bak-prebtn-$TS
sudo sha256sum /data/product_test/qt_console/build/product-test-console \
                /data/product_test/qt_console/build/product-test-console.bak-prebtn-$TS
# 期望：备份 sha256 == 旧值（hf7=61e58cababcfbb310d2087efdd26239f2086a882f7706b55a905f31588b162e0）
```

- 命名规则固定：`product-test-console.bak-prebtn-<ts>`（`<ts>` = `YYYYMMDD-HHMMSS`，与本文件 backup marker 一致）。
- **先校验备份存在且 sha256 == 旧值**，再进入替换；任一项不满足立即停止。

## 3. 替换（只替换一个文件）

```bash
sudo install -m 0755 -o root -g root /tmp/product-test-console.new \
     /data/product_test/qt_console/build/product-test-console
sha256sum /data/product_test/qt_console/build/product-test-console
# 期望 == 新产物 sha256
```

- 不动 `/data/product_test/backend`、`/data/product_test/frontend`、`/data/product_test/cfg`、`/data/product_test/data`、`VERSION`、`run_console.sh`、`runtime-libs`。
- 不重启 `product-test.service`；不改任何配置；不删任何文件。

## 4. 重启 console + 验证（只重启 `product-test-console`）

```bash
sudo systemctl restart product-test-console.service
sleep 8
systemctl is-active product-test-console.service              # 期望 active
systemctl show product-test-console.service \
  -p MainPID -p NRestarts -p ActiveEnterTimestamp -p SubState # 期望 running；NRestarts 不增长（应=0）
ps -eo pid,etime,args | grep 'qt_console/build/product-test-console' | grep -v grep
sudo journalctl -u product-test-console.service -n 20 --no-pager
sha256sum /data/product_test/qt_console/build/product-test-console
```

验收点：
- `systemctl is-active product-test-console.service` = **active**（不是 `activating`）；`SubState=running`；`MainPID` 为**新** PID 且 `etime` 在增长；
- `NRestarts` 保持 0（或 8 秒内不增长）——若持续增长说明新二进制崩溃循环，**立即回滚**；
- `journalctl` 有最新一条 `Started Product Test Native Qt Console (HDMI).`，之后无 `Failed with result`；
- `sha256sum` == 新产物 sha256；
- 现场 HDMI 能看到界面正常启动（人工确认）；
- **后端未动**：`systemctl show product-test -p MainPID -p ActiveEnterTimestamp -p NRestarts` 与 §1 记录一致；
  `curl -s http://127.0.0.1:8099/api/health` → `2.2.27-hf7`（版本不变）。

## 5. 回滚（还原备份 + 只重启 console）

```bash
set -euo pipefail
TS=$(sudo cat /data/product_test/.last-prebtn-backup-ts)
test -n "$TS" || { echo "ERR: backup ts empty"; exit 1; }
BAK=/data/product_test/qt_console/build/product-test-console.bak-prebtn-$TS
test -f "$BAK" || { echo "ERR: backup missing: $BAK"; exit 1; }
sudo sha256sum "$BAK"           # 应 == 旧值
sudo cp -a "$BAK" /data/product_test/qt_console/build/product-test-console
sha256sum /data/product_test/qt_console/build/product-test-console
sudo systemctl restart product-test-console.service
sleep 8
systemctl is-active product-test-console.service
systemctl show product-test-console.service -p MainPID -p NRestarts -p ActiveEnterTimestamp -p SubState
ps -eo pid,etime,args | grep 'qt_console/build/product-test-console' | grep -v grep
```

- **回滚也只重启 `product-test-console.service`，不重启 `product-test.service`**。
- 回滚后确认二进制 sha256 == 旧值（hf7 = `61e58cababcfbb310d2087efdd26239f2086a882f7706b55a905f31588b162e0`）。

## 6. 边界（硬性）

- 不重启 `product-test.service`（后端不动），避免影响在跑的工位任务；仅 `systemctl restart product-test-console.service`。
- 只替换 `/data/product_test/qt_console/build/product-test-console` 一个文件；不动 backend / frontend / cfg / data / VERSION / run_console.sh / runtime-libs。
- 不部署后端、不执行 alembic、不改 `firmware_config.json` / `idh_config.json` / `station_config.json`；不 push。
- 部署/回滚全部命令只作用于 SE9（10.80.40.34）；不碰 IDH（192.168.1.5/172.25.200.59:18021）。
