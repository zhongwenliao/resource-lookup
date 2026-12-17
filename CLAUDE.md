# AI 开发规范 — 华源湘条码追溯系统

> **本文件是本项目唯一的 AI 规范内容源**，随仓库分发。
> `.codebuddy/rules/`、`AGENTS.md` 等入口文件均为指向本文件的薄引用。
> 供 AI 编码助手（Claude Code / CodeBuddy / Codex / Cursor 等）在本仓库工作时遵循。
> 目标：AI 产出必须与现有架构、技术栈约束、代码风格保持一致，减少返工。

---

## 1. 项目概览

华源湘条码追溯系统：条码绑定关系管理 + 溯源查询的 **Windows 桌面工具**（Electron 41 + Vue 2）。

**功能页**（hash 路由，`src/router.js`）：

| 路由 | 页面 | 职责 |
|---|---|---|
| `/` | — | 重定向到 `/pair`（旧路由落空兜底） |
| `/pair` | PairBind | 码对绑定：油墨配对（1↔2）+ 出货直绑（1↔4，第③步油墨码一次保留随直绑自动配对）+ 油墨 4 小时时效管控；绑定/直绑清单均可导出 Excel |
| `/lookup` | QrLookup | 溯源查询：扫码/粘贴关联检索本机库（历史扫码绑定记录 / 出货箱展开 / 码对）+ 明文/规则码解析 |

**已下线模块**（2026-12 移除，勿按旧文档恢复）：标签生成（QcLabel.vue，含 BarTender BTXML 打印链路 `btw:*` IPC、`static/*.btw` 模板、`qrcode` 依赖）与扫码绑定（CodeBind.vue）。`code-bindings`/`batch-*` 等 IndexedDB 存量仓只读保留，供溯源查询回看历史数据。

**核心绑定链路**（v2.0 起，聚合码已移除）：
- 产品PVD码（1码，字母/数字组合）↔ 油墨追溯码（2码）：`pair-bindings` 仓，一个油墨码挂多个 PVD（写入只清同 PVD 旧关系，油墨码保留供连续配对）
- 产品PVD码（1码）→ 出货码（4码）：`ship-pairs` 仓直绑（装箱场景，一个产品同时只在一个箱，一箱可装多件）
- **出货直绑可同时自动配油墨**：直绑模式第③步扫油墨码一次保留（专用入口，不占扫码步骤态），每件直绑落库时同笔写入 `pair-bindings`（重绑覆盖口径与直绑一致，两链路对同一 PVD 始终指向同一箱/同一油墨）；直绑先于油墨码完成时记入会话内待补清单，油墨码录入后自动补配。油墨码与出货码码型不可区分（同为含字母/符号单行码，禁按长度/前缀硬猜），故油墨码只走第③步专用入口（摄像头按目标步骤分发），扫码枪全局扫描保持「非 PVD 码 = 出货码」语义并拦截与已保留油墨码同值的误扫
- **跨机自动补配油墨**（多工位 + 同步服务场景）：油墨配对在 A 机完成（pair-save 已上报），B 机出货直绑第③步未扫油墨时自动补齐三码——本机优先（已有配对绝不覆盖，操作工本机输入是第一事实）→ 服务器 `/api/pair` 按 PVD 反查（须命中 `role:'digit'`，镜像前重读本机防 TOCTOU 覆盖刚扫的③）→ 命中即镜像落库（沿用直绑文档归属，不回投 pair-save）；未命中同时进 `pendingInkDigits`（操作工事后扫③补配）与 `pendingSyncInkDigits`（15s 定时反查收敛「A 机后扫油墨」时序，30 分钟无果放弃防无限重试），两条补配通道共用 `_inkChain` 串行；服务器查询 60s 熔断（网络失败后跳过，`syncOk` 恢复即解除），仅 ship 模式 + 服务器在线时执行；清单不持久化，与「补配不回溯历史」同口径
- 溯源查询扫出货码 → 展开箱内全部产品码；扫产品码 → 码对详情 + 所在出货箱；扫油墨码 → 全部配对产品列表（各带所在出货箱）

**目标环境**：Windows x64、中文环境（用户路径、文件名可能含中文，所有文件读写必须显式指定 `utf8` 编码）。

---

## 2. 技术栈红线（AI 禁止事项）

| 层 | 锁定技术 | 禁止 |
|---|---|---|
| 前端框架 | Vue **2.6**（Options API） | Vue 3、Composition API、`<script setup>` |
| UI 库 | Element UI **2.13** | Element Plus、其他 UI 库 |
| 路由 | vue-router 3，**hash 模式** | history 模式（Electron `file://` 下不可用） |
| 构建 | webpack 3 + babel 6（vue-cli 2 模板） | Vite、webpack 5 配置写法 |
| 样式 | Less | Sass/Stylus |
| 桌面 | Electron 41，NSIS x64 | 改打包目标 |

**语法限制（babel 6 编译，重要）**：

- 禁用可选链 `?.`、空值合并 `??`、`BigInt`、`Array.prototype.flat` 等 ES2019+ 语法/API，编译会直接报错
- 安全写法：`obj && obj.prop`、`(x != null) ? x : y`
- 新增 npm 依赖前必须确认兼容 webpack 3 / babel 6，并说明理由，禁止擅自引入大型依赖

---

## 3. 目录结构与代码归属

```
electron/            主进程（CommonJS require）
  main.js            窗口创建、IPC handler（excel:/license:/sync:）
  preload.js         contextBridge 白名单（window.electronAPI）
  license.js         授权状态机（试用期 3 天 + 激活码，HMAC 防篡改）
  license-core.js    机器码 / 签名核心（SECRET 修改会使已发授权码全部失效）
  sync.js            绑定关系同步通道（sync:* IPC → 局域网 server/ 服务，地址存 sync-server.json）
  keygen.js          注册机（供方使用，不随包分发：files 已排除）
server/              绑定关系同步服务（部署在公司服务器，独立于桌面应用）
  server.js          零路由 Node http + better-sqlite3 单文件库（/api/ping、/api/sync、补查三接口）
src/                 渲染进程（ES Module import）
  views/             页面级组件：PairBind / QrLookup（标签生成 QcLabel、扫码绑定 CodeBind 已下线删除）
  components/        通用组件：DemoPage / DemoBlock / LicenseGate / ScanDialog（摄像头扫码）
  common/            跨页面共享模块（见 §4.3）
build/ config/       webpack 构建配置（vue-cli 2 模板，非必要不动）
build-res/           打包资源：应用图标
openspec/            spec-driven 变更流程（changes/ 进行中，specs/ 归档）
```

**新增代码归属规则**：

1. 仅单个页面使用的逻辑 → 放该 view 内部
2. **多页共用的规则/常量/编解码/解析函数 → 必须放 `src/common/` 对应模块**（单一事实来源，防止两端规则漂移，这是本项目核心设计）
3. 需要系统能力（文件、进程、注册表、临时目录）→ 一律主进程 + IPC，**禁止**在渲染进程开启 nodeIntegration 或直接 require node 模块

**应用身份（与旧版质检二维码生成器隔离，勿改回）**：

- `package.json`：`name: huayuanxiang-trace`、`version: 2.0.0+`、`build.appId: com.huayuanxiang.trace`
- appId 决定 Windows 卸载注册表 GUID，改回旧值（`com.qclabel.generator`）会与「质检二维码标签生成器」互相覆盖安装

---

## 4. 架构与安全约定

### 4.1 Electron 安全模型

- `contextIsolation: true`、`nodeIntegration: false`，渲染进程只能通过 `window.electronAPI.*` 调用主进程
- 新增主进程能力三步走：
  1. `electron/main.js`：`ipcMain.handle('域:动作', handler)`
  2. `electron/preload.js`：`contextBridge.exposeInMainWorld` 暴露方法
  3. 渲染进程调用
- IPC 通道命名：`域:动作`，现有通道：`excel:pick-file`、`excel:stat-file`、`excel:read-file`、`excel:export-file`、`license:get-state`、`license:activate`、`sync:post`、`sync:query`、`sync:status`、`sync:get-config`、`sync:set-config`
- 主进程 handler 统一返回 `{ ok: boolean, error?: string }`，**不向渲染层抛异常**
- 付费/授权相关能力，**主进程侧必须二次校验授权状态**（纵深防御；标签打印通道已随标签生成模块下线移除）

### 4.2 浏览器/Electron 双环境兼容

`npm run dev` 是纯浏览器环境，**`window.electronAPI` 不存在**。渲染进程所有调用必须判空降级：

```js
if (window.electronAPI && window.electronAPI.readExcelFile) {
  // Electron 环境
} else {
  // 浏览器降级提示
}
```

### 4.3 共享模块约定（src/common/）

- `qc-code-rules.js`：编码规则单一事实来源——编码规则码映射表与拼码/拆段（`splitRuleCode`）、数字码判定（`isDigitCode`）；新增颜色/阶段/组件词条只改这一处
- `qc-excel.js`：Excel 解析管线（判定列识别 → 时间/序号/测量/设备列识别 → 行转记录），码对绑定页共用；**无 OK/NG 判定列时降级导入**（`buildRecordsNoJudge`：有内容的行全部视为 OK，`noJudge: true` 标记）
- `sync-queue.js`：绑定关系后台同步队列（PairBind 落库成功后 `queueBinding` 投递）——localStorage 持久化（断电不丢）、批量上报、指数退避重试、断网不阻断产线；浏览器 dev 模式判空降级为空转
- `qc-db.js`：IndexedDB 轻封装（库名 `qc-label-db`，**当前 DB_VERSION 9**），所有接口返回 Promise，失败由调用方降级提示、不阻断主流程。仓库：
  - `batch-meta` / `batch-records` / `rule-codes`（v5 批次拆仓 + 规则码倒排索引；历史批次数据只读保留，写入端标签生成页已下线）
  - `code-bindings`（扫码绑定记录快照，v4 起按 sourceKey 检索；**写入端扫码绑定页已下线，存量数据仅供溯源查询回看**）
  - `bind-docs`（绑定文档分组）/ `pair-bindings`（1↔2 码对；出货直绑双写也落此仓，写入只清同 PVD 旧关系）/ `ship-pairs`（1↔4 出货直绑）
  - `agg-codes` / `shipment-codes`：**已废弃，v9 起不再创建/读写**（存量旧仓保留不删，勿新建依赖）
- `qr-parse.js`：二维码内容解析（text 明文 / rule 规则码两种模式，agg 已移除）
- `scanner-gun.js`：扫码枪（HID 键盘模式）全局输入监听，配对/查询两页共用

### 4.4 本机持久化键

- IndexedDB（`qc-label-db`）：历史批次/扫码绑定（只读存量）、码对、出货直绑（见上）
- localStorage：`qc-lookup-history`（查询历史）、`qc-ink-changed-at`（油墨更换时间戳）、`qc-pair-source-paths`（码对页数据源路径记忆，按绑定模式分键）、`qc-sync-queue`（绑定关系待上传队列，server 同步）；`qc-bind-source-path`/`qc-bind-machine-map` 为已下线扫码绑定页的历史遗留键（无消费方，勿复用）
- 授权状态：主进程 `{userData}/license.json`（productName 命名目录，两软件天然隔离）；同步服务地址：主进程 `{userData}/sync-server.json`（空 = 仅本机模式）

---

## 5. 代码风格（ESLint standard + 项目自定义）

- **无分号**（`semi: 0`）、单引号、2 空格缩进、单行 ≤ 300 字符
- Vue 组件用 Options API（`data` / `methods` / `computed`）
- 模块体系：渲染进程 `import/export`，主进程 `require/module.exports`
- **注释用中文，写"为什么"而非"是什么"**（现有代码风格，如 utf8 显式编码防中文乱码等均有先例）
- 提交信息：中文、简明、说清变更点

---

## 6. 领域知识（改代码前必读）

- **编码规则**：`KBWK@@##*!%YMMDDXXXXX` = 项目+组件+试制阶段+颜色+供方/原材/阳极供方首字母+年月日+五位流水码（自动 +1）
- 码值映射（阶段 V3→3/V4→4/VN1→5/VN2→6/LV→7；颜色 锖色→Q/银色→Y；月份 10/11/12→A/B/C）只在 `qc-code-rules.js` 定义
- **码型约定**：产品PVD码（1码）= 字母/数字组合可含连字符分段、不限位数（`isPvdCode`，如 HN0116B23H / HTM2336C03-0107；兼容早期纯数字码；表格列识别时排除 OK/NG/纯数字序号噪声）；油墨追溯码（2码）/出货码（4码）= 含字母或符号的单行码（规则码走 `splitRuleCode` 拆段）；判定用 `isPvdCode`/`splitRuleCode` 区分，勿用长度/前缀硬猜
- OK/NG 判定：自动识别 OK/NG 占比最高的判定列；**NG 记录不参与绑定**（防错绑，不可破坏）；表格无判定列时降级为「有数据即合格」（UI 须提示 `noJudge`）
- 油墨 4 小时时效：喷码油墨须每 4 小时更换，超时/未确认锁定油墨码录入（pair 锁第 ② 步；ship 锁第 ③ 步自动配对油墨码与含油墨的直绑保存，inkless 装箱不受限）；时间戳存 localStorage（单机计时）
- PairBind 双写与补配契约：`saveDirect` 油墨配对写入失败不回滚直绑（失败项入待补清单兜底）；补配链 `_inkChain`/`_syncInkChain` 串行 + 快照处理（防并发轮次互相抹掉待补项）；ship 模式整表自动连绑要求第 ② 步出货码已保留、已录油墨码且油墨超时则退出
- 授权状态机：首次启动 → trial（3 天）→ expired（需激活码）→ activated；`license.json` 带 HMAC 签名，篡改即判 expired；永久授权码 = 机器码 + SECRET 的 HMAC；临时授权码 = `T+到期日(YYYYMMDD)` 明文前缀 + 机器码/到期日 HMAC（到期日当天 24:00 失效）；均由 `keygen.js` 生成：无参数 = 永久，`--days N` / `--until YYYYMMDD` = 临时
- Excel 读取：码对绑定页实时读取数据源文件（轮询 mtime，变化才重读全文件）；设备写一半导致的解析失败属暂态，保留旧数据等下轮重试

---

## 7. 常用命令

```bash
npm run dev            # 浏览器调试（localhost:8080，无 Electron 能力）
npm run electron:dev   # Electron 窗口运行（需先 build 或同时起 dev）
npm run electron:build # 打 NSIS 安装包 → release/华源湘条码追溯系统-Setup-x.x.x.exe
```

---

## 8. 变更流程（OpenSpec）

较大的功能/重构走 `openspec/` spec-driven 流程：

1. `openspec/changes/<变更名>/` 下建 proposal、specs、tasks
2. 实现完成并验证后归档到 `openspec/specs/`
3. 小修小补可直接改代码，但需遵守本规范全部约定

---

## 9. AI 自检清单（提交前逐项确认）

- [ ] 未使用 Vue 3 / Element Plus / ES2019+ 语法（`?.`、`??` 等）
- [ ] ESLint 通过（无分号、单引号、standard 风格）
- [ ] 浏览器模式（`npm run dev`）不报 `window.electronAPI` 未定义（已判空降级）
- [ ] 生成端/解析端规则改动只落在 `src/common/` 共享模块一处
- [ ] 新增 IPC 遵循 `域:动作` 命名，返回 `{ ok, error }`，preload 已同步暴露
- [ ] IndexedDB 结构变更：DB_VERSION 已递增，只增仓不改旧仓，废弃仓不再读写
- [ ] 文件读写显式 `utf8`
- [ ] 中文路径/文件名场景可用（Windows 中文环境）
- [ ] 未破坏业务红线：NG 不参与绑定、授权主进程二次校验、PairBind 直绑双写油墨配对与直绑同覆盖口径（一个 PVD 同时只在一箱/配一墨，补配不回溯历史）
- [ ] 已下线模块未复活：标签生成（含 BarTender/BTXML 打印链路）与扫码绑定已移除，勿按旧文档恢复
- [ ] 未改回旧应用身份（appId `com.huayuanxiang.trace`，与质检二维码生成器共存）
