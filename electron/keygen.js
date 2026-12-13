/**
 * 注册机(软件提供方使用,不随功能流程运行)
 *
 * 用法:
 *   node electron/keygen.js <机器码>                    永久授权码
 *   node electron/keygen.js <机器码> --days 3           临时授权码:N 天后到期(到期日当天 24:00 失效)
 *   node electron/keygen.js <机器码> --until 20261211   临时授权码:指定到期日
 *   省略机器码 → 自动取本机机器码(为当前这台电脑生成时最方便)
 *
 * 临时授权码以 T+到期日 开头,到期日明文可见;签名与到期日绑定,手改日期即失配。
 * 远程客户的机器码在应用「试用提示条 / 激活界面」中展示,用户复制发给你。
 *
 * 注意:密钥在 electron/license-core.js 的 SECRET 中,与打包进应用的必须一致。
 */
const { getMachineCode, computeLicenseCode, computeTempLicenseCode } = require('./license-core');

function pad (n) { return (n < 10 ? '0' + n : '' + n); }

/** 本地日期 → YYYYMMDD(到期日按签发方本地时区计算,与主进程校验时区一致) */
function fmtYmd (d) {
  return '' + d.getFullYear() + pad(d.getMonth() + 1) + pad(d.getDate());
}

/** YYYYMMDD → YYYY-MM-DD(输出展示用) */
function ymdText (ymd) {
  return ymd.slice(0, 4) + '-' + ymd.slice(4, 6) + '-' + ymd.slice(6, 8);
}

// 解析参数:位置参数为机器码(可省),--days/--until 各带一个值
let machineArg = '';
let daysArg = '';
let untilArg = '';
for (let i = 2; i < process.argv.length; i++) {
  const a = process.argv[i];
  if (a === '--days' || a === '--until') {
    if (a === '--days') daysArg = process.argv[i + 1] || '';
    else untilArg = process.argv[i + 1] || '';
    i++;
  } else {
    machineArg = a;
  }
}

// 完全无参数才打印用法；只给机器码 = 永久授权码（--days/--until 才是临时码）
if (!machineArg && !daysArg && !untilArg) {
  console.log('用法: node electron/keygen.js [机器码] [--days 天数 | --until YYYYMMDD]');
  console.log('示例: node electron/keygen.js A1B2-C3D4-E5F6-0718 --days 3   (3 天临时码)');
  console.log('      node electron/keygen.js --days 3                      (省略机器码 = 为本机生成)');
  console.log('      node electron/keygen.js A1B2-C3D4-E5F6-0718           (只给机器码 = 永久授权码)');
  process.exit(1);
}

// 机器码格式固定为 XXXX-XXXX-XXXX-XXXX,不匹配时提示(复制错/漏段是最常见失误)
const machineCode = (machineArg || getMachineCode()).toUpperCase();
if (machineArg && !/^[A-Z0-9]{4}(-[A-Z0-9]{4}){3}$/.test(machineCode)) {
  console.log('警告: 机器码格式应为 XXXX-XXXX-XXXX-XXXX,当前输入 "' + machineCode + '" 可能不正确');
}

let code = '';
let note = '';

if (daysArg) {
  // 到期日 = 今天 + N 天:本地日期直接加天数,避免时区换算偏差
  const days = parseInt(daysArg, 10);
  if (!(days > 0)) {
    console.log('--days 需为正整数,如 --days 3');
    process.exit(1);
  }
  const now = new Date();
  const expiry = new Date(now.getFullYear(), now.getMonth(), now.getDate() + days);
  const ymd = fmtYmd(expiry);
  code = computeTempLicenseCode(machineCode, ymd);
  note = '临时授权码,有效期至 ' + ymdText(ymd) + ' 当天 24:00';
} else if (untilArg) {
  const ymd = String(untilArg).replace(/[^0-9]/g, '');
  if (!/^\d{8}$/.test(ymd)) {
    console.log('--until 需为 8 位日期,如 --until 20261211');
    process.exit(1);
  }
  code = computeTempLicenseCode(machineCode, ymd);
  note = '临时授权码,有效期至 ' + ymdText(ymd) + ' 当天 24:00';
} else {
  // 只给机器码(或仅省略临时参数):永久授权码
  code = computeLicenseCode(machineCode);
  note = '永久授权码';
}

if (!machineArg && !daysArg && !untilArg) {
  // 为本机且未指定临时参数时顺带给出永久码,方便对照/改发永久授权
  note += '\n永久码: ' + computeLicenseCode(machineCode);
}

console.log('机器码: ' + machineCode + (machineArg ? '' : '(本机)'));
console.log('授权码: ' + code);
console.log('说明: ' + note);
