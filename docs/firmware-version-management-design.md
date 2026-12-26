# 固件版本管理（配置管理 → 固件版本管理子页）设计文档

- 版本：**v0.5**（Q7 由 DFS/SMB 更正为 dfss，含实测细节）
- 日期：2026-12-26
- 作者：VO_product2（PM）
- 状态：待开发评审

---

## 1. 背景与目标

SE13 多数出厂时固件已由 SM13 组装完成，产测**不需要刷固件**；SM13 每轮必刷。
现状「刷不刷」由 TFTP 目录里有没有刷机包隐式决定：只要有 `boot_fip.scr`/`boot_emmc.scr`，U-Boot 进入自动 TFTP 就会全量重写 gpt/recovery/rootfs/rootfs_rw/data/misc/boot 七个分区，`/data` 被重建。

目标：

1. 配置管理里显式配置「该型号接口测试是否烧录固件」；
2. 烧录时从**按产品归类的固件池**里选压缩包，解压到该型号 TFTP 目录并做 MD5 校验；
3. 不烧录时，创建任务（按产测码解析产品类型）时清理该型号 TFTP 目录中的烧录包，保存配置为「关」时也清理一次；
4. 任何时刻 TFTP 目录不得出现半包；
5. 工单可选携带 `fw_version.json`，平台在建任务时与「将要烧录的固件」比对，不一致直接拦截。

## 2. 现状盘点

| 对象 | 现状 |
|---|---|
| TFTP 根 | `data/Firmware/<line>/` |
| SE13 根（已清理） | 仅 `oem_*.bin`、`config.txt`、`config.txt.example`、`fw_version.json`（9 个文件、36KB） |
| SE13 固件池（临时） | `data/firmware_pool/SE13/se13_20261221/`：内含 **`tftp.tgz`（1.4GB，顶层目录 `tftp/`）** + 89 个已解压文件（2.85GB，与 tgz 内容重复） |
| SM13 根 | 2.7GB 全量包（当前默认烧录） |
| `fw_version.json` | `firmware_version.py` 用于 `firmware_version_check` 比对 `bm_version`，必须留在 TFTP 根 |
| `config.txt` | SD 卡模板，`eth_check` 依赖其中 `eth1ip` |
| U-Boot | SD 有 `config.txt` + boot1 block1 无 ATFT → 进 TFTP；任一取包失败 fail-closed 停在 `sophon#` |

> 过渡清理：池中已解压的 89 个文件与 `tftp.tgz` 重复（硬链接，不额外占盘），开发完成后只保留压缩包。

## 3. 术语

- **池（pool）**：`data/firmware_pool/<line>/`，**扁平存放压缩包**（`.tgz/.tar.gz/.tar`），文件名即版本标识。
- **版本（version）**：压缩包文件名（如 `se13_20261221.tgz`），展示与选择都用这个原名。
- **TFTP 根（root）**：`data/Firmware/<line>/`。
- **保留文件（keep-list）**：`oem_*.bin`、`config.txt`、`config.txt.example`、`fw_version.json`。
- **烧录包（package）**：压缩包解压后的全部文件（除 keep-list 外的 `boot*.scr/cmd`、`*.gz`、`fip.bin`、`md5.txt`、脚本、xml 等）。

## 4. 数据模型

### 4.1 配置（按产品线）

```json
{
  "line": "SE13",
  "flash_enabled": false,
  "version": "",              // 压缩包文件名；flash_enabled=true 时必填
  "verify_work_order_fw": true,  // 是否校验工单 fw_version.json（见 §9）
  "updated_at": "2026-12-26 19:20:00",
  "updated_by": "operator"
}
```

默认 `flash_enabled=false`。迁移：SM13 置 `true` 并绑定当前包。

### 4.2 池条目元数据（导入时生成，`<压缩包>.meta.json`）

| 字段 | 说明 |
|---|---|
| filename / bytes / sha256 | 压缩包原名、大小、校验和 |
| imported_at / source | 导入时间、来源（remote / usb:<dev> / sd:<dev> / manual） |
| fw_version | 从压缩包内 `tftp/fw_version.json` 读取（不完整解压：`tar xzOf`） |
| has_md5_txt | 包内是否有 `md5.txt`（校验用） |

### 4.3 应用记录 `firmware_apply_log`

`id / line / version / action(apply|clean|auto_clean|import) / status(running|success|failed|rolled_back) / files / bytes / md5_ok / operator / source / started_at / finished_at / error`

### 4.4 应用指纹

TFTP 根下 `.applied_version`：`{line, version, applied_at, files, bytes, md5_ok, tarball_sha256}`。

## 5. 池与导入

### 5.1 池结构

```
data/firmware_pool/
├── SE13/
│   ├── se13_20261221.tgz
│   └── se13_20261221.tgz.meta.json
└── SM13/
    └── sm13_20261221.tgz
```

### 5.2 导入方式一：远程拷贝（Q7：FTP + dfss）

`POST /api/v1/firmware/import/remote` `{line, source, filename?, auth?}`
- `source` 支持：
  - `ftp://[user:pass@]host/path/file.tgz`（FTP，被动模式）
  - **dfss**：`open@sophgo.com:/open/product-test/images/<...>`（`pip install dfss` 后用 `python3 -m dfss --url=<url>` 下载）
  - `http(s)://...`（基线能力）
  - 本地绝对路径（挂载点/共享盘）
- **dfss 落地细节（2026-12-26 实测）**：
  - SE9 上 `linaro` 用户已装 dfss（`python3 -m dfss` v1.11.1，能连到 `106.38.208.114:32022`，实测 **1.9MiB/s**）；
  - **平台以 root 运行，root 当前没有 dfss 模块**（`ModuleNotFoundError`）→ 发布时必须 `pip install dfss`（或固定用 linaro 解释器执行并显式传路径），并把版本写进部署清单；
  - dfss **没有目录浏览能力**（`--list` 是列出服务器信息，不是列目录），因此 UI 只提供 URL 输入框 + 「下载」按钮，不做远程文件浏览；
  - 用户给的 `open@sophgo.com:/open/product-test/images/SM13` 实测返回 `stat failed (errno 2)`，需确认正确路径（或目录是否需要尾部 `/`）后再写联调用例；
- 流程：流式下载/复制到 `pool/.incoming-<uuid>` → 算 sha256 → rename 入池 → 生成 meta（含包内 `fw_version.json`）；
- 同名文件存在时默认拒绝，`overwrite=true` 才覆盖（覆盖前把旧包移到 `pool/.trash-<ts>/`）；
- 凭据只存在内存/本次请求，不落库；日志脱敏。

### 5.3 导入方式二：U 盘 / SD 卡

1. `GET /api/v1/firmware/import/devices`
   - `lsblk -J` 枚举；**只列可移动设备**（`/sys/block/<dev>/removable=1` 或有分区表且非系统盘）；
   - 返回 `{device, size, label, fstype, mounted_at}`；系统盘（含 `/`、`/boot`、`/data` 的分区所在的盘）**禁止出现在列表**。
2. `POST /api/v1/firmware/import/mount` `{device}`（如 `sdb1`、`mmcblk1p1`）
   - 服务端**只读挂载**到 `/mnt/fw-import/<device>`（`mount -o ro,nosuid,nodev,noexec`）；
   - 校验：设备存在、未挂载到系统路径、fstype ∈ {vfat,exfat,ext4,ntfs}；
   - 返回挂载点与顶层目录列表。
3. `GET /api/v1/firmware/import/files?path=<相对路径>`
   - 只返回目录 + 允许的压缩包后缀；单文件大小上限可配（默认 8GB）；路径必须落在挂载点内（realpath 校验）。
4. `POST /api/v1/firmware/import` `{line, device, files:[相对路径]}`
   - 复制到 `pool/.incoming-<uuid>` → sha256 → rename 入池 → meta；
   - 完成后可选自动卸载；进度用 `job_id` 轮询。
5. `POST /api/v1/firmware/import/umount` `{device}`

安全约束：只读挂载、`noexec`、禁止符号链接逃逸、禁止从系统盘导入、只接受白名单后缀、导入不执行包内任何脚本。

## 6. 应用（解压到 TFTP 根）

`POST /api/v1/firmware/apply` `{line, version}` → 异步 job：

1. **预检**：池文件存在、sha256 与 meta 一致、磁盘余量 ≥ 解压后预估 ×1.2；
2. **解压到 staging**：`root/.staging-<uuid>/`，`tar xzf <pool>/<file> -C staging`；若包只有一个顶层目录（如 `tftp/`）自动 `--strip-components=1`；
3. **MD5 校验**：按包内 `md5.txt` 全量校验（缺失则整包 sha256 记录 + 逐文件大小比对，并在 UI 标黄「包内无 md5.txt」）；
4. **原子切换**：把 root 内现有 package 文件移入 `root/.trash-<ts>/` → staging 内文件 rename 进 root（同文件系统）；写 `.applied_version`；`fw_version.json` 用包内的覆盖；
5. **清理**：`.trash-<ts>` 保留 7 天，定时任务清理；
6. 失败：删除 staging，root 保持原状态（要么 clean，要么上一个 ready），记录 failed。

**压缩包保留在池中**，不删除。

## 7. 清理（不烧录）

`POST /api/v1/firmware/clean` `{line}`（幂等）：
- 只删 package 文件（按 keep-list 白名单反选），**永不匹配删除 `oem_*.bin`**；
- 保留 `fw_version.json`（Q6）；
- 清 `.staging-*` / 旧 `.trash-*`；
- 触发时机（Q4）：① 创建任务且配置为关；② 保存配置为关时立即清一次。

## 8. 业务规则

- **R1** 默认关（SE13/SM13 迁移后：SE13 关，SM13 开并绑定现有包）。
- **R2 任务创建钩子**（接口循环 / 产测循环 / 单次测试）：产测码 → line → 读配置：
  - 关 → `clean(line)`（`source=auto_clean`），不阻塞；
  - 开 → 校验 `.applied_version.version == 配置版本` 且 `md5_ok`，不满足 → 拒绝并提示「请先在固件版本管理应用版本 X」。
- **R3** 型号存在运行中任务时，apply/clean/改配置/导入一律 409。
- **R4** 池条目可用性：sha256 匹配、包含 `boot_fip.scr` 与 `boot_emmc.scr`、可读出 `fw_version.json`。
- **R5** 版本名只允许 `[A-Za-z0-9._-]{1,128}`，服务端二次校验。
- **R6** 磁盘余量不足 → 507，附「需要/可用」字节数。
- **R7** 同一 line 的 apply/clean/import 串行（行级锁），并发请求 409/排队（默认排队）。

## 9. 工单固件版本校验（Q3，跨子任务）

### 9.1 分工

- **代码开发**：产测执行过程中生成并**上传 `fw_version.json` 到工单**（新增字段或附件），工单平台公有接口随工单返回该 JSON。
- **产测平台**：输入产测码/创建任务时拉取工单的 `fw_version.json`，与「将要烧录的固件」（即所选池版本内的 `fw_version.json`）逐字段比对。

### 9.2 比对字段

`sdk`、`libsophon`、`uboot`、`kernel`（缺失字段跳过；全部缺失 → 视为工单未提供，按配置 `verify_work_order_fw` 决定放行或警告）。

### 9.3 行为

| 情况 | 行为 |
|---|---|
| 一致 | 放行，任务详情记录比对结果 |
| 不一致 | **拒绝创建任务**，返回逐字段差异（工单值 vs 将烧录值） |
| 工单未提供 json | `verify_work_order_fw=false` 放行；`true` 时拒绝并提示先补传 |
| 配置 `flash_enabled=false` | 仍做校验（若工单提供），不通过则拒绝——避免「不刷机但固件版本不对」的板子流入测试 |

### 9.4 需要的接口（对 IDH，已由代码开发给出方案）

- **上传（登录态）**：`POST /api/work-orders/{wo_id}/firmware-version`，body 为 `{line,sdk,libsophon,uboot,kernel,...}` 或 multipart `file`；
- **上传（公有，产测盒无 JWT）**：`POST /api/public/test/{test_code}/firmware-version`（限流 30/60s）；
- **读取**：工单详情与 `GET /api/public/test/{test_code}`、`POST /api/public/test/{test_code}/task` 返回 `fw_version` + `fw_version_updated_at`；
- 幂等覆盖 + 审计（旧值→新值），不落附件、不复用旧字段 `firmware_ver`。

### 9.5 数据来源铁律（防「自证」）

上传到工单的 `fw_version` **必须来自板端实际版本**（产测盒在刷机完成并启动后，从板子读取的 `fw_version.json` / `bm_version` 等信息），**禁止上传「将要烧录的池版本 manifest」**。否则平台拿自己写的值跟自己比，校验恒真、失去意义。

平台侧比对链路固定为：

```
工单 fw_version（来源=板端实测）  ⟷  本次将烧录的池版本 manifest
```

测试完成后，平台再把「板端实测 fw_version」回传工单（`source=device`），供下一轮/下游使用。

## 10. UI 设计

**入口**：配置管理 → 左列表选中型号 → 右侧新增 tab「固件版本管理」。

1. **状态卡**：是否烧录 / 当前配置版本 / TFTP 目录状态（干净·已就绪·应用中·异常）/ 占用（文件数、字节）/ 最近操作 / `立即清理`
2. **开关**「接口测试是否烧录固件」
   - 打开 → 弹出**产品池压缩包列表**（列：文件名、大小、导入时间、`fw_version` 摘要、可用性；不可用置灰给原因）
   - 选中 → 确认 → 二次红色警告（重写 7 分区、`/data` 清空）→ 保存配置 + 触发 apply（显示 解压→校验→切换 三段进度）
   - 关闭 → 保存即触发一次 clean，并提示「创建任务时也会再次自动清理」
3. **导入入库**（池管理）
   - 按钮组：`远程拷贝`（填 URL/路径）、`从 U 盘/SD 导入`（选设备 → 浏览文件 → 勾选 → 导入）
   - 导入进度（文件名、已传/总量、速度）；完成后自动刷新池列表与 meta
4. **池列表**：文件名、大小、导入时间、来源、`fw_version` 摘要、状态（当前应用 / 可用 / 不可用）、操作（应用 / 查看 meta / **删除**）
   - 删除（Q8）：只允许删「非当前应用」的版本，二次确认后移入 `pool/.trash-<ts>/`（保留 7 天），审计留痕。
5. **任务创建结果**：任务详情里展示「固件比对：一致 / 不一致（差异字段）」与「本次是否烧录」

## 11. 与现有模块耦合

| 模块 | 影响 |
|---|---|
| `firmware_version.py` | 继续读 root 的 `fw_version.json`；apply 覆盖、clean 保留 |
| `flow_manager._tftp_selftest` / `tftp_expected` | 应用后重算包文件数 |
| `interface_loop._ensure_tftp` / `_write_oem_item` | root 路径不变 |
| `eth_check` | 依赖 root 的 `config.txt` 模板，clean 必须保留 |
| IDH 工单 | 新增 `fw_version` 字段/上传接口（代码开发） |
| 任务创建 API（三处） | 统一走 `firmware_layout.ensure(line)` + `verify_work_order_fw()` |

## 12. 安全与审计

- 导入：只读挂载、`noexec`、白名单后缀、realpath 校验、禁系统盘、限速/限大小；
- 应用/清理：二次确认 + `firmware_apply_log` 全量审计；
- 删除：只删白名单外文件，绝不删 `oem_*.bin`；
- `.trash` 7 天保留，支持回滚。

## 13. 测试计划

单测：状态机（clean→apply→ready→clean、失败回滚）、解压 strip、md5 失败、keep-list 保护、路径穿越、系统盘拒绝、并发 409、磁盘不足。

集成：远程导入（http 本地服务）、U 盘/SD 导入（模拟挂载点）、SE13 关→建任务自动清理、SM13 开→应用→刷机→`firmware_version_check` 通过、工单 fw_version 一致/不一致/缺失三态。

真板：SM13 刷指定版本；SE13 不刷机跑完整流程（含 eth_check）。

## 14. 迁移与发布

1. SE13：`flash_enabled=false`；SM13：`true` + 绑定现有包（Q5）。
2. 现有 `Firmware/SM13/` 打包为 `firmware_pool/SM13/sm13_20261221.tgz` 并登记 meta（硬链接/直接 tar 避免再占一份）。
3. 池中 SE13 已解压的 89 个文件在功能上线后删除，只留 `se13_20261221.tgz`（需先重命名为带版本名）。
4. 特性开关 `firmware.version_management.enabled`，异常一键回到手工放包。

## 15. 已确认结论（Q1–Q9）

| 问题 | 结论 |
|---|---|
| Q1 | 池内存**压缩包**，文件名即版本名，按产品分池；解压到 TFTP 目录后做 MD5 校验，压缩包保留 |
| Q2 | 支持远程拷贝（**FTP + DFS/SMB 共享**）与 U 盘/SD 导入 |
| Q3 | 工单携带 `fw_version.json`，建任务时与将烧录固件逐字段比对，不一致拒绝 |
| Q4 | 关闭时：建任务清理 + 保存配置清理，两处都做 |
| Q5 | SM13 首版一并迁移（默认开，绑定现有包） |
| Q6 | clean 保留 `fw_version.json` |
| Q7 | 远程拷贝支持 **FTP 与 dfss**（`open@sophgo.com:/...`）；凭据不落库 |
| Q8 | 允许删除非当前应用版本，二次确认 + `.trash` 保留 7 天 |
| Q9 | 单文件上限 8GB、池剩余 <10GB 告警 |
| Q10 | IDH 侧**同时保留**登录态上传与公有上传（产测盒无 JWT），公有口限流 |
| Q11 | 允许**重复上传覆盖**（幂等）+ 审计旧值→新值；上传值必须来自板端实测（§9.5） |
| Q12 | IDH 工单详情做**只读展示**（4 个键），可选工日，不阻塞 |

**唯一待补充**：DFS 共享请给一个现场实际路径样例（如 `//10.80.40.x/fw` 或 `smb://...`）与是否需要域账号，我按样例写进联调用例。
