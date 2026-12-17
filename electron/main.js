// Electron 主进程：华源湘条码追溯系统
const { app, BrowserWindow, ipcMain, dialog } = require('electron');
const path = require('path');
const fs = require('fs');
const license = require('./license');
const sync = require('./sync');

// ==================== Excel 数据源实时读取（码对绑定页） ====================
// 绑定页不导入批次，改为选定一个检测数据表格文件实时读取（设备持续导出时自动刷新）。
// 渲染进程无 nodeIntegration，文件能力一律走主进程 IPC；Excel 为二进制，无 utf8 编码问题。

// 选择数据源表格（系统对话框，.xlsx/.xls）
ipcMain.handle('excel:pick-file', async (event) => {
  try {
    const win = BrowserWindow.fromWebContents(event.sender);
    const r = await dialog.showOpenDialog(win, {
      title: '选择检测数据表格',
      properties: ['openFile'],
      filters: [{ name: 'Excel 表格', extensions: ['xlsx', 'xls'] }]
    });
    if (r.canceled || !r.filePaths.length) return { ok: false, canceled: true };
    return { ok: true, path: r.filePaths[0] };
  } catch (e) {
    return { ok: false, error: '打开文件选择框失败：' + e.message };
  }
});

// 探测文件 mtime/size：渲染层轮询用，mtime 未变不重读全文件，避免无谓的大体积 IPC 传输
ipcMain.handle('excel:stat-file', (event, p) => {
  if (typeof p !== 'string' || !p) return { ok: false, error: '参数无效' };
  try {
    const st = fs.statSync(p);
    return { ok: true, mtimeMs: st.mtimeMs, size: st.size };
  } catch (e) {
    return { ok: false, error: e.code === 'ENOENT' ? '文件不存在（可能已被移动或删除）' : '访问文件失败：' + e.message };
  }
});

// 读取文件二进制（Uint8Array 经 IPC 结构化克隆直达渲染层，交给共享解析管线 qc-excel.js）。
// 检测设备写入瞬间可能短暂独占锁定文件（EBUSY/EPERM），此处如实返回错误，
// 由渲染层静默等下一轮轮询重试（stat 不受写入锁影响，可继续探测）
ipcMain.handle('excel:read-file', (event, p) => {
  if (typeof p !== 'string' || !p) return { ok: false, error: '参数无效' };
  try {
    const st = fs.statSync(p);
    const buf = fs.readFileSync(p);
    return { ok: true, mtimeMs: st.mtimeMs, data: new Uint8Array(buf) };
  } catch (e) {
    return { ok: false, error: '读取文件失败：' + e.message };
  }
});

// 导出 Excel 绑定清单：渲染层用 SheetJS 组好 xlsx 二进制（Uint8Array），
// 主进程弹出系统保存对话框定名落盘（xlsx 为二进制格式，Buffer 直写不设编码；
// 「显式 utf8」约定只针对文本文件——Windows 中文环境下无 BOM 文本会乱码）
ipcMain.handle('excel:export-file', async (event, defaultName, payload) => {
  if (typeof defaultName !== 'string' || !defaultName) {
    return { ok: false, error: '导出文件名无效' };
  }
  if (!(payload instanceof Uint8Array) || !payload.length) {
    return { ok: false, error: '导出内容为空' };
  }
  try {
    const win = BrowserWindow.fromWebContents(event.sender);
    const r = await dialog.showSaveDialog(win, {
      title: '导出绑定清单',
      defaultPath: defaultName,
      filters: [{ name: 'Excel 表格', extensions: ['xlsx'] }]
    });
    if (r.canceled || !r.filePath) return { ok: false, canceled: true };
    await fs.promises.writeFile(r.filePath, Buffer.from(payload));
    return { ok: true, path: r.filePath };
  } catch (e) {
    return { ok: false, error: '导出失败：' + e.message };
  }
});

// ==================== 授权(试用期 + 授权码)====================
// 渲染进程启动时查询状态;过期后界面锁死,激活需输入与机器码绑定的授权码
ipcMain.handle('license:get-state', () => license.getState());
ipcMain.handle('license:activate', (event, code) => license.activate(code));

function createWindow () {
  const win = new BrowserWindow({
    width: 1280,
    height: 860,
    title: '华源湘条码追溯系统',
    icon: path.join(__dirname, '..', 'build-res', 'icon.ico'),
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      preload: path.join(__dirname, 'preload.js')
    }
  });
  win.setMenuBarVisibility(false);
  win.loadFile(path.join(__dirname, '..', 'dist', 'index.html'));
}

app.whenReady().then(() => {
  // 同步服务通道：注册 sync:* IPC（渲染层经此与局域网后台库收发绑定关系）
  sync.register();
  createWindow();
});

app.on('window-all-closed', () => {
  app.quit();
});
