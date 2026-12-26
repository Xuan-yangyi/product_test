# 产测工具管理平台（PTM）

管理产测工具盒子：在线状态、工具身份（SN/DEVICE_SN/MAC/产品字段）、
管理员审批后开通 SSH 隧道远程登录设备。不额外部署 Agent，客户端内置于
`product-test` 服务。

## 服务器（123.56.73.173）

```text
Web 管理页: http://123.56.73.173/ptm/
后端服务:   ptm-manager.service (127.0.0.1:18080, nginx /ptm/ 反代)
数据目录:   /data/product_test_manager/
  manager.db            SQLite（agents/bindings/commands/tunnels）
  config.json           管理员密码 hash、会话 secret、enroll_key、frp 配置
  ADMIN.txt             管理员密码 / enroll_key（仅本机可读）
  app/                  main.py + index.html
  frp/frps.toml         专用 frps 配置（监听 443，独立于现有 :7000 的 frps）
  frp/frpc              服务器侧 visitor 客户端
  frp/visitors/         每设备 visitor 配置与日志
专用 frps:  ptm-frps.service (0.0.0.0:443，dashboard 127.0.0.1:17500)
```

**不会修改也不使用原有 `frps.service`（`:7000`）**；原有 7000 实例保持不动，
新隧道走独立 `ptm-frps.service`（`:443`）。

## 产测工具侧（内置客户端）

不新增常驻进程，模块 `backend/services/ptm_client.py` 随 `product-test.service`
启动一个后台线程：

- 读取 `cfg/ptm_config.json`：
  ```json
  {
    "enabled": true,
    "server_url": "http://123.56.73.173/ptm",
    "enroll_key": "<见服务器 ADMIN.txt>",
    "agent_id": "HQDZW55BFJAAG0178",
    "frpc_bin": "/data/product_test/data/ptm/frpc",
    "frpc_config": "/data/product_test/data/ptm/frpc.toml",
    "allow_commands": false,
    "interval_seconds": 20
  }
  ```
- 首次自动注册拿 agent token（存 `data/ptm_state.json`），随后每 20s 心跳上报：
  身份、版本、工位、挂载 DUT、资源指标；
- 仅当管理员在平台点击「允许 SSH」后，心跳响应才返回 STCP 隧道配置，客户端
  启动 `frpc`（`127.0.0.1:22`）；审批撤销/过期后自动停止 frpc；
- 只支持 SSH，不做 Web 8099 转发。

部署文件：
```text
/data/product_test/backend/main.py            （增加 ptm_client.start/stop）
/data/product_test/backend/services/ptm_client.py
/data/product_test/data/ptm/frpc              （arm64 frpc 0.61.0）
/data/product_test/cfg/ptm_config.json
```

## 审批与 SSH

1. 打开 `http://123.56.73.173/ptm/`，用 `/data/product_test_manager/ADMIN.txt`
   中的 `ADMIN_PASSWORD` 登录；
2. 设备列表选中产测工具 → 详情 → 「远程 SSH」；
3. 设置有效期（默认 30 分钟），点击「允许 SSH」；
4. 每次批准会为该设备生成独立 SSH 密钥（ed25519）：
   - 私钥只保存在服务器 `/data/product_test_manager/ssh_keys/<agent_id>.key`；
   - 设备端自动创建受限用户 `ptm`（无密码登录），并写入该设备专属公钥
     `/home/ptm/.ssh/authorized_keys`（带 `# ptm:<agent_id>` 标记）；
5. 网页直接操作：点击「打开网页终端」，使用 xterm.js 通过 WebSocket 进入
   设备 shell（经 STCP 隧道），支持窗口大小自适应；
6. 也可在服务器本机执行
   `ssh -i /data/product_test_manager/ssh_keys/<agent_id>.key -p <port> ptm@127.0.0.1`；
7. 点击「关闭 SSH」或到期后：visitor 停止、设备停止 frpc 并移除该设备公钥；
   再次批准会轮换新密钥。

API（需登录 Cookie）：
```text
GET  /ptm/api/agents
GET  /ptm/api/agents/{agent_id}
POST /ptm/api/agents/{agent_id}/tunnel/approve   {"ttl_minutes": 30}
POST /ptm/api/agents/{agent_id}/tunnel/revoke
GET  /ptm/api/agents/{agent_id}/tunnel
GET  /ptm/api/search?sn=xxx
```

Agent 侧：
```text
POST /ptm/api/agent/register        (X-Enroll-Key)
POST /ptm/api/agent/heartbeat       (X-Agent-Token) -> {tunnel: ...}
```

## 安全

- 隧道使用 STCP + 每设备独立 secretKey；服务器侧 visitor 只绑定 `127.0.0.1`，
  不暴露设备任何公网端口；
- 审批有有效期并记录 approved_at/expires_at/revoked_at；
- 管理平台登录使用 PBKDF2 哈希 + HMAC 会话 Cookie；
- 如不需要远程命令，`allow_commands` 保持 `false`。


## 设备别名与身份验证

- 管理页面设备列表下方「创建设备别名」：填写别名 + 至少一个身份字段
  （SN / Device SN / MAC0 / MAC1，以及可选 agent_id、备注）。
- 别名创建后**始终保留在设备列表中**：
  - 设备在线且身份匹配：显示该别名，并显示在线；
  - 设备离线：显示为离线；
  - 尚未有设备注册匹配：显示为离线占位（“未匹配设备”），不会消失。
- 匹配规则：
  - 指定了 `agent_id`：只有该 agent 匹配；
  - 未指定 `agent_id` 但填写了身份字段：设备注册/心跳时按**所有非空字段都匹配**
    （SN/Device SN 去分隔符大小写不敏感，MAC 忽略冒号/横线）自动绑定；
  - 一个设备可以有多个别名，详情页可新增/改名/删除。
- 身份验证状态：
  - `ok`：别名声明的身份字段都与当前设备一致；
  - `unverified`：别名部分字段当前设备尚未上报（如 SE13 未回读 SN/MAC）或未声明字段；
  - `mismatch`：别名中的字段与当前设备身份不一致，列表显示红色提示。
- API：
  ```text
  GET    /ptm/api/aliases
  POST   /ptm/api/aliases            {alias, sn?, device_sn?, mac0?, mac1?, agent_id?, note?}
  PUT    /ptm/api/aliases/{id}       同上
  DELETE /ptm/api/aliases/{id}
  GET    /ptm/api/aliases/{id}
  ```
  所有创建/修改/删除均写入审计日志（`alias_create` / `alias_update` / `alias_delete`）。
