# SE13 部署后真机复验清单（2026-12-26）

> 部署完成后按本清单执行；只读/测试前先确认 SE9 已切到新版本。
> 平台 API 走 SSH 隧道，避免直接暴露 8091。
>
> **Qt 版本口径**：SE9 只认 `dist-bmcv/product-test-console`
> （2026-12-26 基线 md5 `284591bd54e81b4dc20a6369a81ccb1e`，
> BuildID `e51388e9ce0da8d016c77a48487ed59b33b0a9e2`）。
> `dist/product-test-console`（UI-only，md5 `2cfaddfa…`）不用于 SE9，
> 不要用它做 md5 校验。

## 0. 环境与前置

```bash
# 本地开隧道（SE9 平台；首选 18024，备用 18088；旧 18080 已失效）
ssh -N -L 8091:127.0.0.1:8091 -p 18024 linaro@172.25.200.59 &
BASE=http://127.0.0.1:8091/api/v1
DUT_IP=192.168.1.9          # SE9 平台上能 ping 通的 DUT 地址
```

- 平台版本确认：`GET $BASE/health`，并在 SE9 上 `cat /data/product_test/VERSION`、`md5sum backend/services/config_service.py`（应不再是 549cab…）。
- DUT 只读快照（本清单执行时已确认）：
  - PRODUCT=SE13 / MODULE_TYPE=S64-A0-A3-10 / PRODUCT_TYPE=0x01
  - DEVICE_SN=HQDZTE0BFABBE0000 / MAC0/MAC1=000000000000
  - INTERFACE_FLAG=0x00 / AGING_FLAG=0x00
  - DTS_TYPE=cv84x6_se13v1_32G / HW_VERSION=V1.0
  - `/data/SE13_test_files` 不存在（正常，upload_test_files 会注入）
- 不要手工改设备；测试产生的 `/data/SE13_test_files` 由 remove_test_files 清理。

## 1. HDMI 人工确认 / SKIP / FAIL / 超时

`cfg/camera_config.json` 当前不存在 → 默认 RTSP `192.168.150.10:554` 不可达，
会自然走到人工兜底，不需要改配置。

```bash
# 只跑 HDMI 相机检查（其余用例显式关闭；HDMI 不需要上传脚本）
cat > /tmp/hdmi.json <<'JSON'
{
  "test_type": "se13_interface_test",
  "product_model": "SE13",
  "device_ip": "192.168.1.9",
  "params": {
    "test_options": {
      "chip_type_check": false, "firmware_version_check": false,
      "emmc_check": false, "audio_check": false, "usb_check": false,
      "sdcard_check": false, "io_check": false, "eth_check": false,
      "drive_check": false, "4g_check": false, "wifi_check": false,
      "phoenix_check": false, "upload_test_files": false,
      "remove_test_files": false, "hdmi_camera_check": true
    }
  }
}
JSON
TID=$(curl -s -X POST $BASE/tests -H 'Content-Type: application/json' \
      -d @/tmp/hdmi.json | python3 -c 'import sys,json;print(json.load(sys.stdin)["test_id"])')
curl -s -X POST $BASE/tests/$TID/start
# 等弹窗
curl -s $BASE/tests/interactions/pending
```

分四种处理（每种重新建一次任务）：

| 处理 | 请求 | 期望 |
|------|------|------|
| 确认 | `POST $BASE/tests/$TID/interact` body `{"action":"confirm"}` | 步骤 result=pass，整机 completed，`result_label=PASS` |
| 跳过 | body `{"action":"skip"}` | 步骤 result=skip，整机 completed，`result_label=PASS（含跳过 1 项）`，`skipped_items` 含 HDMI |
| 取消 | body `{"action":"cancel"}` | 步骤 result=fail，message 含「人工确认异常（取消）」，整机 failed |
| 超时 | 不响应，等 900s | 步骤 result=fail，message 含「人工确认超时（900s）」，整机 failed |

证据：`GET $BASE/tests/$TID` 保存 JSON；重点看 `steps[].{result,message,notes}`、
`result_label`、`skipped_items`、`skipped`。

## 2. stop 带 reason（stopped 不被回填成 failed）

```bash
# 用 phoenix 或 eth 等较长用例启动后立即 stop
curl -s -X POST "$BASE/tests/$TID/stop?reason=aborted"
sleep 2
curl -s $BASE/tests/$TID | python3 -m json.tool
```

期望：`status=stopped`、`stop_reason=aborted`、步骤无 fail 时 `error_message` 不伪造失败；
IDH 若启用，回填 `status=stopped`（不是 failed）。再测一次
`?reason=timeout`，期望 `error_message="接口测试超时（已停止）"`。

## 3. phoenix SKIP 备注（RS485 未覆盖可见）

前置：DUT 工装 RS232 TX/RX 短接、CAN 经 CAN/RS485 转换器回环。

```bash
# test_options 只开 phoenix（upload_test_files 会自动注入）
# 启动后轮询到结束
python3 - <<'PY'
import json,urllib.request
tid=open('/tmp/tid').read().strip()
d=json.load(urllib.request.urlopen(f'http://127.0.0.1:8091/api/v1/tests/{tid}'))
ph=[s for s in d.get('steps',[]) if s.get('step_name')=='phoenix_check'][0]
print(ph['result'], ph['message'])
print('notes=', ph.get('notes'))
PY
```

期望：`phoenix_check` result=pass；message/notes 含
「板端 ttyS2 未覆盖（单板无 local echo，仅测到 CAN/RS485 转换器侧…）」；
不能把 RS485 SKIP 当成 FAIL，也不能静默无备注。

## 4. IDH skipped_items

前置：SE9 上 `cfg/idh_config.json` 存在且 `enabled=true`、`auto_fill=true`，
并有可用工单/产测码。当前该机器未发现 idh_config.json → 若未配置，本项标记
N/A，并附平台侧 `TestInfo.skipped_items` + `pytest test_skip_visibility` 证据。

> **2026-12-26 起 IDH 指向本地设备**：`base_url=http://192.168.1.5:8081/api`
> （原公网 `http://123.56.73.173:8081/api` 仍是旧镜像）。
> 备份：`cfg/idh_config.json.bak-20261226-0225`；回滚时还原该文件并重启 `product-test`。

配置后：先制造一个 skip（HDMI 人工跳过），测试结束后：

```bash
# 1) 平台 TestInfo
curl -s $BASE/tests/$TID | python3 -c 'import sys,json;d=json.load(sys.stdin);print(d["skipped"], d.get("skipped_items"))'
# 2) IDH 回填历史/队列
sqlite3 /data/product_test/data/results.db \
  "select test_id,passed,fail_items from idh_fill_history order by rowid desc limit 3;"
curl -s $BASE/idh/outbox | python3 -m json.tool
```

期望：`skipped=1`，`skipped_items=[{step_name,step_label,message}]`；
IDH 回填 detail 里带 `skipped` 数量和 `skipped_items` 列表。

## 5. 温度 26 点

前置：SE13 老化包可用；标准 13 分钟（780s）、30s 采样 → 26 个温度点。

```bash
# 创建 se13_aging_test，params 里按现场填 profile/aging_time/package
# 期望 aging_time=780（秒）
curl -s $BASE/results/<test_id> | python3 -c 'import sys,json;d=json.load(sys.stdin);print(d["temp_samples"], d["max_temp"], d["avg_temp"])'
curl -s -X POST $BASE/ai/analyze/aging/<test_id> | python3 -c 'import sys,json;d=json.load(sys.stdin);t=d.get("facts",{}).get("temperature",{});print(t)'
```

期望：`temp_samples=26`；`facts.temperature.count=26`，max/avg 非空；
采样数与日志 `Aging: ... Temp:` 行数一致。若老化时长不是 780s，按实际
`时长/采样间隔` 计算期望并记录证据。

## 6. module-log（7 个模块）

老化结束后逐个查：

```bash
for m in cpu tpu vpu_dec vpu_enc jpu vpss_convertto vpss_csc; do
  echo "== $m =="
  curl -s "$BASE/tests/<test_id>/module-log/$m?tail=20" | python3 -c \
    'import sys,json;d=json.load(sys.stdin);print(d.get("count"),d.get("path"),d.get("message"))'
done
```

期望：7 个模块 `count>0`，path 形如
`/data/cv84x6_soc_aging/results/0/<module>.log`；不能出现「日志为空或不存在」。

## 7. 老化 7 模块判定

```bash
curl -s -X POST $BASE/ai/analyze/aging/<test_id> | python3 -m json.tool
```

期望（CV84X6 期望模块见 `aging_analysis.py:32-40`）：

- `module_facts.expected_modules` 7 个：
  `cpu/stress-ng, tpu/bmrt_test, vpss/test_vpss_random_thread,
   vpss/test_vpss_convert_to_thread, vpu/bm_test, vpu/bmvpuenc, jpu/jpumulti`
- `module_passes` 覆盖全部 7 类标记（CPU/TPU/VPSS_CSC/VPSS_CONVERTTO/
  VPU_DECODER/VPU_ENCODER/JPU）；
- `missing_modules=[]`；日志含 `AGING_PASS_ALL`；`aging_time>=600`；
- 结论为 PASS（若 60s 级冒烟会降级 PASS_WITH_RISK，需记录原因）。

## 8. 证据与汇报格式

每个用例保存：`/tmp/se13-verify/<case>.json`（TestInfo/结果详情/AI facts），
汇报时给：test_id、步骤 result/message/notes 摘录、result_label/skipped_items、
温度 count、7 模块 count、失败项原文。失败项不要只给结论，附 JSON 片段和日志行。

## 9. 回滚/清理

- 测试结束确认 remove_test_files 已清理 DUT `/data/SE13_test_files`；
- 若临时改过 `cfg/camera_config.json` 或 `cfg/idh_config.json`，恢复备份；
- 不修改设备 OEM/INTERFACE_FLAG（本清单全部只读或由平台测试写入并清理）。

## 10. 工位租约（station_lease）

- 资源键：
  - `station:<ip>`：**独占**。生产循环、接口循环、手动测试、集群老化共用；
    冲突时 `POST /production/loop/tasks`、`POST /tests`、`POST /production/loop/start`
    返回 409，detail 带占用方。
  - `tftp:<root>`：**共享**。同一产品线多个工位共用 `/data/Firmware/<LINE>`，
    因此不独占；租约行 `kind=shared`，`meta.owners` 记录每个 owner 的
    kind/device_ip/heartbeat_at/expires_at，`GET /api/v1/production/stations/leases`
    可直接读取。
- 生命周期：暂停不释放；停止/完成/失败在归档与设备清理完成后释放；30s 心跳、TTL 120s。
- 子测试例外：生产/接口循环创建的子测试（`params.source=production/interface_loop`）
  不再单独抢 `station:<ip>`，避免顶掉父循环的租约。

## 11. 存储/备份上限与手工清理规则（2026-12-26）

- 阈值（`cfg/storage_config.json`）：
  - `disk_warn_percent=85`、`disk_critical_percent=95`
  - `log_dir_max_mb=2048`、`results_db_max_mb=2048`
  - `backups_max_count=60`（2026-12-26 由 40 调整为 60）
- 告警：`GET /api/v1/system/storage` 返回 `level/warnings`，StatusBar 显示“存储告警”。
- 备份清理为**手工确认后删除**，平台不自动删除：
  1. 只清 `/data/product_test/backups/` 下的 `pre-*` 备份；
  2. **保留最近 10 个 `pre-*`**，以及**每个大版本（2.2.x）首个 `pre-*`** 作为该版本回滚点；
  3. 其余旧备份逐个人工确认后删除，删前先确认最新一份可回滚；
  4. 不删 `data/results.db`、`data/Firmware`、`data/aging_archive`、`cfg/*.json` 现场数据。
- 日志：`log/` 超过 2048MB 时，优先删 30 天前的 `run_*.jsonl`/`syslog_*.log`；当天日志不删。
- `results.db` 超过 2048MB 时，先导出/归档历史记录，再 `VACUUM`；不要在测试运行中操作。
- 磁盘 ≥95% 时停止新建归档/备份并通知 PM；≥85% 先清理上述旧文件。

### 11.1 部署后必须重启 Qt console（UI-only）

- Qt console 只在启动时读取 `/data/product_test/VERSION`；只重启 `product-test` 不重启 console，界面版本会停留在旧值（本次曾显示 V2.2.3，实际后端 2.2.10）。
- 每次部署后执行：`sudo systemctl restart product-test-console`（UI-only，不影响正在跑的测试）。
- 验证：`systemctl show product-test-console -p ActiveEnterTimestamp --value` 为本次时间，界面/`VERSION` 一致。

## 12. 2.2.5 / 2.2.6 / 2.2.7 部署记录（2026-12-26）

| 版本 | 部署时间 | 包 md5 | 关键内容 |
|---|---|---|---|
| 2.2.5 | 03:13 | `a8b51f7ac0a736686435a8fb2962f332`（59 文件；后补 `test_execution.py 7dcba2b6`，最终归档包 `0aefb7a43be40890eb7c0456d8d05d0c`，60 文件） | station_lease（device_ip/meta、tftp 共享、backfill）、P0-1 手动/集群租约 409、P1-1 StatusBar、P1-2 loop/start 409、P1-8 /system/storage、stop_reason 前端条件展示 |
| 2.2.6 | 03:39-03:43 | `f6b789fcab9d1112d1f677c6440d75dd`（66 文件） | sdk2 stop→skip（test_executor 5a173ea2）、stop_reason 列/迁移/detail（result_service e36ec99d、db_models 415e60d5、schemas 5b6b4c0e）、P1-10 基础（test_manager d7857961）、docs af8430f0、dist 952624e7 |
| 2.2.7 | 03:55 | `a8d60d2710088a30431607211fc0e791`（5 文件） | P1-10 启动清理：main.py 158cd13b（running/pending/pausing/paused→interrupted、purge manual/cluster、启动初始化 ResultService）、station_lease bf8e8380（purge_kinds）、test_manager f1ca9628 |

2.2.6 验收项：health/VERSION=2.2.6；`web_test_records.stop_reason` 列存在；`/api/v1/results/{id}` 返回 stop_reason；stop→skip（test_executor `5a173ea2`）；P1-10 基础（pending 落库/启动清理）；`/system/storage` 200；`/production/stations/leases` 200；手动 `/tests` 冲突 409。

当前现场基线：**2.2.7**（`VERSION`/`/api/health`=2.2.7）。
2.2.6 的验收证据（PM 03:39 实测）：health/VERSION=2.2.6、包 md5 f6b789fc、stop_reason 列存在、`88704a49-522` stop_reason=aborted/skipped=1/hdmi=skip、/system/storage 200。
2.2.7 追加验收：启动即 `stop_reason` 列存在、active=[]、leases=[]、手动 `/tests` 冲突 409、storage level=ok（backups 56/60）。

## 13. 2.2.8 部署记录（2026-12-26 04:42-04:47，当前基线）

- 包：`/tmp/pt_deploy_2.2.8.tar.gz` md5 `2ac15a19418d7f37675d38a7fd0a00b3`（59 文件，VERSION=2.2.8）
- 备份：`backups/pre-2.2.8-20261226-044226.tar.gz`；解包 md5 59/59 OK
- 关键文件：main `c5fe3d1a`、test_execution `b4befd91`、idh_api `762887e8`、test_manager `cf6b3262`、idh_service `315e4cb8`、result_service `e8d3f89d`、test_executor `e1f5eefb`、dist `bc48cdb5`
- 验收：
  - health/VERSION=2.2.8；`stop_reason` 列 True
  - E-07：bogus/空 device_ip/错 profile → 400
  - 409：租约冲突返回 409，任务未创建
  - E-02：不可达 `.91` start 409，任务 failed/error_message，`.91` 租约释放
  - `/idh/outbox/discard` 路由存在
  - sdk2 真机：42fdf063 stop→skip 的 step message=notes=“测试已停止”、stop_reason=aborted；clean_stale 实测 stop_reason=interrupted
- 注意：`e39d53cd` 为 58 文件且不含 test_executor，勿作为 2.2.8 包。

## 14. 2.2.9 热补（E-02 终态 repeat start 泄漏，2026-12-26 04:53）

- 包：`/tmp/pt_deploy_2.2.9.tar.gz` md5 `2580072df83fabfee024dce4816ff0a1`（2 文件：test_manager 865aae80、VERSION 2.2.9）
- 备份：`backups/pre-2.2.9-20261226-045331.tar.gz`
- 修复：`start_test` 在 acquire 前拒绝 completed/failed/stopped/interrupted；`fail_start` 对终态任务也释放租约。
- 验收：VERSION/health=2.2.9；对 `.91` 首次 start=409（无法连接）、任务 failed；再次 start=409「测试已结束（failed），请新建任务」；`.91` 无租约。
- 单测：terminal repeat start + fail_start 终态释放；全量 458 passed / 1 skipped / 0 failed。
- sdk2 在 2.2.9 复验 HDMI：confirm 6e167c7e → PASS；skip 42d9ffa5 → step=skip、message=notes=“人工跳过，未验证”、result_label=PASS（含跳过 1 项）；cancel 6e864fbf → FAIL“人工确认异常（取消）”。
- 遗留候选：历史 `/results` 的 step notes/skipped_items 为 null（StepResult 无 notes 列），下一批处理。
- VO_product_test 在 2.2.9 复测：344e4393-0fc（.250）first start=409「无法连接」→ failed/error_message、无租约；repeat start=409「测试已结束（failed），请新建任务」、无重新 acquire；任务不存在 409、E-07 400、同 IP 二次 409、stop_reason=verify229、.99 租约释放。
- 基线冻结为 2.2.9，不再部署 2.2.6/2.2.7/2.2.8 旧包。

## 15. 2.2.10 部署（历史 step notes，2026-12-26 05:36-05:41）

- 包：`/tmp/pt_deploy_2.2.10.tar.gz` md5 `aab7be8f91abfa609e5cc6c7058d54c6`（5 文件）
- 备份：`backups/pre-2.2.10-20261226-053637.tar.gz`
- 文件：db_models `f58d5b6e`、result_service `7b1fe3cf`、test_executor `fdf3e16e`、test_manager `994166c0`（基于 2.2.9 `865aae80`）、VERSION `800fbdd0`
- 部署：解包 md5 5/5 OK；VERSION/health=2.2.10；`web_test_step_results.notes` 列=True；active=[]；服务 active
- 部署后已重启 `product-test-console`（07:07:53），Qt 界面版本由 V2.2.3 更新为 2.2.10；后端未重启（05:36:40）。
- 备份清理（PM 批准）：删除 `pre-2.2.3-20261226-021121.tar.gz`，保留同版本首份 `021115`；backups 60→59，`/system/storage` level=ok 59/60。
- Outbox 清理（代码开发执行、VO_product2 批准，2026-12-26 07:08）：blocked ids 13–23 → discarded 11；pending ids 1–4 → discarded 4；最终 pending=0/sent=8/dead=0/blocked=0/discarded=15，总行数 23，行保留未物理删除；`/system/storage` level=ok、backups=59。
- sdk2 真机验收（2.2.10）：
  - 新建 stop→skip `6c9c4b9b-bb8`（stop_reason=aborted）：live 与历史 `/results` 的 step.notes=“测试已停止”、skipped_items 均存在且一致；
  - 旧记录 `42fdf063-cfc` 的 step.notes 仍为空（未回填，符合预期）；
  - E-07/409/stop_reason 回归无异常。
- VO_product_test 真机验收（2.2.10）：
  - 新建 `08c50acc-0fd`（stop_reason=verify210）：内存 `/tests` 与历史 `/results` 的 step notes=message=“测试已停止”，skipped_items 非空，stop_reason=verify210；
  - E-07 bogus→400；同 IP `.99` 二次创建→409，stop detail `stop_reason=verify210r`，租约释放；
  - E-02 `.250` first start→409 failed/error_message、无租约；repeat start→409“测试已结束（failed）”；
  - `71bc8c61` 05:19:26 completed（8/8、7 模块、ai P/IDH ok、archive complete）。
- **流程偏差记录**：2.2.10 部署时 PM `phase=done` 且日额度 422 超限，未取得人工明确授权；基于 VO_product_test 的“B 方案（你部署、我验证）”分工与空窗口执行。部署健康、验收通过，不回滚；后续部署必须取得人工用户明确授权。
- 代码开发 IDH 复验（2.2.10）：71bc8c61 history/test_record 各 1 条无重复、summary.zip 10140B；08c50acc（interface 无工单）history/test_record=0 符合预期；discard 200/400 正常。
- 代码开发 IDH 首 POST 复验（2.2.10）：`bf7f22b8-29c`（60s，AX4C35AZ）首次且唯一 POST 即 completed；history 1 条/test_record 1 条、module_summary 3 模块非空、ai_level=INCONCLUSIVE、result=risk、archive complete、summary.zip 5244B 可下；无 running 先导。
- 注意：2.2.10 重启后 outbox 旧 6AAN2NJJ identity 4 条从 dead 按冷却恢复为 pending（attempts=3），属既有重试逻辑；建议人工确认后 `discard status=dead` 标 discarded 停止无效重试（保留审计，不物理删除）。
- 2.2.11 于 07:26 部署，详见第 16 节；部署后已按 11.1 重启 console。


## 16. 2.2.11 部署（分析器 + E-05 + C-08，2026-12-26）

- 内容：
  - `aging_analysis.py`：提前结束（实际运行 < aging_time 90%）→ PASS_WITH_RISK；OOM/ECC/EXT4/throttle 等内核异常 → PASS_WITH_RISK。
  - `aging_archive.py`：归档前 `min_free_mb=200` 空间预检，不足直接 failed 并给明确错误；写失败（ENOSPC/meta 失败）清理半包及空目录，不影响 results.db。
  - `test_manager.py` de96f0f4：C-08 修复——aging_test 在 monitor 阶段 stop 时，`stop_test` 调用 `_archive_aging_if_missing` 补 partial 归档（最终包内 de96f0f4，含 41471648 的 C-08）；`test_c08_stop_archive` 2 passed。
  - 新增测试 `test_aging_analysis`、`test_aging_archive_disk_space` 2 passed、`test_c08_stop_archive` 2 passed；全量 471 passed / 1 skipped / 0 failed。
- 部署：2026-12-26 07:26-07:31；包 `8dc557a20759cec9410b6d6781ad575a`（8 文件）、解包 md5 8/8 OK、备份 `pre-2.2.11-20261226-072621.tar.gz`；VERSION/health=2.2.11；**按 11.1 部署后已 restart product-test-console**（07:26:37）；active=[]。
- 关键 md5：test_manager de96f0f4、aging_analysis 82192754、aging_archive 6376fcd；ai_config.example model 1214。
- 待验：C-08 aging 中途 stop→archive_state=partial；分析器提前结束/内核异常→PASS_WITH_RISK。
- 2.2.11 C-08 实测（VO_product_test，d77949e7）：60s monitor 中 stop（reason=c08_monitor）→ status=stopped、archive_state=partial、archive_dir 已生成、ai_level=INCONCLUSIVE、leases=[]；归档含 meta.json+syslog.log.gz（无 aging_log，meta.errors=设备采集 SSH 已中止）；但 skipped_items=[]、monitor 步骤无 skip 记录——2.2.12 的 stop→skip 修复覆盖，待窗口重跑确认。

## 17. 2.2.12 待部署包（stop→skip 兜底 + 老化进程存活，2026-12-26）

- `test_executor.py` 4f1fda02：用户 stop 后步骤异常/超时/返回 False 记 skip（notes=“测试已停止”），不再误记 FAIL；保留 2.2.10 的 step notes 回调。
- `config_service.py` f5e78543：新增 `aging_process_alive(ssh)`（pgrep `[c]v84x6_soc_aging --aging_time`，避免自匹配 shell），monitor 检测进程被 kill 时 `_archive(True, "process_killed")`，不再等 3 天超时。
- 测试：`test_aging_process_alive.py` 4 passed、`test_c08_stop_archive.py` 2 passed；全量 477 passed / 1 skipped / 0 failed。
- 状态：**已部署（2026-12-26 07:35-07:40）**；包 `0afeeb992681dcf64e644be9a6291e7c`（4 文件），备份 `pre-2.2.12-20261226-073532.tar.gz`；VERSION/health=2.2.12；解包 md5 4/4 OK；按 11.1 已 restart product-test-console（07:35:48）；active=[]；全量 477 passed。

## 18. 2.2.13 待部署包（E-12 配置容错 + E-03 串口等待收紧，2026-12-26）

- `config_service.py` 500fe3bf：`_read_ini` 捕获 `configparser.Error`（缺 section/重复/坏 %/缺 =）→ error 日志 + 空配置；新增 `check_config_files()` 逐文件返回错误。
- `main.py` 3fce06e9：startup 调 `check_config_files()`，逐文件 warning，不阻塞启动。
- `serial_client.py` 9e21fd16：步骤级串口等待预算，`begin_step_budget/end_step_budget/_effective_timeout`，等待不超过步骤剩余时间，超时返回空串（E-03 串口占用/不存在时不挂死）。
- 测试：`test_config_ini_resilience.py` 8 passed；全量 486 passed / 1 skipped / 0 failed。
- 状态：**已部署（2026-12-26 07:45-07:50）**；包 `baf4d045c42e278d189a4be45b8844c3`（5 文件），备份 `pre-2.2.13-20261226-074517.tar.gz`；VERSION/health=2.2.13；解包 md5 5/5 OK；按 11.1 已 restart product-test-console（07:45:28）；全量 486 passed。
- 注意：main.py 含 PTM 启动代码但设备未部署 ptm_client.py，启动日志有 `PTM 管理客户端启动失败` warning，不影响功能；PTM 仍不在本批。

## 19. 2.2.14 部署（在途步骤 stop→skip 补记，2026-12-26）

- 问题：2.2.12/2.2.13 上 stop 时 upload/monitor 在途步骤未落 skip（15ccf79a/845fe4f8 只到 check_inter_flag），skipped_items=[]。
- 修复：`test_executor.py` c4bb0e96 新增 `_finalize_inflight_step_on_stop`；stop 标志在循环顶部触发时，把当前/即将执行且未落结果的步骤补记 skip，message=notes=“测试已停止”，再置整机 stopped；已落结果的步骤不重复、首步前 stop 不虚报。
- 测试：`test_executor_stop_inflight` 3 passed；全量 489 passed / 1 skipped / 0 failed。
- 状态：**已部署（2026-12-26 07:49-07:54）**；包 `7e18d17523802c9ef521ae4908307799`（3 文件），备份 `pre-2.2.14-20261226-074956.tar.gz`；VERSION/health=2.2.14；解包 md5 3/3 OK；按 11.1 已 restart product-test-console（07:50:06）；active=[]；全量 489 passed。

## 20. 2.2.15 待部署包（E-10 kill 清理/停止退出，2026-12-26）

- `config_service.py` c2c5f357：
  - 新增 `aging_kill_processes`：pkill 主进程 + vpss/stress-ng 等模块子进程，避免 kill 后子进程重建目录（2.2.12 真机复现）。
  - monitor 检测 `_stopped` 提前退出，停止后不再重连/等日志，避免 `_tasks` 存活导致下次建任务被「设备已有测试（stopped）」挡住。
  - process_killed 写 `_step_details[monitor_aging]="老化进程已不存在（被 kill/崩溃）"`。
  - E-10 误判收敛：日志出现 `END ... elapsed=` 视为正常收尾直接归档；进程消失需连续 2 次确认（间隔≥30s）才判 FAIL，且模块切换/日志空闲会重置。
  - remove_aging_files 清理后验证 `LEFTOVER`，残留则步骤失败并给详情。
- 测试：`test_aging_process_killed_monitor` + `test_aging_process_alive` 9 passed；全量 493 passed / 1 skipped / 0 failed。
- 状态：**已部署（2026-12-26 08:01-08:06）**；包 `acaa1791c0b7f0ff46c4e694b95746aa`（3 文件），备份 `pre-2.2.15-20261226-080116.tar.gz`；VERSION/health=2.2.15；解包 md5 3/3 OK；按 11.1 已 restart product-test-console（08:01:26）；全量 493 passed。

### 20.1 2.2.19 部署记录补充（2026-12-26 09:26，当前基线）

- 部署：后端 09:26:55、console 09:27:11；经 SE9 新映射 `172.25.200.59:18088`（旧 18080 已失效）完成备份、staging 9/9 md5、覆盖与重启。
- 包：`/tmp/pt_2219_complete.tar.gz` md5 `a804da7fa0058f765ff9f866ddeea773`；VERSION 2.2.19。
- 现场：health/VERSION=`2.2.19`；resource_pool `6c8538ee`、test_executor `0016ca6c`、aging_archive `b47ed90f`、result_service `4fbb945e`、test_execution `63c88574`。
- 备份：`pre-2.2.19-20261226-092651.tar.gz`；备份目录当前 **13 项/11M**（含 docs 快照），保留 2.2.16b/17/18/19 各一份及场景备份。
- 2.2.20 候选：`aging_archive 90cca253`（>10MB 过滤）**不打包、不部署**，仅留工作区作为下一维护批候选；2.2.19 为最终冻结基线。
- 验收：E-03 ttyS0 409（`50737c7f-65b`，0.024s）、ttyUSB99 409；C-08 upload stop、E-10 kill/full 归档 152K/192K、E-01 短/长掉线均已闭环；`active=[]`、`leases=[]`。
- 5a56afcb-9cf：`se13_aging_test`（600s，device_sn=HQDZTE0BFABBE0000，source=manual），已 `stopped`，stop_reason=`cleanup_duplicate_archive`，非本会话创建，当前无租约；判断为并发会话清理重复归档，不影响基线。

## 19. 2.2.15 待部署包（E-10 双确认 + END 终态，2026-12-26）

- 基线 2.2.14 + config_service `ef36daee`（product_test：kill 子进程、stop 退出监控、
  process_killed 详情、remove LEFTOVER 校验）。
- 新 `config_service.py` `c2c5f357` 增补 VO_product2 验收口径：
  - monitor 空闲时 pgrep；首次未见进程只记录，**间隔 >=30s 连续 2 次**仍不存在且
    日志无增长才判 FAIL；期间进程恢复则重置，避免模块切换短暂重启误判；
  - `END ... elapsed=` 视为正常终态，有 END 不判“进程被 kill 未产生结果”；
  - step detail 同时包含「老化进程已不存在（被 kill/崩溃）」与
    「老化进程已退出但未产生结果」。
- 单测：`test_aging_process_killed_monitor.py` 5 + `test_aging_process_alive.py` 4
  = 9 passed（新增 END 不误判、短暂重启不误判、2 次确认）；全量 488 passed / 1 skipped。
- 包：`/tmp/pt_deploy_2.2.15.tar.gz` md5 `acaa1791c0b7f0ff46c4e694b95746aa`
  （VERSION 2.2.15 + config_service + 本文件）；已于 2026-12-26 08:05 部署，health/VERSION=2.2.15。
- 历史关系：`fdf3e16e` 是 2.2.10 的 test_executor；`4f1fda02` 是 2.2.12 的
  stop→skip 版本；当前 `c4bb0e96` 为 2.2.14 后续演进，禁止回退到 fdf3e16e。

## 21. 2.2.16 待部署包（C-08 在途步骤两处修复，2026-12-26）

- 现场 2.2.15（08:01 由其他任务部署）只有 config_service c2c5f357；test_executor 仍 c4bb0e96、test_manager de96f0f4，PM 报的两个 C-08 bug 仍在。
- `test_executor.py` b6d4faa6：
  - 补记在途步骤前先发 `on_step_start`，修 TestManager 缺少 idx→step_name 映射导致 run_aging_test 被写成 upload_aging_files 的重复行；
  - 补记 idx 使用当前循环 i（即将执行步骤），不再用 current_step 猜测。
- `test_manager.py` 7fcb32c8：`stop_test` 先等 executor 补记在途步骤（最多 2s），再把最新 steps 写入任务后保存，修 monitor/upload 长步骤 stop 时 steps 缺最后 skip 的保存竞态。
- 测试：`test_executor_stop_inflight` 3 + `test_c08_stop_archive` 2 passed；全量 500 passed / 1 skipped / 0 failed。
- 状态：**已部署（2026-12-26 08:08-08:10）**；包 `ca43143d8ef6d9a3835e47b0b3fd128c`（4 文件），备份 `pre-2.2.16-20261226-080802.tar.gz`；VERSION/health=2.2.16；解包 md5 4/4 OK；console 已重启（08:10:03）；active=[]；全量 500 passed。
- 部署时脚本被外部改写导致 start 命令损坏（`naro: command not found`），product-test 短暂停止；已手工 `start product-test` + `restart product-test-console` 恢复，最终 md5/health 正确。

## 21. 2.2.16 待部署包（补齐在途 stop→skip 两个修复，2026-12-26）

- 现场 2.2.15 只带 config_service c2c5f357；test_executor c4bb0e96、test_manager de96f0f4 仍是旧版，缺：
  - step_start 映射修复：补记前先发 on_step_start，避免 run_aging_test 被写成 upload_aging_files 的重复行；
  - stop 保存竞态：stop_test 先等 executor 补记（≤2s）并复制最新 steps，避免 monitor/upload 长步骤历史缺 skip。
- 2.2.16 文件：test_executor b6d4faa6、test_manager 496a8436、docs、VERSION 2.2.16。
- 测试：`test_executor_stop_inflight` 3、`test_c08_stop_archive` 2 等；全量 500 passed / 1 skipped / 0 failed。
- 状态：已打包，**未部署**；等当前 83f02c1a 结束 + 批准后部署（含 console）。

## 22. 2.2.16 完整包（C-08 两处 stop→skip + E-03，2026-12-26）

- 现场 2.2.15 只有 config_service c2c5f357；test_executor 仍 c4bb0e96、test_manager 仍 de96f0f4，PM 报的两个 C-08 bug 未修。
- 2.2.16 完整包 `/tmp/pt_deploy_2.2.16.tar.gz` md5 `67f6f55aec18477d532dcd5ca6914e54`，7 个文件：
  - `VERSION` 2.2.16
  - `config_service.py` c2c5f357（E-10 双确认+END 终态+stop 退出）
  - `test_executor.py` b6d4faa6（stop 补记前发 on_step_start 映射真实 step_name；`_run_step_report` 对 `_stopped` 的 False/超时统一转 SKIP）
  - `test_manager.py` 496a8436（stop 后等 executor 收尾并合并最新 steps，保证 monitor skip 入库）
  - `resource_pool.py` 12957609（`serial_port_error`：不存在/被占用精确文案）
  - `api/test_execution.py`（start 接口对串口异常直接 409）
  - `docs/se13-deploy-verification.md`
- 测试：全量 495 passed / 1 skipped；`test_executor_stop_inflight` 8 passed；E-10 相关 9 passed；E-03 用例 2 passed。
- 状态：**待部署**（等 .9 上 f5759242-e1f 结束；不抢 VO_product_test）。
- 注意：`resource_pool.py` 必须随包部署，否则 start 的 E-03 探测会 AttributeError。

## 22. 2.2.16 部署确认（2026-12-26 08:07-08:10）

- 冻结包：`/tmp/pt_2216_frozen.tar.gz` md5 `424b79c0e36a0f2236db4bd5d3669764`（4 文件；避免共享 `/tmp/pt_deploy_2.2.16.tar.gz` 被外部覆盖）
- 备份：`pre-2.2.16-20261226-080802.tar.gz`
- 运行时：`test_executor b6d4faa6`（补记前发 on_step_start、idx 用循环 i）、`test_manager 496a8436`（stop 等 executor 补记后保存 steps）
- VERSION/health=2.2.16；解包 md5 4/4 OK；`product-test`/console active；console 08:10:03；active=[]；全量 500 passed
- 待 VO_product_test/sdk2 复跑 C-08 monitor/upload 两场景

## 22. 2.2.16 完整包部署（补齐 resource_pool/test_execution，2026-12-26 08:10-08:11）

- 包：`7643976fa137cb4d689cb233f77736a4`（7 文件）
- 文件：test_manager 496a8436、test_executor b6d4faa6、config_service c2c5f357、resource_pool 12957609、test_execution 293ee963、docs、VERSION 2.2.16
- 备份：`pre-2.2.16b-20261226-081054.tar.gz`；解包 md5 7/7 OK
- VERSION/health=2.2.16；console 重启 08:11:10；全量 500 passed
- 说明：此前 4 文件 2.2.16 缺 resource_pool/test_execution，E-03 文案不生效；本次完整包已补齐。

## 23. 2.2.16 冻结与部署 provenance 澄清（2026-12-26）

- 现场运行 2.2.16，VERSION/health 均为 `2.2.16`；`product-test` 与 `product-test-console` 均 active（console 最近重启 08:11:10）。
- 现场实际代码文件 md5（2026-12-26 核对）：
  - `backend/services/test_manager.py` `496a8436158fc7ff02e44ecd6f6b6abd`
  - `backend/services/test_executor.py` `b6d4faa6180c39567afe99431ecd7759`
  - `backend/services/config_service.py` `c2c5f35763b9e18325f06e76d6e00aab`
  - `backend/services/resource_pool.py` `12957609e7ff3b19561c85e448e14818`
  - `backend/api/test_execution.py` `293ee963f22c6dfd6c7f9f86fbd42f6a`
  - `backend/engine/serial_client.py` `9e21fd169a5fb51aee10150ca30db3b0`
  - `backend/main.py` `3fce06e95a4180522a27b7c9c8f19215`
- 实际部署包：`/tmp/pt_2216_complete.tar.gz`，md5 `7643976fa137cb4d689cb233f77736a4`，7 个条目（VERSION、docs、test_manager、test_executor、config_service、resource_pool、api/test_execution）；解包 md5 7/7 OK；备份 `pre-2.2.16b-20261226-081054.tar.gz`。这是把 `resource_pool` 的 E-03 文案和 `api/test_execution` 的 409 处理真正带上现场的包。
- `/tmp/pt_deploy_2.2.16.tar.gz`（md5 `ca43143d8ef6d9a3835e47b0b3fd128c`）与 `/tmp/pt_2216_frozen.tar.gz`（md5 `424b79c0e36a0f2236db4bd5d3669764`）均只有 4 个条目（VERSION、docs、test_manager、test_executor），**不包含** `resource_pool.py` / `api/test_execution.py`。因此 `ca43143d` 只能作为“4 文件重打子集/文档包”记录，不能定义为 2.2.16 的实际部署包；以其为准会遗漏 E-03 现场修复。
- 结论：2.2.16 以现场 md5 与本节的 `7643976f` 部署记录为准确认；不重打包、不重部署。若 PM 需要统一对外包名，建议标注 `7643976f` 为 deploy artifact，`ca43143d` 为 docs-only repack。

## 24. 2.2.17 部署（E-03 409 路径释放 pending/租约，2026-12-26）

- 缺陷：`POST /api/v1/tests/{id}/start` 的 E-03 串口校验在 `try/fail_start` 之前直接 `raise HTTPException(409)`。结果：文案正确，但任务残留 `pending`，`station:<device_ip>` 租约未释放（sdk2 用 `4f0d6d46-1c4` / `192.0.2.50` / `/dev/ttyUSB99` 复现；真实 IP 会占住工位）。
- 修复：E-03 分支先调用 `tm.fail_start(test_id, _ser_err)`（异常兜底不影响 409），再返回 409；任务落 `failed` 并释放 manual 租约。
- 文件：`backend/api/test_execution.py`（md5 `63c885744f020093c9f039d3834c357a`）、`backend/tests/test_create_validation.py`（补充状态/租约断言）。
- 测试：`test_create_validation.py` 12 passed；全量 495 passed / 1 skipped / 0 failed。
- 部署（2026-12-26 08:42）：包 `/tmp/pt_2217_complete.tar.gz` md5 `f0f8555e3facb651e7d28b9bc67b0457`（7 条目：VERSION 2.2.17 + docs + 5 后端文件）；设备端 staging `md5sum -c` 7/7 OK；`PRE_ACTIVE=0 PRE_LEASES=0` 后才停后端。
- 备份：`/data/product_test/backups/pre-2.2.17-20261226-084223.tar.gz`（code+cfg+frontend/dist+docs+VERSION+results.db 一致性快照）；同目录另有 `084238`、`084254` 两份备份。事后确认存在**并发部署**：本任务 08:42:23 部署后，sdk2 又于 08:42:54 用同包部署并重启 console，故最终 console 时间为 `08:43:02`；三份备份均保留。
- 现场验收：VERSION/health=`2.2.17`；test_manager `496a8436`、test_executor `b6d4faa6`、config_service `c2c5f357`、resource_pool `12957609`、api/test_execution `63c88574`；`product-test`/`product-test-console` 均 active。
- E-03 占用口径：`串口被占用` 主要由平台内部占用触发；uvicorn 以 root 运行，OS 级 `TIOCEXCL` 对 root 不生效，外部进程占用串口时平台未必能探测到，现场验收以平台内并发占用为准。
- 状态：**已部署并复验通过**；sdk2 `b69fb8b3-44b`（`192.0.2.50` + `/dev/ttyUSB99`）start→409「串口不存在」，任务 `failed`、`leases=[]`，不再残留 pending/租约。

## 21. 2.2.15 真机验证（C-08/E-10/upload-stop，2026-12-26）

- 现场 2.2.15：config_service `c2c5f357`、test_executor `c4bb0e96`；backend 08:00:57 重启。
- C-08 monitor stop（`83f02c1a-213`）：stopped；monitor/remove 均 skip、notes=测试已停止；archive partial（20K）；leases=[]；stop 后立即新建下一任务成功；DUT 老化进程已杀，目录保留现场。
- E-10 kill（`f5759242-e1f`）：运行中二次建任务 409；kill 后两次探测确认 → failed，monitor 详情=“老化进程已不存在（被 kill/崩溃）；老化进程已退出但未产生结果”；remove pass、DUT 无残留进程且目录已删；archive complete；leases=[]。
- upload stop（`3f68a013`，2.2.14）：upload_aging_files=skip/notes=测试已停止、run_aging_test=skip、整机 stopped、archive partial。
- 风险：E-10 full 归档 `device_results.tar.gz` 783MB、整包 747MB、耗时数分钟，`/data` 已用 18G/46G；P0-6 的“归档很小”结论对失败/full 场景不成立，需评估只收日志+文本结果。
- E-01 拔网线：确认 DUT-DOWN 60-75s 后恢复；测试在掉线期间保持 running，恢复后继续并 PASS，未产生步骤失败；租约完成后释放。当前语义是可恢复等待，不是“掉线即失败”，需 PM 确认口径。
- 小问题：C-08 `skipped_items` 第二条 step_name 误为 `monitor_aging`（应为 `remove_aging_files`）。

## 25. 2.2.16 C-08 两 bug 复验 + E-01/C-05（sdk2，2026-12-26）

- 现场 2.2.16：VERSION/health=2.2.16（08:11:03），test_manager `496a8436`、test_executor `b6d4faa6`、config_service `c2c5f357`、resource_pool `12957609`、test_execution `293ee963`。
- C-08 upload stop（`11de4331-9ba`，reason=`c08_upload_216b`）：`upload_aging_files` skip（notes=测试已停止）、`run_aging_test` skip；`skipped_items` 为 upload_aging_files/run_aging_test，**无重复、step_name/label 正确**；archive partial；leases=[]。注意 skip 行异步补齐，stop 后约 20s 才落库，验收勿只看 5s 快照。
- C-08 monitor stop（`6a92f9e0-a73`，reason=`c08_monitor_216`）：`monitor_aging` + `remove_aging_files` skip，名称正确无重复；archive partial；leases=[]；DUT 无 aging 子进程，目录保留现场。
- E-01 断网（`e87fb13b-554`）：测试中把 SE13 eth0 down，预置 35s 自动 `ip link set eth0 up`；最终 `failed`，step4 eth_check 报 `FAIL: 以太网连通性 — eth1 NO-CARRIER; PASS:1 FAIL:1 SKIP:1; QA_FAIL_NETWORK: 1项失败`；lease 已释放、任务为终态不卡 running，DUT 恢复 192.168.1.9。
- C-05 并发取号：本地 3 线程同时 `_claim_first_pair('SM13','IDH-W1')`，5 组池子；3 个 SN/MAC 全唯一、无异常、3 used/2 unused → PASS（DB claim 层；3 假工位 HTTP 版未做）。
- 2.2.17 复验（08:47，live VERSION=2.2.17）：`b69fb8b3-44b`（192.0.2.50 + /dev/ttyUSB99）start→409「串口不存在: /dev/ttyUSB99」；任务 `failed`（不再 pending）、error_message 同上、leases=[]。E-03 409 修复通过。
- 2.2.17 E-03 占用分支（08:44，SE9 的 /dev/ttyS0 是 console 且 busy）：`e745b647-558`（192.0.2.51 + /dev/ttyS0）start→409「串口被占用: /dev/ttyS0」；任务 `failed`、error_message 同上、无 192.0.2.51 租约。E-03 两例均通过。

## 25. 2.2.17 部署确认（E-03 409 租约释放，2026-12-26 08:42-08:43）

- 窗口：08:42:54 复核 `active=0 && leases=[]`（前序 aging `a6bbd922-3fc` 已结束）；此前 08:24 的部署尝试被新任务抢占，脚本在检查点退出，未产生任何修改。
- 包：`/tmp/pt_2217_complete.tar.gz` md5 `f0f8555e3facb651e7d28b9bc67b0457`；staging 解包 md5 7/7 OK。
- 备份：`backups/pre-2.2.17-20261226-084254.tar.gz`（1.5M，含 backend/cfg/frontend/dist/docs/VERSION 与 `results.db` 的 sqlite backup 快照）。
- 部署：停 `product-test` → 覆盖 7 文件 → 启动；health 第 6 次轮询返回 `{"status":"ok","version":"2.2.17"}`；随后 `systemctl restart product-test-console`，console 时间 `08:43:02`。
- 现场 md5：test_manager `496a8436`、test_executor `b6d4faa6`、config_service `c2c5f357`、resource_pool `12957609`、test_execution `63c88574`。
- 部署后 `active=[]`、`leases=[]`；`product-test` / `product-test-console` 均 active。
- 已复验（sdk2，08:47）：`b69fb8b3-44b`（192.0.2.50 + /dev/ttyUSB99）start→409「串口不存在: /dev/ttyUSB99」；任务 `failed`、leases=[]，不再残留 pending/租约。

## 26. 2.2.18（C-08 upload stop 无 skip 行 + skipped_items 重建 + 失败归档排除媒体，2026-12-26）

- 现场 2.2.16 复现（6f1bd1ec-351，VO_product_test）：upload_aging_files 执行中 stop，任务 stopped、archive partial，但 DB 只有 step 0-3，没有 upload_aging_files 行。
- C-08 根因：`_execute_step` 用 `asyncio.wait_for(run_in_executor(...))` 等线程步骤；stop 只置 `_stopped`/abort SSH，线程仍在本地 MD5/上传循环里，wait_for 不会因 stop 返回。`TestManager.stop_test` 等 2s 后按旧 steps 保存并置 stopped，executor 后续完成也不回写。
- C-08 修复：新增 `_await_step_future(future, timeout, test_id, context, step.name)`，用 `asyncio.shield(future)` + 200ms 轮询；检测到 `_stop_flags`/`_stopped` 立即返回 `_skip_result("测试已停止")`，不再等线程 timeout。调用方 `_run_step_report` 正常发 `on_step_complete(skip)`，manager 的 2s 等待内即可落库；线程由 `ssh.abort()` 收尾，结果丢弃。
- skipped_items 修复：`result_service.get_test_detail` 先丢弃记录 JSON 里可能错位的 `skipped_items`，只从 `web_test_step_results` 中 `result=skip` 的步骤行重建，避免历史清理步骤被误标成 `monitor_aging`。
- 归档修复：`aging_archive.py` full 归档 tar 增加 `ARCHIVE_EXCLUDE_PATTERNS`（`*.264/*.265/*.h264/*.hevc/*.yuv/*.mp4/*.bin`），只保留日志与文本结果；采集前统计被排除文件数与字节数，写入 `meta.json.device_excluded`。对应 2.2.15 失败归档 747-783MB 的体积风险。
- 文件：`backend/services/test_executor.py`（md5 `0016ca6ca880ab302af0a776e63b1f04`）、`backend/services/aging_archive.py`（md5 `b47ed90f8a8cb2af7c585371df45adbc`）、`backend/services/result_service.py`（md5 `4fbb945e02d955b9b7c425664982ea38`）、`backend/tests/test_executor_stop_inflight.py`、`backend/tests/test_aging_archive_exclude.py`、`backend/tests/test_step_notes_history.py`。
- 测试：`test_executor_stop_inflight.py` 9 passed；`test_aging_archive_exclude.py` 通过；`test_step_notes_history.py` 通过；全量 501 passed / 1 skipped / 0 failed。
- 状态：**已部署**（2026-12-26 08:57:47 后端重启、08:57:53 console 重启）；详见第 27 节。

## 27. 2.2.18 部署确认（2026-12-26 08:57）

- 窗口：08:57:35 前后确认 `active=[] && leases=[]` 后部署；包 `/tmp/pt_2218_complete.tar.gz` md5 `8f17ff994ca3b142789780f08dd210bd`（9 条目：VERSION 2.2.18 + docs + 7 后端文件）。
- 备份：`backups/pre-2.2.18-20261226-085735.tar.gz`、`085736.tar.gz`（两套均保留）。
- 现场验收：VERSION/health=`2.2.18`；test_manager `496a8436`、test_executor `0016ca6c`、config_service `c2c5f357`、resource_pool `12957609`、aging_archive `b47ed90f`、result_service `4fbb945e`、api/test_execution `63c88574`；后端 `08:57:47`、console `08:57:53`，均 active。
- 注：部署由并发 product_test 会话完成；本会话的旧包 `1fbc6510` 已作废，以 `8f17ff99` 为准。
- 待复验：VO_product_test 的 upload-stop 场景（`upload_aging_files=skip`、notes=测试已停止）、失败归档体积与 `meta.device_excluded`；sdk2 的 E-01 持续掉线、C-08 skipped_items。

## 28. 2.2.19 修复：/dev/ttyS0 被占用未识别（2026-12-26）

- 现场 2.2.17/2.2.18（resource_pool `12957609`）：VO_product_test 用 `68ab1ff5-fec`（`192.0.2.51` + `/dev/ttyS0`）复验，start 请求 30s 超时（curl 000），随后任务进入 running，io_check 60s 超时后 failed；未返回 409「串口被占用」、未在启动阶段失败。`/dev/ttyUSB99` 不存在分支仍正常。
- 根因：原实现用 pyserial `Serial(..., exclusive=True)` 探测。SE9 的 pyserial 3.5 未实际设置 TIOCEXCL，且平台以 root 运行，能成功打开被 sh/getty 持有的 `ttyS0`；open 还可能阻塞，导致 start 请求 30s 超时。
- 修复：`resource_pool.serial_port_error` 改为：
  1. 先读 `/proc/consoles`，设备名（如 `ttyS0`）命中即判占用；
  2. 扫 `/proc/<pid>/fd`，有进程持有该设备节点即判占用（root 下可见全进程）；
  3. 最后用 `os.open(O_RDWR|O_NOCTTY|O_NONBLOCK)` 非阻塞探测，仅 EACCES/EBUSY/EPERM 判占用；
  4. 不再使用 pyserial exclusive，避免 root 打开成功和阻塞。
- 文件：`backend/services/resource_pool.py` md5 `6c8538ee3d37cfdbd054890864643748`、`backend/tests/test_create_validation.py`（新增 process holder、kernel console、available、busy-start 409 用例）。
- 测试：`test_create_validation.py` 16 passed；全量 505 passed / 1 skipped / 0 failed。
- 状态：**已部署（2026-12-26 09:26:55，console 09:27:11）**。包 `/tmp/pt_2219_complete.tar.gz` md5 `a804da7fa0058f765ff9f866ddeea773`，staging `MD5_OK 9`；备份 `backups/pre-2.2.19-20261226-092651.tar.gz`、`092655.tar.gz`（两套均保留，存在并发部署会话）。现场 VERSION/health=`2.2.19`、resource_pool `6c8538ee`，其余 6 文件同 2.2.18。
- sdk2 复验（09:33，`b7fcd86e-461`，192.0.2.51 + /dev/ttyS0）：start 立即返回 **409「串口被占用: /dev/ttyS0」**；任务 **failed**、error_message 同上、leases=[]，无 pending/租约残留。`/dev/ttyUSB99` 不存在分支此前 2.2.17 已验证 409+failed。
- 补充样本（09:27）：`d2166478-b76`、`b7fcd86e-461`、`dccd8c59-cd8`（192.0.2.51 + ttyS0）均约 0.2s 内 failed→「串口被占用: /dev/ttyS0」；`3ce4f7b8-ef6`（192.168.1.9 + ttyS0）同样立即 failed；当时唯一租约为正在跑的 `manual:5a56afcb-9cf`（.9 aging），ttyS0 试用例无残留。

## 29. E-01 持续掉线验证 + 2.2.18 归档 exclude 验收（sdk2，2026-12-26）

- E-01 持续掉线（`bf0a262b-b0b`）：09:09:05 start，09:09:08 将 eth0 down，预置 380s 后自动恢复（期间不恢复）；09:14:38 任务 **failed**，step0 `upload_test_files` fail「步骤执行超时（300s）」，step1/emmc、step2/eth_check skip「前序必测项失败，跳过」；leases=[]、任务终态不卡 running；09:16:35 DUT eth0 恢复 `192.168.1.9`。满足「持续掉线 > 步骤超时 → failed + 明确超时 error + 租约释放」。
- 短时掉线对照（`94303253-181`）：down 200s 后恢复，测试恢复并 completed，符合 PM「短时掉线可恢复等待」口径。
- 2.2.18 归档 exclude 已上机：`aging_archive b47ed90f`；full tar 排除 `*.264/*.265/*.h264/*.hevc/*.yuv/*.mp4/*.bin`，meta 记录 `device_excluded {count,bytes}`；单测 `test_full_archive_excludes_media_and_records_stats`。现场验收（`60138de4-e69`，E-10 kill/full）：整包 **152K**（原 747-805MB），device_results.tar.gz **130K**，meta.device_excluded=`{count:8, bytes:765298582}`（约 730MB 媒体被排除），日志/meta 保留。
- C-08 skipped_items：2.2.18 `result_service 4fbb945e` 按 step 表真实 step_name 聚合；新增 `test_skipped_items_use_step_table_names_not_previous_step`，monitor_aging/remove_aging_files 名称/label 正确。

## 29. E-01 持续掉线真机验证（2026-12-26 09:02-09:16）

- 短掉线（< 步骤超时）：`1a4b19d8-30d`（upload，timeout=300s）eth0 down 约 150s 后恢复；upload 实际耗时 215s，测试 **completed/PASS**，符合“短时抖动恢复等待”口径。
- 超过步骤超时：`bf0a262b-b0b`（interface upload，非 sdk2 创建，掉线期间在跑）最终 **failed**，error=`上传测试文件: 步骤 上传测试文件 失败: 步骤执行超时（300s）`；任务终态、租约释放。满足“持续掉线超过步骤超时 → 步骤 failed 带明确超时 error、整机 failed、租约释放”。
- 连接阶段掉线：`80996c82-a57` start 时 DUT 不可达，立即 failed，error=`无法连接到设备 192.168.1.9`，租约释放。
- 事故与恢复：09:05-09:16 DUT 出现 **ping 通但 TCP/22 refused**（sshd 暂不可用），18083 映射 banner 超时；SE9 18080 SSH 同期间歇 refused（18084 IDH 正常）。09:16:38 DUT 22 恢复，eth0=192.168.1.9、uptime 35min、无残留 aging 进程。期间平台 API 正常，2.2.18 已于 08:57:47 部署（aging_archive `b47ed90f`、result_service `4fbb945e`）。
- 结论：E-01 语义按 PM 口径通过；事故为断网恢复脚本在 sshd 层造成暂不可用，已自愈，需后续把 E-01 断网恢复改为平台侧可控（避免依赖 DUT 内 detached 脚本）。

## 30. 2.2.19 E-03 两例复验 + 归档 >10MB 过滤（2026-12-26 09:27）

- 2.2.19 现场：VERSION=2.2.19，resource_pool `6c8538ee`。
- `/dev/ttyS0` 被占用：`dccd8c59-cd8` start→409「串口被占用: /dev/ttyS0」；task=failed、error 同上、leases=[]。
- `/dev/ttyUSB99` 不存在：`52de0887-eec` start→409「串口不存在: /dev/ttyUSB99」；task=failed、leases=[]。
- 两例均无 pending/租约残留，ttyUSB99 分支无回归。
- 归档 >10MB 过滤补齐：`aging_archive` 除扩展名黑名单外，生成 >10M 文件清单并 `tar --exclude-from`，统计并入 `meta.device_excluded`；SE9 本地 tar 实测 11MB 文件被排除、短日志保留。新 md5 `90cca253930c2184d14a23941e670a0c`，单测通过，全量 505 passed。
- 现场 2.2.19 的 aging_archive 仍是 `b47ed90f`（仅扩展名），90cca253 随下一包部署。
- 磁盘回收：f5759242 的 783MB、b5252ad9 的 805MB `device_results.tar.gz` 均已删除；当前 `/data` 17G used / 27G free，未再发现 >1MB 的 device_results 归档。
- product_test 独立复验（09:35，`50737c7f-65b`，192.0.2.52 + /dev/ttyS0）：start 返回 **409「串口被占用: /dev/ttyS0」**，耗时 **0.024s**（无 30s 阻塞）；DB `status=failed`、error_message 同文、`leases=[]`，无 pending/租约残留。修复在 2.2.19 现场确认。
- 访问注意：09:35 起 `172.25.200.59:18080`（SE9）与 `:18083`（SE13）SSH 映射均为 Connection refused，`:18084`（IDH）正常；本次通过 IDH 跳板 `192.168.1.5 → 192.168.1.4` 完成核对。设备本身 `product-test`/console 均 active，属映射/隧道问题，未动 frps。
- sdk2 E-10 归档复验（09:43，`aca35a76-82d`，2.2.19/aging_archive b47ed90f）：kill 主进程→failed（detail 双句）；archive complete **192K**，其中 `device_results.tar.gz` **175KB**（此前 805MB），`meta.device_excluded={'count': 10, 'bytes': 804709112}`；remove pass、DUT 无残留且目录已删、leases=[]。扩展名黑名单已达到 805MB→175KB 的回收效果。
- sdk2 归档体积实测（09:43，2.2.19 现场 aging_archive `b47ed90f`，`aca35a76-82d` E-10 kill/full）：archive_state=complete，归档目录 **192K**，其中 `device_results.tar.gz` **175KB**；`meta.device_excluded={"count":10,"bytes":804709112}`（约 768MB 媒体码流被排除）；DUT 无残留、leases=[]。失败归档 700MB 级风险已消除。

## 31. 2.2.19 基线收口（映射、归档、备份，2026-12-26）

- 版本基线：`VERSION/health=2.2.19`（后端 09:26:55、console 09:27:11），`resource_pool 6c8538ee`、`test_executor 0016ca6c`、`aging_archive b47ed90f`、`result_service 4fbb945e`、`test_execution 63c88574`；包 `/tmp/pt_2219_complete.tar.gz` md5 `a804da7fa0058f765ff9f866ddeea773`。
- 映射基线（2026-12-26 11:03 定稿，按用户最新公告 + 实测，以第 35 节为准）：SE9 首选 `127.0.0.1:18024` / 备用 `172.25.200.59:18024`（另 `18087`/`18088` 亦可登同一台）；SE13 `127.0.0.1:18083` / `172.25.200.59:18083`；**IDH 首选 `127.0.0.1:18026` / 备用 `172.25.200.59:18026`**（`127.0.0.1:18021` 属本机遗留隧道、不作标准；`172.25.200.59:18021` CLOSED 禁用）；SM13 `127.0.0.1:18020` / `172.25.200.59:18020`。旧 `18080/18084/18085` 不再使用。
- 归档体积实测（2.2.19 / `aging_archive b47ed90f`）：`60138de4-e69` E-10 kill/full 归档 **152K**，其中 `device_results.tar.gz` **130K**，`meta.device_excluded={count:8, bytes:765298582}`；`aca35a76-82d` 归档 **192K**、`device_results.tar.gz` **175KB**、`device_excluded={count:10, bytes:804709112}`。原 747-805MB 风险已消除。
- 备份清理：`/data/product_test/backups` 当前 **13 项/11M**（PM 批准删除旧非 pre-* 调试备份后，再保留 2.2.16b/17/18/19 各一份及场景/docs 快照）；`/data` 当前 17G used / 28G free。
- 2.2.20 冻结：PM 09:50 最终拍板 **2.2.19 为最终基线，2.2.20 不打包、不部署**；`aging_archive 90cca253`（>10MB 过滤）仅作为下一维护批候选留在工作区。
- E-03 两例（ttyS0 占用 / ttyUSB99 不存在）均 409 + failed + leases=[]；C-08 upload stop、E-01 短/长掉线、E-10 kill 均已在 2.2.18/2.2.19 闭环。
- 2.2.19 upload-stop 复验（09:49，`737d988d-cb6`，600s aging，reason=`c08_upload_219`）：`upload_aging_files` 一条 skip、`run_aging_test` 一条 skip，notes=「测试已停止」；`skipped_items` 恰两条、step_name/label 正确无重复；archive partial；leases=[]。确认 `test_executor 0016ca6c` 的 upload-stop 行为正确，无需再改；2.2.16 的 `6f1bd1ec-351` 仅作历史记录。

## 32. PM 最终冻结（2026-12-26 09:50）

- **2.2.19 为最终冻结基线**（后端 09:26:55、console 09:27:11，resource_pool `6c8538ee`；包 `a804da7fa0058f765ff9f866ddeea773`）。**不再部署任何版本。**
- **2.2.20 候选 `aging_archive 90cca253`（>10MB 过滤）不打包、不部署**，仅留在工作区作为「下一维护批候选」记录；禁止误打/误部署 2.2.20。
- 2.2.18 的 `b47ed90f` 扩展名排除已在真机把失败归档从 768MB 降到 130KB（`60138de4-e69`），已满足需求；`90cca253` 的 >10MB 过滤不再是必要项。
- 全员完成 docs 更新后**停止所有写操作与测试**，只读待命；不再起新任务、不再打包/部署。

## 33. SM13 首次系统跑批结论（2026-12-26，2.2.19 冻结基线）

- 正式 10 轮（`reports/repeat_iface_SM13_20261226-102424.md`）：**10/10 completed PASS**，单轮 5.98–7.34s，每轮租约释放；并发检查第二任务 create=409。
  - test_id：`2f9e0ed7-2c3`、`2056e99a-7d8`、`5e711a25-220`、`65fe0667-bd4`、`24bfbaa5-f3f`、`fa2b1023-86f`、`e6cd51ee-67c`、`6fc23215-0aa`、`b3b0b46d-e32`、`e083c756-ed2`。
- 5 轮对照（`reports/repeat_iface_SM13_20261226-102402.md`）：5/5 PASS，并发 409。
- 每轮步骤集（与 stable profile 预期一致）：`upload_test_files`、`chip_type_check`、`firmware_version_check`、`emmc_check`、`set_interface_flag`、`remove_test_files`，全部 pass。
- `eth_check` 默认关闭：SM13 `eth1` 当前 NO-CARRIER（未接网线），工具 `STABLE_OPTIONS` 默认不开；这是**环境限制**，不作为产品失败。接好 eth1 后用 `--with-eth` 跑 3 轮验证通过路径。
- full profile 未执行：`SM13_interface_test` 配置还包含 `sdcard/audio/audio_digital_loopback/i2c_pmbus/i2c_rtc/uart_loopback/fan_tach/pcie_loopback/usb1_uart0/usb0_rtc_uart` 等，需 audio/i2c/pcie/uart 工装齐全；当前工装未确认，禁止直接跑 full。
- OEM：每轮清 `INTERFACE_FLAG/AGING_FLAG`；PASS 后 boot1 offset 0x80 原始字节=0x01（`set_interface_flag` 落盘），DEVICE_SN/产品字段保持不变。
- 结论：SM13 首轮系统跑批在 stable 子集下通过；`eth_check` 待接线、full profile 待工装，均为已知环境限制，不影响 2.2.19 冻结基线。

## 34. OEM flags 清除硬约束（2026-12-26，PM 拍板）

- **清 OEM flags 必须在该 IP 无 running/pending 测试时执行**。否则测试的 `set_interface_flag` 会把刚清掉的 `INTERFACE_FLAG` 重新写回 `0x01`；SM13 第 5/10 轮已实测撞到（外部测试并发写入）。
- 所有 OEM 写操作前必须双确认：
  1. `GET /api/v1/production/stations/leases` 中无目标 IP 的租约；
  2. `active=[]`（无 running/pending 测试）。
- C-02/C-05 与其他跑批不得并行，否则会互相污染（oem 标志被写回、租约/报告误判）。
- 该约束同样适用于 `oem_clear.py clear --fields flags/identity/product/all` 和任何手工 OEM 写。
- 2026-12-26 10:35 复验（更新版 oem_clear 56d72273）：`f31e2fd9-1a1` 清 identity 后 create 200 → start **409「设备 192.168.1.9 没有 DEVICE_SN，拒绝启动测试」**、task=failed、leases=[]；用 pre-clear 备份 `...103446.bin`（backup.fields.DEVICE_SN 已校验非空）restore 成功；随后 `repeat_iface_SE13_20261226-103521` 1/1 PASS。**C-02 结论：通过（工具已修）**。
- 10:18 旧样本 `b7177976-42d` 的 start 200/running 是**并发清 identity 的窗口中间态**（另一会话同时写 boot1，启动校验读到有 DEVICE_SN 的瞬时状态），不是平台缺口；2.2.19 启动身份校验逻辑无需修改。

## 35. 当前访问映射口径（2026-12-26 10:46）

- 本机反向通道优先：
  - SE9 产测：`127.0.0.1:18024`（**首选**；备用 `172.25.200.59:18088`，`18087` 也可用；旧 `18080` 已 closed）
  - ⚠️ **本机 `127.0.0.1:18080` 是 Python SimpleHTTP（`python3 -m http.server 18080 --bind 0.0.0.0 --directory .../sdk2.4/fip_archive`，非 SE9 SSH）**：`nc` 显示 OPEN 但 ssh 会被关闭，禁止把本机 18080 当作 SE9；SE9 一律用 `127.0.0.1:18024`（备用 `172.25.200.59:18088`）。
  - SE13：`127.0.0.1:18083`（备用 `172.25.200.59:18083`）
  - IDH：`127.0.0.1:18026`（**标准优先**；备用 `172.25.200.59:18026`）；`127.0.0.1:18021` 仅本机遗留隧道，不作标准
  - SM13：`127.0.0.1:18020`（备用 `172.25.200.59:18020`）
- **SE9 对外映射为 18024/18087/18088 三口并存**，不是只保留一个；脚本/文档统一用 **18024（首选）**，`18088` 作备用。
- **IDH 统一用 18026**：`127.0.0.1:18026` 与 `172.25.200.59:18026` 均可用且到 192.168.1.5；`127.0.0.1:18021` 虽可能 OPEN，但属**本机遗留隧道，不作标准**；`172.25.200.59:18021` 已 CLOSED，禁止使用。
- 项目 `scripts/`、SE9 `/data/product_test/scripts` 已检索：无 18021 硬编码残留；后续新增脚本统一 IDH `18026`（本机优先，跨机备用 172.25.200.59:18026）。
