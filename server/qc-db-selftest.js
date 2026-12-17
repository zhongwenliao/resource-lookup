/**
 * qc-db.js 回归自测（临时脚本）：fake-indexeddb + 真实 ESM 模块动态加载。
 * 重点回归：findPairByDigit / findPairByLabel 两个「命中即挂死」修复点，
 * 以及 QrLookup / PairBind 消费面的全部查询函数与重绑覆盖口径。
 */
require('fake-indexeddb/auto');

let pass = 0, fail = 0;
function check (name, cond, extra) {
  if (cond) { pass++; console.log('  PASS ' + name); }
  else { fail++; console.log('  FAIL ' + name + (extra !== undefined ? ' => ' + JSON.stringify(extra) : '')); }
}
function timeout (ms) { return new Promise((_, rej) => setTimeout(() => rej(new Error('TIMEOUT')), ms)); }

async function main () {
  const db = await import('file://' + require('path').join(__dirname, '../src/common/qc-db.js').replace(/\\/g, '/'));
  const T = async (name, p, fn) => { // 带超时护栏：挂死的 Promise 会在此暴露为 FAIL
    try { const r = await Promise.race([p, timeout(3000)]); check(name, fn(r), r); }
    catch (e) { check(name, false, e && (e.message || e)); }
  };
  const R = 'q' + Date.now();

  // ---- 码对绑定：写入 + 按 PVD 查（修复点 1：命中须 resolve 而非挂死）----
  await db.savePairBinding({ digitCode: 'PVD1-' + R, labelCode: 'ink-a-' + R, docName: '文档一' });
  await db.savePairBinding({ digitCode: 'PVD2-' + R, labelCode: 'INK-B-' + R, docName: '文档二' });
  await T('1a.findPairByDigit 命中（曾挂死）', db.findPairByDigit('PVD1-' + R),
    r => r && r.labelCode === 'ink-a-' + R && r.docName === '文档一');
  await T('1b.findPairByDigit 未命中返回 null', db.findPairByDigit('PVDX-' + R), r => r === null);
  await T('1c.findPairByDigit 空入参返回 null', db.findPairByDigit(''), r => r === null);

  // ---- 码对绑定：按油墨码查（修复点 2：命中须 resolve 而非挂死；大小写宽松）----
  await T('2a.findPairByLabel 命中（曾挂死）', db.findPairByLabel('ink-a-' + R),
    r => r && r.digitCode === 'PVD1-' + R);
  await T('2b.findPairByLabel 大写宽松命中', db.findPairByLabel(('INK-A-' + R).toLowerCase()),
    r => r && r.digitCode === 'PVD1-' + R);
  await T('2c.findPairByLabel 未命中返回 null', db.findPairByLabel('NOPE-' + R), r => r === null);
  await T('2d.findPairByLabel 空入参返回 null', db.findPairByLabel('  '), r => r === null);

  // ---- findPairsByLabel：同油墨多 PVD 合法状态，数组返回 ----
  await db.savePairBinding({ digitCode: 'PVD3-' + R, labelCode: 'INK-SHARED-' + R, docName: '文档三' });
  await db.savePairBinding({ digitCode: 'PVD4-' + R, labelCode: 'ink-shared-' + R, docName: '文档四' });
  await T('3.findPairsByLabel 大小写宽松聚合多条', db.findPairsByLabel('ink-SHARED-' + R),
    r => r.length === 2 && r.every(x => /PVD[34]/.test(x.digitCode)));

  // ---- 重绑覆盖口径：同 PVD 再绑新油墨，旧关系删除 ----
  await db.savePairBinding({ digitCode: 'PVD1-' + R, labelCode: 'ink-a2-' + R, docName: '文档一' });
  await T('4a.重绑后按新油墨命中', db.findPairByLabel('INK-A2-' + R), r => r && r.digitCode === 'PVD1-' + R);
  await T('4b.重绑后旧油墨不再命中（单条查询）', db.findPairByLabel('INK-A-' + R), r => r === null);
  const shared = await db.findPairsByLabel('INK-SHARED-' + R);
  check('4c.重绑不影响其他油墨的配对', shared.length === 2, shared.length);
  await T('4d.重绑后按 PVD 查到新油墨', db.findPairByDigit('PVD1-' + R), r => r && r.labelCode === 'ink-a2-' + R);

  // ---- findPairsByDigits 批量 ----
  await T('5.findPairsByDigits 批量命中 3 条', db.findPairsByDigits(['PVD1-' + R, 'PVD2-' + R, 'PVD3-' + R, 'MISS-' + R]),
    r => r.length === 3);
  await T('5b.findPairsByDigits 空入参返回 []', db.findPairsByDigits([]), r => Array.isArray(r) && r.length === 0);

  // ---- listPairBindings / deletePairBinding ----
  const listed = await db.listPairBindings(10);
  await T('6a.listPairBindings 含本次数据', Promise.resolve(listed),
    r => r.filter(x => String(x.digitCode).indexOf(R) >= 0).length === 4);
  const one = listed.find(x => x.digitCode === 'PVD2-' + R);
  await db.deletePairBinding(one.id);
  await T('6b.删除后 findPairByDigit 返回 null', db.findPairByDigit('PVD2-' + R), r => r === null);

  // ---- 出货直绑：写入 + 按 PVD 查 + 重绑覆盖 ----
  await db.saveShipPair({ digitCode: 'PVD1-' + R, shipmentCode: 'ship-x-' + R, docName: '箱一' });
  await db.saveShipPair({ digitCode: 'PVD3-' + R, shipmentCode: 'SHIP-Y-' + R, docName: '箱二' });
  await T('7a.findShipPairByDigit 命中', db.findShipPairByDigit('PVD1-' + R),
    r => r && r.shipmentCode === 'ship-x-' + R); // 返回库内原文，大写宽松仅在 findShipPairsByShipment 比对侧
  await T('7b.findShipPairByDigit 未命中 null', db.findShipPairByDigit('PVD2-' + R), r => r === null);
  await db.saveShipPair({ digitCode: 'PVD1-' + R, shipmentCode: 'SHIP-Z-' + R, docName: '箱三' });
  await T('7c.直绑重绑覆盖：PVD 查到新箱', db.findShipPairByDigit('PVD1-' + R),
    r => r && r.shipmentCode === 'SHIP-Z-' + R);
  const inOld = await db.findShipPairsByShipment('ship-x-' + R);
  check('7d.直绑重绑后旧箱不再含该 PVD', inOld.length === 0, inOld.length);

  // ---- findShipPairsByShipment：大小写宽松 + 多 PVD 一箱 ----
  await db.saveShipPair({ digitCode: 'PVD4-' + R, shipmentCode: 'ship-z-' + R, docName: '箱三' });
  await T('8a.同箱多 PVD + 大写宽松反查', db.findShipPairsByShipment(('SHIP-Z-' + R).toLowerCase()),
    r => r.length === 2 && r.every(x => /PVD[14]/.test(x.digitCode)));
  await T('8b.findShipPairsByShipment 未命中 []', db.findShipPairsByShipment('NOPE'), r => Array.isArray(r) && r.length === 0);

  // ---- listShipPairBindings / deleteShipPairBinding ----
  const shipList = await db.listShipPairBindings(10);
  await T('9a.listShipPairBindings 含本次 3 条', Promise.resolve(shipList),
    r => r.filter(x => String(x.digitCode).indexOf(R) >= 0).length === 3);
  const shipOne = shipList.find(x => x.digitCode === 'PVD3-' + R);
  await db.deleteShipPairBinding(shipOne.id);
  await T('9b.删除后按 PVD 查直绑 null', db.findShipPairByDigit('PVD3-' + R), r => r === null);

  // ---- 旧绑定表（QrLookup 兼容入口）----
  await db.saveBinding({ code: 'BC-1-' + R, record: { seq: 1 }, boundAt: '2026-12-17T10:00:00Z' });
  await T('10a.findBindingByCode 大小写宽松命中', db.findBindingByCode(('bc-1-' + R).toUpperCase()),
    r => r && r.code === 'BC-1-' + R);
  await T('10b.findBindingByCode 未命中 null', db.findBindingByCode('NOPE'), r => r === null);

  console.log('------');
  console.log('TOTAL: ' + pass + ' pass, ' + fail + ' fail');
  process.exit(fail ? 1 : 0);
}

process.on('unhandledRejection', e => { console.error('UNHANDLED_REJECTION', e && (e.stack || e.message)); process.exit(2); });
main().catch(e => { console.error('SELFTEST_ERROR', e && (e.stack || e.message)); process.exit(1); });
