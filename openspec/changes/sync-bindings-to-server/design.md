# 设计：绑定关系入后台数据库（局域网同步服务）

## 总体架构

```
渲染进程（Vue）                       主进程（Electron）              公司服务器
┌─────────────────┐    IPC     ┌──────────────────┐   HTTP    ┌──────────────┐
│ 业务页（PairBind/ │ ────────→ │ sync:post/post    │ ────────→ │ server.js    │
│ CodeBind/QrLookup│           │ sync:query/status │           │ Node 内置 http│
│ sync-queue.js    │           │ （内置 http 模块）  │           │ better-sqlite3│
│ 队列+localStorage │           └──────────────────┘           │ SQLite 文件   │
└─────────────────┘                                          └──────────────┘
```

- 渲染进程**不直接发 HTTP**（Electron 渲染层 CORS/file:// 限制 + 统一降级控制），统一经主进程 IPC 转发；浏览器 dev 模式判空降级为纯本机模式
- 本机 IndexedDB 仍是**第一写入目标**（产线数据安全边界不变）；同步队列只是叠加在上面的旁路
- 服务器为**单文件服务**：`server/server.js`（内置 `http` 模块手写路由，约 200 行）+ `better-sqlite3`（同步 API、零配置、文件库）

## 数据流

### 写路径（异步队列上传）

1. 业务页既有落库调用成功后，追加一行 `queueBinding(op, payload)` 投递（不 await、不阻塞）
2. `sync-queue.js`：队列存 localStorage（`qc-sync-queue`，上限 5000 条防爆内存），`flush()` 尽快上传
   - 触发时机：入队时 + 定时器（30s）+ 页面加载时
   - 批量上报（一次 ≤ 200 条），成功按 `uuid` 出队；失败保留，重试间隔指数退避（30s → 1m → 5m → 15m 封顶），页面卸载前 `beforeunload` 再 flush 一次
3. 每条记录结构：`{ uuid, op, kind, data, clientId, clientAt }`
   - `uuid`：`clientId + '-' + 时间戳 + '-' + 随机`，幂等键
   - `kind`：`doc-create` / `doc-update` / `doc-delete` / `pair-save` / `pair-delete` / `ship-save` / `ship-delete` / `binding-save` / `binding-delete`（事件语义，非全量镜像）
   - `clientId`：授权机器码（`license-core.getMachineCode`，已有稳定标识，复用）
4. 服务器 `POST /api/sync`：批量幂等写 SQLite（`INSERT OR REPLACE`，主键 `uuid`）；删除事件按业务键删除对应行
5. 删除事件语义：IndexedDB 里码对/直绑都是「先清后写」重绑覆盖，因此 `pair-save`/`ship-save` 上报全量记录即可自然覆盖后台旧行（与本地一致）；显式删除（deletePairBinding 等）单独上报删除事件

### 读路径（溯源补查）

1. QrLookup `doQuery` 既有链路**全部未命中**后、回退明文/规则码解析**之前**，插入后台补查：
   - `GET /api/pair?code=xxx`（码对双向：digitCode/labelCode 任一命中）
   - `GET /api/ship?code=xxx`（单 PVD 所在箱）
   - `GET /api/ship-expand?code=xxx`（出货码 → 箱内全部 PVD + 各自码对）
2. 主进程 `sync:query` IPC 内部 http.get 超时 3s；失败返回 `{ ok: false, error }`，渲染层 catch 后静默忽略（表现与现状一致）
3. 命中结果 `result.data.fromServer = true`，结果卡片显示「后台」徽标；后台数据**只读展示，不写回本机 IndexedDB**（避免反向污染与合并冲突）

## 服务器数据表（SQLite）

```sql
CREATE TABLE IF NOT EXISTS bind_docs (
  uuid TEXT PRIMARY KEY, docId INTEGER, name TEXT, note TEXT,
  deleted INTEGER DEFAULT 0, clientId TEXT, clientAt TEXT
);
CREATE TABLE IF NOT EXISTS pair_bindings (
  uuid TEXT PRIMARY KEY, digitCode TEXT, labelCode TEXT, docId INTEGER, docName TEXT,
  deleted INTEGER DEFAULT 0, clientId TEXT, clientAt TEXT
);
CREATE INDEX IF NOT EXISTS idx_pair_digit ON pair_bindings(digitCode);
CREATE INDEX IF NOT EXISTS idx_pair_label ON pair_bindings(labelCode);
CREATE TABLE IF NOT EXISTS ship_pairs (
  uuid TEXT PRIMARY KEY, digitCode TEXT, shipmentCode TEXT, docId INTEGER, docName TEXT,
  deleted INTEGER DEFAULT 0, clientId TEXT, clientAt TEXT
);
CREATE INDEX IF NOT EXISTS idx_ship_digit ON ship_pairs(digitCode);
CREATE INDEX IF NOT EXISTS idx_ship_shipment ON ship_pairs(shipmentCode);
CREATE TABLE IF NOT EXISTS code_bindings (
  uuid TEXT PRIMARY KEY, code TEXT, batchId INTEGER, recordJson TEXT,
  deleted INTEGER DEFAULT 0, clientId TEXT, clientAt TEXT
);
CREATE INDEX IF NOT EXISTS idx_cb_code ON code_bindings(code);
```

- 查询接口过滤 `deleted = 0`
- 「一个 PVD 只在一个箱」等业务约束不靠服务器强制（本地已保证，服务器存的是事件流投影）；按 `digitCode` 查 ship 时取 `clientAt` 最新一条非删除记录

## 接口约定（`域:动作` IPC + HTTP）

| IPC 通道 | HTTP | 说明 |
|---|---|---|
| `sync:post` | `POST /api/sync` | 批量上报（≤200 条/批），返回 `{ ok, accepted }` |
| `sync:query` | `GET /api/pair?code=...` 等 | 补查三接口，主进程按需调用，超时 3s |
| `sync:status` | `GET /api/ping` | 连通探测，返回服务端时间 |

统一返回 `{ ok: boolean, error?: string }`，主进程不向渲染层抛异常；服务器配置（`{userData}/sync-server.json`：`{ baseUrl }`）主进程读写，渲染层经 `sync:get-config` / `sync:set-config` 查看/修改。

## 关键取舍

- **不引 npm HTTP 库**：主进程用内置 `http`/`https`，客户端零新增依赖（符合 webpack3/babel6 项目约束，主进程 CommonJS 无编译链）
- **事件流而非全量同步**：绑定关系数据量小（每条 < 200B），事件流实现简单且天然支持删除语义；不做双向合并（本机是唯一写入源，后台只投影）
- **补查只读不回写**：后台命中不落本机 IndexedDB——跨机数据是别人的绑定现场，回写会破坏「本机现场」语义且引入同步环
- **队列上限 5000**：超限时丢弃最旧并保留计数（极端断网数月场景），状态条显示丢弃数提示人工处理
- **复用机器码作 clientId**：授权系统已有稳定机器标识，不再造第二套设备 ID

## 风险与缓解

| 风险 | 缓解 |
|---|---|
| 服务器单点（断网/宕机） | 本机优先架构天然降级；队列续传保证最终一致 |
| 机器码变化（重装系统） | clientId 仅作来源标注，不参与业务键；查询按码不按机器 |
| SQLite 文件损坏 | 单文件易备份；README 建议定时复制备份 |
| 多机同时绑定同码 | 事件流按 clientAt 排序展示；查询取最新（与本地「重绑覆盖」语义一致） |
