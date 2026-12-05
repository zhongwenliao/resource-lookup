/**
 * 检测设备 Excel 解析纯函数（生成端与绑定端共用，防止解析规则漂移）
 *
 * 从 QcLabel.vue 抽出的解析管线：SheetJS 读表 → 判定列自动识别（OK/NG 占比）
 * → 以判定列为锚点识别时间/序号/测量列 → 设备/机台列识别（表头关键词）
 * → 行转结构化记录。
 * 标签生成页（QcLabel.vue）与扫码绑定页（CodeBind.vue）必须走同一份实现，
 * 否则同一文件两页解析出的记录不一致，绑定快照与生成数据对不上。
 */
import XLSX from 'xlsx';
import { pad2 } from './qc-code-rules';

/**
 * 读取工作簿第一个 Sheet 为二维数组（header:1，保留原始类型含 Date）。
 * @param {ArrayBuffer} buf 文件二进制
 * @returns {Array<Array>} rows 二维数组，rows[行][列]
 */
export function readSheetRows (buf) {
  const wb = XLSX.read(new Uint8Array(buf), { type: 'array', cellDates: true });
  const ws = wb.Sheets[wb.SheetNames[0]];
  return XLSX.utils.sheet_to_json(ws, { header: 1, raw: true, defval: null });
}

/**
 * 从文件名猜测产品型号：去扩展名 → 去导出时间戳（_2026_9_8 16_26_48）→ 去尾部日期（-3-28）。
 */
export function guessModelFromName (name) {
  return name.replace(/\.[^.]+$/, '')
    .replace(/[-_ ]?\d{4}[_ ]\d.*$/, '')
    .replace(/[-_]\d{1,2}[-_]\d{1,2}$/, '');
}

/**
 * 自动识别判定列：统计每列中 OK/NG 值的个数，取最多的一列。
 * @returns {{ col: number, count: number } | null} 命中列与有效判定值个数；无命中返回 null
 */
export function detectJudgeCol (rows) {
  const maxCol = rows.reduce((m, r) => Math.max(m, r.length), 0);
  let col = -1;
  let count = 0;
  for (let c = 0; c < maxCol; c++) {
    let n = 0;
    rows.forEach(r => {
      const v = r[c];
      if (v !== null && v !== undefined && /^(ok|ng)$/i.test(String(v).trim())) n++;
    });
    if (n > count) {
      count = n;
      col = c;
    }
  }
  return col >= 0 ? { col, count } : null;
}

/**
 * 以判定列为锚点识别其余列：
 *   时间列 —— 判定列左侧，Date 类型占比 > 50%（取最靠近判定列的命中者）
 *   序号列 —— 判定列左侧（跳过时间列），数值且递增比例 > 80%；
 *             单行数据递增无法验证，回退按表头关键词精确匹配识别
 *   测量列 —— 判定列右侧，数值占比 > 80%（全部收集）
 * @param {Array<Array>} rows 原始二维数组
 * @param {number} judgeCol 判定列索引
 * @returns {{ timeCol: number, seqCol: number, measureCols: number[] }} 各列索引，-1 表示未识别
 */
export function detectOtherCols (rows, judgeCol) {
  // 只统计判定列有效的行，排除表头/汇总行等噪声
  const recRows = rows.filter(r => {
    const v = r[judgeCol];
    return v !== null && v !== undefined && /^(ok|ng)$/i.test(String(v).trim());
  });
  const maxCol = rows.reduce((m, r) => Math.max(m, r.length), 0);

  // 时间列：判定列左侧 Date 占比高的列
  let timeCol = -1;
  for (let c = judgeCol - 1; c >= 0; c--) {
    let total = 0;
    let dates = 0;
    recRows.forEach(r => {
      const v = r[c];
      if (v !== null && v !== undefined && String(v).trim() !== '') {
        total++;
        if (v instanceof Date) dates++;
      }
    });
    if (total > recRows.length * 0.5 && dates > total * 0.5) {
      timeCol = c;
      break;
    }
  }

  // 序号列：判定列左侧（跳过时间列）数值且递增
  let seqCol = -1;
  for (let c = judgeCol - 1; c >= 0; c--) {
    if (c === timeCol) continue;
    let nums = 0;
    let inc = 0;
    let pairs = 0;
    let prev = null;
    recRows.forEach(r => {
      const v = r[c];
      if (v !== null && v !== undefined && v !== '' && !isNaN(Number(v))) {
        nums++;
        const n = Number(v);
        if (prev !== null) {
          pairs++;
          if (n > prev) inc++;
        }
        prev = n;
      }
    });
    if (nums > recRows.length * 0.5 && pairs > 0 && inc / pairs > 0.8) {
      seqCol = c;
      break;
    }
  }

  // 单行数据无法用「递增」验证序号列（至少两行才有递增对，pairs 恒为 0）：
  // 回退按表头关键词精确匹配识别。这样设备逐行追加场景下（1 行 → 多行）
  // 序号列识别结果保持同一列，绑定标识（seq 优先）不会因识别翻转而丢行标记
  if (seqCol < 0 && recRows.length < 2) {
    const seqHeaderKeys = ['序号', 'no', 'no.', 'seq', 'index', '#'];
    for (let c = judgeCol - 1; c >= 0; c--) {
      if (c === timeCol) continue;
      for (let r = 0; r < rows.length && r < 5; r++) {
        const v = rows[r][c];
        const s = v === null || v === undefined ? '' : String(v).trim().toLowerCase();
        if (s && seqHeaderKeys.indexOf(s) >= 0) {
          seqCol = c;
          break;
        }
      }
      if (seqCol >= 0) break;
    }
  }

  // 测量列：判定列右侧数值占比 > 80%
  const measureCols = [];
  for (let c = judgeCol + 1; c < maxCol; c++) {
    let total = 0;
    let nums = 0;
    recRows.forEach(r => {
      const v = r[c];
      if (v !== null && v !== undefined && String(v).trim() !== '') {
        total++;
        if (v !== '' && !isNaN(Number(v))) nums++;
      }
    });
    if (total > recRows.length * 0.5 && nums > total * 0.8) measureCols.push(c);
  }

  return { timeCol, seqCol, measureCols };
}

// 设备/机台列表头关键词（小写匹配，中文不受影响）：命中即认为该列标识检测设备
const MACHINE_HEADER_KEYS = ['设备', '机台', '机器', '机号', '测试机', 'machine', 'station', '线体', '产线'];

/**
 * 识别设备/机台列：表头区（前 5 行）单元格文本命中关键词的列，
 * 排除判定/时间/序号/测量等已识别列。只认表头关键词、不做值模式猜测，
 * 避免把型号/备注等文本列误判为设备列；识别不到时由绑定页手动指定整表设备标识。
 * @param {Array<Array>} rows 原始二维数组
 * @param {number} judgeCol 判定列索引
 * @param {number} timeCol 时间列索引（-1 未识别）
 * @param {number} seqCol 序号列索引（-1 未识别）
 * @param {number[]} measureCols 测量列索引数组
 * @returns {number} 设备列索引，-1 表示未识别
 */
export function detectMachineCol (rows, judgeCol, timeCol, seqCol, measureCols) {
  const skip = {};
  skip[judgeCol] = true;
  if (timeCol >= 0) skip[timeCol] = true;
  if (seqCol >= 0) skip[seqCol] = true;
  (measureCols || []).forEach(c => { skip[c] = true; });
  const maxCol = rows.reduce((m, r) => Math.max(m, r.length), 0);
  const headRows = rows.slice(0, 5); // 表头区：检测设备导出的表头一般在前几行
  for (let c = 0; c < maxCol; c++) {
    if (skip[c]) continue;
    for (let r = 0; r < headRows.length; r++) {
      const v = headRows[r][c];
      const s = v === null || v === undefined ? '' : String(v).trim().toLowerCase();
      if (s && MACHINE_HEADER_KEYS.some(k => s.indexOf(k) >= 0)) return c;
    }
  }
  return -1;
}

/** 时间格式化为 'YYYY-MM-DD HH:mm:ss'，兼容 Date 对象与 Excel 日期序列号 */
export function formatTimeVal (v) {
  if (v instanceof Date) {
    return v.getFullYear() + '-' + pad2(v.getMonth() + 1) + '-' + pad2(v.getDate()) + ' ' +
      pad2(v.getHours()) + ':' + pad2(v.getMinutes()) + ':' + pad2(v.getSeconds());
  }
  if (typeof v === 'number') {
    const d = XLSX.SSF.parse_date_code(v);
    if (d) {
      return d.y + '-' + pad2(d.m) + '-' + pad2(d.d) + ' ' + pad2(d.H) + ':' + pad2(d.M) + ':' + pad2(d.S);
    }
  }
  return v === null || v === undefined ? '' : String(v);
}

/** 测量值格式化：数值统一保留 3 位小数，非数值原样输出 */
export function formatMeasureVal (v) {
  if (v === null || v === undefined || v === '') return '';
  const n = Number(v);
  return isNaN(n) ? String(v) : n.toFixed(3);
}

/**
 * 按列映射把原始行转为结构化记录，并汇总统计数字。
 * @param {Array<Array>} rows 原始二维数组
 * @param {{ judgeCol: number, timeCol?: number, seqCol?: number, measureCols?: number[], machineCol?: number }} mapping 列映射
 * @returns {{ records: Array<{seq,time,judge,measures,machine}>, stats: { total, ok, ng } }}
 *   machine 为该行的设备/机台标识（表格自带设备列时按行取值，未识别设备列为空串）
 */
export function buildRecords (rows, mapping) {
  const { judgeCol, timeCol, seqCol, measureCols, machineCol } = Object.assign(
    { timeCol: -1, seqCol: -1, measureCols: [], machineCol: -1 }, mapping);
  const records = [];
  rows.forEach(r => {
    const v = r[judgeCol];
    if (v === null || v === undefined) return;
    const judge = String(v).trim().toUpperCase();
    if (judge !== 'OK' && judge !== 'NG') return; // 跳过表头/噪声行
    // 序号：去掉 Excel 数值化带来的尾部 .0
    let seq = '';
    if (seqCol >= 0) {
      const sv = r[seqCol];
      seq = sv === null || sv === undefined ? '' : String(sv).replace(/\.0+$/, '');
    }
    const time = timeCol >= 0 ? formatTimeVal(r[timeCol]) : '';
    const measures = measureCols.map(c => formatMeasureVal(r[c]));
    // 设备/机台标识：多台设备混在同一文件时逐行区分（1号机/2号机各测各的行）
    const machine = machineCol >= 0 && r[machineCol] !== null && r[machineCol] !== undefined
      ? String(r[machineCol]).trim() : '';
    records.push({ seq, time, judge, measures, machine });
  });
  const ok = records.filter(r => r.judge === 'OK').length;
  return { records, stats: { total: records.length, ok, ng: records.length - ok } };
}

/**
 * 识别表头行（0 起）：连续两行内容重合度高的视为表头与数据交界（列位置特征相同的两行，
 * 如「序号 时间 判定 …」连排两遍的设备导出表头）；否则回退首行是否为文本（非数值/日期）判定。
 * 识别结果只用于无判定列时的数据行切分，不影响有判定列的正常识别路径。
 * @param {Array<Array>} rows 原始二维数组
 * @returns {number} 数据起始行索引（表头行数）
 */
export function detectHeaderRows (rows) {
  if (!rows.length) return 0;
  const nonEmpty = r => r.filter(v => v !== null && v !== undefined && String(v).trim() !== '');
  const first = nonEmpty(rows[0]);
  if (!first.length) return 0;
  // 首行为数值/日期为主的行：没有表头，直接是数据
  const isDataLike = first.filter(v => v instanceof Date || !isNaN(Number(v))).length > first.length / 2;
  if (isDataLike) return 0;
  // 连续两行重合检测：第 r 行与第 r+1 行在相同列位置都有内容且互不相同（表头连排两遍时
  // 中文表头与单位行同列异值），且两行内容重合度高（同列同值视为同列含义）
  for (let r = 0; r < Math.min(rows.length - 1, 10); r++) {
    const a = nonEmpty(rows[r]);
    const b = nonEmpty(rows[r + 1]);
    if (!a.length || !b.length) continue;
    let samePos = 0;
    const minLen = Math.max(a.length, b.length);
    let diff = 0;
    for (let c = 0; c < Math.max(rows[r].length, rows[r + 1].length); c++) {
      const va = rows[r][c] === null || rows[r][c] === undefined ? '' : String(rows[r][c]).trim();
      const vb = rows[r + 1][c] === null || rows[r + 1][c] === undefined ? '' : String(rows[r + 1][c]).trim();
      if (va && vb) {
        samePos++;
        if (va !== vb) diff++;
      }
    }
    // 两行在多数列上都有值且多数同列异值：r 是表头、r+1 是数据开始
    if (samePos >= minLen * 0.5 && diff >= samePos * 0.5) return r + 1;
    // 两行同列同值为主：可能是重复表头，跳过继续找数据行
  }
  // 无连排表头特征：首行是文本即表头（1 行）
  return 1;
}

/**
 * 无判定列降级解析：有内容的行全部导入，判定一律视为 OK（无判定数据即默认合格，
 * 绑定/生成链路无需改动）。列识别以数据行为样本：
 *   时间列 —— Date 或可解析为日期的文本占比 > 50%（整表范围）
 *   序号列 —— 数值且递增占比 > 80%，回退表头关键词
 *   测量列 —— 数值占比 > 80%
 * @param {Array<Array>} rows 原始二维数组
 * @returns {{ records, stats, judgeCol: -1, timeCol, seqCol, measureCols, headerRows }}
 */
export function buildRecordsNoJudge (rows) {
  const headerRows = detectHeaderRows(rows);
  const dataRows = rows.slice(headerRows).filter(r => {
    // 空行过滤：全空或全为空白字符的行不算记录
    return r.some(v => v !== null && v !== undefined && String(v).trim() !== '');
  });
  const maxCol = rows.reduce((m, r) => Math.max(m, r.length), 0);

  // 时间列：Date 类型或「日期文本」（yyyy-mm-dd / yyyy/m/d 等）占比 > 50%
  let timeCol = -1;
  for (let c = 0; c < maxCol; c++) {
    let total = 0;
    let dates = 0;
    dataRows.forEach(r => {
      const v = r[c];
      if (v === null || v === undefined || String(v).trim() === '') return;
      total++;
      if (v instanceof Date || (typeof v === 'string' && /^\s*\d{4}[-/]\d{1,2}[-/]\d{1,2}/.test(v))) dates++;
    });
    if (total > dataRows.length * 0.5 && dates > total * 0.5) {
      timeCol = c;
      break;
    }
  }

  // 序号列：数值且递增（与 detectOtherCols 同规则，样本换成 dataRows）
  let seqCol = -1;
  for (let c = 0; c < maxCol; c++) {
    if (c === timeCol) continue;
    let nums = 0;
    let inc = 0;
    let pairs = 0;
    let prev = null;
    dataRows.forEach(r => {
      const v = r[c];
      if (v !== null && v !== undefined && v !== '' && !isNaN(Number(v))) {
        nums++;
        const n = Number(v);
        if (prev !== null) {
          pairs++;
          if (n > prev) inc++;
        }
        prev = n;
      }
    });
    if (nums > dataRows.length * 0.5 && pairs > 0 && inc / pairs > 0.8) {
      seqCol = c;
      break;
    }
  }

  // 单行数据回退表头关键词识别序号列（与 detectOtherCols 同规则）
  if (seqCol < 0 && dataRows.length < 2) {
    const seqHeaderKeys = ['序号', 'no', 'no.', 'seq', 'index', '#'];
    for (let c = 0; c < maxCol; c++) {
      if (c === timeCol) continue;
      for (let r = 0; r < headerRows; r++) {
        const v = rows[r][c];
        const s = v === null || v === undefined ? '' : String(v).trim().toLowerCase();
        if (s && seqHeaderKeys.indexOf(s) >= 0) {
          seqCol = c;
          break;
        }
      }
      if (seqCol < 0) {
        // 表头区没命中：首行同列文本即表头时也允许用首行文本判定
        const f = rows[0] && rows[0][c];
        const s = f === null || f === undefined ? '' : String(f).trim().toLowerCase();
        if (s && seqHeaderKeys.indexOf(s) >= 0) seqCol = c;
      }
      if (seqCol >= 0) break;
    }
  }

  // 测量列：数值占比 > 80%（排除时间/序号列）
  const measureCols = [];
  for (let c = 0; c < maxCol; c++) {
    if (c === timeCol || c === seqCol) continue;
    let total = 0;
    let nums = 0;
    dataRows.forEach(r => {
      const v = r[c];
      if (v !== null && v !== undefined && String(v).trim() !== '') {
        total++;
        if (!isNaN(Number(v))) nums++;
      }
    });
    if (total > dataRows.length * 0.5 && nums > total * 0.8) measureCols.push(c);
  }

  // 行转记录：判定一律 OK（无判定数据即默认合格）
  const records = dataRows.map((r, i) => {
    let seq = '';
    if (seqCol >= 0) {
      const sv = r[seqCol];
      seq = sv === null || sv === undefined ? '' : String(sv).replace(/\.0+$/, '');
    } else {
      seq = String(i + 1); // 无序号列时按导入顺序编号，绑定页行标识仍稳定
    }
    const time = timeCol >= 0 ? formatTimeVal(r[timeCol]) : '';
    const measures = measureCols.map(c => formatMeasureVal(r[c]));
    return { seq, time, judge: 'OK', measures, machine: '' };
  });
  return {
    records,
    stats: { total: records.length, ok: records.length, ng: 0 },
    judgeCol: -1,
    timeCol,
    seqCol,
    measureCols,
    headerRows
  };
}

/**
 * 一站式解析：文件二进制 → 列识别 → 结构化记录（绑定页直接消费）。
 * @param {ArrayBuffer} buf 文件二进制
 * @param {string} name 文件名（型号猜测用）
 * @returns {{ rows, fileName, model, judgeCol, timeCol, seqCol, measureCols, machineCol, records, stats, noJudge }}
 *   machineCol 为设备/机台列索引（-1 未识别，绑定页以整表手动标识兜底）；
 *   noJudge 为 true 表示表格无 OK/NG 判定列（降级导入：有内容的行全部视为 OK）
 * @throws {Error} 表格完全无内容（空表）或工作簿解析失败
 */
export function parseQcExcel (buf, name) {
  const rows = readSheetRows(buf);
  const hit = detectJudgeCol(rows);
  // 无判定列降级：有内容的行全部导入、判定视为 OK——用户表格千差万别，
  // 「没有 OK/NG 就拒绝」会把无判定列的简单表格挡在门外，与「有字符就能导入」需求冲突
  if (!hit) {
    const fallback = buildRecordsNoJudge(rows);
    if (!fallback.records.length) {
      throw new Error('表格无有效数据行，请确认文件内容非空');
    }
    return Object.assign({
      rows,
      fileName: name,
      model: guessModelFromName(name),
      machineCol: -1,
      noJudge: true
    }, fallback, { headerRows: undefined });
  }
  const others = detectOtherCols(rows, hit.col);
  const machineCol = detectMachineCol(rows, hit.col, others.timeCol, others.seqCol, others.measureCols);
  const built = buildRecords(rows, Object.assign({ judgeCol: hit.col, machineCol }, others));
  return Object.assign({
    rows,
    fileName: name,
    model: guessModelFromName(name),
    machineCol
  }, others, { judgeCol: hit.col }, built);
}
