# eth1 SD-first R1/R2/R3 修复只读复验（fix/eth1-sd-first @ bf40a00）

- 日期：2026-12-29
- 验收对象：worktree `/media/cvitek2/martin.xuan/edge_sdk/product_test/eth1-sd-first-wt`，分支 `fix/eth1-sd-first`，HEAD `bf40a00`（基于 `2e310ac`，未部署/未 push；工作区干净）
- 改动范围（`git diff --stat 2e310ac..bf40a00`）：`backend/tests/test_eth1_ip_config.py`（+112）、`data/SE13_test_files/test_network.sh`（+69/-24）、`data/SM13_test_files/test_network.sh`（+69/-24）
- 性质：只读复验（未改代码/未部署/未 push/未碰板/未写数据）

## 一、结论摘要

| # | 项 | 结论 | 说明 |
|---|----|------|------|
| 1 | R1（flush→置位→失败恢复） | **PASS** | 源码 160–167 顺序正确；bash stub 复现 add/up/wait 失败均恢复原地址，flush 失败不误恢复 |
| 2 | R2（IPv4 校验收紧） | **PASS** | 5 个指定非法用例 + 其它前导零/空段/尾点/越界均 rc=1；正常 IP rc=0 |
| 3 | R3（同网段预检 + 目标一致） | **PASS（含 1 项高影响现场风险）** | 不同 /24 在配置阶段 FAIL、无 ping；同网段通过；`test_eth_basic` 使用预检值（359/395）；但 fail-closed 会挡住合法跨网段路由，见第四节 |
| 4 | 回归（一致性/语法/netplan/旧断言） | **PASS** | 两脚本逐字节一致；`bash -n` OK；netplan/networkctl 0 次；缺 ipaddr/eth1ip、eth0 多地址、eth1 恢复、顺序断言仍通过 |
| 5 | 新风险（R3 fail-closed 现场影响） | **需关注（高影响）** | 见第四节：默认配置下 `routeip=server_ip` 与默认 `eth1ip=192.168.1.15` 不同 /24，eth1 预检将直接 FAIL；合法跨 /24 路由也被挡 |
| 6 | pytest 21 passed | **PASS** | `PYTHONPATH=. python3 -m pytest backend/tests/test_eth1_ip_config.py -q` → 21 passed, 2 warnings in 0.10s（实际路径 `backend/tests/test_eth1_ip_config.py`，非 `tests/`） |

## 二、分项证据与行号（SM13 脚本；SE13 逐字节相同）

两脚本 sha256 均 `653e0610f289591464a20b7b7c9ed70edb54bfd42e8214eab44be21af82885e6`，21969 B，`cmp` 相同，`bash -n` 通过；`grep -ciE 'netplan|networkctl'` 均 0。

### 1) R1 PASS

源码（147–187）：
- 158–159 保存 `ETH1_SAVED_ADDRS`（`ip -4 -o addr show dev eth1 scope global`）；
- 160–165 `run_sudo ip addr flush dev eth1 scope global` 失败 → `log_fail`/`add_result`/`print_summary`/`return 1`（此时 `ETH1_IP_APPLIED` 仍为 0）；
- 166–167 **flush 成功后立即 `ETH1_IP_APPLIED=1`**；
- 168–173 add 失败 → `print_summary`；174–179 up 失败 → `print_summary`；180–185 wait 超时 → `print_summary`；
- 189–198 `restore_eth1_runtime` 仅当 `ETH1_IP_APPLIED=1` 时 flush 并逐个 `ip addr add "$a" dev eth1` 恢复；
- `main` trap 462 调用 `restore_eth1_runtime` + eth0 临时地址删除。

bash stub 独立复现（从脚本抽取 147–198 函数体，stub `ip`/`run_sudo`/`print_summary`/`wait_addr`，原地址 `10.0.0.2/24` + `10.0.0.9/24`）：

| 模式 | 退出码 | 关键调用序列 | 恢复 |
|------|--------|--------------|------|
| add 失败 | 1 | flush → add 10.0.0.1/24（失败）→ FAIL/SUMMARY → trap：flush → add 10.0.0.2/24 → add 10.0.0.9/24 → 已恢复 | **PASS（2 个原地址均恢复）** |
| up 失败 | 1 | flush → add 10.0.0.1/24 → link up（失败）→ FAIL/SUMMARY → trap 恢复 2 地址 | **PASS** |
| wait 超时 | 1 | flush → add 10.0.0.1/24 → link up → wait（失败）→ trap 恢复 2 地址 | **PASS** |
| flush 失败 | 1 | flush（失败）→ FAIL/SUMMARY → 无 trap 恢复调用 | **PASS（未改地址，不误恢复）** |
| 正常 | 0 | flush → add → up → PASS → 退出 trap 恢复原地址 | **PASS（行为保持）** |

测试侧：`test_network_scripts_r1_restore_after_flush_add_fail`（176–222）用 stub 覆盖 add 失败；`test_network_scripts_r1_applied_flag_set_after_flush`（225–235）断言行序 flush < applied < add < up。未覆盖 up 失败/wait 超时的 stub（本次独立 stub 已补测通过）。

### 2) R2 PASS

`is_valid_ipv4`（201–218）新增 `case "$ip" in ''|.*|*.|*..*) return 1`（203–205）、拒绝前导零（214）、`$((10#$o)) -le 255`（215，避免 `08` 八进制）。

实跑（抽取函数在 bash 中调用）：
- 指定非法（均 rc=1）：`192.168.01.5`、`000.0.0.0`、`1.2.3.4.`、`.1.2.3.4`、`1..2.3`；
- 其它非法（rc=1）：`192.168.1`、`1.2.3`、`192.168.1.256`、`192.168.1.000`、`00.0.0.0`、`192.168.1.08`、空串、`1.2.3.4 `、` 1.2.3.4`、`1.2.3.4/24`；
- 合法（rc=0）：`10.0.0.1`、`192.168.150.3`、`0.0.0.0`、`255.255.255.255`、`10.0.0.0`。

测试侧：`test_network_scripts_r2_ipv4_validator_strict`（237–247）实跑 12 组用例；旧 `test_network_scripts_ipv4_validator`（337–345）保留，仍通过。

### 3) R3 PASS（行为）+ 现场风险见第四节

- `same_subnet24` 221–224（仅比较前 3 段字符串，调用前已 `is_valid_ipv4` 校验源，满足 /24 约定，与脚本固定 `add .../24` 一致）；
- `resolve_eth0_target` 227–231（`PING_PEER → ROUTE_IP → SSH_PEER → 默认网关`）；`resolve_eth1_target` 233–235（`PING_PEER → ROUTE_IP → SSH_PEER → 192.168.150.224`）；
- main 506–519：`ETH0_PEER=$(resolve_eth0_target)` 507、`ETH1_PEER=$(resolve_eth1_target)` 508；eth1 不同网段检查 509–513；eth0 不同网段检查 514–518；均在 `configure_eth0_runtime` 522 / `apply_eth1_runtime` 523 / `test_eth_basic` 526 之前；
- `test_eth_basic` 359 `local target0="$ETH0_PEER"`、395 `local target1="$ETH1_PEER"`，与预检同源。

bash stub 构造用例（source 脚本去掉前 9 行 sudo 重入，stub `ip route` 默认网关 `10.80.40.1`、`configure_eth0_runtime`/`apply_eth1_runtime`/`test_eth_basic` 打点，记录是否进入配置/ping）：

| 用例 | eth0 ipaddr | eth1 ip | routeip/peer | 结果 |
|------|-------------|---------|--------------|------|
| 同网段 | 192.168.150.1 | 192.168.150.2 | routeip=192.168.150.223 | 预检通过 → 进入 configure/apply/basic；`TEST_ETH_BASIC target0=192.168.150.223 target1=192.168.150.223`（与预检一致） |
| eth1 不同网段 | 192.168.150.1 | 192.168.1.15 | routeip=192.168.150.223 | FAIL `配置未就绪: eth1ip 192.168.1.15 与 ping 目标 192.168.150.223 不同网段`；未进入 configure/apply/ping（调用日志为空），退出码由 `print_summary` exit 1 处理 |
| eth0 不同网段 | 10.80.40.64 | 192.168.150.2 | routeip=192.168.150.223 | FAIL `配置未就绪: eth0 ipaddr 10.80.40.64 与 ping 目标 192.168.150.223 不同网段`；未进入后续 |
| 生产网 + eth1 默认 | 10.80.40.64 | 192.168.1.15 | routeip=10.80.40.34 | FAIL eth1 不同网段（见第四节） |
| 无 routeip（环境带 SSH_PEER=10.80.38.2） | 10.80.40.64 | 192.168.150.2 | ROUTE_IP 空、PING_PEER 空 | eth1 target 落到 SSH_PEER=10.80.38.2 → FAIL 不同网段（说明 SSH_PEER 参与时也会 fail-closed） |
| `--peer 192.168.1.224` | 192.168.150.1 | 192.168.1.15 | routeip=192.168.150.223 | FAIL eth0 不同网段（先检查 eth1？实际先 eth1 不同网段也会命中；本例预检 eth1 先触发或 eth0：实测输出为 eth0 不同网段，因 eth1 192.168.1.15 vs peer 192.168.1.224 同 /24 通过，eth0 150 vs 1 失败） |

（注：上表“eth0/eth1 不同网段”日志与退出码均来自实跑；任何 precheck FAIL 均在 configure/apply/ping 之前 `print_summary` 退出。）

测试侧：`test_network_scripts_r3_subnet_precheck`（249–270）以源码断言为主；本次 stub 实跑补足行为验证。

### 4) 回归 PASS

- 两脚本一致：`cmp` 相同、sha256 `653e0610…`、21969 B；
- `bash -n` 两脚本通过；
- `netplan|networkctl` 两脚本 0 次；旧符号 0（grep 检查 text 中 `使用默认 ping 目标`、`192.168.150.223` 均 0）；
- 缺 ipaddr / 缺 eth1ip / 多地址保留（eth0 不 flush、只告警 current_addrs）/ eth1 恢复 / 顺序断言：`pytest` 16 项旧用例 + 5 项新增全部通过（21 passed）；
- 配置阶段缺 ipaddr/eth1ip 在 main 467–504 仍先于预检/配置/ping；
- `configure_eth0_runtime` 242–274 / `test_eth_basic` 335–415 仍保留 `run_sudo ip link set eth0/eth1 up`（248/350/387），无裸 `ip link set`。

### 5) R4/R5/R6 文案与 sudo

- R4：usage 109 改为「调试兜底 … 仅 SD config.txt ipaddr 为空时使用」；**残留**：注释 32 仍写「仅调试覆盖」、main 472 日志仍写「调试覆盖，SD ipaddr 未配置」（文案小瑕疵，不阻塞）。
- R5：326 改为 `未找到 SD config.txt`（不再说“使用默认 ping 目标”）。
- R6：`configure_eth0_runtime` 248、`test_eth_basic` 350/387 均 `run_sudo ip link set ... up`；全脚本无裸 `ip link set`。
- 注释/默认值统一：27、112、234 均为 `192.168.150.224`；`192.168.150.223` 在脚本中 0 次。

### 6) pytest

命令：`cd eth1-sd-first-wt && PYTHONPATH=. python3 -m pytest backend/tests/test_eth1_ip_config.py -q`
结果：**21 passed, 2 warnings in 0.10s**（任务写 `tests/test_eth1_ip_config.py`，实际文件在 `backend/tests/`）。

## 三、测试覆盖度备注

新增 5 项中：
- 行为执行类：`test_network_scripts_r1_restore_after_flush_add_fail`（stub add 失败 + trap 恢复）、`test_network_scripts_r2_ipv4_validator_strict`（实跑函数）；
- 源码/文本断言类：`test_network_scripts_r1_applied_flag_set_after_flush`、`test_network_scripts_r3_subnet_precheck`、`test_network_scripts_r4_r5_r6_cleanup`；
- 本次独立用 bash stub 补跑 up 失败/wait 超时/flush 失败、同网段/不同网段/SSH_PEER/无 routeip 等行为分支，结果均符合预期。

## 四、R3 fail-closed 现场影响与剩余风险

### 4.1 高影响：默认配置/跨网段合法路由会被挡

- 预检逻辑：eth0 源 `ETH0_TARGET` 与 `ETH0_PEER`、eth1 源 `ETH1_IP` 与 `ETH1_PEER` 必须同 `/24`（`same_subnet24` 比较前 3 段），否则在配置阶段 FAIL，**不进入 ping**。
- 现场默认链路风险：
  - 平台 `DEFAULT_CONFIG`：`eth.eth1_ip=192.168.1.15`（`flow_manager.py`），`startup._config_txt` 的 `routeip = net.routeip or server_ip`（`startup.py:105`），`server_ip` 由 `get_ip_for_peer(_guess_station_ip(...))` 得到，通常是平台生产网地址（如 SE9 `10.80.40.34`）或 `192.168.150.x`。
  - 若 SD `config.txt` 未显式把 `routeip` 与 `eth1ip` 配到同一 `/24`（例如 `routeip=10.80.40.34`、`eth1ip=192.168.1.15`），**eth1 预检必然 FAIL**（实测用例 4）。旧版本会继续 ping 并在 ping 失败时报连通性失败；新版本提前报“配置未就绪”。对现场是“更早、更明确暴露配置问题”，但若现场原本依赖跨网段路由让 ping 通，则会被误判为配置错误。
  - eth0 同理：若 `ipaddr`（工位 IP，如 192.168.1.9）与 `routeip`（如 192.168.150.223 或平台 IP）不同 /24 但网络实际有路由可达，旧版可能通过，新版直接 FAIL。
- 需现场确认：SE9 现网及 SM13/SE13 工位 SD `config.txt`（或平台 `network.routeip`、`eth.eth1_ip`/`eth.lines`）是否保证 ipaddr、eth1ip 分别与 routeip 同 `/24`；如现场存在合法的跨 /24 路由或 L3 交换，需产品/开发决定是调整 SD 配置还是放宽预检（例如允许通过网关路由）。
- 之前已记的既存风险 R3（routeip 来自 server_ip）在本版由“ping 失败”变为“配置预检失败”，未消除根因，只是提前暴露。

### 4.2 低风险/观察

| 编号 | 级别 | 内容 | 证据 |
|------|------|------|------|
| O1 | 低 | `is_valid_ipv4` 对 peer 非 IPv4（如主机名/非法串）返回假时，预检被短路（`is_valid_ipv4 "$ETH*_PEER"` 为假则不检查），不会报“目标非法”，而是继续到 ping 阶段失败（非 fail-closed 分类） | 509/514 条件 `[ -n ... ] && is_valid_ipv4 ... && ! same_subnet24 ...` |
| O2 | 低 | `resolve_eth0_target` 在 `configure_eth0_runtime`（eth0 up/补地址）之前调用 `ip route` 取默认网关；若默认路由依赖 eth0 拉起后才出现，`ETH0_PEER` 可能为空（旧逻辑在 `test_eth_basic` 内取 gateway，时机更晚） | 507 先于 522；227–231 |
| O3 | 低 | 未设置 `PING_PEER`/`ROUTE_IP` 时，`SSH_PEER`（通常在 SSH 执行时非空）会作为 eth0/eth1 目标；若 SSH 来源 IP 与板端源地址不同 /24（如经 NAT/跳板），预检会 FAIL | stub 用例 5；10 行 `SSH_PEER` |
| O4 | 低 | `restore_eth1_runtime` 只恢复 IPv4 地址，不恢复 `ip link` up/down 状态（原脚本也如此）；若执行前 eth1 为 down，退出后保持 up | 189–198 |
| O5 | 低（文案残留） | 注释 32 仍写「仅调试覆盖」、main 472 日志仍写「调试覆盖，SD ipaddr 未配置」，与 usage 109「调试兜底」措辞不一致 | 32、472 |
| O6 | 低 | `ETH0_PEER`/`ETH1_PEER` 预检只覆盖 `/24`（与脚本固定 `add .../24` 一致）；若将来支持其它掩码需同步调整 | 221–224、260、168 |

## 五、只读边界声明

- 未改任何业务代码、未部署、未 push、未重启服务、未碰板卡/IDH、未写数据；
- 仅执行只读命令（git/cmp/sha256sum/bash -n/grep）、pytest 与在 `/media/.../r1_stub` 下的临时 bash stub 脚本（复现完成后已删除）。
