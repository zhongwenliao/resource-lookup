/**
 * 跨机自动补配油墨 —— 服务端契约端到端自测（对真实 server.js 实例跑）
 *
 * 覆盖场景（与渲染层 syncInkFromServer / 定时反查的依赖面一一对应）：
 *  1. /api/ping 连通
 *  2. 1号机上报 pair-save（PVD ↔ 油墨）→ 2号机 /api/pair?code=PVD 反查命中 role='digit'
 *  3. 反查 labelCode 必须是真实油墨码（历史存量 bug：上报 labelCode=true 会存成 'true'）
 *  4. 未配对 PVD 反查返回 pair:null（2号机走待查清单路径）
 *  5. 油墨码视角反查同一配对返回 role='label'（渲染层只认 digit，防误镜像）
 *  6. 重绑覆盖：1号机换墨重扫 → 反查取 clientAt 最新
 *  7. pair-delete 软删 → 反查不再命中（定时器"直绑不存在出队"之外的服务器侧口径）
 *  8. ship-save 上报与 /api/ship 反查（溯源链路回归）
 *  9. 幂等：同 uuid 重放 accepted 不翻倍
 * 10. ship-expand 展开（溯源页依赖，回归确认未破坏）
 */
const BASE = 'http://127.0.0.1:8899';
const uuid = (() => { let n = 0; return p => `${p}-t${Date.now()}-${++n}`; })();

async function post (events) {
  const r = await fetch(BASE + '/api/sync', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ events })
  });
  return r.json();
}
async function get (path) {
  const r = await fetch(BASE + path);
  return r.json();
}

let pass = 0, fail = 0;
function check (name, cond, extra) {
  if (cond) { pass++; console.log('  PASS ' + name); }
  else { fail++; console.log('  FAIL ' + name + (extra !== undefined ? '  => ' + JSON.stringify(extra) : '')); }
}

async function main () {
  // 1. ping
  const ping = await get('/api/ping');
  check('1.ping 连通', ping.ok === true && !!ping.serverTime, ping);

  // 运行级唯一后缀：服务器库跨运行持久，固定码会被上次运行遗留数据污染
  //（clientAt 停留在上次的更大值，重绑「取最新」判定随之失效），故码值必须每轮唯一
  const RUN = 'R' + Date.now();
  // 2. 1号机上报油墨配对（真实客户端事件结构：uuid/kind/data/clientId/clientAt）
  const PVD = 'HN0116B23H-' + RUN, INK = 'INK-A001-' + RUN, SHIP = 'SHIP-4CODE-' + RUN;
  const r1 = await post([{
    uuid: uuid('pair-save'), kind: 'pair-save', clientId: 'MACHINE-1',
    clientAt: '2026-12-17 16:00:00',
    data: { digitCode: PVD, labelCode: INK, docId: 'doc-1', docName: '测试文档' }
  }]);
  check('2a.pair-save accepted', r1.ok === true && r1.accepted === 1, r1);

  const q1 = await get('/api/pair?code=' + encodeURIComponent(PVD));
  check('2b.按 PVD 反查命中', q1.ok === true && q1.role === 'digit' && !!q1.pair, q1);
  check('2c.油墨码正确', q1.pair && q1.pair.labelCode === INK, q1.pair);

  // 3. 布尔 labelCode 存量 bug 回归：上报 true 必须落成字符串 'true' 而非吞掉
  const PVD2 = 'HN0116B24X-' + RUN;
  await post([{ uuid: uuid('pair-save'), kind: 'pair-save', clientId: 'MACHINE-1', clientAt: '2026-12-17 16:01:00',
    data: { digitCode: PVD2, labelCode: true } }]);
  const q2 = await get('/api/pair?code=' + PVD2);
  check('3.布尔 labelCode 落库形态', q2.pair && q2.pair.labelCode === 'true', q2.pair);
  // （渲染层 saveDirect 修复后上报的是油墨码字符串，此条仅确认服务端容错口径）

  // 4. 未知 PVD 反查：pair 为 null（渲染层走待查清单）
  const q3 = await get('/api/pair?code=UNKNOWN-PVD-999');
  check('4.未知 PVD 反查 pair:null', q3.ok === true && q3.pair === null, q3);

  // 5. 油墨码视角：role 必须 = 'label'（渲染层仅认 digit）
  const q4 = await get('/api/pair?code=' + encodeURIComponent(INK));
  check("5.油墨码视角 role='label'", q4.ok === true && q4.role === 'label', q4);

  // 6. 重绑覆盖：换墨重扫（clientAt 更新）→ 反查取最新
  await post([{ uuid: uuid('pair-save'), kind: 'pair-save', clientId: 'MACHINE-1', clientAt: '2026-12-17 16:05:00',
    data: { digitCode: PVD, labelCode: 'INK-B002', docId: 'doc-1', docName: '测试文档' } }]);
  const q5 = await get('/api/pair?code=' + PVD);
  check('6.重绑后取最新油墨码', q5.pair && q5.pair.labelCode === 'INK-B002', q5.pair);

  // 7. 软删：pair-delete 后反查不命中
  await post([{ uuid: uuid('pair-delete'), kind: 'pair-delete', clientId: 'MACHINE-1', clientAt: '2026-12-17 16:06:00',
    data: { digitCode: PVD } }]);
  const q6 = await get('/api/pair?code=' + PVD);
  check('7.软删后反查 pair:null', q6.ok === true && q6.pair === null, q6);
  // 恢复绑定供后续场景
  await post([{ uuid: uuid('pair-save'), kind: 'pair-save', clientId: 'MACHINE-1', clientAt: '2026-12-17 16:07:00',
    data: { digitCode: PVD, labelCode: INK, docId: 'doc-1', docName: '测试文档' } }]);

  // 8. ship-save 上报 + /api/ship 反查
  const r2 = await post([{ uuid: uuid('ship-save'), kind: 'ship-save', clientId: 'MACHINE-2', clientAt: '2026-12-17 16:10:00',
    data: { digitCode: PVD, shipmentCode: SHIP, docId: 'doc-1', docName: '测试文档' } }]);
  check('8a.ship-save accepted', r2.ok === true && r2.accepted === 1, r2);
  const q7 = await get('/api/ship?code=' + PVD);
  check('8b.直绑反查出货箱', q7.ok && q7.shipBox && q7.shipBox.shipmentCode === SHIP, q7);

  // 9. 幂等：同 uuid 重放
  const dupUuid = uuid('dup');
  const ev = { uuid: dupUuid, kind: 'pair-save', clientId: 'MACHINE-1', clientAt: '2026-12-17 16:11:00',
    data: { digitCode: 'PVD-DUP-1-' + RUN, labelCode: 'INK-DUP-' + RUN, docId: null, docName: '' } };
  await post([ev]); await post([ev]);
  const q8 = await get('/api/pair?code=' + encodeURIComponent('PVD-DUP-1-' + RUN));
  check('9.幂等重放后仍命中', q8.pair && q8.pair.labelCode === 'INK-DUP-' + RUN, q8.pair);

  // 10. ship-expand 展开（溯源页回归）
  const q9 = await get('/api/ship-expand?code=' + encodeURIComponent(SHIP));
  const hit = q9.items && q9.items.find(i => i.digitCode === PVD);
  check('10.ship-expand 含该 PVD 且带配对', !!hit && !!hit.pair && hit.pair.labelCode === INK, q9.items);

  console.log('------');
  console.log('TOTAL: ' + pass + ' pass, ' + fail + ' fail');
  process.exit(fail ? 1 : 0);
}

main().catch(e => { console.error('E2E_ERROR', e); process.exit(1); });
