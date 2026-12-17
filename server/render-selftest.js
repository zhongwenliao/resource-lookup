/**
 * 渲染层跨机补配逻辑自测 —— 加载真实 src/common 源码 + fake-indexeddb，
 * querySync 走真实 HTTP 到本地 server.js 实例，验证 syncInkFromServer 全部分支
 * 与双待补清单（pendingInkDigits / pendingSyncInkDigits）的协同口径。
 *
 * 运行前提：server 已在 127.0.0.1:8899 运行（npm run e2e 或 node server.js）
 */
const path = require('path');
const fs = require('fs');
const vm = require('vm');

process.on('unhandledRejection', e => { console.error('UNHANDLED_REJECTION', e && (e.stack || e.message)); process.exit(2); });
process.on('uncaughtException', e => { console.error('UNCAUGHT', e && (e.stack || e.message)); process.exit(2); });

// ---- fake-indexeddb 注入（qc-db.js 是 ESM，用动态 import 加载；全局先备好）----
require('fake-indexeddb/auto');
const { fetch } = require('undici') || {};
globalThis.fetch = globalThis.fetch || require('http').request; // Node 24 自带 fetch

const ROOT = path.join(__dirname, '..');
let pass = 0, fail = 0;
function check (name, cond, extra) {
  if (cond) { pass++; console.log('  PASS ' + name); }
  else { fail++; console.log('  FAIL ' + name + (extra !== undefined ? ' => ' + JSON.stringify(extra) : '')); }
}

async function main () {
  // 动态 import 真实共享模块（ESM）
  const dbMod = await import('file://' + path.join(ROOT, 'src/common/qc-db.js').replace(/\\/g, '/'));
  // 服务端清场：删掉可能存在的测试 PVD 记录（不提供删除接口，直接换唯一码避免干扰）
  const RUN = 's' + Date.now();
  const PVD_NEW = 'XTEST' + RUN;          // 两端都没有配对的 PVD（走「未命中」路径）
  const PVD_A = 'XTEA' + RUN;             // 1号机已配对（走「服务器命中」路径）
  const PVD_L = 'XTEL' + RUN;             // 仅本机有配对（走「本机优先」路径）

  // ---- 构造最小组件上下文：真实方法体 + 模拟的 this ----
  // 提取 PairBind.vue <script> 中 methods 的目标方法（真实源码，非复刻）
  const src = fs.readFileSync(path.join(ROOT, 'src/views/PairBind.vue'), 'utf8');
  const m = src.match(/<script>([\s\S]*?)<\/script>/)[1];
  // 方法体以源码文本解析：syncInkFromServer / runSyncInkBackfill / retrySyncInkBackfill
  // （提取后去掉方法名转匿名函数，沙箱内赋值给属性——Vue methods 的等价形态）
  function grabMethod (name) {
    const re = new RegExp('    (async )?' + name.replace(/\$/g, '\\$') + ' \\(');
    const hit = re.exec(m);
    if (!hit) throw new Error('method not found: ' + name);
    const i = hit.index;
    // 从方法名起按括号配平截取完整方法
    let depth = 0, started = false, end = -1;
    for (let j = m.indexOf('(', i); j < m.length; j++) {
      const c = m[j];
      if (c === '{') { depth++; started = true; }
      if (c === '}') { depth--; if (started && depth === 0) { end = j + 1; break; } }
    }
    let body = m.slice(i, end);
    // 「async 方法名 (…) {」→「async function (…) {」（匿名 async 函数表达式，可赋值给属性）
    body = body.replace(/^(\s*)(async\s+)?[A-Za-z_$][\w$]*\s*\(/, '$1' + (body.trimStart().startsWith('async') ? 'async function (' : 'function ('));
    return name + ': ' + body;
  }
  const methodsSrc = ['syncInkFromServer', 'runSyncInkBackfill', 'retrySyncInkBackfill'].map(grabMethod).join(',\n');
  const sandbox = vm.createContext({
    findPairByDigit: dbMod.findPairByDigit,
    savePairBinding: dbMod.savePairBinding,
    fetch: globalThis.fetch,
    window: { electronAPI: {
      // 真实 HTTP 走主进程同款通道（/api/pair）
      querySync: (kind, code) => fetch('http://127.0.0.1:8899/api/pair?code=' + encodeURIComponent(code))
        .then(r => r.json()).then(data => ({ ok: !!data.ok, data: data }))
    } },
    Date, console, Promise, JSON, String, encodeURIComponent, Object, Array,
    SYNC_INK_GIVEUP_MS: 30 * 60 * 1000,
    nowStr: () => '2026-12-17 16:00:00',
    setTimeout: (fn) => { fn(); return 0; } // 立即执行便于断言
  });
  const methods = vm.runInContext('({ ' + methodsSrc + ' })', sandbox);

  // 模拟组件实例（Vue this 形态）：nowStr 是组件 methods（this.nowStr() 调用），必须挂上
  const ctx = Object.assign({}, methods, {
    syncBaseUrl: 'http://127.0.0.1:8899',
    bindMode: 'ship', // retrySyncInkBackfill 守卫条件需要
    syncOk: true, // 同上（定时器入口在线守卫）
    pendingInkDigits: [],
    pendingSyncInkDigits: [],
    pendingSyncInkAt: {},
    shipPairs: [],
    _syncInkFailAt: 0,
    _inkChain: null,
    nowStr: () => '2026-12-17 16:00:00',
    refreshAll: async () => {}
  });

  // ---- 场景 1：两端均无配对 → null，应入双清单 ----
  const r1 = await ctx.syncInkFromServer(PVD_NEW, { docId: null, docName: '' });
  check('1.两端无配对返回 null', r1 === null, r1);

  // ---- 场景 2：1号机已上报配对 → 服务器命中并镜像落库 ----
  await fetch('http://127.0.0.1:8899/api/sync', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ events: [{ uuid: 'e2e-r2-' + RUN, kind: 'pair-save', clientId: 'M1',
      clientAt: '2026-12-17 16:10:00', data: { digitCode: PVD_A, labelCode: 'INK-A-' + RUN, docId: 'd1', docName: '一号机文档' } }] })
  }).then(r => r.json());
  const r2 = await ctx.syncInkFromServer(PVD_A, { docId: 'doc-2', docName: '二号机文档' });
  check('2a.服务器命中返回油墨码', r2 && r2.label === 'INK-A-' + RUN && r2.source === 'server', r2);
  const local = await dbMod.findPairByDigit(PVD_A);
  check('2b.镜像已落本机（沿用直绑文档）', local && local.labelCode === 'INK-A-' + RUN && local.docName === '二号机文档', local);
  const r2b = await ctx.syncInkFromServer(PVD_A, { docId: null, docName: '' });
  check('2c.再次反查走本机优先（source=local）', r2b && r2b.source === 'local' && r2b.label === 'INK-A-' + RUN, r2b);

  // ---- 场景 3：仅本机有配对（服务器无）→ 本机优先命中 ----
  await dbMod.savePairBinding({ digitCode: PVD_L, labelCode: 'INK-LOCAL-' + RUN, docId: null, docName: '', createdAt: '2026-12-17 16:20:00' });
  const r3 = await ctx.syncInkFromServer(PVD_L, { docId: null, docName: '' });
  check('3.仅本机有 → source=local', r3 && r3.source === 'local' && r3.label === 'INK-LOCAL-' + RUN, r3);

  // ---- 场景 4：双清单协同（模拟 saveDirect 的入队逻辑 + 定时器收敛）----
  ctx.shipPairs = [{ digitCode: PVD_NEW, docId: 'doc-9', docName: '直绑文档' }];
  ctx.pendingInkDigits.push(PVD_NEW);
  ctx.pendingSyncInkDigits.push(PVD_NEW);
  ctx.pendingSyncInkAt[PVD_NEW] = Date.now();
  // 1号机此刻补扫上报
  await fetch('http://127.0.0.1:8899/api/sync', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ events: [{ uuid: 'e2e-r4-' + RUN, kind: 'pair-save', clientId: 'M1',
      clientAt: '2026-12-17 16:30:00', data: { digitCode: PVD_NEW, labelCode: 'INK-NEW-' + RUN, docId: 'd1', docName: '一号机文档' } }] })
  }).then(r => r.json());
  const n = await ctx.runSyncInkBackfill();
  check('4a.定时反查收敛 1 条', n === 1, n);
  check('4b.pendingSyncInkDigits 已出队', ctx.pendingSyncInkDigits.length === 0, ctx.pendingSyncInkDigits);
  const got = await dbMod.findPairByDigit(PVD_NEW);
  check('4c.镜像落库成功', got && got.labelCode === 'INK-NEW-' + RUN, got);
  // 操作工事后扫③链路：runBackfill 对已在 pendingInkDigits 的 PVD 幂等（本机已有→savePairBinding 覆盖写同值，无害）
  check('4d.pendingInkDigits 仍在（本地补配链路保留）', ctx.pendingInkDigits.length === 1, ctx.pendingInkDigits);

  // ---- 场景 5：串行链 retrySyncInkBackfill 排队不并发 ----
  // （场景4把 shipPairs 覆盖成了 PVD_NEW，这里补上 PVD_L 的直绑记录供反查）
  ctx.shipPairs = [{ digitCode: PVD_NEW, docId: 'doc-9', docName: '直绑文档' }, { digitCode: PVD_L, docId: null, docName: '' }];
  ctx.pendingSyncInkDigits.push(PVD_L); // 本机已有 → 立即收敛
  ctx.pendingSyncInkAt[PVD_L] = Date.now();
  const p1 = ctx.retrySyncInkBackfill();
  const p2 = ctx.retrySyncInkBackfill();
  const [n1, n2] = await Promise.all([p1, p2]);
  check('5.两轮触发合计收敛 1 条（无重复计数）', n1 + n2 === 1, [n1, n2]);

  // ---- 场景 6：熔断 —— 服务器不可达后 60s 内跳过服务器查询（本机命中不受熔断影响）----
  const PVD_F = 'XTEF' + RUN; // 两端均无配对的新 PVD：熔断只能拦服务器查询，本机有值会短路服务器
  ctx._syncInkFailAt = Date.now() - 1000; // 刚失败过
  ctx.pendingSyncInkDigits = [PVD_F];
  ctx.pendingSyncInkAt[PVD_F] = Date.now();
  ctx.shipPairs = [{ digitCode: PVD_F, docId: null, docName: '' }];
  const t0 = Date.now();
  const n6 = await ctx.runSyncInkBackfill();
  const dt = Date.now() - t0;
  check('6a.熔断期跳过服务器查询（瞬间返回未命中）', n6 === 0 && dt < 100, [n6, dt + 'ms']);
  ctx._syncInkFailAt = 0; // 解除熔断（对应 syncOk 恢复）
  const n6b = await ctx.runSyncInkBackfill();
  check('6b.熔断解除后服务器查询恢复（仍无配对→保留在清单）', n6b === 0 && ctx.pendingSyncInkDigits.length === 1, [n6b, ctx.pendingSyncInkDigits]);

  console.log('------');
  console.log('TOTAL: ' + pass + ' pass, ' + fail + ' fail');
  process.exit(fail ? 1 : 0);
}

main().catch(e => { console.error('SELFTEST_ERROR', e); process.exit(1); });
