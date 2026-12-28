# GET /api/v1/firmware/pool 增加 line_default（2026-12-28）

## 契约

`GET /api/v1/firmware/pool?line=<line>` 响应新增与 `items` 并列的字段：

```json
{
  "line": "SM13",
  "items": [ ... ],
  "line_default": { "flash_enabled": true, "version": "sm13_20261221.tgz" }
}
```

- `line_default` 直接来自 `cfg/firmware_config.json` 的 `lines[<line>]`：
  - `flash_enabled`：该行 `flash_enabled`，缺省为 `false`
  - `version`：该行 `version`，缺省为 `""`
  - 不合并 `DEFAULT_LINE_CONFIG`、不落盘、不硬编码 SE13/SM13 值
- **cfg 中没有该 line 的配置时，`line_default` 返回 `null`**（不省略字段）
- 不改变 pool items、resolve、prepare、flash 的任何既有行为

## 未知 line 语义

平台 `/pool` 目前没有 `line_not_allowed`：任何满足 `valid_line` 的 line 都返回
HTTP 200；池里没有该线时 `items=[]`。因此未知 line：

```json
{ "line": "NOPE", "items": [], "line_default": null }
```

`line_not_allowed` 是 IDH 侧白名单（SE13/SM13，拒绝 SE9），不属于平台 pool 接口。

## 实现位置

- `backend/services/firmware_manager.py:1082` `line_default()`
- `backend/api/firmware_api.py:80` `get_pool()` 增加字段
- `backend/tests/test_firmware_manager_m1.py` `test_api_pool_line_default`

## 实测响应（本地临时代码路径，items 为空因临时 root 无包）

SE13：

```json
{
  "line": "SE13",
  "items": [],
  "line_default": { "flash_enabled": false, "version": "sm13_20261221.tgz" }
}
```

SM13：

```json
{
  "line": "SM13",
  "items": [],
  "line_default": { "flash_enabled": true, "version": "sm13_20261221.tgz" }
}
```

未知 line：

```json
{ "line": "NOPE", "items": [], "line_default": null }
```

测试：`backend/tests/test_firmware_manager_m1.py` 33 passed。
