/**
 * 授权状态管理(依赖 Electron app,主进程使用)
 *
 * 状态文件:{userData}/license.json,记录:
 *   firstRun   首次启动时间戳(试用期起点)
 *   lastSeen   最近一次启动时间戳(防时钟回拨:当前时间早于它则按它算)
 *   activated  是否已激活
 *   licenseCode 已验证的授权码(每次启动重新校验,防止直接改文件伪造)
 *   sig        以上字段的 HMAC 签名(手改任何字段即失配 → 判定篡改,要求激活)
 *
 * 状态流转:
 *   首次启动 → trial(3 天)→ expired(需授权码激活)→ activated
 *   激活临时授权码(T+到期日 前缀)→ activated,到期日当天 24:00 后自动转 expired
 *   文件被篡改 → expired(需授权码激活)
 *
 * 已知局限(离线授权固有):删除整个 license.json 可重置试用;
 * 如需更严格可在注册表存第二份交叉校验,或接入在线验证服务。
 */
const fs = require('fs');
const path = require('path');
const { app } = require('electron');
const { getMachineCode, isValidLicense, signPayload, parseTempLicenseCode, tempExpiryEndMs } = require('./license-core');

// 试用期天数
const TRIAL_DAYS = 3;
const DAY_MS = 24 * 60 * 60 * 1000;

function licenseFile () {
  return path.join(app.getPath('userData'), 'license.json');
}

/** YYYYMMDD → YYYY-MM-DD(提示文本用) */
function ymdText (ymd) {
  return ymd.slice(0, 4) + '-' + ymd.slice(4, 6) + '-' + ymd.slice(6, 8);
}

/** 临时授权码到期日(YYYYMMDD)转本地 Date(当天 0 点,仅用于展示) */
function ymdToDate (ymd) {
  return new Date(parseInt(ymd.slice(0, 4), 10), parseInt(ymd.slice(4, 6), 10) - 1, parseInt(ymd.slice(6, 8), 10));
}

/**
 * 读取并校验状态文件:
 *   无文件 → {}(首次启动)
 *   签名有效 → 完整状态
 *   有文件但签名失配 → { tampered: true }(被篡改/损坏)
 */
function readStore () {
  try {
    const obj = JSON.parse(fs.readFileSync(licenseFile(), 'utf8'));
    if (!obj || typeof obj !== 'object') return {};
    const payload = {
      firstRun: obj.firstRun,
      lastSeen: obj.lastSeen,
      activated: !!obj.activated,
      licenseCode: obj.licenseCode || ''
    };
    if (obj.sig && signPayload(payload) === obj.sig) return payload;
    return { tampered: true };
  } catch (e) {
    return {}; // 文件不存在(首次启动)或 JSON 解析失败
  }
}

function writeStore (data) {
  const payload = {
    firstRun: data.firstRun,
    lastSeen: data.lastSeen,
    activated: !!data.activated,
    licenseCode: data.licenseCode || ''
  };
  const sig = signPayload(payload);
  fs.writeFileSync(licenseFile(), JSON.stringify(Object.assign({ sig }, payload), null, 2), 'utf8');
}

/**
 * 获取当前授权状态(每次启动调用;同时落盘 firstRun / lastSeen)
 * 返回:
 *   { status: 'activated', machineCode, licenseExpiry? }
 *     licenseExpiry 仅临时授权码存在:到期日(当天 24:00 失效)
 *   { status: 'trial', machineCode, daysLeft, trialEndDate }
 *   { status: 'expired', machineCode, trialEndDate?, tampered?, tempExpired? }
 *     tempExpired 为真表示此前激活的临时授权码已到期(区别于试用期结束)
 */
function getState () {
  const store = readStore();
  const machineCode = getMachineCode();
  const now = Date.now();

  // 状态文件被篡改/损坏:直接要求激活(正常使用不会手改此文件)
  if (store.tampered) {
    return { status: 'expired', machineCode, tampered: true };
  }

  // 防时钟回拨:系统时间早于上次记录,则按上次时间计算(回拨无法延长试用/临时授权)
  const effectiveNow = Math.max(now, store.lastSeen || 0);

  // 已激活:重新校验授权码与机器码仍匹配(防止改文件伪造 activated 标记)
  if (store.activated && isValidLicense(store.licenseCode, machineCode)) {
    const expiryYmd = parseTempLicenseCode(store.licenseCode);
    if (expiryYmd) {
      // 临时授权码:到期日当天 24:00 后即使签名正确也判过期;
      // 激活期间持续落盘 lastSeen,回拨时钟无法延长有效期
      if (effectiveNow >= tempExpiryEndMs(expiryYmd)) {
        return { status: 'expired', machineCode, tempExpired: true, licenseExpiry: ymdToDate(expiryYmd) };
      }
      store.lastSeen = effectiveNow;
      writeStore(store);
      return { status: 'activated', machineCode, licenseExpiry: ymdToDate(expiryYmd) };
    }
    return { status: 'activated', machineCode };
  }

  // 防 firstRun 篡改到未来:firstRun 不得晚于 effectiveNow,晚则重置(签名机制下已难发生,双保险)
  if (!store.firstRun || store.firstRun > effectiveNow) store.firstRun = effectiveNow;
  store.lastSeen = effectiveNow;
  writeStore(store);

  const trialEnd = store.firstRun + TRIAL_DAYS * DAY_MS;
  if (effectiveNow >= trialEnd) {
    return { status: 'expired', machineCode, trialEndDate: new Date(trialEnd) };
  }
  const daysLeft = Math.max(0, Math.ceil((trialEnd - effectiveNow) / DAY_MS));
  return { status: 'trial', machineCode, daysLeft, trialEndDate: new Date(trialEnd) };
}

/**
 * 激活:校验授权码,通过则落盘(带签名)
 * 返回 { ok: true } 或 { ok: false, error }
 */
function activate (code) {
  const machineCode = getMachineCode();
  const trimmed = code ? String(code).trim().toUpperCase() : '';
  if (!trimmed) {
    return { ok: false, error: '请输入授权码' };
  }
  if (!isValidLicense(trimmed, machineCode)) {
    return { ok: false, error: '授权码无效:授权码与机器码绑定,请核对后重试' };
  }
  // 临时授权码:签名正确但到期日已过时拒绝激活,避免"激活即过期"的困惑
  const expiryYmd = parseTempLicenseCode(trimmed);
  if (expiryYmd && Date.now() >= tempExpiryEndMs(expiryYmd)) {
    return { ok: false, error: '临时授权码已过期(有效期至 ' + ymdText(expiryYmd) + '),请向软件提供方索取新的授权码' };
  }
  const store = readStore();
  // 文件被篡改过也不影响激活:激活即以当前时间为 lastSeen 重新起算落盘
  const now = Date.now();
  writeStore({
    firstRun: store.firstRun || now,
    lastSeen: Math.max(now, store.lastSeen || 0),
    activated: true,
    licenseCode: trimmed
  });
  return { ok: true };
}

module.exports = { getState, activate, TRIAL_DAYS };
