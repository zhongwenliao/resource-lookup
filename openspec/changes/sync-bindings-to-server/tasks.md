# 任务：绑定关系入后台数据库（局域网同步服务）

## 1. 服务器端（server/，部署在公司服务器）

- [x] 1.1 `server/package.json`：仅 `better-sqlite3` 依赖 + `start` 脚本；`server/README.md`：部署/备份/端口说明
- [x] 1.2 `server/server.js`：建表（bind_docs / pair_bindings / ship_pairs / code_bindings，uuid 主键 + deleted 软删 + 业务索引）
- [x] 1.3 路由：`GET /api/ping`、`POST /api/sync`（批量幂等写 + 删除事件）、`GET /api/pair?code=`（双向）、`GET /api/ship?code=`、`GET /api/ship-expand?code=`（箱展开 + 各 PVD 码对）；统一 JSON `{ ok, ... }`，异常 500 不崩进程
- [x] 1.4 本机验证：node 启动 → curl ping/批量上报/查询/删除事件 → 重启数据仍在

## 2. 客户端主进程通道（electron/）

- [x] 2.1 `sync-server.json` 配置读写（`{ baseUrl }`，默认值、判空容错）
- [x] 2.2 IPC：`sync:post`（http POST，超时 5s）、`sync:query`（http GET，超时 3s）、`sync:status`（ping 探测）、`sync:get-config` / `sync:set-config`；统一 `{ ok, error }`，不抛异常
- [x] 2.3 `preload.js` 暴露 `postSync / querySync / getSyncStatus / getSyncConfig / setSyncConfig`

## 3. 渲染进程同步层（src/common/sync-queue.js）

- [x] 3.1 队列实现：localStorage 持久化（`qc-sync-queue`）、入队/出队/上限 5000 丢弃最旧、uuid 生成（机器码前缀）
- [x] 3.2 flush 调度：入队触发 + 30s 定时 + beforeunload；批量 200 条/次、指数退避重试（30s→1m→5m→15m 封顶）；electronAPI 判空降级（浏览器模式空转）
- [x] 3.3 状态查询接口 `getQueueState()`（待传数/丢弃数/最近结果），供页面展示

## 4. 业务页接入（写入点投递）

- [x] 4.1 PairBind：savePair / saveDirect / deletePairBinding / deleteShipPairBinding / 文档新建改名删除 五处落库成功后 `queueBinding` 投递
- [x] 4.2 CodeBind：绑定保存/删除处投递
- [x] 4.3 PairBind 顶部同步状态条：服务器地址、连通状态、待上传数（积压醒目提示）

## 5. 溯源补查（QrLookup.vue）

- [x] 5.1 `doQuery` 末段（明文/规则码回退前）插入后台补查：pair 双向 → ship → ship-expand；3s 超时静默降级
- [x] 5.2 命中结果 `fromServer` 标记 +「后台」徽标展示；历史记录正常写入（标后台来源）

## 6. 收尾

- [x] 6.1 `CLAUDE.md`：§4.1 IPC 通道清单、§4.4 本机持久化键（`qc-sync-queue` / sync-server.json）、目录结构补 `server/`
- [x] 6.2 `package.json` files 排除确认（`server/` 不进安装包）；ESLint 全量通过；浏览器 dev 模式回归（无 electronAPI 时不报错、纯本机功能不变）
- [x] 6.3 双机联调：A 机绑定 → 服务器库可见 → B 机溯源查到（标「后台」）；断网绑定 → 恢复后补传 → 无重复
