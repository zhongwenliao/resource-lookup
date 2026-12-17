// 预加载脚本：contextIsolation 下向渲染进程安全暴露主进程能力（不放开 nodeIntegration）
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('electronAPI', {
  // 绑定页数据源表格（实时读取，不导入批次）：选择文件 / 探测变化（轮询 mtime）/ 读取二进制
  pickExcelFile: () => ipcRenderer.invoke('excel:pick-file'),
  statExcelFile: (path) => ipcRenderer.invoke('excel:stat-file', path),
  readExcelFile: (path) => ipcRenderer.invoke('excel:read-file', path),
  // 码对绑定页导出 Excel 清单：data 为渲染层组好的 xlsx 二进制（Uint8Array），主进程保存对话框定名写盘
  exportExcelFile: (defaultName, data) => ipcRenderer.invoke('excel:export-file', defaultName, data),
  // 授权:查询试用期/激活状态;输入授权码激活(与机器码绑定)
  getLicenseState: () => ipcRenderer.invoke('license:get-state'),
  activateLicense: (code) => ipcRenderer.invoke('license:activate', code),
  // 绑定关系同步:连通探测/批量上报/补查/服务器地址配置(未配置时主进程返回 ok:false 降级)
  getSyncStatus: () => ipcRenderer.invoke('sync:status'),
  postSync: (events) => ipcRenderer.invoke('sync:post', events),
  querySync: (kind, code) => ipcRenderer.invoke('sync:query', kind, code),
  getSyncConfig: () => ipcRenderer.invoke('sync:get-config'),
  setSyncConfig: (baseUrl) => ipcRenderer.invoke('sync:set-config', baseUrl)
});
