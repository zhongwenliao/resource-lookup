# 绑定关系同步服务（部署在公司服务器）

桌面端各机器的绑定关系（码对 1↔2 / 出货直绑 1↔4 / 扫码绑定 / 绑定文档）经本服务集中存储到 SQLite 文件库，实现：

- A 机绑定的码，B 机溯源查询能查到（标「后台」来源）
- 全部产线绑定流水集中留痕（含来源机器标识）

桌面端断网不影响绑定操作——本机 IndexedDB 先落库，后台恢复后自动补传。

## 部署（一次性）

```bash
cd server
npm install        # 仅 better-sqlite3 一个依赖（Windows 服务器直接装即可，自带预编译二进制）
npm start          # 默认监听 0.0.0.0:8899
```

改端口：`set SYNC_PORT=9000 && npm start`（或 Linux `SYNC_PORT=9000 npm start`）。

服务器防火墙需放行该端口（桌面端按 `http://<服务器IP>:8899` 访问）。建议配置为 Windows 计划任务 / NSSM 服务实现开机自启。

## 数据与备份

- 数据库文件：`server/trace-bindings.db`（SQLite 单文件，WAL 模式）
- **备份 = 直接复制该文件**（建议每日计划任务复制到备份目录）
- 删除为软删（`deleted=1` 置位），历史可审计；确认不再需要旧历史时可手工清理

## 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/ping` | 连通探测，返回 `{ ok, serverTime }` |
| POST | `/api/sync` | 批量上报事件 `{ events: [{ uuid, kind, data, clientId, clientAt }] }`，uuid 幂等 |
| GET | `/api/pair?code=X` | 码对双向查（PVD 码 / 油墨码任一命中），返回 `{ ok, pair, role }` |
| GET | `/api/ship?code=X` | PVD 码 → 所在出货箱，返回 `{ ok, shipBox }` |
| GET | `/api/ship-expand?code=X` | 出货码展开箱内全部 PVD 及各自码对，返回 `{ ok, items }` |

事件类型 `kind`：`doc-create` / `doc-update` / `doc-delete` / `pair-save` / `pair-delete` / `ship-save` / `ship-delete` / `binding-save` / `binding-delete`（`*-delete` 按业务键软删）。

## 桌面端配置

桌面应用「码对绑定页 → 同步设置」填服务器地址（如 `http://192.168.1.100:8899`），配置存本机 `{userData}/sync-server.json`。填好即自动开始同步；留空 = 仅本机模式（与旧版行为一致）。
