# eth1 只从 SD config.txt 读取复验（fix/eth1-sd-first @ fc95cc9）

- 日期：2026-12-29
- 验收对象：worktree `/media/cvitek2/martin.xuan/edge_sdk/product_test/eth1-sd-first-wt`，分支 `fix/eth1-sd-first`，HEAD `fc95cc9`（基于 `bf40a00`，未部署/未 push；工作区干净）
- 改动范围（`git diff --stat bf40a00..fc95cc9`）：`backend/engine/script_runner.py`（-25）、`backend/services/production/flow_manager.py`（+7/-6）、`backend/services/production/startup.py`（+1）、`backend/tests/test_eth1_ip_config.py`（+64/-54）、`data/SE13_test_files/test_network.sh`（+13/-20）、`data/SM13_test_files/test_network.sh`（+13/-20）
- 用户口径：eth1 IP 只用 SD `config.txt` 的 `eth1ip`，平台 `--eth1-ip` 兜底取消；eth0/eth1 同一局域网，`ipaddr/eth1ip/routeip` 必须同 /24。
- 性质：只读复验（未改代码/未部署/未 push/未碰板/未写数据）

## 一、结论摘要

| # | 项 | 结论 | 说明 |
|---|----|------|------|
| 1 | 脚本：无 `--eth1-ip`/`PLATFORM_ETH1_IP`；缺 SD eth1ip 配置阶段 FAIL、不进 ping；传 `--eth1-ip` 为未知参数 | **PASS** | grep 均 0；stub 实跑缺 eth1ip rc=1、无 configure/apply/ping 调用；`--eth1-ip` → 未知参数 rc=1（79 行） |
| 2 | runner：不再追加 `--eth1-ip`；无残留调用 | **PASS** | `_augment_cmd` 已删除（`hasattr` False）；`run_ssh` 实测命令无 `--eth1-ip`；`script_runner.py` 无 eth1 引用 |
| 3 | startup：显式 `eth.lines.SE13/SM13`/`eth.eth1_ip` 写入 `eth1ip=`；空配置写空；默认不再是 `192.168.1.15` | **PASS** | `DEFAULT_CONFIG["eth"]={"eth1_ip":"","lines":{}}`（flow_manager 77）；实测 SE13/SM13/lines/eth1_ip/空/default 五种输出正确 |
| 4 | R3 同网段预检仍生效；同局域网用例通过 | **PASS** | 主流程 496–507 保留；stub 实测 `10.80.40.64/10.80.40.65/routeip 10.80.40.1` 预检通过并进入配置/ping 准备；不同网段仍 FAIL |
| 5 | 回归：两脚本一致 + bash -n；R1/R2/R4-R6 未回退；`test_eth1_ip_config.py` 20 passed；全量 backend | **PASS（全量首跑 1 项 flaky，复跑通过）** | cmp 相同 sha256 `9cd07a7f…` 21247 B；bash -n OK；netplan 0；20 passed；全量首跑 1 failed（`test_se13_station_loop.py::test_claim_first_pair_concurrent_threads_unique`）复跑单测 3/3 通过、全量复跑 884 passed/1 skipped |
| 6 | 风险：SD config.txt 空/缺 eth1ip 现场配置阶段 FAIL；startup 生成空 `eth1ip=` 是否误导 | **需关注（口径一致但现场影响高）+ 发现前端文案/默认值残留** | 见第四节 |

## 二、分项证据与行号（SM13 脚本；SE13 逐字节相同）

两脚本 sha256 均 `9cd07a7fb7b5ed0421ae4204155117044530a596df922e005aa576c27becd3f8`，21247 B，`cmp` 相同，`bash -n` 通过；`grep -ciE 'netplan|networkctl'` 均 0；`grep -nE 'PLATFORM_ETH1_IP|--eth1-ip|eth1-ip'` 两脚本 0 命中（rc=1）；脚本中无 `192.168.1.15`。

### 1) 脚本 PASS

- `parse_args` 73–81：仅保留 `--help|-h`、`--verbose|-v`、`--eth0-static-ip`、`--peer`；79 行 `*) echo "未知参数: $1"; usage; exit 1 ;;`。
- 变量定义 28–33：`PLATFORM_ETH1_IP` 已删除；注释明确「ETH1_IP 只来自 SD config.txt 的 eth1ip（不使用平台参数）」。
- `load_sd_config` 321–330：`ETH1_IP="$(cfg_value eth1ip)"`（327）。
- `main` 483–493：`if [ -n "$ETH1_IP" ]` → `log_info "eth1ip 来源: SD config.txt ..."`（483）；`else` 直接 `log_fail "SD config.txt 未配置 eth1ip，无法配置/校验 eth1"`（485）/`add_result "网口 IP 配置" "FAIL" "配置未就绪: SD config.txt 未配置 eth1ip"`（486）/`print_summary`（即 exit 1）；随后 `is_valid_ipv4 "$ETH1_IP"` 校验（489–493）。
- `apply_eth1_runtime` 144–150 也有空值兜底 FAIL（文案同上）。
- bash stub 实测（抽脚本去 sudo 重入，stub `ip/run_sudo/ping/configure_eth0_runtime/apply_eth1_runtime/test_eth_basic`，记录调用）：
  - 缺 SD eth1ip（ipaddr=10.80.40.64、routeip=10.80.40.1）→ 输出 `FAIL: 网口 IP 配置 — 配置未就绪: SD config.txt 未配置 eth1ip`，`QA_FAIL_NETWORK: 1项失败`，**rc=1，调用日志 0 条**（未进入 configure/apply/ping）；
  - 传 `--eth1-ip 10.80.40.65` → 输出 `未知参数: --eth1-ip` + usage，**rc=1**；
  - 用实际 `cfg_value` 对 `eth1ip=` 空行实测返回空串（len=0），会走上面的 FAIL 分支。

### 2) runner PASS

- `backend/engine/script_runner.py`：原 `_augment_cmd`（原 143–158）及 `run_serial`/`run_ssh` 中两处调用已删除（diff 显示 `run_serial` 原 186–190、`run_ssh` 原 239–243 各删除 5 行 `try: cmd = self._augment_cmd(...)`）。
- 当前 `run_serial` 143（命令构造 172）、`run_ssh` 193（命令构造 220）均不追加参数；`grep -n "eth1\|augment\|--eth1" backend/engine/script_runner.py` 无命中（rc=1）。
- 实测 `ScriptRunner("se13_interface_test")`：`hasattr(runner, "_augment_cmd")` = False；FakeSSH `run_ssh(..., "eth_check")` 收到的命令为：
  `if [ ! -d /data/SE13_test_files ]; then echo 'FAIL: 测试目录 /data/SE13_test_files 不存在（upload_test_files 未执行或失败）'; exit 1; fi; cd /data/SE13_test_files && ./test_network.sh`
  ——无 `--eth1-ip`；result=pass。
- 残留引用：全仓仅 `backend/services/production/flow_manager.py:104–105` 文档字符串提到「平台不再向脚本传 `--eth1-ip`」及测试断言（非调用）；`eth1_ip_for_test_type()`（flow_manager 100–121）保留供测试/兼容，运行时已无调用方（grep 仅 tests 引用）。

### 3) startup PASS

- `backend/services/production/flow_manager.py:75–77`：`"eth": {"eth1_ip": "", "lines": {}}`（不再默认 `192.168.1.15`）。
- `backend/services/production/startup.py:71–96` `_eth1_ip_for_config_txt`：优先级 `eth.lines.<LINE>` → `eth.eth1_ip` → `network.eth1_ip`；`99–119` `_config_txt` 在 117 行写 `eth1ip={eth1ip}\n`；`routeip = str(net.get("routeip") or server_ip or "")`（106，未改）。
- 直接调用 `startup._config_txt` 实测：
  - `{"eth":{"lines":{"SE13":"10.80.40.65","SM13":"10.80.40.66"}}}` + line=SE13 → `eth1ip=10.80.40.65`；line=SM13 → `eth1ip=10.80.40.66`；
  - `{"eth":{"eth1_ip":"10.80.40.67"}}` → `eth1ip=10.80.40.67`；
  - `{}` → `eth1ip=`；`flow_manager.DEFAULT_CONFIG` → `eth1ip=`（无 `192.168.1.15`）。
- `flow_manager.eth1_ip_for_test_type` 实测：`DEFAULT_CONFIG` 下 `""`；显式 `_cfg("192.168.1.15")` 仍返回 `192.168.1.15`（tests 覆盖）；非法值抛 `ValueError`（此处校验较脚本宽松：前导零如 `01` 会被 `isdigit()+int()` 接受，见风险 O3）。

### 4) R3 PASS

- `same_subnet24` 218–221、`resolve_eth0_target` 224–228、`resolve_eth1_target` 230–232；main 496–508：`ETH0_PEER/ETH1_PEER` 解析（496–497）、eth1 预检（498–502）、eth0 预检（503–507）；之后 511 `configure_eth0_runtime`、512 `apply_eth1_runtime`、515 `test_eth_basic`；`test_eth_basic` 356 `target0="$ETH0_PEER"`、392 `target1="$ETH1_PEER"`。
- stub 实测：
  - 同局域网 `ipaddr=10.80.40.64 / eth1ip=10.80.40.65 / routeip=10.80.40.1` → `ping 目标: eth0=10.80.40.1 eth1=10.80.40.1（同网段预检通过）` → 进入 `CONFIGURE_ETH0_CALLED`、`APPLY_ETH1_CALLED`、`TEST_ETH_BASIC_CALLED target0=10.80.40.1 target1=10.80.40.1`；
  - `eth1ip=192.168.1.15 / routeip=10.80.40.1` → FAIL `配置未就绪: eth1ip 192.168.1.15 与 ping 目标 10.80.40.1 不同网段`，无 configure/apply/ping；
  - `eth1ip=10.80.40.65 / routeip=192.168.150.223` → FAIL eth1 不同网段（eth1 先检），无后续配置/ping。

### 5) 回归 PASS

- 两脚本一致（cmp/sha256 见上），`bash -n` 通过，netplan/networkctl 0 次；
- R1 未回退：`apply_eth1_runtime` 157 `run_sudo ip addr flush dev eth1 scope global` 失败分支、164 `ETH1_IP_APPLIED=1` 紧接 flush 后、186–195 `restore_eth1_runtime`、trap 459；
- R2 未回退：`is_valid_ipv4` 198–216（空/首尾点/连续点 201–203、前导零 212、10# 214）；
- R4/R5/R6：usage 106「调试兜底…仅 SD config.txt ipaddr 为空时使用」；无「使用默认 ping 目标」/`192.168.150.223`；`ip link set ... up` 全部 171/245/347/384 用 `run_sudo`（171 为 eth1，245/347/384 为 eth0/eth1）；**残留文案**：main 469 日志仍写「调试覆盖，SD ipaddr 未配置」（O5 遗留，不阻塞）；
- `PYTHONPATH=. python3 -m pytest backend/tests/test_eth1_ip_config.py -q` → **20 passed, 2 warnings in 0.10s**；
- 全量 `PYTHONPATH=. python3 -m pytest backend/tests -q`：首跑 1 failed（`test_se13_station_loop.py::test_claim_first_pair_concurrent_threads_unique`，883 passed/1 skipped），该单测单独重跑 3 次均通过、`test_se13_station_loop.py` 25 passed、全量复跑 **884 passed, 1 skipped**；判定为与本次改动无关的并发时序 flaky（fc95cc9 未改 station_loop）。
- 测试覆盖度：新增/修改测试中 `test_network_scripts_eth1_ip_only_from_sd`、`test_network_scripts_eth1_sd_source_contract`、`test_network_scripts_r3_subnet_precheck`、`test_runner_no_longer_appends_eth1_ip`（实测 FakeSSH 命令）等；行为实跑仍靠 R1/R2 stub 与本次补充 stub（缺 eth1ip/--eth1-ip/同网段/不同网段已补跑）。

## 三、只读边界声明

- 未改任何业务代码、未部署、未 push、未重启服务、未碰板卡/IDH、未写数据；
- 仅执行只读命令（git/cmp/sha256sum/bash -n/grep）、pytest、`_config_txt` 直接调用与 `/media/.../fc95_stub` 下临时 bash stub（完成后已删除）。

## 四、剩余风险

| 编号 | 级别 | 风险 | 证据/说明 | 建议 |
|------|------|------|-----------|------|
| N1 | 高（现场口径相关，非代码缺陷） | SD `config.txt` 缺 `eth1ip` 或 `eth1ip=` 为空时，eth_check 在配置阶段直接 FAIL，不 ping；平台默认 `eth.eth1_ip` 也改为空，若现场未把 `eth.lines.<LINE>`/`eth.eth1_ip` 配好且 SD 卡未手工填 `eth1ip`，部署后 eth_check 必失败 | main 483–493；flow_manager 77；`cfg_value` 对空行返回空 | 与用户口径一致（fail-closed）；部署前确认各工位 SD/平台配置已填 `eth1ip`，并将 `eth1ip=` 空值视为未配置 |
| N2 | 中（文案/默认值残留） | 前端 `ConfigManageView.vue` 仍保留旧口径：注释/标签「与 SD 卡无关」「eth_check 优先使用，与 SD 卡无关」（78、83、548–549）、placeholder/说明「默认 192.168.1.15；…全部留空才回退读 SD 卡」（89、105）、表单初值 `eth1_ip: '192.168.1.15'`（551）；预构建 `frontend/dist` 中同样含旧文案。若运维在页面保存或 `loadEthConfig` 失败后保存，可能把 `192.168.1.15` 写回 `production_config.json`，随后 startup 生成 `eth1ip=192.168.1.15`，与用户「同局域网 10.80.40.x」口径冲突（R3 预检会 FAIL 或脚本用错 IP） | grep 上述行号；fc95cc9 未改前端 | 建议后续更新前端文案/默认值为空并重建 dist（本次只读，不改） |
| N3 | 中（现场配置生成） | `startup._write_config_txt` 只在 config.txt 不存在或含自动生成标记时覆盖；若现场已有手工 `config.txt`（含旧 `eth1ip=192.168.1.15` 或无此行），不会自动改成新口径；自动生成的文件则出现空 `eth1ip=` 行 | startup 122–143、162–168；`cfg_value` 实测空行→空串 | 上线/现场需逐台检查 SD config.txt；空 `eth1ip=` 虽会被脚本 FAIL 拦住，但易被误认为已配置，建议在配置说明/日志明确提示 |
| N4 | 低 | `flow_manager.eth1_ip_for_test_type` 仍保留（仅测试调用，运行时无调用方）；其校验只做 `isdigit/int<=255`，接受前导零（如 `192.168.1.01`），与脚本 R2 严格校验不一致；startup `_eth1_ip_for_config_txt` 不做 IPv4 校验，非法值会原样写入 `eth1ip=`，靠脚本运行时 FAIL 拦截 | flow_manager 100–121；startup 71–96 | 可保留兼容；若后续再复用该函数需同步收敛校验 |
| N5 | 低（既有 O1/O2/O3/O5/O6） | R3 预检对非 IPv4 peer 短路、`resolve_eth0_target` 在 eth0 拉起前取默认网关、SSH_PEER 经 NAT/跳板可能不同 /24、`restore_eth1_runtime` 只恢复 IPv4 不恢复 link 状态、main 469 仍写「调试覆盖」、固定 /24 假设 —— 本轮均未变化 | 同前轮报告 bf40a00 | 现场真机按前轮清单验证 |
| N6 | 低 | 全量 backend 首跑出现 1 次 `test_se13_station_loop.py::test_claim_first_pair_concurrent_threads_unique` 失败，复跑通过，属并发时序 flaky，与本次 eth 改动无关 | 见上 | 仅记录，不阻塞 |
