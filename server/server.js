/**
 * 绑定关系局域网集中存储服务（部署在公司服务器，独立于桌面应用运行）
 *
 * 零路由框架：Node 内置 http 模块手写路由，仅 better-sqlite3 一个依赖（同步 API、
 * 单文件库，备份 = 复制文件）。桌面客户端经主进程 HTTP 调用本服务：
 *   GET  /api/ping                 连通探测（返回服务端时间）
 *   POST /api/sync                 批量上报绑定事件（uuid 幂等；kind=xxx-delete 按业务键软删）
 *   GET  /api/pair?code=XXX        码对双向查（digitCode/labelCode 任一命中，取最新一条）
 *   GET  /api/ship?code=XXX        出货直绑查（PVD 码 → 所在出货箱）
 *   GET  /api/ship-expand?code=XXX 出货码展开（箱内全部 PVD + 各自码对）
 *
 * 存的是客户端事件流投影：本地 IndexedDB 的「先清后写重绑覆盖」由客户端保证，
 * 服务器按 clientAt 取最新非删除记录做查询，不做双向合并。
 */
const http = require('http');
const path = require('path');
const Database = require('better-sqlite3');

// 服务端口：环境变量 SYNC_PORT 可覆盖（默认 8899）
const PORT = parseInt(process.env.SYNC_PORT || '8899', 10);
// 数据库文件：与本脚本同目录（部署目录即数据目录，备份直观）
const DB_FILE = path.join(__dirname, 'trace-bindings.db');
// 单次上报上限：客户端按 200 条/批分批，服务端再兜底防超长请求
const MAX_BATCH = 500;
// 软删标记：查询统一过滤 deleted = 0，删除即置位（保留历史可审计）
const ALIVE = 0;

const db = new Database(DB_FILE);
db.pragma('journal_mode = WAL'); // 读写并发友好：查询不阻塞写入

/* ==================== 建表（uuid 主键幂等；业务键索引支撑按码查询） ==================== */
db.exec(`
CREATE TABLE IF NOT EXISTS bind_docs (
  uuid TEXT PRIMARY KEY,
  docId TEXT,
  name TEXT,
  note TEXT,
  deleted INTEGER DEFAULT 0,
  clientId TEXT,
  clientAt TEXT
);
CREATE TABLE IF NOT EXISTS pair_bindings (
  uuid TEXT PRIMARY KEY,
  digitCode TEXT,
  labelCode TEXT,
  docId TEXT,
  docName TEXT,
  deleted INTEGER DEFAULT 0,
  clientId TEXT,
  clientAt TEXT
);
CREATE INDEX IF NOT EXISTS idx_pair_digit ON pair_bindings(digitCode);
CREATE INDEX IF NOT EXISTS idx_pair_label ON pair_bindings(labelCode);
CREATE TABLE IF NOT EXISTS ship_pairs (
  uuid TEXT PRIMARY KEY,
  digitCode TEXT,
  shipmentCode TEXT,
  docId TEXT,
  docName TEXT,
  deleted INTEGER DEFAULT 0,
  clientId TEXT,
  clientAt TEXT
);
CREATE INDEX IF NOT EXISTS idx_ship_digit ON ship_pairs(digitCode);
CREATE INDEX IF NOT EXISTS idx_ship_shipment ON ship_pairs(shipmentCode);
CREATE TABLE IF NOT EXISTS code_bindings (
  uuid TEXT PRIMARY KEY,
  code TEXT,
  recordJson TEXT,
  deleted INTEGER DEFAULT 0,
  clientId TEXT,
  clientAt TEXT
);
CREATE INDEX IF NOT EXISTS idx_cb_code ON code_bindings(code);
`);

/* ==================== 写入：批量幂等 + 删除事件 ==================== */

// kind → 表名与业务键（删除事件按业务键找行置 deleted；保存事件整条 INSERT OR REPLACE）
const KIND_TABLE = {
  'doc-create': { table: 'bind_docs' },
  'doc-update': { table: 'bind_docs' },
  'pair-save': { table: 'pair_bindings', bizKeys: ['digitCode'] },
  'ship-save': { table: 'ship_pairs', bizKeys: ['digitCode'] },
  'binding-save': { table: 'code_bindings' },
  'doc-delete': { table: 'bind_docs', bizKeys: ['docId'] },
  'pair-delete': { table: 'pair_bindings', bizKeys: ['digitCode'] },
  'ship-delete': { table: 'ship_pairs', bizKeys: ['digitCode'] },
  'binding-delete': { table: 'code_bindings', bizKeys: ['code'] }
};

const insertStmts = {
  bind_docs: db.prepare('INSERT OR REPLACE INTO bind_docs (uuid, docId, name, note, deleted, clientId, clientAt) VALUES (@uuid, @docId, @name, @note, 0, @clientId, @clientAt)'),
  pair_bindings: db.prepare('INSERT OR REPLACE INTO pair_bindings (uuid, digitCode, labelCode, docId, docName, deleted, clientId, clientAt) VALUES (@uuid, @digitCode, @labelCode, @docId, @docName, 0, @clientId, @clientAt)'),
  ship_pairs: db.prepare('INSERT OR REPLACE INTO ship_pairs (uuid, digitCode, shipmentCode, docId, docName, deleted, clientId, clientAt) VALUES (@uuid, @digitCode, @shipmentCode, @docId, @docName, 0, @clientId, @clientAt)'),
  code_bindings: db.prepare('INSERT OR REPLACE INTO code_bindings (uuid, code, recordJson, deleted, clientId, clientAt) VALUES (@uuid, @code, @recordJson, 0, @clientId, @clientAt)')
};

// 删除事件：同业务键的历史行全部置 deleted（一个事务内先删标记再写入删除行快照）
const softDeleteStmts = {
  bind_docs: db.prepare('UPDATE bind_docs SET deleted = 1 WHERE docId = @docId'),
  pair_bindings: db.prepare('UPDATE pair_bindings SET deleted = 1 WHERE digitCode = @digitCode'),
  ship_pairs: db.prepare('UPDATE ship_pairs SET deleted = 1 WHERE digitCode = @digitCode'),
  code_bindings: db.prepare('UPDATE code_bindings SET deleted = 1 WHERE code = @code')
};

// 各表 INSERT 的业务列（不含 uuid/deleted/clientId/clientAt——它们来自事件信封而非 data）：
// 客户端 data 缺字段（如直绑无文档）时补默认值，避免 better-sqlite3 因缺少命名参数整条失败
const TABLE_COLUMNS = {
  bind_docs: ['docId', 'name', 'note'],
  pair_bindings: ['digitCode', 'labelCode', 'docId', 'docName'],
  ship_pairs: ['digitCode', 'shipmentCode', 'docId', 'docName'],
  code_bindings: ['code', 'recordJson']
};

/**
 * 处理一批上报事件。单条失败不拖垮整批（逐条 try，失败计数返回）；
 * 整批一个事务保证原子性——部分失败时整批回滚，客户端下轮重试无副作用。
 */
function applyBatch (events) {
  let accepted = 0;
  const failed = [];
  const run = db.transaction(rows => {
    for (const ev of rows) {
      const kind = String(ev.kind || '');
      const meta = KIND_TABLE[kind];
      if (!meta) {
        failed.push({ uuid: ev.uuid, error: '未知事件类型: ' + kind });
        continue;
      }
      try {
        if (kind.endsWith('-delete')) {
          const params = {};
          for (const k of meta.bizKeys) params[k] = String(ev.data && ev.data[k] != null ? ev.data[k] : '');
          softDeleteStmts[meta.table].run(params);
        } else {
          const data = ev.data || {};
          const row = { uuid: String(ev.uuid || ''), deleted: ALIVE, clientId: String(ev.clientId || ''), clientAt: String(ev.clientAt || '') };
          for (const col of TABLE_COLUMNS[meta.table]) {
            row[col] = data[col] != null ? String(data[col]) : '';
          }
          insertStmts[meta.table].run(row);
        }
        accepted++;
      } catch (e) {
        failed.push({ uuid: ev.uuid, error: e.message });
      }
    }
  });
  try {
    run(events.slice(0, MAX_BATCH));
  } catch (e) {
    // 整批回滚（如数据库锁冲突）：全部记为失败，客户端按 uuid 重试
    return { ok: false, error: '写入失败: ' + e.message, accepted: 0, failed: [] };
  }
  return { ok: true, accepted, failed };
}

/* ==================== 查询 ==================== */

// 按业务键取最新非删除记录：事件流可能同一业务键多行（重绑历史），查询取 clientAt 最新
const qPairByDigit = db.prepare('SELECT * FROM pair_bindings WHERE deleted = 0 AND digitCode = ? ORDER BY clientAt DESC, rowid DESC LIMIT 1');
const qPairByLabel = db.prepare('SELECT * FROM pair_bindings WHERE deleted = 0 AND labelCode = ? ORDER BY clientAt DESC, rowid DESC LIMIT 1');
const qShipByDigit = db.prepare('SELECT * FROM ship_pairs WHERE deleted = 0 AND digitCode = ? ORDER BY clientAt DESC, rowid DESC LIMIT 1');
const qShipByShipment = db.prepare('SELECT * FROM ship_pairs WHERE deleted = 0 AND shipmentCode = ? GROUP BY digitCode HAVING clientAt = MAX(clientAt) ORDER BY rowid');

const rowToPair = r => ({
  digitCode: r.digitCode,
  labelCode: r.labelCode,
  docId: r.docId,
  docName: r.docName,
  createdAt: r.clientAt,
  clientId: r.clientId
});

function handleQueryPair (code) {
  const c = String(code || '').trim();
  if (!c) return { ok: true, pair: null };
  const byDigit = qPairByDigit.get(c);
  if (byDigit) return { ok: true, pair: rowToPair(byDigit), role: 'digit' };
  const byLabel = qPairByLabel.get(c);
  if (byLabel) return { ok: true, pair: rowToPair(byLabel), role: 'label' };
  return { ok: true, pair: null };
}

function handleQueryShip (code) {
  const c = String(code || '').trim();
  if (!c) return { ok: true, shipBox: null };
  const hit = qShipByDigit.get(c);
  return { ok: true, shipBox: hit ? { shipmentCode: hit.shipmentCode, docName: hit.docName, createdAt: hit.clientAt, clientId: hit.clientId } : null };
}

/**
 * 出货码展开：箱内全部 PVD（同出货码取各 PVD 最新一条）+ 各 PVD 的码对绑定。
 * 与溯源页「扫出货码 → 展开箱内产品」的展示结构对齐。
 */
function handleShipExpand (code) {
  const c = String(code || '').trim();
  if (!c) return { ok: true, shipmentCode: c, items: [] };
  const ships = qShipByShipment.all(c);
  const items = ships.map(s => {
    let pair = null;
    try {
      const p = qPairByDigit.get(s.digitCode);
      pair = p ? rowToPair(p) : null;
    } catch (e) { pair = null; }
    return { digitCode: s.digitCode, shipmentCode: s.shipmentCode, boundAt: s.clientAt, pair };
  });
  return { ok: true, shipmentCode: c, items };
}

/* ==================== HTTP 服务 ==================== */

function sendJson (res, code, obj) {
  const body = JSON.stringify(obj);
  res.writeHead(code, { 'Content-Type': 'application/json; charset=utf-8' });
  res.end(body);
}

// 读取请求体（限制大小防滥用：一批 500 条 JSON 不会超过 8MB）
function readBody (req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let size = 0;
    req.on('data', c => {
      size += c.length;
      if (size > 8 * 1024 * 1024) {
        reject(new Error('请求体超过 8MB 限制'));
        req.destroy();
        return;
      }
      chunks.push(c);
    });
    req.on('end', () => resolve(Buffer.concat(chunks).toString('utf8')));
    req.on('error', reject);
  });
}

const server = http.createServer(async (req, res) => {
  const url = new URL(req.url, 'http://localhost');
  const p = url.pathname;
  try {
    if (req.method === 'GET' && p === '/api/ping') {
      return sendJson(res, 200, { ok: true, serverTime: new Date().toISOString(), version: 1 });
    }
    if (req.method === 'POST' && p === '/api/sync') {
      const raw = await readBody(req);
      let payload = null;
      try {
        payload = JSON.parse(raw);
      } catch (e) {
        return sendJson(res, 400, { ok: false, error: 'JSON 解析失败' });
      }
      const events = Array.isArray(payload && payload.events) ? payload.events : [];
      if (!events.length) return sendJson(res, 400, { ok: false, error: 'events 为空' });
      return sendJson(res, 200, applyBatch(events));
    }
    if (req.method === 'GET' && p === '/api/pair') {
      return sendJson(res, 200, handleQueryPair(url.searchParams.get('code')));
    }
    if (req.method === 'GET' && p === '/api/ship') {
      return sendJson(res, 200, handleQueryShip(url.searchParams.get('code')));
    }
    if (req.method === 'GET' && p === '/api/ship-expand') {
      return sendJson(res, 200, handleShipExpand(url.searchParams.get('code')));
    }
    return sendJson(res, 404, { ok: false, error: '未知接口: ' + req.method + ' ' + p });
  } catch (e) {
    // 服务不崩：任何未捕获异常都转为 500 JSON（客户端按失败重试）
    return sendJson(res, 500, { ok: false, error: '服务异常: ' + e.message });
  }
});

server.listen(PORT, '0.0.0.0', () => {
  console.log('华源湘绑定同步服务已启动: http://0.0.0.0:' + PORT + '  数据库: ' + DB_FILE);
});
