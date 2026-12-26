# F-05 接口循环换板 3 次可行性评估（2026-12-26）

## 目标
interface_loop 在工位 `.9` 上连续识别 3 块不同 DEVICE_SN 的板，完成 3 轮接口测试，验证换板等待/SN 领取/释放逻辑。

## 方案对比

### A. 逻辑级仿真（推荐先做，不碰 DUT）
- `decide_device_sn(last_passed_sn, observations)` 是纯函数：可用单测覆盖
  首次 continue、同 SN pause、换 SN continue 的序列。
- mock `_read_device_sn` 返回 `SN1, SN1, SN2, SN2, SN3, SN3`，配合假 REST/executor，
  验证每轮 start、pause 等待、SN claim 领取/释放。
- 优点：无硬件、无身份污染，可纳入 CI；缺点：不验证真实 SSH/上电/换板时序。
- 预计：0.5 天，只加测试，不改线上。

### B. 单板重烧 DEVICE_SN（不推荐，需 PM 明确批准）
- 每轮之间用 OEM 烧录把 DUT DEVICE_SN 改成新值，再让 interface_loop 识别为换板。
- 风险：DEVICE_SN 是持久身份，会污染 DUT；需先备份原 OEM/DEVICE_SN，结束后恢复；
  烧录失败/断电可能留下错误身份，影响后续工单/IDH。
- 需要：OEM 烧录权限、原身份备份、恢复脚本、PM 批准。

### C. 真机 3 块板（最真实，需硬件）
- 需要 3 块 SE13 板，DEVICE_SN 互不相同，均可被 `.9` 工位 SSH 访问；同一工装/网络。
- 步骤：
  1. 创建 interface_loop 任务（station_ip=192.168.1.9，line=SE13，test_options 关掉未接工装项）；
  2. 放板 1 → 等本轮 completed → 记录 DEVICE_SN/claims；
  3. 断电换板 2 → 等下一轮自动开始 → 记录；
  4. 换板 3 → 完成第 3 轮；
  5. stop 任务，核对 leases 释放、runs 记录 3 条、SN 不重复、无 pause 卡死。
- 预计：0.5 天现场 + 3 块板；无需改代码。

## 建议
1. 先做 A 的逻辑单测（不占窗口、无风险）；
2. C 作为最终真机验收，由 PM 协调 3 块板与工位；
3. B 仅在无法提供 3 块板且 PM 明确批准时使用，必须先备份/恢复 DEVICE_SN。
