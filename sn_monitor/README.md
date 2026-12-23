# SN 识别监控（已并入 product_test）

> 原仓库 `sn_monitor_bm1688` 已合并到这里，后续只维护 product_test。

## 目录

| 路径 | 说明 |
|---|---|
| `sn_monitor.py` | 主程序（SN 识别 + 调机预览内嵌） |
| `sncore/` | SN 提取、格式校验、多帧投票、结果门控 |
| `sn_preview_embed.py` | 与识别同进程的内嵌预览（Flask） |
| `preview_service.py` | 独立预览服务（可选，需 flask） |
| `tools/sn_uploader.py` | 抓拍结果上传到产测（`/api/v1/captures`） |
| `deploy/preview_supervisor.sh` | 双路预览推流监督脚本 |

PP-OCR 运行时随产测仓库提供在 `deploy/ocr_runtime/`（python + int8 模型 + 字典，约 25MB）。

## 路径与环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `PP_OCR_DIR` | `/data/product_test/deploy/ocr_runtime/python` → 回退 `/data/soph_SN/sophon-demo/sample/PP-OCR/python` | OCR demo 与模型目录（模型用相对路径 `../models`） |
| `SN_DATA_ROOT` | 有 `/data/soph_SN` 则沿用，否则 `/data/product_test/sn_monitor/data` | 结果根目录 |
| `SN_RESULTS_DIR` | `$SN_DATA_ROOT/sn_results` | 抓拍结果 |
| `SN_DEBUG_DIR` | `$SN_DATA_ROOT/debug` | 漏检/待确认留证 |
| `SN_UPLOAD_URL` | `http://127.0.0.1:8099/api/v1/captures` | 上传目标 |
| `FRONT_RTSP` / `BACK_RTSP` | 现场相机 | 预览推流地址 |

## 安装（新设备）

```bash
sudo /data/product_test/deploy/install_sn_monitor.sh
```

脚本会：装 `opencv-python-headless`/`flask` → 建结果目录 → 禁用旧的 `sn-*` 单元 →
安装 `product-test-sn-{monitor,uploader,preview}.service` → 启动。

## 与旧仓库的差异

- 代码路径 `/data/soph_SN` → `/data/product_test/sn_monitor`；
- PP-OCR 运行时优先用随产测部署的 `deploy/ocr_runtime`；
- 升级上来的设备仍沿用 `/data/soph_SN/sn_results`（不丢历史结果）；
- 服务单元改名为 `product-test-sn-*`，旧的 `sn-*` 单元由安装脚本禁用。
