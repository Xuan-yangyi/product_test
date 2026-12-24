# 产测平台 OTA 发布服务器

## 服务器

| 项目 | 值 |
|---|---|
| 公网地址 | `123.56.73.173` |
| 系统 | Ubuntu 24.04 |
| 存储盘 | `/dev/vda3`（40G，挂载在 `/`） |
| OTA 根目录 | `/data/product_test_ota` |
| HTTP 入口 | `http://123.56.73.173/product-test-ota/` |
| Nginx | 默认站点，`/var/www/html/product-test-ota -> /data/product_test_ota/www` |

## 目录结构

```text
/data/product_test_ota/
  www/                         # nginx 暴露目录
    product_test_update.json   # 当前版本清单（始终指向最高版本）
    versions.json              # 历史版本索引
    index.html                 # 版本列表页
    product_test_ota_<ver>_arm64v8.tar.gz
  releases/<version>/
    product_test_ota_<ver>_arm64v8.tar.gz
    product_test_update.json   # 该版本自己的清单
  incoming/                    # scp 上传暂存，不对外
  bin/publish_ota_server.sh    # 发布/归档脚本
  logs/
```

## 构建与发布

开发机构建（默认 URL 已指向公网服务器）：

```bash
cd product_test
./scripts/package_ota.sh
# 或覆盖地址：
OTA_BASE_URL=http://123.56.73.173/product-test-ota ./scripts/package_ota.sh
```

上传并发布：

```bash
scp dist_ota/product_test_ota_2.2.2_arm64v8.tar.gz \
  root@123.56.73.173:/data/product_test_ota/incoming/

ssh root@123.56.73.173 \
  /data/product_test_ota/bin/publish_ota_server.sh \
  2.2.2 /data/product_test_ota/incoming/product_test_ota_2.2.2_arm64v8.tar.gz \
  "更新说明" "$(git rev-parse --short HEAD)"
```

脚本会：

1. 计算 sha256/size；
2. 归档到 `releases/<version>/`；
3. 硬链接到 `www/`；
4. 原子更新 `www/product_test_update.json`；
5. 重新生成 `versions.json` 和 `index.html`。

同版本重复发布且 sha 不同会被拒绝；确需覆盖：

```bash
OTA_FORCE=1 /data/product_test_ota/bin/publish_ota_server.sh ...
```

## 平台配置

产测平台只需配置清单地址：

```text
http://123.56.73.173/product-test-ota/product_test_update.json
```

后端默认值已改为该地址；已有部署也可在「配置管理 → 软件升级」里改，或写
`cfg/update_config.json`：

```json
{
  "manifest_url": "http://123.56.73.173/product-test-ota/product_test_update.json",
  "auto_check": true,
  "interval_hours": 6
}
```

平台比较清单 `version` 与本地 `VERSION`，更高才提示升级；包下载后校验 `sha256`。

## 版本管理

- HTTP 列表：`http://123.56.73.173/product-test-ota/`
- 机器可读：`.../versions.json`
- 当前清单：`.../product_test_update.json`
- 历史包保留在 `releases/<version>/`，磁盘 40G，按 41MB/版本可存很多轮。
- 后补发旧版本不会把 `product_test_update.json` 降级，始终取最高版本。
