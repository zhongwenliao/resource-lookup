# AI 开发规范（入口文件）

> 本项目完整的 AI 开发规范在仓库根目录 **`CLAUDE.md`**（唯一内容源）。
> **开始任何编码任务前，必须先完整阅读 `CLAUDE.md`。**

## 最高优先级红线速览（兜底摘要，详见 CLAUDE.md）

- **技术栈锁定**：Vue 2.6（Options API）/ Element UI 2 / webpack 3 + babel 6 / Electron 41；禁止 Vue 3、Element Plus、Vite
- **语法限制**：禁用 `?.`、`??` 等 ES2019+ 语法（babel 6 编译直接报错）；用 `obj && obj.prop` 替代
- **规则单一来源**：多页共用的规则/编解码/解析函数只改 `src/common/` 对应模块（编码规则 `qc-code-rules.js`、Excel 解析 `qc-excel.js`）
- **双环境兼容**：渲染进程调用 `window.electronAPI` 必须判空降级（浏览器 dev 模式无此对象）
- **业务红线**：NG 记录不参与绑定；授权相关能力主进程必须二次校验；PairBind 出货直绑第③步油墨码一次保留随直绑自动配对（双写同覆盖口径，补配不回溯历史）
- **已下线模块**：标签生成（QcLabel，含 BarTender/BTXML 打印链路）与扫码绑定（CodeBind）已移除，勿按旧文档恢复；其 IndexedDB 存量数据只读保留供溯源查询
- **应用身份**：appId `com.huayuanxiang.trace`（v2.0），勿改回旧值，否则与「质检二维码标签生成器」互相覆盖安装
- **数据层**：IndexedDB `qc-label-db` v9，只增仓不改旧仓；`agg-codes`/`shipment-codes` 已废弃不再读写
- **代码风格**：无分号、单引号、2 空格缩进、中文注释写"为什么"
- **文件读写**：显式 `utf8` 编码（Windows 中文环境）
