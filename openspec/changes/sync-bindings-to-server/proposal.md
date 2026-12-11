# 提案：绑定关系入后台数据库（局域网同步服务）

## Why

当前全部绑定关系（码对 1↔2、出货直绑 1↔4、扫码绑定、绑定文档）只存在**每台电脑各自的 IndexedDB** 里，跨机器不可见：

- A 机绑定的码，B 机溯源查询查不到——产线多台电脑各自绑定、查询互盲；
- 电脑故障/重装即丢失全部绑定历史，无集中备份；
- 管理方无法在一处看到全部产线的绑定流水。

用户已确认方案：公司服务器部署 **Node + SQLite** 小型后台服务；仅同步**绑定关系**（不含质检批次大表）；溯源查询**本机优先、后台补查**；写入口走**异步队列上传**，后台断网不阻断产线。

## What Changes

- 新增 `server/` 目录（独立于 Electron 应用，部署在公司服务器）：
  - `server/server.js`：零依赖 Node HTTP 服务（纯 `http` 模块，无 npm 安装）+ SQLite 文件库（`better-sqlite3` 单依赖），监听如 `0.0.0.0:8899`
  - 数据表：`bind_docs` / `pair_bindings` / `ship_pairs` / `code_bindings`（与 IndexedDB 仓一一对应，含来源机器标识 `clientId` 与上传时间）
  - 幂等写入：同一 `uuid` 重复上传不产生重复行（INSERT OR REPLACE）
- 渲染进程新增共享同步层 `src/common/sync-queue.js`：
  - localStorage 持久化待上传队列（`qc-sync-queue`），绑定/删除操作成功落 IndexedDB 后投递
  - 定时/写时触发上传，成功即出队；失败保留并指数退避重试，断网不阻断产线
- 主进程新增 HTTP 通道（渲染进程禁跨域直连，统一走 IPC）：
  - `sync:post`（批量上报绑定记录）、`sync:status`（服务连通性/最近同步时间）
  - 服务器地址配置持久化（`{userData}/sync-server.json`），默认 `http://<服务器IP>:8899`
- 码对绑定页 / 绑定文档增删改、出货直绑保存、扫码绑定保存四处写入点接入同步队列（写入成功后异步投递，不等待后台确认）
- 溯源查询页（QrLookup）补查：本机 IndexedDB 未命中时经 IPC 查后台库（码对双向 / 出货直绑 / 出货码展开），命中结果标记「来自后台」；后台不可达静默降级（与现状一致，仅查本机）
- 码对绑定页新增同步状态指示（待上传条数 / 服务器连通状态），删除操作同步投递删除事件（后台软删或硬删）

## Capabilities

### New Capabilities

- `server-binding-sync`: 绑定关系局域网后台同步——客户端异步队列上传（断网续传、幂等去重），服务器 SQLite 集中存储，溯源查询后台补查，服务状态可视

## Impact

- 新增 `server/server.js`（约 200 行，服务器部署）、`server/package.json`（仅 better-sqlite3 依赖）、`server/README.md`（部署说明）
- 新增 `src/common/sync-queue.js`（共享同步队列，渲染进程）
- `electron/main.js` / `preload.js`：新增 `sync:post` / `sync:query` / `sync:status` 三个 IPC 通道（`域:动作` 命名，统一 `{ ok, error }` 返回）
- `src/views/PairBind.vue` / `QrLookup.vue` / `CodeBind.vue`：写入点投递 + 查询补查 + 状态展示（改动集中在既有调用点后追加一行投递，不重构数据层）
- `src/common/qc-db.js`：**不改**（IndexedDB 结构与 DB_VERSION 均不动，同步层在调用方之上叠加）
- `CLAUDE.md` §4.4 本机持久化键新增 `qc-sync-queue` / 服务器配置说明
- 打包排除 `server/`（electron-builder files 不含该目录，服务器侧独立部署）
- 客户端零新增 npm 依赖（主进程用内置 `http` 模块）；服务器仅 `better-sqlite3` 一个依赖
