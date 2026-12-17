/**
 * 导入批次本地持久化（IndexedDB 轻封装，浏览器与 Electron 渲染进程通用）
 *
 * - 数据库 `qc-label-db`，v5 起批次拆为三仓：
 *   - `batch-meta`：批次摘要 { id, fileName, model, importedAt, stats }，历史列表只读此仓
 *   - `batch-records`：批次明细 { batchId, records }，每批次一条
 *   - `rule-codes`：规则码倒排索引 { code, batchId, batch, record }，溯源回查按码精确命中
 *   （不存二维码图片：可再生成，避免体积膨胀）
 * - `code-bindings`（v3 新增，keyPath `id` 自增，code/boundAt/batchId/sourceKey 索引）：
 *   扫码绑定数据 { id, code, batchId, batchFileName, record, recordKey, boundAt }，
 *   存记录快照而非引用（批次删除后绑定仍可独立查询展示）
 * - v4 绑定页改为「实时读取数据源文件、不导入批次」：新绑定不再写 batchId/batchFileName，
 *   改写 sourceKey（数据源标识，桌面版为文件绝对路径）/ sourceName（文件名）；
 *   code-bindings 补 sourceKey 索引（旧绑定无此字段，索引自动跳过，回查不受影响）
 * - v5 迁移：旧单仓 import-batches 拆写进上述三仓后删除（旧结构不符约定时无数据可迁，直接弃用）
 * - v6 码对绑定与汇总码（华源湘条码追溯）新增三仓（只增不改旧仓，无历史数据迁移）：
 *   - `bind-docs`：绑定文档 { id, name, createdAt, note }，码对与汇总的分组单位
 *   - `pair-bindings`：码对绑定 { id, digitCode, labelCode, docId, docName, createdAt }，
 *     产品PVD码 ↔ 油墨追溯码多对一（一个油墨码挂多个 PVD，唯一性由 savePairBinding
 *     写入前按 digitCode 清理维护，重绑即覆盖；油墨码不清——同一油墨连续配对多件）
 *   - `agg-codes`：汇总码 { id, title, content, codes[], createdAt }，
 *     codes 用 multiEntry 索引支撑「成员码 → 所在汇总」反查；content 索引支撑扫码精确回查
 * - v7 四级套娃绑定链（1产品码↔2追溯码 → 3聚合码 → 4出货码）：
 *   - agg-codes 成员字段 digitCodes → codes（成员改为 2码 油墨追溯码列表，扫码聚合由 2码 驱动），
 *     旧结构检测到后同事务内游标搬迁重建，不丢历史记录
 *   - 新增 `shipment-codes`：出货绑定 { id, shipmentCode, aggContent, aggTitle, createdAt }，
 *     4码出货码 ↔ 3码聚合码；shipmentCode 先清后写维持一箱一码，aggContent 索引反查聚合去向
 * - v8 出货直绑（产品装箱场景）：新增 `ship-pairs`：
 *   - `ship-pairs`：直绑 { id, digitCode, shipmentCode, docId, docName, createdAt }，
 *     产品PVD码（1码）直接绑出货码（4码），不必先有油墨追溯码/聚合码；
 *     一个 PVD 码同一时间只在一个箱（digitCode 先清后写，重绑即覆盖），一箱可装多个 PVD 码
 * - v9 移除聚合码链路（产品码直接绑出货码）：不再创建 agg-codes / shipment-codes 两仓；
 *   存量装机已建的旧仓与历史数据保留不动（无写入入口后自然归档，读取端不再依赖）。
 *   溯源查询的出货展开改走 ship-pairs 直绑仓
 * - `importedAt` / `boundAt` / `createdAt` 须为可排序值（ISO 字符串或时间戳），历史列表按其倒序排列
 * - 所有接口返回 Promise：打开或读写失败时 reject(Error)，由调用方降级提示、不阻断解析
 */

const DB_NAME = 'qc-label-db';
// v3：新增 code-bindings 仓库（扫码绑定）；v2 期间 import-batches 结构曾调整（keyPath/自增
// 配置变更），升版本触发 onupgradeneeded 校验重建，避免沿用本机遗留的旧结构仓库导致 put 报 keyPath 无效
// v4：code-bindings 补 sourceKey 索引（实时读取模式下按数据源文件检索绑定标记）
// v5：批次拆仓 + rule-codes 倒排索引——历史列表不再反序列化全量明细，
//     溯源回查由「遍历全部批次全部记录」降为按码索引精确命中，批次积累后不再变慢
// v6：码对绑定（bind-docs / pair-bindings）与汇总二维码（agg-codes）三仓
// v7：四级套娃绑定链——聚合成员改 codes（2码驱动）+ 出货码仓 shipment-codes（4码 ↔ 3码）
// v8：出货直绑（产品装箱）——ship-pairs 仓（1码产品PVD码 ↔ 4码出货码，跳过油墨/聚合环节）
// v9：移除聚合码链路——不再创建 agg-codes / shipment-codes（旧仓留存，仅停止写入与读取）
const DB_VERSION = 9;
const META_STORE = 'batch-meta'; // 批次摘要（不含 records，历史列表只读此仓）
const RECORDS_STORE = 'batch-records'; // 批次记录明细（每批次一条 { batchId, records }）
const RULECODE_STORE = 'rule-codes'; // 规则码倒排索引（溯源回查 O(log n) 命中）
const BINDING_STORE = 'code-bindings';
const DOC_STORE = 'bind-docs'; // 绑定文档（码对/聚合的分组单位）
const PAIR_STORE = 'pair-bindings'; // 产品PVD码 ↔ 油墨追溯码 1:1 绑定
const SHIP_PAIR_STORE = 'ship-pairs'; // 出货直绑（1码产品PVD码 ↔ 4码出货码，装箱场景）

// 打开成功的数据库连接缓存（失败不缓存，下次调用自动重试）
let dbPromise = null;

/**
 * 打开（或复用）数据库连接；首次打开时创建仓库与索引。
 * 环境不支持（如无 indexedDB 全局）、打开失败或被其他页面阻塞时 reject。
 */
function openDb () {
  if (!dbPromise) {
    dbPromise = new Promise((resolve, reject) => {
      if (typeof indexedDB === 'undefined') {
        reject(new Error('当前环境不支持 IndexedDB，无法本地保存'));
        return;
      }
      const req = indexedDB.open(DB_NAME, DB_VERSION);
      req.onupgradeneeded = () => {
        const db = req.result;
        const tx = req.transaction;
        // v5 迁移准备：旧 import-batches（v2-v4 单仓结构）结构不符约定（主键非 id 或未开自增）
        // 时旧数据无法按当前约定读写，直接删除（无数据可迁）；结构正常则保留待下方迁移
        let legacyStore = null;
        if (db.objectStoreNames.contains('import-batches')) {
          const legacy = tx.objectStore('import-batches');
          if (legacy.keyPath === 'id' && legacy.autoIncrement === true) {
            legacyStore = legacy;
          } else {
            db.deleteObjectStore('import-batches');
          }
        }
        if (!db.objectStoreNames.contains(META_STORE)) {
          const store = db.createObjectStore(META_STORE, { keyPath: 'id', autoIncrement: true });
          store.createIndex('importedAt', 'importedAt', { unique: false });
        }
        if (!db.objectStoreNames.contains(RECORDS_STORE)) {
          const store = db.createObjectStore(RECORDS_STORE, { keyPath: 'id', autoIncrement: true });
          store.createIndex('batchId', 'batchId', { unique: false });
        }
        if (!db.objectStoreNames.contains(RULECODE_STORE)) {
          const store = db.createObjectStore(RULECODE_STORE, { keyPath: 'id', autoIncrement: true });
          store.createIndex('code', 'code', { unique: false });
          store.createIndex('batchId', 'batchId', { unique: false });
        }
        // v3：扫码绑定仓库（一码一行，索引均非唯一——唯一性由 saveBinding 写入前清理维护）
        if (!db.objectStoreNames.contains(BINDING_STORE)) {
          const store = db.createObjectStore(BINDING_STORE, { keyPath: 'id', autoIncrement: true });
          store.createIndex('code', 'code', { unique: false });
          store.createIndex('boundAt', 'boundAt', { unique: false });
          store.createIndex('batchId', 'batchId', { unique: false });
          store.createIndex('sourceKey', 'sourceKey', { unique: false });
        } else if (!tx.objectStore(BINDING_STORE).indexNames.contains('sourceKey')) {
          // v4：既有绑定仓库补 sourceKey 索引（v3 装机用户原地升级；旧绑定无该字段，索引自动跳过）
          tx.objectStore(BINDING_STORE).createIndex('sourceKey', 'sourceKey', { unique: false });
        }
        // v6：码对绑定与聚合码三仓（索引均非唯一，唯一性/一致性由写入端先清后写维护）
        if (!db.objectStoreNames.contains(DOC_STORE)) {
          const store = db.createObjectStore(DOC_STORE, { keyPath: 'id', autoIncrement: true });
          store.createIndex('createdAt', 'createdAt', { unique: false });
        } else if (!tx.objectStore(DOC_STORE).indexNames.contains('createdAt')) {
          // 早期装机仓缺索引时原地补齐（缺字段的旧记录不入索引，非 unique 无冲突）
          tx.objectStore(DOC_STORE).createIndex('createdAt', 'createdAt', { unique: false });
        }
        if (!db.objectStoreNames.contains(PAIR_STORE)) {
          const store = db.createObjectStore(PAIR_STORE, { keyPath: 'id', autoIncrement: true });
          store.createIndex('digitCode', 'digitCode', { unique: false });
          store.createIndex('labelCode', 'labelCode', { unique: false });
          store.createIndex('docId', 'docId', { unique: false });
          store.createIndex('createdAt', 'createdAt', { unique: false });
        } else {
          // 旧装机码对仓缺索引时逐个补齐——否则读取走 index() 直接抛 index not found
          const store = tx.objectStore(PAIR_STORE);
          const names = store.indexNames;
          if (!names.contains('digitCode')) store.createIndex('digitCode', 'digitCode', { unique: false });
          if (!names.contains('labelCode')) store.createIndex('labelCode', 'labelCode', { unique: false });
          if (!names.contains('docId')) store.createIndex('docId', 'docId', { unique: false });
          if (!names.contains('createdAt')) store.createIndex('createdAt', 'createdAt', { unique: false });
        }
        // v9 起不再创建 agg-codes / shipment-codes 仓（聚合码链路移除）：
        // 存量装机旧仓与历史数据保留不动，本版本及之后无写入与读取路径
        // v8：出货直绑仓（1码产品PVD码 ↔ 4码出货码，装箱场景；索引均非唯一，
        // 一 PVD 一箱由 saveShipPair 先清后写维护，一箱多 PVD 不做出货码侧唯一限制）
        if (!db.objectStoreNames.contains(SHIP_PAIR_STORE)) {
          const store = db.createObjectStore(SHIP_PAIR_STORE, { keyPath: 'id', autoIncrement: true });
          store.createIndex('digitCode', 'digitCode', { unique: false });
          store.createIndex('shipmentCode', 'shipmentCode', { unique: false });
          store.createIndex('docId', 'docId', { unique: false });
          store.createIndex('createdAt', 'createdAt', { unique: false });
        } else {
          // 旧装机直绑仓缺索引时逐个补齐（防御性，与码对仓同策略）
          const store = tx.objectStore(SHIP_PAIR_STORE);
          const names = store.indexNames;
          if (!names.contains('digitCode')) store.createIndex('digitCode', 'digitCode', { unique: false });
          if (!names.contains('shipmentCode')) store.createIndex('shipmentCode', 'shipmentCode', { unique: false });
          if (!names.contains('docId')) store.createIndex('docId', 'docId', { unique: false });
          if (!names.contains('createdAt')) store.createIndex('createdAt', 'createdAt', { unique: false });
        }
        // v5 数据迁移：旧仓逐批拆写进摘要/明细/倒排索引三仓，读完后删除旧仓。
        // cursor 异步推进期间版本事务保持活跃；沿用旧自增 id，批次引用（currentBatchId）不断链
        if (legacyStore) {
          const metaStore = tx.objectStore(META_STORE);
          const recStore = tx.objectStore(RECORDS_STORE);
          const rcStore = tx.objectStore(RULECODE_STORE);
          const oldReq = legacyStore.openCursor();
          oldReq.onsuccess = () => {
            const cursor = oldReq.result;
            if (!cursor) {
              db.deleteObjectStore('import-batches'); // 迁移完成，移除旧单仓
              return;
            }
            const b = cursor.value;
            metaStore.put({ id: b.id, fileName: b.fileName, model: b.model, importedAt: b.importedAt, stats: b.stats });
            recStore.put({ batchId: b.id, records: b.records || [] });
            const brief = { fileName: b.fileName, model: b.model, importedAt: b.importedAt };
            (b.records || []).forEach(r => {
              if (r && r.ruleCode) {
                rcStore.put({ code: String(r.ruleCode).toUpperCase(), batchId: b.id, batch: brief, record: r });
              }
            });
            cursor.continue();
          };
        }
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error || new Error('打开本地数据库失败'));
      req.onblocked = () => reject(new Error('本地数据库被其他页面占用，请关闭其他标签页后重试'));
    }).catch(err => {
      dbPromise = null;
      throw err;
    });
  }
  return dbPromise;
}

/**
 * 在单仓库事务上执行操作，事务完成 resolve、出错/中止 reject。
 * @param {IDBTransactionMode} mode 事务模式
 * @param {(store: IDBObjectStore) => IDBRequest} run 仓库操作，返回取值请求（可为 null）
 * @param {string} storeName 目标仓库名
 */
function withStore (mode, run, storeName) {
  return openDb().then(db => new Promise((resolve, reject) => {
    let req = null;
    const tx = db.transaction(storeName, mode);
    try {
      req = run(tx.objectStore(storeName));
    } catch (e) {
      reject(e);
      return;
    }
    tx.oncomplete = () => resolve(req ? req.result : undefined);
    tx.onerror = () => reject(tx.error || new Error('本地数据库操作失败'));
    tx.onabort = () => reject(tx.error || new Error('本地数据库操作已中止'));
  }));
}

/** 是否为可用的自增主键回填值（仅接受正数；null/空串/NaN 等一律视为无主键） */
function isValidId (v) {
  return typeof v === 'number' && Number.isFinite(v) && v > 0;
}

/**
 * 按索引清空某键值的全部条目（openCursor 逐条 delete；更新/删除批次时清理旧数据用）。
 * @param {Function} [done] 清理完成回调：游标异步推进，同事务内「先清后写」必须等
 *                          清理走完再发写入请求，否则新写入条目会被游标扫到误删
 */
function clearByIndex (store, indexName, value, done) {
  const req = store.index(indexName).openCursor(IDBKeyRange.only(value));
  req.onsuccess = () => {
    const cursor = req.result;
    if (cursor) {
      cursor.delete();
      cursor.continue();
    } else if (done) {
      done();
    }
  };
}

/**
 * 写入批次：无有效 id 新增（自增主键），带有效 id 更新（判定列改选后同步当前批次）。
 * 摘要进 batch-meta、明细进 batch-records，同时维护 rule-codes 倒排索引：
 * 先按 batchId 清掉本批次旧明细与旧索引再写入，更新场景下规则码重排后索引不残留。
 * 写入前浅拷贝并剔除无效 id 字段：自增主键只在 keyPath 求值为 undefined 时生成，
 * 显式传入 null/空串等无效值会令 put 直接抛 keyPath 无效错误，这里统一防御。
 * @param {object} batch { id?, fileName, model, importedAt, stats, records }
 * @returns {Promise<number>} 写入后的批次 id
 */
export function saveBatch (batch) {
  return openDb().then(db => new Promise((resolve, reject) => {
    const doc = Object.assign({}, batch);
    if (!isValidId(doc.id)) delete doc.id;
    const records = doc.records || [];
    const tx = db.transaction([META_STORE, RECORDS_STORE, RULECODE_STORE], 'readwrite');
    const metaStore = tx.objectStore(META_STORE);
    const recStore = tx.objectStore(RECORDS_STORE);
    const rcStore = tx.objectStore(RULECODE_STORE);
    // 摘要不含 records（历史列表游标只反序列化轻量摘要）；明细每批次一条挂 batchId
    const metaDoc = {
      fileName: doc.fileName,
      model: doc.model,
      importedAt: doc.importedAt,
      stats: doc.stats
    };
    if (isValidId(doc.id)) metaDoc.id = doc.id;
    const putMeta = metaStore.put(metaDoc);
    putMeta.onsuccess = () => {
      const batchId = isValidId(doc.id) ? doc.id : putMeta.result;
      // 先清旧（更新场景）再写新：清理由游标异步推进，必须等其完成回调再写入，
      // 否则新条目会被仍在推进的清理游标扫到并误删（已用 fake-indexeddb 验证过该时序）
      clearByIndex(recStore, 'batchId', batchId, () => {
        clearByIndex(rcStore, 'batchId', batchId, () => {
          recStore.put({ batchId: batchId, records: records });
          const brief = { fileName: doc.fileName, model: doc.model, importedAt: doc.importedAt };
          records.forEach(r => {
            if (r && r.ruleCode) {
              // 索引统一按大写存取（匹配大小写不敏感约定）；batch 存摘要快照，回查免二次读批次
              rcStore.put({
                code: String(r.ruleCode).toUpperCase(),
                batchId: batchId,
                batch: brief,
                record: r
              });
            }
          });
        });
      });
    };
    tx.oncomplete = () => resolve(isValidId(doc.id) ? doc.id : putMeta.result);
    tx.onerror = () => reject(tx.error || new Error('保存批次失败'));
    tx.onabort = () => reject(tx.error || new Error('保存批次已中止'));
  }));
}

/**
 * 历史批次列表：按导入时间倒序，返回摘要。
 * v5 起摘要独立成仓（batch-meta 不含 records），游标不再反序列化全量明细，
 * 批次记录多时打开历史弹层依旧轻快。
 * @returns {Promise<Array<{id,fileName,model,importedAt,stats}>>}
 */
export function listBatches () {
  return openDb().then(db => new Promise((resolve, reject) => {
    const out = [];
    const tx = db.transaction(META_STORE, 'readonly');
    const req = tx.objectStore(META_STORE).index('importedAt').openCursor(null, 'prev');
    req.onsuccess = () => {
      const cursor = req.result;
      if (cursor) {
        out.push(cursor.value);
        cursor.continue();
      } else {
        resolve(out);
      }
    };
    tx.oncomplete = () => resolve(out);
    tx.onerror = () => reject(tx.error || new Error('读取历史批次失败'));
    tx.onabort = () => reject(tx.error || new Error('读取历史批次已中止'));
  }));
}

/**
 * 读取单个完整批次（摘要 + 明细合并，返回结构与旧版单仓一致，调用方无感知），
 * 用于历史批次载入恢复。
 * @param {number} id 批次 id
 * @returns {Promise<object|undefined>} 批次对象；不存在返回 undefined
 */
export function getBatch (id) {
  return openDb().then(db => new Promise((resolve, reject) => {
    const tx = db.transaction([META_STORE, RECORDS_STORE], 'readonly');
    const metaReq = tx.objectStore(META_STORE).get(id);
    // 每批次在明细仓只写一条，索引 get 即该条
    const recReq = tx.objectStore(RECORDS_STORE).index('batchId').get(id);
    tx.oncomplete = () => {
      const meta = metaReq.result;
      if (!meta) {
        resolve(undefined);
        return;
      }
      const recDoc = recReq.result;
      resolve(Object.assign({}, meta, { records: (recDoc && recDoc.records) || [] }));
    };
    tx.onerror = () => reject(tx.error || new Error('读取批次失败'));
    tx.onabort = () => reject(tx.error || new Error('读取批次已中止'));
  }));
}

/**
 * 删除批次：摘要、明细与规则码索引同事务原子清理。
 * @param {number} id 批次 id
 * @returns {Promise<void>}
 */
export function deleteBatch (id) {
  return openDb().then(db => new Promise((resolve, reject) => {
    const tx = db.transaction([META_STORE, RECORDS_STORE, RULECODE_STORE], 'readwrite');
    tx.objectStore(META_STORE).delete(id);
    clearByIndex(tx.objectStore(RECORDS_STORE), 'batchId', id);
    clearByIndex(tx.objectStore(RULECODE_STORE), 'batchId', id);
    tx.oncomplete = () => resolve(undefined);
    tx.onerror = () => reject(tx.error || new Error('删除批次失败'));
    tx.onabort = () => reject(tx.error || new Error('删除批次已中止'));
  }));
}

/**
 * 按规则码检索关联检测记录：走 rule-codes 倒排索引按码精确命中
 * （生成端 saveBatch 时写入；生成端标签生成页已下线，存量索引仅供溯源查询回看），
 * 替代旧版「遍历全部批次全部记录」的全表扫描，批次积累后回查不再变慢。
 * 匹配大小写不敏感（供方首字母段可能存在大小写差异，索引统一按大写存取）。
 * @param {string} code 规则码（完整码值）
 * @returns {Promise<Array<{batch: {id,fileName,model,importedAt}, record: object}>>}
 *          同一规则码在多个批次命中时全部返回；无命中返回空数组
 */
export function findByRuleCode (code) {
  const target = String(code || '').trim().toUpperCase();
  if (!target) return Promise.resolve([]);
  return openDb().then(db => new Promise((resolve, reject) => {
    const hits = [];
    const tx = db.transaction(RULECODE_STORE, 'readonly');
    const req = tx.objectStore(RULECODE_STORE).index('code').openCursor(IDBKeyRange.only(target));
    req.onsuccess = () => {
      const cursor = req.result;
      if (cursor) {
        const e = cursor.value;
        hits.push({
          batch: Object.assign({ id: e.batchId }, e.batch || {}),
          record: e.record
        });
        cursor.continue();
      } else {
        resolve(hits);
      }
    };
    tx.onerror = () => reject(tx.error || new Error('检索关联记录失败'));
    tx.onabort = () => reject(tx.error || new Error('检索关联记录已中止'));
  }));
}

/* ==================== 扫码绑定（code-bindings 仓库） ==================== */

/**
 * 写入一条扫码绑定（一码一行，双向唯一）：
 * 同码旧绑定与同 recordKey 旧绑定在同一事务内先删除再写入，保证
 * 「一个码只指向一条记录、一条记录只挂一个码」，重绑即覆盖。
 * @param {object} binding { code, sourceKey, sourceName, record, recordKey, boundAt }
 *   record 为绑定行的记录快照（seq/time/judge/measures），数据源文件删除/更换后仍可独立展示；
 *   sourceKey 为数据源标识（桌面版实时读取模式为文件绝对路径，浏览器降级上传为 'upload:文件名'）；
 *   batchId/batchFileName 为旧批次模式遗留字段，仅历史绑定记录存在，查询端向后兼容展示
 * @returns {Promise<void>}
 */
export function saveBinding (binding) {
  const code = String((binding && binding.code) || '').trim();
  if (!code) return Promise.reject(new Error('绑定码值不能为空'));
  return openDb().then(db => new Promise((resolve, reject) => {
    const tx = db.transaction(BINDING_STORE, 'readwrite');
    const store = tx.objectStore(BINDING_STORE);
    const req = store.openCursor();
    req.onsuccess = () => {
      const cursor = req.result;
      if (cursor) {
        const b = cursor.value;
        // 大小写不敏感比对：物理标签码内容恒定，宽松匹配仅为容错手动输入的大小写误差
        const sameCode = String(b.code || '').toUpperCase() === code.toUpperCase();
        const sameRow = binding.recordKey && b.recordKey === binding.recordKey;
        if (sameCode || sameRow) cursor.delete();
        cursor.continue();
      } else {
        store.put(Object.assign({}, binding, { code }));
      }
    };
    tx.oncomplete = () => resolve(undefined);
    tx.onerror = () => reject(tx.error || new Error('保存绑定失败'));
    tx.onabort = () => reject(tx.error || new Error('保存绑定已中止'));
  }));
}

/**
 * 按码值查绑定（溯源查询端优先入口）：大小写不敏感（同 findByRuleCode 约定）。
 * @param {string} code 码值（外部码或本系统规则码，原样传入）
 * @returns {Promise<object|null>} 绑定记录 { id, code, batchId, batchFileName, record, boundAt }；无绑定返回 null
 */
export function findBindingByCode (code) {
  const target = String(code || '').trim().toUpperCase();
  if (!target) return Promise.resolve(null);
  return openDb().then(db => new Promise((resolve, reject) => {
    let hit = null;
    const tx = db.transaction(BINDING_STORE, 'readonly');
    const req = tx.objectStore(BINDING_STORE).index('code').openCursor();
    req.onsuccess = () => {
      const cursor = req.result;
      if (cursor) {
        const b = cursor.value;
        if (String(b.code || '').toUpperCase() === target) hit = b;
        cursor.continue();
      } else {
        resolve(hit);
      }
    };
    tx.onerror = () => reject(tx.error || new Error('查询绑定失败'));
    tx.onabort = () => reject(tx.error || new Error('查询绑定已中止'));
  }));
}

/**
 * 某批次下的全部绑定（绑定页标记「该行已绑定」用）。
 * @param {number} batchId 批次 id
 * @returns {Promise<Array<object>>} 绑定数组
 */
export function findBindingsByBatch (batchId) {
  if (typeof batchId !== 'number' || !Number.isFinite(batchId)) return Promise.resolve([]);
  return openDb().then(db => new Promise((resolve, reject) => {
    const out = [];
    const tx = db.transaction(BINDING_STORE, 'readonly');
    const req = tx.objectStore(BINDING_STORE).index('batchId').openCursor(IDBKeyRange.only(batchId));
    req.onsuccess = () => {
      const cursor = req.result;
      if (cursor) {
        out.push(cursor.value);
        cursor.continue();
      } else {
        resolve(out);
      }
    };
    tx.onerror = () => reject(tx.error || new Error('查询批次绑定失败'));
    tx.onabort = () => reject(tx.error || new Error('查询批次绑定已中止'));
  }));
}

/**
 * 某数据源下的全部绑定（绑定页标记「该行已绑定」用，实时读取模式按文件路径检索）。
 * @param {string} sourceKey 数据源标识（文件绝对路径或 'upload:文件名'）
 * @returns {Promise<Array<object>>} 绑定数组
 */
export function findBindingsBySource (sourceKey) {
  if (typeof sourceKey !== 'string' || !sourceKey) return Promise.resolve([]);
  return openDb().then(db => new Promise((resolve, reject) => {
    const out = [];
    const tx = db.transaction(BINDING_STORE, 'readonly');
    const req = tx.objectStore(BINDING_STORE).index('sourceKey').openCursor(IDBKeyRange.only(sourceKey));
    req.onsuccess = () => {
      const cursor = req.result;
      if (cursor) {
        out.push(cursor.value);
        cursor.continue();
      } else {
        resolve(out);
      }
    };
    tx.onerror = () => reject(tx.error || new Error('查询数据源绑定失败'));
    tx.onabort = () => reject(tx.error || new Error('查询数据源绑定已中止'));
  }));
}

/**
 * 本机绑定列表（按绑定时间倒序，绑定页回看用）。
 * @param {number} [limit] 最多返回条数，缺省 50
 * @returns {Promise<Array<object>>}
 */
export function listBindings (limit) {
  const max = typeof limit === 'number' && limit > 0 ? limit : 50;
  return openDb().then(db => new Promise((resolve, reject) => {
    const out = [];
    const tx = db.transaction(BINDING_STORE, 'readonly');
    const req = tx.objectStore(BINDING_STORE).index('boundAt').openCursor(null, 'prev');
    req.onsuccess = () => {
      const cursor = req.result;
      if (cursor) {
        out.push(cursor.value);
        if (out.length >= max) {
          resolve(out.slice(0, max));
          return;
        }
        cursor.continue();
      } else {
        resolve(out);
      }
    };
    tx.onerror = () => reject(tx.error || new Error('读取绑定列表失败'));
    tx.onabort = () => reject(tx.error || new Error('读取绑定列表已中止'));
  }));
}

/**
 * 删除一条绑定（解绑）。
 * @param {number} id 绑定 id
 * @returns {Promise<void>}
 */
export function deleteBinding (id) {
  return withStore('readwrite', store => store.delete(id), BINDING_STORE).then(() => undefined);
}

/* ==================== 绑定文档（bind-docs 仓库） ==================== */

// 校验可用的文档 id（正数）；未选文档时码对 docId 存 null（「未分组」）
function isValidDocId (v) {
  return typeof v === 'number' && Number.isFinite(v) && v > 0;
}

/**
 * 写入绑定文档：无有效 id 新增（自增主键），带有效 id 更新。
 * @param {object} doc { id?, name, createdAt, note }
 * @returns {Promise<number>} 写入后的文档 id
 */
export function saveDoc (doc) {
  const name = String((doc && doc.name) || '').trim();
  if (!name) return Promise.reject(new Error('文档名称不能为空'));
  return openDb().then(db => new Promise((resolve, reject) => {
    const rec = { name: name, note: String(doc.note || ''), createdAt: doc.createdAt || new Date().toISOString() };
    if (isValidDocId(doc.id)) rec.id = doc.id;
    const tx = db.transaction(DOC_STORE, 'readwrite');
    const req = tx.objectStore(DOC_STORE).put(rec);
    tx.oncomplete = () => resolve(req.result);
    tx.onerror = () => reject(tx.error || new Error('保存文档失败'));
    tx.onabort = () => reject(tx.error || new Error('保存文档已中止'));
  }));
}

/**
 * 文档列表（按创建时间倒序）。
 * @returns {Promise<Array<{id,name,createdAt,note}>>}
 */
export function listDocs () {
  return openDb().then(db => new Promise((resolve, reject) => {
    const out = [];
    const tx = db.transaction(DOC_STORE, 'readonly');
    const req = tx.objectStore(DOC_STORE).index('createdAt').openCursor(null, 'prev');
    req.onsuccess = () => {
      const cursor = req.result;
      if (cursor) {
        out.push(cursor.value);
        cursor.continue();
      } else {
        resolve(out);
      }
    };
    tx.onerror = () => reject(tx.error || new Error('读取文档列表失败'));
    tx.onabort = () => reject(tx.error || new Error('读取文档列表已中止'));
  }));
}

/**
 * 文档改名：文档记录更新，同时游标刷新其下全部码对的 docName 快照
 * （码对存文档名快照是为了列表/查询免二次关联；改名必须同步否则展示漂移）。
 * @param {number} id 文档 id
 * @param {string} name 新名称
 * @returns {Promise<void>}
 */
export function updateDocName (id, name) {
  const n = String(name || '').trim();
  if (!n) return Promise.reject(new Error('文档名称不能为空'));
  return openDb().then(db => new Promise((resolve, reject) => {
    const tx = db.transaction([DOC_STORE, PAIR_STORE], 'readwrite');
    const docStore = tx.objectStore(DOC_STORE);
    const pairStore = tx.objectStore(PAIR_STORE);
    const getReq = docStore.get(id);
    getReq.onsuccess = () => {
      const doc = getReq.result;
      if (!doc) return; // 文档不存在：tx 正常完成，由调用方按无变化提示
      doc.name = n;
      docStore.put(doc);
      const req = pairStore.index('docId').openCursor(IDBKeyRange.only(id));
      req.onsuccess = () => {
        const cursor = req.result;
        if (cursor) {
          const p = cursor.value;
          p.docName = n;
          cursor.update(p);
          cursor.continue();
        }
      };
    };
    tx.oncomplete = () => resolve(undefined);
    tx.onerror = () => reject(tx.error || new Error('文档改名失败'));
    tx.onabort = () => reject(tx.error || new Error('文档改名已中止'));
  }));
}

/**
 * 删除文档并级联删除其下全部码对绑定（同事务原子清理，防「文档没了绑定还挂着 docId」脏数据）。
 * @param {number} id 文档 id
 * @returns {Promise<number>} 级联删除的码对条数（确认弹窗文案需要）
 */
export function deleteDocCascade (id) {
  return openDb().then(db => new Promise((resolve, reject) => {
    let removed = 0;
    const tx = db.transaction([DOC_STORE, PAIR_STORE], 'readwrite');
    tx.objectStore(DOC_STORE).delete(id);
    const req = tx.objectStore(PAIR_STORE).index('docId').openCursor(IDBKeyRange.only(id));
    req.onsuccess = () => {
      const cursor = req.result;
      if (cursor) {
        cursor.delete();
        removed++;
        cursor.continue();
      }
    };
    tx.oncomplete = () => resolve(removed);
    tx.onerror = () => reject(tx.error || new Error('删除文档失败'));
    tx.onabort = () => reject(tx.error || new Error('删除文档已中止'));
  }));
}

/* ==================== 码对绑定（pair-bindings 仓库） ==================== */

/**
 * 写入一条码对绑定（产品PVD码 ↔ 油墨追溯码）：
 * 仅同 digitCode 的旧绑定在同一事务内先删除再写入——一个 PVD 码只绑一个油墨追溯码
 * （重绑即覆盖）；油墨追溯码不清，同一油墨码可连续挂多个 PVD（喷油墨后逐件配对，
 * 油墨码扫一次即可连续使用，不因新绑定挤掉旧关系）。
 * @param {object} pair { digitCode, labelCode, docId, docName, createdAt }
 *   docId 为所属绑定文档 id（未选文档存 null，展示「未分组」）；docName 存快照免二次关联
 * @returns {Promise<void>}
 */
export function savePairBinding (pair) {
  const digit = String((pair && pair.digitCode) || '').trim();
  const label = String((pair && pair.labelCode) || '').trim();
  if (!digit || !label) return Promise.reject(new Error('码对绑定的产品PVD码与油墨追溯码均不能为空'));
  return openDb().then(db => new Promise((resolve, reject) => {
    const rec = Object.assign({}, pair, {
      digitCode: digit,
      labelCode: label,
      docId: isValidDocId(pair.docId) ? pair.docId : null,
      docName: String(pair.docName || ''),
      createdAt: pair.createdAt || new Date().toISOString()
    });
    const tx = db.transaction(PAIR_STORE, 'readwrite');
    const store = tx.objectStore(PAIR_STORE);
    const req = store.openCursor();
    req.onsuccess = () => {
      const cursor = req.result;
      if (cursor) {
        const b = cursor.value;
        // 只清同 PVD 码旧关系；油墨码按原样保留大小写（同油墨多 PVD 是合法状态）
        if (String(b.digitCode || '') === digit) cursor.delete();
        cursor.continue();
      } else {
        store.put(rec);
      }
    };
    tx.oncomplete = () => resolve(undefined);
    tx.onerror = () => reject(tx.error || new Error('保存码对绑定失败'));
    tx.onabort = () => reject(tx.error || new Error('保存码对绑定已中止'));
  }));
}

/**
 * 按产品PVD码查码对绑定。
 * @param {string} code 产品PVD码（字母/数字组合，历史数据兼容纯数字）
 * @returns {Promise<object|null>} 码对 { id, digitCode, labelCode, docId, docName, createdAt }；无绑定返回 null
 */
export function findPairByDigit (code) {
  const target = String(code || '').trim();
  if (!target) return Promise.resolve(null);
  return openDb().then(db => new Promise((resolve, reject) => {
    // 索引 get()：命中返回首条（同 PVD 唯一由写入覆盖保证），无命中返回 undefined。
    // 勿改回 openCursor：命中分支若不 continue 也不 resolve，Promise 会永久挂起
    // （曾因此「查到已存在的配对反而挂死」，与 findShipPairByDigit 同款 get 模式）
    const tx = db.transaction(PAIR_STORE, 'readonly');
    const req = tx.objectStore(PAIR_STORE).index('digitCode').get(target);
    req.onsuccess = () => resolve(req.result || null);
    tx.onerror = () => reject(tx.error || new Error('查询码对绑定失败'));
    tx.onabort = () => reject(tx.error || new Error('查询码对绑定已中止'));
  }));
}

/**
 * 按油墨追溯码查码对绑定（反向查询：扫油墨追溯码找产品PVD码）。
 * 油墨追溯码可能含字母，索引存原文、比对统一大写（与 savePairBinding 写入约定一致）。
 * @param {string} code 油墨追溯码
 * @returns {Promise<object|null>} 码对；无绑定返回 null
 */
export function findPairByLabel (code) {
  const target = String(code || '').trim().toUpperCase();
  if (!target) return Promise.resolve(null);
  return openDb().then(db => new Promise((resolve, reject) => {
    // 全仓扫（labelCode 大小写宽松比对，无同口径索引）：命中即 resolve 结束遍历。
    // 勿写「命中后不 continue」——游标停止后 onsuccess 不再触发，Promise 会永久挂起
    // （同 findPairByDigit 教训：查到已存在的配对反而挂死）
    const tx = db.transaction(PAIR_STORE, 'readonly');
    const req = tx.objectStore(PAIR_STORE).openCursor();
    req.onsuccess = () => {
      const cursor = req.result;
      if (!cursor) return resolve(null);
      const b = cursor.value;
      if (String(b.labelCode || '').toUpperCase() === target) return resolve(b);
      cursor.continue();
    };
    tx.onerror = () => reject(tx.error || new Error('查询码对绑定失败'));
    tx.onabort = () => reject(tx.error || new Error('查询码对绑定已中止'));
  }));
}

/**
 * 按油墨追溯码查全部码对绑定（一个油墨码挂多个 PVD：扫一次油墨码列出全部配对产品）。
 * 比对统一大写（与 savePairBinding 写入约定一致），按绑定时间正序（配对先后）排列。
 * @param {string} code 油墨追溯码
 * @returns {Promise<Array<object>>} 码对数组（无绑定返回空数组）
 */
export function findPairsByLabel (code) {
  const target = String(code || '').trim().toUpperCase();
  if (!target) return Promise.resolve([]);
  return openDb().then(db => new Promise((resolve, reject) => {
    const out = [];
    const tx = db.transaction(PAIR_STORE, 'readonly');
    const req = tx.objectStore(PAIR_STORE).openCursor();
    req.onsuccess = () => {
      const cursor = req.result;
      if (cursor) {
        const b = cursor.value;
        if (String(b.labelCode || '').toUpperCase() === target) out.push(b);
        cursor.continue();
      } else {
        out.sort((a, b) => String(a.createdAt || '').localeCompare(String(b.createdAt || '')));
        resolve(out);
      }
    };
    tx.onerror = () => reject(tx.error || new Error('查询码对绑定失败'));
    tx.onabort = () => reject(tx.error || new Error('查询码对绑定已中止'));
  }));
}

/**
 * 批量取一组成员码的码对绑定（聚合码成员成对展示用）：
 * 游标全仓扫一遍在内存按集合匹配（码对量级几百条，单次全扫远快于逐码索引往返）。
 * @param {string[]} codes 成员油墨追溯码数组
 * @returns {Promise<Array<object>>} 命中的码对数组（顺序与库内一致）
 */
export function findPairsByDigits (codes) {
  const set = {};
  (codes || []).forEach(c => {
    const s = String(c || '').trim();
    if (s) set[s] = true;
  });
  return openDb().then(db => new Promise((resolve, reject) => {
    const out = [];
    const tx = db.transaction(PAIR_STORE, 'readonly');
    const req = tx.objectStore(PAIR_STORE).openCursor();
    req.onsuccess = () => {
      const cursor = req.result;
      if (cursor) {
        const b = cursor.value;
        if (b && set[String(b.digitCode || '')]) out.push(b);
        cursor.continue();
      } else {
        resolve(out);
      }
    };
    tx.onerror = () => reject(tx.error || new Error('批量查询码对绑定失败'));
    tx.onabort = () => reject(tx.error || new Error('批量查询码对绑定已中止'));
  }));
}

/**
 * 某文档下的全部码对绑定（文档清单导出与汇总取数用）。
 * @param {number} docId 文档 id
 * @returns {Promise<Array<object>>}
 */
export function findPairsByDoc (docId) {
  if (!isValidDocId(docId)) return Promise.resolve([]);
  return openDb().then(db => new Promise((resolve, reject) => {
    const out = [];
    const tx = db.transaction(PAIR_STORE, 'readonly');
    const req = tx.objectStore(PAIR_STORE).index('docId').openCursor(IDBKeyRange.only(docId));
    req.onsuccess = () => {
      const cursor = req.result;
      if (cursor) {
        out.push(cursor.value);
        cursor.continue();
      } else {
        resolve(out);
      }
    };
    tx.onerror = () => reject(tx.error || new Error('查询文档码对失败'));
    tx.onabort = () => reject(tx.error || new Error('查询文档码对已中止'));
  }));
}

/**
 * 码对绑定列表（按绑定时间倒序，绑定页回看用）。
 * @param {number} [limit] 最多返回条数，缺省 50
 * @returns {Promise<Array<object>>}
 */
export function listPairBindings (limit) {
  const max = typeof limit === 'number' && limit > 0 ? limit : 50;
  return openDb().then(db => new Promise((resolve, reject) => {
    const out = [];
    const tx = db.transaction(PAIR_STORE, 'readonly');
    const req = tx.objectStore(PAIR_STORE).index('createdAt').openCursor(null, 'prev');
    req.onsuccess = () => {
      const cursor = req.result;
      if (cursor) {
        out.push(cursor.value);
        if (out.length >= max) {
          resolve(out.slice(0, max));
          return;
        }
        cursor.continue();
      } else {
        resolve(out);
      }
    };
    tx.onerror = () => reject(tx.error || new Error('读取码对列表失败'));
    tx.onabort = () => reject(tx.error || new Error('读取码对列表已中止'));
  }));
}

/**
 * 删除一条码对绑定。
 * @param {number} id 码对 id
 * @returns {Promise<void>}
 */
export function deletePairBinding (id) {
  return withStore('readwrite', store => store.delete(id), PAIR_STORE).then(() => undefined);
}

/* ==================== 出货直绑（ship-pairs 仓库，产品装箱场景） ==================== */

/**
 * 写入一条出货直绑（1码产品PVD码 ↔ 4码出货码，跳过油墨/聚合环节的装箱绑定）：
 * 同 digitCode 旧绑定在同一事务内先删除再写入——一个 PVD 码同一时间只在一个箱，
 * 重绑即覆盖；同一出货码可装多个 PVD 码，不做出货码侧唯一限制。
 * @param {object} rec { digitCode, shipmentCode, docId, docName, createdAt }
 * @returns {Promise<void>}
 */
export function saveShipPair (rec) {
  const digit = String((rec && rec.digitCode) || '').trim();
  const shipCode = String((rec && rec.shipmentCode) || '').trim();
  if (!digit || !shipCode) {
    return Promise.reject(new Error('出货直绑的产品PVD码与出货码均不能为空'));
  }
  return openDb().then(db => new Promise((resolve, reject) => {
    const record = {
      digitCode: digit,
      shipmentCode: shipCode,
      docId: (rec && rec.docId) || null,
      docName: String((rec && rec.docName) || ''),
      createdAt: (rec && rec.createdAt) || new Date().toISOString()
    };
    const tx = db.transaction(SHIP_PAIR_STORE, 'readwrite');
    const store = tx.objectStore(SHIP_PAIR_STORE);
    const req = store.index('digitCode').openCursor(IDBKeyRange.only(digit));
    req.onsuccess = () => {
      const cursor = req.result;
      if (cursor) {
        cursor.delete(); // 重绑即覆盖：同 PVD 码旧直绑先删（同箱重复绑等价于无操作 + 重写）
        cursor.continue();
      } else {
        store.put(record);
      }
    };
    tx.oncomplete = () => resolve(undefined);
    tx.onerror = () => reject(tx.error || new Error('保存出货直绑失败'));
    tx.onabort = () => reject(tx.error || new Error('保存出货直绑已中止'));
  }));
}

/**
 * 按产品PVD码查出货直绑（扫 1码 → 这个产品装进了哪个箱）。
 * @param {string} code 产品PVD码（字母/数字组合，历史数据兼容纯数字）
 * @returns {Promise<object|null>} 直绑记录；无绑定返回 null
 */
export function findShipPairByDigit (code) {
  const target = String(code || '').trim();
  if (!target) return Promise.resolve(null);
  return openDb().then(db => new Promise((resolve, reject) => {
    const tx = db.transaction(SHIP_PAIR_STORE, 'readonly');
    const req = tx.objectStore(SHIP_PAIR_STORE).index('digitCode').get(target);
    req.onsuccess = () => resolve(req.result || null);
    tx.onerror = () => reject(tx.error || new Error('查询出货直绑失败'));
    tx.onabort = () => reject(tx.error || new Error('查询出货直绑已中止'));
  }));
}

/**
 * 按出货码反查箱内全部直绑产品（扫 4码 → 展开箱内所有产品PVD码）。
 * 出货码大写宽松比对（容错手动输入大小写差异），返回按绑定时间倒序。
 * @param {string} code 出货码
 * @returns {Promise<Array<object>>} 直绑记录数组；无绑定返回空数组
 */
export function findShipPairsByShipment (code) {
  const target = String(code || '').trim().toUpperCase();
  if (!target) return Promise.resolve([]);
  return openDb().then(db => new Promise((resolve, reject) => {
    const out = [];
    const tx = db.transaction(SHIP_PAIR_STORE, 'readonly');
    const req = tx.objectStore(SHIP_PAIR_STORE).openCursor();
    req.onsuccess = () => {
      const cursor = req.result;
      if (cursor) {
        const b = cursor.value;
        if (String(b.shipmentCode || '').toUpperCase() === target) out.push(b);
        cursor.continue();
      } else {
        out.sort((a, b) => String(b.createdAt || '').localeCompare(String(a.createdAt || '')));
        resolve(out);
      }
    };
    tx.onerror = () => reject(tx.error || new Error('反查出货箱产品失败'));
    tx.onabort = () => reject(tx.error || new Error('反查出货箱产品已中止'));
  }));
}

/**
 * 出货直绑列表（按创建时间倒序，码对绑定页直绑清单用）。
 * @param {number} [limit] 最多返回条数，缺省 1000
 * @returns {Promise<Array<object>>}
 */
export function listShipPairBindings (limit) {
  const max = typeof limit === 'number' && limit > 0 ? limit : 1000;
  return openDb().then(db => new Promise((resolve, reject) => {
    const out = [];
    const tx = db.transaction(SHIP_PAIR_STORE, 'readonly');
    const req = tx.objectStore(SHIP_PAIR_STORE).index('createdAt').openCursor(null, 'prev');
    req.onsuccess = () => {
      const cursor = req.result;
      if (cursor) {
        out.push(cursor.value);
        if (out.length >= max) {
          resolve(out.slice(0, max));
          return;
        }
        cursor.continue();
      } else {
        resolve(out);
      }
    };
    tx.onerror = () => reject(tx.error || new Error('读取出货直绑列表失败'));
    tx.onabort = () => reject(tx.error || new Error('读取出货直绑列表已中止'));
  }));
}

/**
 * 删除一条出货直绑（仅删 1↔4 直绑关系，不影响码对绑定）。
 * @param {number} id 直绑 id
 * @returns {Promise<void>}
 */
export function deleteShipPairBinding (id) {
  return withStore('readwrite', store => store.delete(id), SHIP_PAIR_STORE).then(() => undefined);
}
