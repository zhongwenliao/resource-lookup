# 华源湘条码追溯系统

条码绑定关系管理 + 关联溯源查询的 Windows 桌面系统（Electron + Vue 2）。标签生成与扫码绑定已下线移除，历史数据只读保留供溯源查询。

## 功能

- 码对绑定：产品PVD码（1码）↔ 油墨追溯码（2码）配对，装箱场景切换「出货直绑」直绑出货码（4码），一箱装多件逐对绑定；第③步扫油墨追溯码（一次保留）随每件直绑自动配对油墨；油墨 4 小时时效管控；绑定清单/出货直绑清单均可导出 Excel
- 跨机自动补配油墨：多工位部署同步服务时，油墨配对在 A 机完成、出货直绑在 B 机进行，B 机直绑落库后自动向服务器反查该产品码的油墨配对并镜像落库（三码齐）；配对事件晚到（A 机后扫）由 B 机 15 秒周期重试收敛
- PVD 表格数据源：桌面版实时读取检测表格文件（轮询 mtime 自动刷新，设备持续导出时跟随），PVD 码按行顺序自动带出（绑定成功自动下延）
- 后台同步：绑定数据自动上传局域网同步服务（`server/`，配置地址后启用），断网先存本机、恢复后自动补传
- 关联溯源查询：输入/扫码自动分流——出货码展开箱内全部产品码、码对绑定（产品码/油墨码双向）、产品码所在出货箱反查、历史扫码绑定记录，再回退明文文本 / 编码规则解析；数据存本机 IndexedDB，可关联查询

## 开发

```bash
npm install
npm run dev          # 浏览器开发调试（localhost:8080，无 Electron 能力）
npm run electron:dev # Electron 窗口运行（需先 build 或同时起 dev）
```

## 打包安装程序

```bash
npm run electron:build   # = npm run build + electron-builder --win nsis
```

产物：`release/华源湘条码追溯系统-Setup-x.x.x.exe`（NSIS 安装包，x64）
免安装版：`release/win-unpacked/华源湘条码追溯系统.exe`

## 目录结构

```
electron/main.js                      # Electron 主进程（Excel 实时读取/导出、授权、同步 IPC）
electron/preload.js                   # 渲染层安全白名单（contextBridge）
electron/license.js / license-core.js # 授权状态机（试用期 + 激活码）
electron/keygen.js                    # 注册机（供方使用，不随包分发）
server/server.js                      # 绑定关系同步服务（公司服务器，独立部署）
src/main.js / router.js / App.vue     # Vue 入口（码对绑定 / 溯源查询两路由，根路径重定向到码对绑定）
src/views/PairBind.vue                # 码对绑定页（油墨配对 1↔2 + 出货直绑 1↔4 + Excel 清单导出）
src/views/QrLookup.vue                # 关联溯源查询页
src/components/                       # DemoPage / DemoBlock / ScanDialog / LicenseGate 组件
src/common/                           # 编码规则 / 码值解析 / IndexedDB / 扫码枪 / Excel 解析 / 同步队列共享模块
build-res/                            # 应用图标（icon.ico / icon.png）
build/ config/                        # webpack 构建配置（vue-cli 2 模板）
```

## 业务约定

- 产品PVD码（1码）↔ 油墨追溯码（2码）落 `pair-bindings` 仓；产品PVD码 → 出货码（4码）落 `ship-pairs` 仓
- 出货直绑同时自动写油墨配对（双写同覆盖口径：一个产品同时只在一箱/配一墨）
- NG 记录不参与绑定（防错绑）
- 溯源查询可回看历史扫码绑定记录（`code-bindings` 存量仓，写入端已下线）
