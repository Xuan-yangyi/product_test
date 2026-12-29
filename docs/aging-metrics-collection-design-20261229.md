# 老化多指标采集与展示设计（Phase 1）

- 日期：2026-12-29
- 状态：设计稿（未实现）
- 适用：SM13（CV84X6 SoC，SDK/驱动 0.4.16）；SE13 后续按同一接口扩展
- 目标：老化页面从「只有温度曲线」扩展为温度、风扇、CPU/TPU 频率电压、CPU/TPU 利用率、VENC/VDEC/JPU 帧率的多指标曲线与表格

---

## 1. 范围

### 采集
| 指标 | 来源 | 单位 | 采样 |
|---|---|---|---|
| 温度 3 路 | `/sys/class/thermal/thermal_zone{0,1,2}/temp` | ℃ | 5s |
| 风扇转速 | `/sys/class/hwmon/hwmon0/fan1_input` | RPM | 5s |
| CPU 频率 | `/sys/devices/platform/cv84x2-dvfs/cpu_freq_mhz` | MHz | 5s |
| TPU 频率 | `/sys/devices/platform/cv84x2-dvfs/tpu_freq_mhz` | MHz | 5s |
| CPU/TPU 电压 | `/sys/devices/platform/cv84x2-dvfs/cpu_volt_mv`（共享轨） | mV | 5s |
| CPU 使用率 | `/proc/stat` 差分 | % | 5s |
| TPU 使用率 | `bm-smi` 的 `Tpu-Util` | % | 10s |
| VENC fps/usage/每帧耗时 | `/proc/soph/vpuinfo` | fps/%/us | 5s |
| VDEC fps/usage/每帧耗时 | `/proc/soph/vpuinfo`（4 核） | fps/%/us | 5s |
| JPU fps/dec_nr/usage/实例数 | `/proc/soph/jpuinfo` | fps/次/%/个 | 5s |

### 不做（本期）
- TPU 推理次数 / 耗时分布（`/proc/bmtpu/bmdi_api_info` 在 0.4.16 不存在）
- TPU 寄存器现场（`/proc/bmtpu/tpu_reg_info` 不存在）
- 独立 TPU 电压（硬件为 CPU/TPU 共享轨，只能给共享值）
- 历史数据长期归档/跨任务对比（Phase 2）

---

## 2. 实测依据（SM13 10.80.40.64）

```
cpu_freq_mhz = 2300
tpu_freq_mhz = 1900
cpu_volt_mv  = 930 mV (pmic=JWH63782)
info: tpu: freq=1900 volt=930 mV (single rail, shared)
thermal_zone0/1/2 = 54.2 / 53.1 / 49.8 ℃
fan1_input = 2512 RPM
```

`/proc/soph/vpuinfo` 每行一个 JSON：
```json
{"venc_coreid":0,"usage(instant|long)":"0%|0%","fps":0,"hw_time_per_frame_avg":0,"hw_time_per_frame_cur":0,"status:IDLE","ddr":"r=0.0 w=0.0 MB/s"}
{"vdec_coreid":1,...}
```

`/proc/soph/jpuinfo` 前 3 行为 core 汇总，随后为实例行；实例行才有 fps：
```json
{"jpu_coreid":0,"instance_count":1,"usage(instant|long)":"52%|50%","ddr":"r=176.0 w=1058.7 MB/s"}
{"instance_id":0,"status":"DEC","res":"640x488","dec_nr":1110,"dec_err_nr":0,"fps":559}
```
空闲实例行 `status:IDLE,fps:0`；采集时只统计非 IDLE 实例，fps 按实例求和。

`bm-smi` 路径 `/opt/sophon/libsophon-0.4.16/bin/bm-smi`，需 root；默认 TUI，`--file=/tmp/x --lms=500` 可落盘纯文本，解析 `Tpu-Util` / `Currclk`。

---

## 3. 采集架构

```
monitor_aging 执行线程
  └─ MetricsSampler（daemon thread，随 aging task 启停）
       每 5s：
         一次 SSH 批处理：
           cat thermal_zone*/temp
           cat hwmon0/fan1_input
           cat cv84x2-dvfs/{cpu_freq_mhz,tpu_freq_mhz,cpu_volt_mv}
           cat /proc/stat
           cat /proc/soph/vpuinfo
           cat /proc/soph/jpuinfo
         解析为一条 sample
       每 10s 额外：
         sudo bm-smi --file=/tmp/aging_bm_smi --lms=500（timeout 2s）
         解析最后一次快照的 Tpu-Util
       写入 log/aging_metrics_<test_id>.jsonl（flush）
       通过 _on_log_callback 推一条 "metrics" 摘要（可选）
```

- 不新增常驻进程；sampler 只活在 aging task 生命周期内；
- 每一轮一条 SSH 命令，避免 8 次独立连接；
- SSH 失败/超时：记 `null` 并跳过该轮，**不得导致 aging FAIL**；
- 设备重启/SSH 重连由 monitor_aging 现有逻辑恢复，sampler 跟随重连后的 ssh 对象；
- 任务停止时置 stop 事件，join 2s，flush 文件。

### 采样频率与开销
- sysfs + `/proc`：5s 一轮，CPU/网络开销可忽略；
- `bm-smi`：10s 一次，root，单次 2s 内；只在有 sudo 权限时启用；
- 文件按天/按 test 分文件，单任务 3 天约 5 万行（~20MB），可接受。

---

## 4. 数据格式

`log/aging_metrics_<test_id>.jsonl`，一行一个 sample：

```json
{
  "ts": "2026-12-29T08:00:00+08:00",
  "elapsed_s": 120,
  "thermal_c": [54.2, 53.1, 49.8],
  "fan_rpm": 2512,
  "cpu_mhz": 2300,
  "tpu_mhz": 1900,
  "cpu_mv": 930,
  "tpu_mv": 930,
  "cpu_util": 12.3,
  "tpu_util": 0,
  "venc": {"fps": 0, "usage": 0, "hw_us": 0},
  "vdec": [{"core": 1, "fps": 0, "usage": 0, "hw_us": 0}],
  "jpu": {"fps": 559, "dec_nr": 1110, "usage": 52, "instances": 1},
  "missing": ["tpu_util"]
}
```

- 取不到的指标写 `null`，并在 `missing` 标注；
- 电压是共享轨，`cpu_mv == tpu_mv`，UI 标注“CPU/TPU 共享”；
- `vdec` 为数组，UI 可画 4 核叠加或求和；
- JPU 无活跃实例时 `fps=0, instances=0`。

---

## 5. API

新增：
```
GET /api/v1/tests/{test_id}/metrics?from=&to=&step=
```
返回：
```json
{
  "test_id": "...",
  "data": [
    {"time":"2026-12-29T08:00:00","thermal_c":[54.2,53.1,49.8],"fan_rpm":2512,
     "cpu_mhz":2300,"tpu_mhz":1900,"cpu_mv":930,"cpu_util":12.3,
     "tpu_util":0,"venc_fps":0,"vdec_fps":0,"jpu_fps":559}
  ],
  "summary": {
    "temp": {"min":49.8,"max":54.2,"avg":52.4,"last":54.2},
    "fan": {"min":2500,"max":2520,"avg":2510},
    "cpu_mhz": {"min":2300,"max":2300},
    "tpu_mhz": {"min":1900,"max":1900},
    "cpu_util": {"max":88.0,"avg":12.3},
    "tpu_util": {"max":0,"avg":0},
    "venc_fps": {"max":0}, "vdec_fps": {"max":30}, "jpu_fps": {"max":559}
  },
  "count": 120
}
```
- `step` 用于降采样（默认返回最多 1000 点）；
- 保留现有 `/tests/{id}/temperature` 兼容旧 UI/分析。

---

## 6. Qt 老化页

- 现有 `TemperatureChart` 扩展为 `AgingMetricsChart`：
  - 多选图例：温度 / 风扇 / CPU 频率 / TPU 频率 / CPU 利用率 / TPU 利用率 / VENC fps / VDEC fps / JPU fps；
  - 双 Y 轴：左轴 ℃/MHz/RPM，右轴 %/fps（或按单位分组）；
  - 默认显示温度 + CPU/TPU 利用率；其他可勾选；
  - 悬停 tooltip 显示该时间点全部指标；
  - 保留“最高/平均/最后”摘要条；
- 节点卡片现有“温度”改为“温度 / 风扇 / TPU 利用率”三行摘要；
- 采样失败/字段为空时显示 `-`，不阻塞。

---

## 7. 错误处理与降级

| 场景 | 行为 |
|---|---|
| sysfs 文件不存在 | 该指标 null，`missing` 记录，继续 |
| `bm-smi` 无 sudo/超时 | `tpu_util=null`，降级为只用 sysfs，日志限频 warning |
| `/proc/soph/*` 解析失败 | 该行指标 null，不影响其他 |
| SSH 断线 | 跳过本轮，monitor_aging 重连后继续 |
| 任务停止 | sampler 停止，flush 文件 |
| 日志写失败 | 只 warning，不影响 aging |

---

## 8. 安全与性能

- `bm-smi` 用 `sudo -S`，密码从现有配置读取，**不写入 argv/日志**；
- 不采集任何密钥/环境变量；
- 单轮 SSH 命令超时 5s；bm-smi 超时 3s；
- 采样线程异常不影响 monitor_aging 主循环；
- 目标额外 CPU 开销 < 2%。

---

## 9. 验收标准

1. 启动一个 10 分钟 aging 任务，metrics JSONL 至少每 10s 一条；
2. 页面能同时显示温度、风扇、CPU/TPU 频率、CPU/TPU 利用率；
3. 跑 VDEC/VENC/JPU 负载时，对应 fps 有非零值；空闲时为 0；
4. CPU/TPU 电压显示一致并标注“共享轨”；
5. 拔掉/关闭某指标来源时，该指标为 `-`，aging 不 FAIL；
6. 任务停止/后端重启后，JSONL 不丢已写样本；
7. 对比 sysfs 实测值，曲线数值一致（频率/电压/RPM/温度）。

---

## 10. 排期与分工

| 项 | 负责 | 估时 |
|---|---|---|
| 采集器 + JSONL + 降级 | 后端 | 1.5d |
| API `/tests/{id}/metrics` + 降采样 | 后端 | 0.5d |
| 归档加入 metrics + IDH module_summary | 后端 | 0.5d |
| Qt 多指标图 + 节点摘要 | QT | 1.5d |
| 联调/验收（含 bm-smi sudo、JPU/VDEC 负载、IDH 归档） | 后端+QT+测试 | 0.5d |

合计约 **4.5 人日**。

---

## 11. 上传 IDH 平台

现有老化历史通道已经存在（见 `docs/aging-history-idh-api.md`）：

- 元数据：`POST /public/test/{test_code}/aging/history`
- 归档文件：`POST /public/test/{code}/aging/history/{history_id}/file`，`kind=summary|full`

### 11.1 Phase 1：随老化归档一起上传（不改 IDH 表结构）

1. `aging_archive.archive_test()` 把 `log/aging_metrics_<test_id>.jsonl` 加入归档文件列表；
2. `zip_archive(summary_only=True/False)` 都包含该文件（体积大时可先降采样到 10s）；
3. 元数据增加摘要（写入现有 `module_summary`，不改表）：

```json
"module_summary": {
  "metrics": {
    "samples": 720,
    "temp_max": 61.2,
    "fan_rpm_max": 3200,
    "cpu_mhz_max": 2300,
    "tpu_mhz_max": 1900,
    "cpu_util_max": 88.0,
    "tpu_util_max": 74.0,
    "venc_fps_max": 30,
    "vdec_fps_max": 60,
    "jpu_fps_max": 559
  }
}
```

4. IDH 侧无需改表即可保存 zip；用户在老化历史里下载归档即可查看完整 JSONL。
5. 复用现有 outbox/重试；metrics 文件写入失败时归档继续，只丢 metrics、不影响 aging 结果。

**顺序要求**：任务进入终态时，先停止 sampler 并 flush JSONL，再触发 `aging_archive.zip_archive()` / `upload_aging_history()`；否则会漏最后一段样本。

**体积**：5s 采样、3 天约 5 万行；JSONL 压缩后通常 < 10MB，远低于 IDH 200MB 上限。若 summary zip 仍超限，可对上传版降采样到 30s。

### 11.2 Phase 2：IDH 直接画多指标曲线（需 IDH 改造）

如果要在 IDH 页面直接看曲线，需要：

1. `wo_sn_aging_history` 增加 `metrics_url` / `metrics_size`（或单独 `wo_sn_aging_metrics` 表）；
2. 新增文件类型 `kind=metrics`（JSONL/gzip）或 `GET .../aging/history/{id}/metrics`；
3. IDH 前端老化历史详情页加载 metrics，复用产品测试的曲线配置；
4. 权限/租户校验与现有 aging history 一致。

这部分是 IDH 仓库改动，需要单独排期和部署窗口；Phase 1 不依赖。

## 12. 后续（Phase 2）

- TPU 推理次数/耗时：等 SDK 提供 `/proc/bmtpu/bmdi_api_info` 或 libsophon API；
- 独立 TPU 电压：需 PMIC/硬件支持；
- 跨任务对比、异常自动告警（温度/风扇/降频）；
- SE13 同接口适配（若 sysfs 路径一致可直接复用）。
