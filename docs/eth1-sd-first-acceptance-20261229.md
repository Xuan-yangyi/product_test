# eth1 SD-first 脚本修复只读验收（fix/eth1-sd-first @ 2e310ac）

- 日期：2026-12-29
- 验收对象：worktree `/media/cvitek2/martin.xuan/edge_sdk/product_test/eth1-sd-first-wt`，分支 `fix/eth1-sd-first`，HEAD `2e310ac`（未部署/未 push；工作区干净）
- 基线：`fbd2ac9`（main 侧）；本分支 5 个 commit：`0282bdf → aae083c → 0c99f2a → 9986681 → 2e310ac`
- 改动范围（`git diff --stat fbd2ac9..2e310ac`）：`backend/services/production/startup.py`、`backend/tests/test_eth1_ip_config.py`、`data/SE13_test_files/test_network.sh`、`data/SM13_test_files/test_network.sh`（4 files, +492/-287）
- 性质：只读验收（未改代码/未部署/未 push/未碰板/未写数据）

## 一、分项结论

| # | 要求 | 结论 | 证据 |
|---|------|------|------|
| 1 | 两脚本逐字节相同、`bash -n` 通过 | **PASS** | `cmp` 相同；两者 sha256 均为 `b722067a09be4ac874140e6f9397c754518e60a992992ef8345bd35f5d2eb5e2`，20012 B；`bash -n` 两者均 OK |
| 2 | 顺序：`load_sd_config` → 校验 ipaddr/eth1ip（缺/非法 FAIL）→ `configure_eth0_runtime` → `apply_eth1_runtime` → `test_eth_basic`；未就绪不进 ping | **PASS** | SM13 脚本（SE13 相同）：`load_sd_config` 434；ipaddr 校验 437–452；eth1ip 校验 455–474；`configure_eth0_runtime` 477；`apply_eth1_runtime` 478；`test_eth_basic` 481。`print_summary`（49–72）在 `fail_count>0` 时 `exit 1`，各校验/配置失败分支在调用它后不再继续（`apply_eth1_runtime` 失败分支另 `return 1`） |
| 3 | eth0 已有 ipaddr/24 通过；缺失时不 flush 其它地址、`ip addr add ipaddr/24` 后 `wait_addr`；仅 add 失败/超时 FAIL；退出只删临时地址 | **PASS** | `configure_eth0_runtime` 212–244：`ip_has_addr` 219 命中即 `return 0`（220）；否则 225–229 读取 `current_addrs` 并 `log_warn`（不 flush）；`ip addr add "${ETH0_TARGET}/24" dev eth0` 230 失败 → FAIL/`print_summary`/`return 1`；`ETH0_ADDR_ADDED=1` 236；`wait_addr eth0 "$ETH0_TARGET" 10` 237 超时 → FAIL/`print_summary`/`return 1`；trap 432 行仅当 `ETH0_ADDR_ADDED=1` 时 `ip addr del "${ETH0_TARGET}/24" dev eth0`，不碰其它地址 |
| 4 | eth1 SD eth1ip 优先、平台 `--eth1-ip` 仅 SD 空兜底；flush+add+up+wait，失败即退出；退出恢复原地址 | **PASS（含 1 项边界风险，见 R1）** | main 455–474：`if [ -n "$ETH1_IP" ]`（SD）优先于 `elif [ -n "$PLATFORM_ETH1_IP" ]`（平台兜底，且 `is_valid_ipv4` 校验 458–462），均无 FAIL 466–468；`apply_eth1_runtime` 145–179：`ETH1_SAVED_ADDRS` 156–157（`ip -4 -o addr show ... scope global`，保留前缀长度）、`ip addr flush dev eth1 scope global` 158、`ip addr add "${ETH1_IP}/24"` 159 失败→FAIL/`print_summary`/`return 1`、`ip link set eth1 up` 165 失败→FAIL/`print_summary`/`return 1`、`ETH1_IP_APPLIED=1` 171、`wait_addr eth1 "$ETH1_IP" 10` 172 超时→FAIL/`print_summary`/`return 1`；`restore_eth1_runtime` 181–190 仅当 `ETH1_IP_APPLIED=1` 时 flush 并逐个 `ip addr add "$a" dev eth1` 恢复原地址 |
| 5 | 全脚本 `netplan\|networkctl` 0 次、无相关函数/变量/trap | **PASS** | 两文件 `grep -ciE 'netplan\|networkctl'` 均 0；旧符号 `NETPLAN_BACKUP/NETPLAN_CHANGED/ETH0_IP_APPLIED/apply_eth1_netplan/restore_netplan/backup_netplan/netplan_reload` 均 0；唯一 trap 在 432 行 |
| 6 | `backend/tests/test_eth1_ip_config.py` 通过；断言是否真正覆盖行为 | **PASS（16 passed），覆盖度有保留** | `PYTHONPATH=. python3 -m pytest backend/tests/test_eth1_ip_config.py -q` → 16 passed, 2 warnings in 0.08s。断言中：`test_network_scripts_ipv4_validator`（225–233）真正 `bash -c` 执行 `is_valid_ipv4` 6 组用例；`test_default_eth1_ip`/`test_line_override_wins`/`test_missing_config_falls_back_to_sd`/`test_invalid_config_raises_clear_error`/`test_runner_*`（19–72）真正执行 Python 函数。其余脚本断言（92–223）以源码文本/子串/索引顺序/切片匹配为主，未在 shell 里真正执行 `main`/`configure_eth0_runtime`/`apply_eth1_runtime` 的运行时分支（未模拟 `ip`/`ping`），例如「失败即 `print_summary` 退出」「trap 实际删除/恢复动作」「不 flush eth0」是按源码顺序/文本验证，而非行为模拟 |
| 7 | 风险检查（空值、非法 IP、eth1 不存在、无 carrier、多地址、trap 恢复、print_summary 退出路径），列出需真机验证项 | **见下文风险清单** | — |

## 二、关键行号（SM13 脚本，SE13 逐字节相同）

- `print_summary` 49（fail_count>0 → `exit 1`，否则 `exit 0`）
- `parse_args` 73（`--eth0-static-ip` 77、`--eth1-ip` 78、`--peer` 79）
- `usage` 101–111
- `ip_has_addr` 118–121；`wait_addr` 123–130
- `ETH1_SAVED_ADDRS`/`ETH1_IP_APPLIED` 141–142；`apply_eth1_runtime` 145–179；`restore_eth1_runtime` 181–190
- `is_valid_ipv4` 193–205
- `configure_eth0_runtime` 212–244
- `ping_with_retry` 246–261
- `find_sd_config` 270–286；`cfg_value` 288–292；`load_sd_config` 294–303
- `test_eth_basic` 305–385（eth0 314–349；eth1 351–377）
- `test_eth_dhcp_static` 387–404；`test_eth_exception` 408–424
- `main` 428–485：trap 432、`load_sd_config` 434、ipaddr 校验 437–452、eth1ip 校验 455–474、`configure_eth0_runtime` 477、`apply_eth1_runtime` 478、`test_eth_basic` 481、`test_eth_dhcp_static` 482、`test_eth_exception` 483、`print_summary` 484

## 三、风险清单

| 编号 | 级别 | 风险 | 证据/说明 | 建议（仅报告，不改代码） |
|------|------|------|-----------|--------------------------|
| R1 | **中（需修）** | `apply_eth1_runtime` 先 `ip addr flush dev eth1 scope global`（158），若随后 `ip addr add`（159）或 `ip link set eth1 up`（165）失败，`ETH1_IP_APPLIED` 尚未置 1（171），`print_summary` 退出触发 trap（432）→ `restore_eth1_runtime`（182）直接 `return 0`，**已 flush 的 eth1 原始地址不会恢复** | 156–158 先保存并 flush；159–170 失败路径未置 `ETH1_IP_APPLIED=1`，也不手动恢复；`restore_eth1_runtime` 以 `ETH1_IP_APPLIED` 为前提 | 在 flush 成功后即置 `ETH1_IP_APPLIED=1`（或失败分支手动恢复 `ETH1_SAVED_ADDRS`） |
| R2 | 低 | `is_valid_ipv4`（193–205）接受前导零/尾点：`192.168.01.5`、`192.168.001.5`、`192.168.1.08`、`000.0.0.0`、`1.2.3.4.` 均返回 0（实测 rc=0）；而 `socket.inet_pton` 对前导零均报非法 | 逐段只查 `[!0-9]` 与 `<=255`，未拒绝多字符前导零；尾点被 `IFS='.'; set -- $ip` 丢弃 | 收紧：拒绝 `0` 之外的 `0*` 开头段，并检查原始字符串不含首尾/连续点（或直接依赖 `ip`/`inet_pton` 校验） |
| R3 | 中（既存行为，本轮未改） | eth1 ping 目标 `target1="${PING_PEER:-${ROUTE_IP:-${SSH_PEER:-192.168.150.224}}}"`（365）；若 SD `routeip` 为空，`startup._config_txt` 以 `net.routeip or server_ip` 生成（server_ip 为平台 IP 10.80.40.34），eth1 源为 SD `eth1ip`（192.168.1.x/24）时源/目标不同网段，ping 可能不通 | 已核对 `startup._config_txt` 与 `flow_manager` eth1ip 生成口径；本分支未改 target1 逻辑 | 真机确认 eth1 所在网段与 `routeip` 是否一致；必要时 eth1 默认目标改为同网段 peer |
| R4 | 低（文案） | `--eth0-static-ip` usage 写「调试覆盖 eth0 目标地址（默认用 SD config.txt 的 ipaddr）」（107），main（437–442）实际是 SD `ipaddr` 优先、仅 SD 为空时 `--eth0-static-ip` 生效 | 437 `if [ -n "$SD_IPADDR" ]` 先于 440 `elif [ -n "$ETH0_STATIC_IP" ]` | 行为符合“SD 优先”口径；仅 usage 措辞与「覆盖」语义有出入，可改文案 |
| R5 | 低（文案） | 找不到 SD config.txt 时 `load_sd_config` 打印「未找到 SD config.txt，使用默认 ping 目标」（296）并 return，但 main 随后因 `SD_IPADDR` 为空立即 FAIL（444–446），不会继续到 ping | 294–298 与 437–447 | 文案可改为「未找到 SD config.txt，后续将按缺 ipaddr 失败」 |
| R6 | 低 | `configure_eth0_runtime` 的 `ip link set eth0 up`（218）与 `apply_eth1_runtime` 的 `ip link set eth1 up`（165，该处有 `run_sudo`）不一致；脚本顶部已 sudo 提权为 root（4–9），root 下可用，若未提权场景会有差异 | 4–9 已自动提权 | 仅记录，当前路径安全 |
| R7 | 低 | eth0 存在其它地址时（如 DHCP 地址）只告警不删除（225–229）；退出时仅删除本脚本临时加的 `ETH0_TARGET/24`（432），若脚本执行前 eth0 已自行拥有 `ipaddr/24`（`ETH0_ADDR_ADDED=0`），退出不会删除（预期正确） | 219–222、236、432 | 真机确认多地址场景 SSH 不断连 |
| R8 | 低 | 多地址 eth1 恢复：`ETH1_SAVED_ADDRS` 用 `ip -4 -o addr show dev eth1 scope global | awk '{print $4}'`（156–157）得到带前缀长度地址（如 `192.168.1.5/24`），恢复时 `ip addr add "$a" dev eth1`（186）可恢复多地址；但原地址若为动态/DHCP 租约不会被保留语义 | 156–157、185–187 | 真机验证多地址登录/恢复 |
| R9 | 低 | 无 carrier：先配置 IP（`configure_eth0_runtime`/`apply_eth1_runtime`），再在 `test_eth_basic` 读 `/sys/class/net/eth0|eth1/carrier`（322/359）!=1 → FAIL 配置未就绪；`ip addr add` 在无 carrier 时通常仍可成功，但 `wait_addr` 可能因地址未生效超时 | 218–243、145–179、320–325、357–362 | 真机验证拔网线场景日志与退出码 |
| R10 | 低 | 缺失/空 eth1ip 在 `apply_eth1_runtime`（146–150）与 main（455–469）有重复校验；`ETH1_IP` 为空时 main 已经 FAIL，正常不会走到 `apply_eth1_runtime` 的空值分支；`eth1 不存在` 在 main 未预检，在 `apply_eth1_runtime`（151–155）FAIL（两次 FAIL 文案一致） | 151–155、466–468 | 冗余但一致，仅记录 |

## 四、需真机验证项

1. SD `config.txt` 正常（`ipaddr`、`eth1ip` 均合法）：eth0/eth1 IP 配好并校验后进入 ping；退出后 eth1 恢复原地址、eth0 临时地址被删除、SSH 不断连。
2. SD `ipaddr` 缺失：main 立即 FAIL（配置未就绪），不 ping；`--eth0-static-ip` 仅在 SD `ipaddr` 为空时生效。
3. SD `eth1ip` 缺失且平台 `--eth1-ip` 存在：平台兜底生效；两者均空 FAIL；平台 `--eth1-ip` 非法 FAIL。
4. eth0 已有 `ipaddr/24`：直接 pass；eth0 只有其它地址（如 DHCP）：告警保留原地址并 `ip addr add`，SSH 不断；`ip addr add` 失败或 `wait_addr` 超时 FAIL。
5. eth1 不存在 / eth0 不存在：各自 FAIL（配置未就绪），不进入 ping。
6. eth0/eth1 无 carrier（拔网线）：FAIL（配置未就绪 / NO-CARRIER），退出码 1。
7. eth1 多地址场景：退出恢复全部原地址。
8. **R1 场景**：eth1 flush 后 `ip addr add`/`ip link set up` 失败时，检查 eth1 原地址是否丢失（当前代码不会恢复，需修后真机/模拟验证）。
9. **R3 场景**：SD `routeip` 为空时 eth1 源/目标可能不同网段，真机确认 eth1 ping 目标与 `routeip` 同网段。
10. `netplan|networkctl` 字样 0 次；运行期间 `ip addr` 改动的地址退出恢复，且不触发 netplan reload。

## 五、只读边界声明

- 本次未改任何业务代码、未部署、未 push、未重启服务、未碰板卡/IDH、未写数据；仅在 worktree 内执行 `git status/log/diff/show`、`cmp/sha256sum/bash -n`、`grep`、`pytest` 与只读 shell 函数测试（`is_valid_ipv4` 在 /tmp 下临时脚本执行，已清理）。
