/**
 * 同步服务 IPC 通道（主进程）：
 * 渲染进程不直接发 HTTP（file:// 下 CORS 与降级控制分散），统一经本模块转发到
 * 局域网同步服务（server/server.js）。服务器地址存 {userData}/sync-server.json。
 * 统一返回 { ok, error? }，不向渲染层抛异常。
 */
const http = require('http');
const https = require('https');
const fs = require('fs');
const path = require('path');
const { app, ipcMain } = require('electron');
const { getMachineCode } = require('./license-core');

// 上报超时：批量 200 条局域网内毫秒级，5s 已含服务器慢查询余量
const POST_TIMEOUT = 5000;
// 补查超时：溯源查询是交互路径，3s 无响应即视为后台不可达（渲染层静默降级）
const QUERY_TIMEOUT = 3000;

function configFile () {
  return path.join(app.getPath('userData'), 'sync-server.json');
}

/** 读取服务器地址（无配置/解析失败返回空串 = 未配置，仅本机模式） */
function readBaseUrl () {
  try {
    const obj = JSON.parse(fs.readFileSync(configFile(), 'utf8'));
    return String((obj && obj.baseUrl) || '').trim().replace(/\/+$/, '');
  } catch (e) {
    return '';
  }
}

function writeBaseUrl (baseUrl) {
  fs.writeFileSync(configFile(), JSON.stringify({ baseUrl: String(baseUrl || '').trim() }, null, 2), 'utf8');
}

/** 统一的 http(s) 请求：拼接 baseUrl + apiPath，JSON 收发，超时即 reject */
function requestJson (apiPath, options) {
  const baseUrl = readBaseUrl();
  if (!baseUrl) return Promise.reject(new Error('未配置同步服务器地址'));
  return new Promise((resolve, reject) => {
    let url = null;
    try {
      url = new URL(baseUrl + apiPath);
    } catch (e) {
      reject(new Error('服务器地址无效: ' + baseUrl));
      return;
    }
    const mod = url.protocol === 'https:' ? https : http;
    const req = mod.request(url, {
      method: options.method || 'GET',
      timeout: options.timeout || QUERY_TIMEOUT,
      headers: Object.assign(
        { 'Content-Type': 'application/json' },
        options.body ? { 'Content-Length': Buffer.byteLength(options.body) } : {}
      )
    }, res => {
      const chunks = [];
      let size = 0;
      res.on('data', c => {
        size += c.length;
        if (size > 8 * 1024 * 1024) { res.destroy(); reject(new Error('响应超过 8MB 限制')); return; }
        chunks.push(c);
      });
      res.on('end', () => {
        const raw = Buffer.concat(chunks).toString('utf8');
        try {
          resolve(JSON.parse(raw));
        } catch (e) {
          reject(new Error('响应非 JSON（服务未启动或地址错误）'));
        }
      });
    });
    req.on('timeout', () => { req.destroy(new Error('请求超时')); });
    req.on('error', e => reject(e));
    if (options.body) req.write(options.body);
    req.end();
  });
}

/** 补查路径统一编码：码值可能含连字符等，encodeURIComponent 保证 URL 合法 */
function enc (s) {
  return encodeURIComponent(String(s || ''));
}

function register () {
  // 连通探测（渲染层状态条轮询用）
  ipcMain.handle('sync:status', () => {
    return requestJson('/api/ping', { timeout: QUERY_TIMEOUT })
      .then(data => ({ ok: !!(data && data.ok), serverTime: data && data.serverTime }))
      .catch(e => ({ ok: false, error: e.message }));
  });

  // 批量上报：body 结构 { events: [...] }，服务端幂等写
  ipcMain.handle('sync:post', (event, events) => {
    if (!Array.isArray(events) || !events.length) {
      return Promise.resolve({ ok: false, error: '上报内容为空' });
    }
    const body = JSON.stringify({ events });
    return requestJson('/api/sync', { method: 'POST', body, timeout: POST_TIMEOUT })
      .then(data => ({ ok: !!(data && data.ok), accepted: data && data.accepted, failed: data && data.failed }))
      .catch(e => ({ ok: false, error: e.message }));
  });

  // 补查：按 kind 分发到对应接口（pair / ship / ship-expand）
  ipcMain.handle('sync:query', (event, kind, code) => {
    const c = String(code || '').trim();
    if (!c) return Promise.resolve({ ok: false, error: '查询码为空' });
    const apiPath = kind === 'pair' ? '/api/pair?code=' + enc(c)
      : kind === 'ship' ? '/api/ship?code=' + enc(c)
        : kind === 'ship-expand' ? '/api/ship-expand?code=' + enc(c)
          : null;
    if (!apiPath) return Promise.resolve({ ok: false, error: '未知查询类型: ' + kind });
    return requestJson(apiPath, { timeout: QUERY_TIMEOUT })
      .then(data => ({ ok: !!(data && data.ok), data: data }))
      .catch(e => ({ ok: false, error: e.message }));
  });

  // 服务器地址配置查看/修改（码对绑定页同步设置用）
  ipcMain.handle('sync:get-config', () => {
    return Promise.resolve({ ok: true, baseUrl: readBaseUrl(), clientId: getMachineCode() });
  });
  ipcMain.handle('sync:set-config', (event, baseUrl) => {
    const b = String(baseUrl || '').trim().replace(/\/+$/, '');
    if (b && !/^https?:\/\//i.test(b)) {
      return Promise.resolve({ ok: false, error: '地址需以 http:// 或 https:// 开头' });
    }
    writeBaseUrl(b);
    return Promise.resolve({ ok: true });
  });
}

module.exports = { register };
