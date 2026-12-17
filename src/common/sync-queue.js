/**
 * 绑定关系同步队列（渲染进程共享层，PairBind 写入点投递；历史消费者 CodeBind 已下线）
 *
 * 设计（见 openspec/changes/sync-bindings-to-server/design.md）：
 * - 本机 IndexedDB 仍是第一写入目标，落库成功后调用 queueBinding() 投递（不 await 不阻塞）
 * - 队列持久化在 localStorage（qc-sync-queue）：断电/重启不丢待上传记录
 * - flush 调度：入队即触发 + 30s 定时 + beforeunload 兜底；批量 200 条/次
 * - 失败指数退避重试（30s→1m→5m→15m 封顶），后台恢复后自动补传
 * - 上限 5000 条防爆内存：超限丢弃最旧并计数，状态条提示人工处理
 * - 浏览器 dev 模式（无 window.electronAPI）判空降级：队列照常入队但不上传（空转），
 *   不报错不影响本机功能
 *
 * 记录结构：{ uuid, kind, data, clientId, clientAt }
 *   uuid = clientId-时间戳-随机：服务器幂等键；clientId 复用授权机器码
 *   kind 事件语义见 server/server.js KIND_TABLE（*-delete 为删除事件）
 */

const QUEUE_KEY = 'qc-sync-queue';
const QUEUE_LIMIT = 5000;
const BATCH_SIZE = 200;
const FLUSH_INTERVAL = 30 * 1000;
// 重试退避序列（毫秒）：连续失败次数决定下次 flush 延迟
const BACKOFF_MS = [30 * 1000, 60 * 1000, 5 * 60 * 1000, 15 * 60 * 1000];

// 模块级单例状态（多页面共享同一份内存队列，localStorage 做跨页/跨启动兜底）
let queue = null;
let clientId = '';
let flushing = false;
let failCount = 0;
let backoffTimer = null;
let periodTimer = null;
let lastResult = ''; // 最近一次 flush 结果描述（状态条展示）
let droppedCount = 0; // 超限丢弃累计（提示人工处理）

/** 读取队列（首次从 localStorage 恢复；解析失败按空队处理，丢历史不丢新数据） */
function loadQueue () {
  if (queue) return queue;
  try {
    const raw = window.localStorage.getItem(QUEUE_KEY);
    const arr = raw ? JSON.parse(raw) : [];
    queue = Array.isArray(arr) ? arr.filter(ev => ev && ev.uuid && ev.kind) : [];
  } catch (e) {
    queue = [];
  }
  return queue;
}

function saveQueue () {
  try {
    window.localStorage.setItem(QUEUE_KEY, JSON.stringify(queue));
  } catch (e) { /* 存储满等异常：内存队列仍在，仅重启后可能回退 */ }
}

/** 生成记录：uuid = clientId-时间戳-随机（服务器按 uuid 幂等去重） */
function buildEvent (kind, data) {
  const uuid = clientId + '-' + Date.now() + '-' + Math.random().toString(36).slice(2, 8);
  return {
    uuid: uuid,
    kind: kind,
    data: data || {},
    clientId: clientId,
    clientAt: new Date().toISOString()
  };
}

/** 初始化：取机器码（经 sync:get-config），启动 30s 定时与 beforeunload 兜底 */
function ensureStarted () {
  if (periodTimer) return;
  if (!(window.electronAPI && window.electronAPI.postSync)) return; // 浏览器模式：不启动上传
  periodTimer = setInterval(() => { flush(); }, FLUSH_INTERVAL);
  window.addEventListener('beforeunload', () => { flush(); });
  if (window.electronAPI && window.electronAPI.getSyncConfig) {
    window.electronAPI.getSyncConfig().then(res => {
      if (res && res.ok) clientId = res.clientId || '';
    }).catch(() => {});
  }
}

/**
 * 投递一条绑定事件（业务页在 IndexedDB 落库成功后调用，同步返回立即出结果）。
 * 未配置 clientId 时仍入队（uuid 无前缀也可幂等），下轮 flush 前补齐即可。
 */
function queueBinding (kind, data) {
  const q = loadQueue();
  q.push(buildEvent(kind, data));
  // 超限丢弃最旧：极端断网数月场景防爆内存，丢弃计数供状态条提示
  if (q.length > QUEUE_LIMIT) {
    const drop = q.length - QUEUE_LIMIT;
    q.splice(0, drop);
    droppedCount += drop;
  }
  saveQueue();
  ensureStarted();
  // 入队即尝试 flush（不 await）：服务器可达时秒级同步，不可达走退避
  flush();
}

/**
 * 批量上传：取队头 ≤200 条一次性上报；成功按 uuid 出队（服务端幂等，重复上报无副作用）。
 * 单条服务端失败（failed 数组）也视为已接收——服务端已落库或确认无效，重试无意义。
 */
function flush () {
  if (flushing) return;
  const q = loadQueue();
  if (!q.length) return;
  if (!(window.electronAPI && window.electronAPI.postSync)) return;
  // 未配置服务器地址：主进程会返回 ok:false，但为免每 30s 空转报错，直接跳过
  flushing = true;
  const batch = q.slice(0, BATCH_SIZE);
  window.electronAPI.postSync(batch).then(res => {
    flushing = false;
    if (res && res.ok) {
      // 成功：按本批 uuid 出队（flush 期间可能有新入队，按 uuid 精确移除防误删新记录）
      const done = {};
      batch.forEach(ev => { done[ev.uuid] = true; });
      const rest = loadQueue().filter(ev => !done[ev.uuid]);
      queue = rest;
      saveQueue();
      failCount = 0;
      lastResult = '已同步 ' + batch.length + ' 条（' + new Date().toLocaleTimeString() + '）';
      // 队列还有积压：立即续传下一批
      if (loadQueue().length) flush();
    } else {
      scheduleRetry((res && res.error) || '上报失败');
    }
  }).catch(e => {
    flushing = false;
    scheduleRetry(e && e.message ? e.message : '上报异常');
  });
}

/** 失败退避：按连续失败次数取延迟，到点重试（期间新入队记录一起等下一轮） */
function scheduleRetry (errText) {
  failCount++;
  lastResult = '同步失败（第 ' + failCount + ' 次）: ' + errText;
  const delay = BACKOFF_MS[Math.min(failCount - 1, BACKOFF_MS.length - 1)];
  if (backoffTimer) clearTimeout(backoffTimer);
  backoffTimer = setTimeout(() => {
    backoffTimer = null;
    flush();
  }, delay);
}

/** 状态查询（码对绑定页状态条用）：快照式返回当前队列与最近结果 */
function getQueueState () {
  return {
    pending: loadQueue().length,
    droppedCount: droppedCount,
    lastResult: lastResult,
    clientId: clientId
  };
}

export { queueBinding, flush, getQueueState };
