# hf6 部署 runbook（2026-12-28，待窗口）

> 状态：**仅构建，未部署**。本文件是部署窗口的执行清单，窗口前不得改现网配置。

## 1. 产物

目录：`/media/cvitek2/martin.xuan/edge_sdk/product_test/artifacts/hf6-20261228-0340/`

| 产物 | 文件 | sha256 | md5 |
|---|---|---|---|
| 后端覆盖包 | `product_test_backend_2.2.27-hf6_652f47d.tar.gz` | `b948aa0ccdaad2db25f06a599aa76d37d1e765873ff98753942aa60c2911ae67` | `4a7aca6345df67cc11b9ac40a4c9a3f9` |
| Qt 控制台（aarch64） | `product-test-console_2.2.27-hf6_aarch64` | `e79ac4eb6f395b4a5971a2322aa0f710d93c5d8d89a139fed818828ffefdf4ca` | `21c44f3677cb446a94ffada1487d328e` |
| 全量镜像（审计/兜底） | `product_test_image_2.2.27-hf6_652f47d.tar.gz` | `caa1dce7f130bead66ac7684789e7917d178d629fd080646552aeeed23b25889` | `5869075dfb92e530bab65aab6bb4b5fe` |

- 源码：分支 `hf6-20261228-0340`，commit `652f47d`，VERSION `2.2.27-hf6`。
- 基树：`9c6bb0d`（hf5-sim + 返工 UI），不是 clean-HEAD；返工四 commit 为
  `e1a39f7` / `2efd994` / `cb0b3d2` / `9c6bb0d`。
- hf6 增量：`59d623f`（job UI）+ `c99431f`（旧流程显式提示）+ `09c36d2`（测试）。
- Untracked：构建时 **0 个**；返工 UI 文件已全部提交，无工作区依赖。

## 2. 部署前备份（现网 hf5）

```bash
TS=$(date +%Y%m%d-%H%M)
sudo cp -a /data/product_test/backend            /data/product_test/backend.bak-hf5-$TS
sudo cp -a /data/product_test/frontend/dist      /data/product_test/frontend/dist.bak-hf5-$TS
sudo cp -a /data/product_test/VERSION            /data/product_test/VERSION.bak-hf5-$TS
sudo cp -a /data/product_test/qt_console/build/product-test-console \
            /data/product_test/qt_console/build/product-test-console.bak-hf5-$TS
echo "$TS" | sudo tee /data/product_test/.last-hf5-backup-ts
```

**不要**整包覆盖 `cfg/`、`data/`：现网 `firmware_config.json`、`idh_config.json`、
`ptm_config.json`、`production_config.json` 等是运行时配置，覆盖会丢配置。

## 3. 部署

```bash
cd /media/cvitek2/martin.xuan/edge_sdk/product_test/artifacts/hf6-20261228-0340
sha256sum -c SHA256SUMS

sudo tar -xzf product_test_backend_2.2.27-hf6_652f47d.tar.gz \
     -C /data/product_test --strip-components=1
sudo install -m 0755 product-test-console_2.2.27-hf6_aarch64 \
     /data/product_test/qt_console/build/product-test-console

sudo systemctl restart product-test.service
sudo systemctl restart product-test-console.service
```

## 4. 校验

```bash
curl -s http://127.0.0.1:8099/api/health
curl -s http://127.0.0.1:8099/api/v1/system/version   # 期望 2.2.27-hf6
systemctl is-active product-test.service product-test-console.service
```

hf6 新增路由自检（flag 未开时应 409，而不是 404）：

```bash
curl -s -o /dev/null -w '%{http_code}\n' -X POST \
  http://127.0.0.1:8099/api/v1/firmware/jobs \
  -H 'Content-Type: application/json' -d '{"test_code":"X"}'
# hf6 + flag off => 409 fw_auto_provision_disabled
# hf5          => 404
```

## 5. 打开自动准备（仅本窗口，E2E 必需）

> 默认 `auto_provision.enabled=false`；开启后未配 `lines` 只放 SE13。
> **白名单先只放 SE13，不要 `["SE13", "SM13"]`。**

编辑 `/data/product_test/cfg/firmware_config.json`，保留现有字段，新增：

```json
"auto_provision": { "enabled": true, "lines": ["SE13"] }
```

然后 `sudo systemctl restart product-test.service`。

### 5.1 为什么先只放 SE13（2026-12-28 11:2x VO_product2 裁定）

- `.34` 上 `cfg/firmware_config.json` 实测（root 直读）：
  - `SE13`: `flash_enabled = false`，`version = sm13_20261221.tgz`，`verify_work_order_fw = true`
  - `SM13`: `flash_enabled = **true**`，`version = sm13_20261221.tgz`，`verify_work_order_fw = true`
- 按“无 firmware 块走产线默认”的规则，若白名单写 `["SE13", "SM13"]`，任何不带 `firmware` 块的 SM13 拉单都会默认刷 `sm13_20261221.tgz`。另一个群正在这台平台上做返工测试，风险不可接受。
- **SM13 待 SE13 全链路跑通、且现场确认无其他测试后方可加入**；加入前必须先确认 SM13 `flash_enabled` 的取值是否仍是 `true`，以及是否需要改为 `false`。
- **风险说明**：`flash_enabled=true` 的产线在 `auto_provision` 开启后，无 `firmware` 块的工单会被默认刷机——这是产线默认策略，不是 bug，但开白名单前必须逐条核对每条线的 `flash_enabled` 字段。

本次只写入 runbook；**窗口前不得提前改该文件**。

## 6. E2E 前置

- **SE13 的 `flash_enabled=false`**，因此 E2E 工单必须**显式带 `firmware.mode=flash` + `firmware.target.package_sha256`**，否则不会触发准备（不会走产线默认刷机）。
- 工单必须带 `firmware.mode=flash` 且 `firmware.target.package_sha256`
  （`sm13_20261221.tgz` 的 `release_version` 为空，只给版本号无法定位）。
- 该包 `identity=attested`（SE13/SM13 共享），job 会走 attested 背书路径；
  需保证 `meta.identity.attested` 仍在。
- 同线不能有运行中的接口循环/工位任务，否则 job 409。

## 7. 回滚

```bash
TS=$(sudo cat /data/product_test/.last-hf5-backup-ts)
sudo systemctl stop product-test-console.service product-test.service
sudo rm -rf /data/product_test/backend /data/product_test/frontend/dist
sudo mv /data/product_test/backend.bak-hf5-$TS       /data/product_test/backend
sudo mv /data/product_test/frontend/dist.bak-hf5-$TS /data/product_test/frontend/dist
sudo cp /data/product_test/VERSION.bak-hf5-$TS       /data/product_test/VERSION
sudo cp /data/product_test/qt_console/build/product-test-console.bak-hf5-$TS \
        /data/product_test/qt_console/build/product-test-console
sudo systemctl start product-test.service product-test-console.service
```

- DB：hf6 只新增 `firmware_prepare_jobs` / `firmware_policy_leases` / 索引，
  旧代码不读即忽略，回滚不需要删表。
- 若只回滚 Qt：还原 `product-test-console.bak-hf5-$TS` 并重启 console 服务。
- 若只回滚配置：删掉 `auto_provision` 块并重启 product-test。
