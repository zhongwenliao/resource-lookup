<template>
  <demo-page
    title="二维码溯源查询"
    description="粘贴/输入或摄像头扫描二维码内容，关联检索本机数据库：扫码绑定记录、出货码展开（箱内全部产品PVD码）、码对绑定（产品PVD码 ↔ 油墨追溯码）、产品码所在出货箱反查，再回退明文文本 / 编码规则解析。全程离线、不依赖服务器；查询成功的记录在本机离线留存，可随时回看。">
    <!-- ==================== 区块 1：码值输入 ==================== -->
    <demo-block :index="1" title="码值输入"
      description="支持单行编码规则码、多行明文码；可调用摄像头实时扫码，也支持扫码枪（键盘模式）即扫即查。">
      <el-input v-model="inputText" type="textarea" :rows="6" class="code-input"
        placeholder="粘贴或输入码内容：编码规则码（如 KBWKV3-3QHYX691400001）、明文（型号:/序号:/…）、出货码或产品PVD码/油墨追溯码"></el-input>
      <div class="action-bar">
        <el-button type="primary" size="small" @click="doQuery">查 询</el-button>
        <el-button type="success" size="small" plain icon="el-icon-camera" @click="openScan">摄像头扫码</el-button>
        <span class="action-tip">扫码枪即扫即查（系统输入法需为英文）；无法识别的内容会给出原因，不会误报为某种模式</span>
      </div>
    </demo-block>

    <!-- ==================== 区块 2：解析结果 ==================== -->
    <demo-block v-if="result" :index="2" title="解析结果">
      <div class="mode-bar">
        <el-tag :type="modeTagType" size="small">{{ modeLabel }}</el-tag>
        <span v-if="result.cached" class="cache-flag">来自本机缓存</span>
        <span v-if="result.data && result.data.fromServer" class="server-flag">来自后台（其他机器绑定）</span>
        <span v-if="result.mode === 'rule' && result.data.prefixAmbiguous" class="guess-flag">项目/组件为推断结果</span>
      </div>
      <pre class="raw-code">{{ inputText }}</pre>

      <!-- 无法识别：原因 + 保留原始输入 -->
      <div v-if="result.mode === 'unknown'" class="unknown-box">
        <i class="el-icon-warning"></i> {{ result.error }}
      </div>

      <!-- 出货码直绑箱命中：展开箱内全部产品PVD码（产品码直接绑出货码） -->
      <template v-else-if="result.mode === 'shipbox'">
        <div class="agg-head">
          <i class="el-icon-truck"></i>
          <b>出货码 {{ result.data.shipmentCode }}</b>
          <span class="agg-sub">箱内共 {{ shipBoxMembers.length }} 件产品 · 首绑于 {{ result.data.firstBoundAt }}</span>
        </div>
        <el-table :data="shipBoxMembers" size="mini" border class="agg-table">
          <el-table-column type="index" label="序号" width="70" align="center" />
          <el-table-column label="产品PVD码（1码）" min-width="150">
            <template slot-scope="{ row }">{{ row.digitCode }}</template>
          </el-table-column>
          <el-table-column label="油墨追溯码（2码）" min-width="180">
            <template slot-scope="{ row }">
              <span v-if="row.pair" :title="row.pair.labelCode">{{ row.pair.labelCode }}</span>
              <span v-else class="pair-none">未配对油墨追溯码</span>
            </template>
          </el-table-column>
          <el-table-column label="所属文档" width="180">
            <template slot-scope="{ row }">{{ row.docName || '未分组' }}</template>
          </el-table-column>
          <el-table-column label="装箱时间" width="170">
            <template slot-scope="{ row }">{{ row.createdAt }}</template>
          </el-table-column>
        </el-table>
        <p class="bind-source">
          出货直绑管理：
          <router-link to="/pair" class="bind-manage-link">码对绑定</router-link>
        </p>
      </template>

      <!-- 码对绑定命中：产品PVD码 ↔ 油墨追溯码绑定（双向查询）+ 所在出货箱反查；
           一个油墨码挂多个 PVD 时以表格列出全部配对产品 -->
      <template v-else-if="result.mode === 'pair'">
        <template v-if="result.data.labelPairs && result.data.labelPairs.length">
          <p class="multi-pair-tip">该油墨追溯码已配对 {{ result.data.labelPairs.length }} 个产品：</p>
          <el-table :data="result.data.labelPairs" size="mini" border class="multi-pair-table">
            <el-table-column type="index" label="#" width="50" align="center" />
            <el-table-column prop="digitCode" label="产品PVD码" min-width="150" />
            <el-table-column prop="createdAt" label="配对时间" width="170" />
            <el-table-column label="所在出货箱" min-width="120">
              <template slot-scope="{ row }">
                <span v-if="row.shipBox">{{ row.shipBox.shipmentCode }}</span>
                <span v-else class="no-related">未装箱</span>
              </template>
            </el-table-column>
          </el-table>
          <p class="bind-source">
            本次扫描的是油墨追溯码（反向查到全部配对产品）；码对管理：
            <router-link to="/pair" class="bind-manage-link">码对绑定</router-link>
          </p>
        </template>
        <template v-else-if="result.data.pair">
          <div class="record-grid">
            <div class="record-cell"><span class="k">产品PVD码</span><span class="v">{{ result.data.pair.digitCode || '-' }}</span></div>
            <div class="record-cell"><span class="k">油墨追溯码</span><span class="v">{{ result.data.pair.labelCode || '-' }}</span></div>
            <div class="record-cell"><span class="k">所属文档</span><span class="v">{{ result.data.pair.docName || '未分组' }}</span></div>
            <div class="record-cell"><span class="k">绑定时间</span><span class="v">{{ result.data.pair.createdAt || '-' }}</span></div>
          </div>
          <p class="bind-source">
            本次扫描的是{{ result.data.role === 'label' ? '油墨追溯码（反向查到产品PVD码）' : '产品PVD码' }}；码对管理：
            <router-link to="/pair" class="bind-manage-link">码对绑定</router-link>
          </p>
        </template>
        <p v-else class="no-related">该产品PVD码未建立码对绑定</p>
        <template v-if="result.data.shipBox">
          <h3 class="sub-title">所在出货箱</h3>
          <div class="agg-item">
            <i class="el-icon-truck"></i>
            {{ result.data.shipBox.shipmentCode }}
            <span class="agg-sub">装箱于 {{ result.data.shipBox.createdAt }}</span>
          </div>
        </template>
      </template>

      <!-- 扫码绑定命中：码值已与本机表格数据绑定，直接展示绑定记录（优先于模式解析） -->
      <template v-else-if="result.mode === 'binding'">
        <div class="record-grid">
          <div class="record-cell"><span class="k">序号</span><span class="v">#{{ bindingRecord.seq || '-' }}</span></div>
          <div class="record-cell"><span class="k">检测时间</span><span class="v">{{ bindingRecord.time || '-' }}</span></div>
          <div class="record-cell">
            <span class="k">判定</span>
            <span class="v" :class="judgeClass">{{ bindingRecord.judge || '-' }}</span>
          </div>
          <div class="record-cell"><span class="k">绑定时间</span><span class="v">{{ result.data.boundAt || '-' }}</span></div>
          <div v-if="bindingRecord.machine" class="record-cell"><span class="k">检测设备</span><span class="v">{{ bindingRecord.machine }}</span></div>
        </div>
        <p class="bind-source">
          数据来源：扫码绑定（数据源「{{ result.data.sourceName || result.data.batchFileName || '未命名' }}」）；
          <router-link to="/bind" class="bind-manage-link">管理绑定</router-link>
        </p>
        <template v-if="bindingRecord.measures && bindingRecord.measures.length">
          <h3 class="sub-title">测量值（{{ bindingRecord.measures.length }}）</h3>
          <div class="measure-grid">
            <div v-for="(mv, i) in bindingRecord.measures" :key="i" class="measure-cell">
              <span class="k">测量 {{ i + 1 }}</span><span class="v">{{ mv === '' ? '-' : mv }}</span>
            </div>
          </div>
        </template>
        <p v-else class="no-measure">无测量值</p>
      </template>

      <!-- 明文文本：记录字段网格 -->
      <template v-else-if="result.mode === 'text'">
        <div class="record-grid">
          <div class="record-cell"><span class="k">型号</span><span class="v">{{ recordData.m || '-' }}</span></div>
          <div class="record-cell"><span class="k">序号</span><span class="v">#{{ recordData.s || '-' }}</span></div>
          <div class="record-cell"><span class="k">检测时间</span><span class="v">{{ recordData.t || '-' }}</span></div>
          <div class="record-cell">
            <span class="k">判定</span>
            <span class="v" :class="judgeClass">{{ recordData.j || '-' }}</span>
          </div>
        </div>
        <template v-if="recordData.v && recordData.v.length">
          <h3 class="sub-title">测量值（{{ recordData.v.length }}）</h3>
          <div class="measure-grid">
            <div v-for="(mv, i) in recordData.v" :key="i" class="measure-cell">
              <span class="k">测量 {{ i + 1 }}</span><span class="v">{{ mv === '' ? '-' : mv }}</span>
            </div>
          </div>
        </template>
        <p v-else class="no-measure">无测量值</p>
      </template>

      <!-- 编码规则：逐段含义表 + 本机批次关联记录回查 -->
      <template v-else-if="result.mode === 'rule'">
        <div class="rule-grid">
          <div v-for="row in ruleRows" :key="row.label" class="rule-cell">
            <span class="k">{{ row.label }}</span><span class="v">{{ row.value }}</span>
          </div>
        </div>
        <div v-if="result.data.prefixAmbiguous" class="prefix-fix">
          <span class="prefix-fix-label">组件名称：</span>
          <el-input v-model="customComponent" size="small" class="prefix-fix-input"
            placeholder="如 中框（需为合并前缀的尾部）"></el-input>
          <el-button size="small" @click="applyCustomComponent">重新拆分</el-button>
        </div>

        <!-- 关联检测记录：按码回查本机批次库（生成端生成时落库的规则码 ↔ 记录关联） -->
        <div v-loading="relatedLoading" class="related-box">
          <h3 class="sub-title">关联检测记录</h3>
          <template v-if="relatedHits && relatedHits.length">
            <div v-for="(hit, i) in relatedHits" :key="i" class="related-item">
              <div class="related-batch">
                <span class="b-file">{{ hit.batch.fileName || '未命名批次' }}</span>
                <span class="b-model">{{ hit.batch.model || '-' }}</span>
                <span class="b-time">导入于 {{ hit.batch.importedAt || '-' }}</span>
              </div>
              <div class="record-grid">
                <div class="record-cell"><span class="k">序号</span><span class="v">#{{ hit.record.seq || '-' }}</span></div>
                <div class="record-cell"><span class="k">检测时间</span><span class="v">{{ hit.record.time || '-' }}</span></div>
                <div class="record-cell">
                  <span class="k">判定</span>
                  <span class="v" :class="hit.record.judge === 'OK' ? 'txt-ok' : 'txt-ng'">{{ hit.record.judge || '-' }}</span>
                </div>
                <div v-if="hit.record.machine" class="record-cell"><span class="k">检测设备</span><span class="v">{{ hit.record.machine }}</span></div>
              </div>
              <template v-if="hit.record.measures && hit.record.measures.length">
                <div class="measure-grid">
                  <div v-for="(mv, mi) in hit.record.measures" :key="mi" class="measure-cell">
                    <span class="k">测量 {{ mi + 1 }}</span><span class="v">{{ mv === '' ? '-' : mv }}</span>
                  </div>
                </div>
              </template>
              <p v-else class="no-measure">无测量值</p>
            </div>
          </template>
          <p v-else-if="relatedHits && !relatedHits.length" class="no-related">
            未找到关联检测记录（标签可能先于数据入库，或生成配置变更后重新生成导致码值已更新）
          </p>
        </div>
      </template>
    </demo-block>

    <!-- ==================== 区块 3：最近查询（本机离线留存） ==================== -->
    <demo-block :index="3" title="最近查询"
      description="扫码与手动查询成功的记录（码值、解析结果、时间）保存在本机，重启应用后仍可直接回看，无需重新解析。">
      <div v-if="history.length" class="history-bar">
        <span class="history-count">共 {{ history.length }} 条（最多保留 20 条）</span>
        <el-button type="danger" size="mini" plain @click="clearHistory">清空历史</el-button>
      </div>
      <ul v-if="history.length" class="history-list">
        <li v-for="h in history" :key="h.text + h.time" class="history-item" @click="openHistory(h)">
          <el-tag :type="historyTagType(h.mode)" size="mini" class="history-mode">{{ historyModeLabel(h.mode) }}</el-tag>
          <span class="history-text">{{ firstLine(h.text) }}</span>
          <span class="history-time">{{ h.time }}</span>
          <i class="el-icon-arrow-right"></i>
        </li>
      </ul>
      <p v-else class="history-empty">暂无查询记录</p>
    </demo-block>

    <!-- ==================== 摄像头扫码弹层（公共组件） ==================== -->
    <scan-dialog :visible.sync="scanVisible" @scan="onScanCode"></scan-dialog>
  </demo-page>
</template>

<script>
/**
 * 二维码溯源查询页 —— 与标签生成页（QcLabel.vue）并列的路由页
 *
 * 数据流（关联检索，先具体后宽泛）：
 *   输入/扫码 → 本机扫码绑定库（code-bindings，命中展示绑定的表格记录）
 *   → 出货码直绑库（ship-pairs，扫 4码 展开箱内全部产品PVD码及其油墨配对）
 *   → 码对绑定库（pair-bindings，产品PVD码/油墨追溯码双向）+ 出货直绑反查（产品码所在箱）
 *   → parseQrContent 识别 text/rule 模式 → 展示结构化溯源信息
 *   → 成功解析的记录写入 localStorage（qc-lookup-history，离线缓存，含解析结果）
 * 摄像头扫码走公共组件 ScanDialog（与绑定页共用）。全程纯前端、数据不出本机。
 */
import DemoPage from '@/components/DemoPage';
import DemoBlock from '@/components/DemoBlock';
import ScanDialog from '@/components/ScanDialog';
import { createScannerGun } from '@/common/scanner-gun';
import { parseQrContent } from '@/common/qr-parse';
import { isPvdCode, pad2 } from '@/common/qc-code-rules';
import {
  findByRuleCode, findBindingByCode,
  findPairByDigit, findPairsByDigits, findPairsByLabel,
  findShipPairByDigit, findShipPairsByShipment
} from '@/common/qc-db';

// 查询历史 localStorage 键与容量（设计 D6：最近 20 条，去重置顶）
const HISTORY_KEY = 'qc-lookup-history';
const HISTORY_MAX = 20;

export default {
  name: 'QrLookup',
  components: { DemoPage, DemoBlock, ScanDialog },
  data () {
    return {
      inputText: '', // 码值输入（含换行多行）
      result: null, // 解析结果：{ mode, data | error, cached 是否来自历史缓存 }
      customComponent: '', // 规则码前缀歧义时用户手动指定的组件名称
      relatedHits: null, // 规则码关联记录回查结果：null 未查 / [] 未命中 / 数组命中（多批次全部列出）
      relatedLoading: false, // 关联记录检索中
      history: [], // 查询历史：[{ text, time, mode, data }]，时间倒序
      scanVisible: false // 摄像头扫码弹层
    };
  },
  computed: {
    /** 绑定模式的记录字段（快照结构 { seq, time, judge, measures, machine }） */
    bindingRecord () {
      const d = (this.result && this.result.data) || {};
      const r = d.record || {};
      return {
        seq: r.seq,
        time: r.time,
        judge: r.judge,
        measures: Array.isArray(r.measures) ? r.measures : [],
        // 设备标识：绑定快照顶层（行级值优先整表标识的合成结果）优先，旧绑定回退记录内嵌值
        machine: d.machine || r.machine || ''
      };
    },
    /** 明文模式的记录字段（缺失字段展示 '-'） */
    recordData () {
      const d = (this.result && this.result.data) || {};
      return { m: d.m, s: d.s, t: d.t, j: d.j, v: Array.isArray(d.v) ? d.v : [] };
    },
    /** 判定值着色（明文与绑定两种模式取各自记录的判定） */
    judgeClass () {
      const j = this.result && this.result.mode === 'binding' ? this.bindingRecord.judge : this.recordData.j;
      return j === 'OK' ? 'txt-ok' : (j === 'NG' ? 'txt-ng' : '');
    },
    /**
     * 出货码直绑箱展开明细：箱内直绑记录逐条关联码对（补展示油墨追溯码）。
     * 未配对油墨追溯码的直绑行也列出并标注（装箱不依赖配对）。
     */
    shipBoxMembers () {
      const d = (this.result && this.result.data) || {};
      const map = d.pairMap || {};
      return (d.items || []).map(item => ({
        digitCode: item.digitCode,
        createdAt: item.createdAt,
        docName: item.docName,
        pair: map[item.digitCode] || null
      }));
    },
    /** 编码规则逐段含义行 */
    ruleRows () {
      const d = this.result && this.result.data;
      if (!d) return [];
      const prefixText = d.prefixAmbiguous
        ? d.prefix + '（项目+组件合并前缀）'
        : d.project + (d.component ? '（组件：' + d.component + '）' : '');
      return [
        { label: '项目 / 组件', value: prefixText },
        { label: '试制阶段', value: d.stage.code + '（' + d.stage.name + '）' },
        { label: '颜色', value: d.color.code + '（' + d.color.name + '）' },
        { label: '供方', value: d.supplier },
        { label: '原材供方', value: d.raw },
        { label: '阳极供方', value: d.anode },
        { label: '年份', value: d.year + '（末位，推断 ' + this.inferYear(d.year) + '）' },
        { label: '月份', value: d.month + '（' + d.monthNum + ' 月）' },
        { label: '日期', value: d.day + ' 日' },
        { label: '流水号', value: d.serial },
        { label: '完整码值', value: d.code || (d.prefix + (d.stageSegment || d.stage.code) + d.color.code + d.supplier + d.raw + d.anode + d.year + d.month + d.day + d.serial) }
      ];
    },
    /** 结果区模式标签 */
    modeLabel () {
      return this.result ? this.historyModeLabel(this.result.mode) : '';
    },
    modeTagType () {
      return this.result ? this.historyTagType(this.result.mode) : 'info';
    }
  },
  created () {
    this.loadHistory();
  },
  mounted () {
    // 扫码枪（键盘模式）全局监听：页面任意位置扫码即回填查询，与摄像头扫码共用回填逻辑
    this._stopGun = createScannerGun(code => this.onScanCode(code));
  },
  beforeDestroy () {
    if (this._stopGun) this._stopGun();
  },
  methods: {
    /* ==================== 查询与解析 ==================== */

    /**
     * 触发查询（关联检索，先具体后宽泛）：空输入提示不解析。
     * ① 本机扫码绑定库（外部码/规则码都可能已绑定表格数据，命中直接展示绑定记录）；
     * ② 出货码直绑库（4码）→ 展开箱内全部产品PVD码（含各自油墨配对关联）；
     * ③ 码对绑定库（产品PVD码/油墨追溯码双向）+ 出货直绑反查（产品码所在箱）；
     * ④ parseQrContent 模式解析（text/rule）。
     * 库查询失败静默降级为下一步（解析能力不受影响）。
     */
    async doQuery () {
      const text = this.inputText.trim();
      if (!text) {
        this.$message.warning('请先输入或扫描二维码内容');
        return;
      }
      // 查询令牌：扫码枪连续扫码会并发多个查询，仅令牌最新的结果可写状态，
      // 防止慢返回的旧查询覆盖新结果（界面码值与绑定记录对不上）
      const seq = this._querySeq = (this._querySeq || 0) + 1;
      let binding = null;
      try {
        binding = await findBindingByCode(text);
      } catch (e) {
        binding = null;
      }
      if (seq !== this._querySeq) return; // 已有更新的查询在跑，丢弃本次过期结果
      if (binding) {
        this.customComponent = '';
        this.relatedHits = null;
        this.result = { mode: 'binding', data: binding, cached: false };
        this.upsertHistory(text, 'binding', binding);
        return;
      }
      // 出货码直绑箱（产品码直接绑出货码）：扫 4码 → 展开箱内全部产品PVD码；
      // 多件产品的箱取最早一条绑定时间展示，逐件关联码对补展示油墨追溯码
      let items = [];
      try {
        items = await findShipPairsByShipment(text);
      } catch (e) {
        items = [];
      }
      if (seq !== this._querySeq) return;
      if (items.length) {
        let pairs = [];
        try {
          pairs = await findPairsByDigits(items.map(it => it.digitCode));
        } catch (e) {
          pairs = [];
        }
        if (seq !== this._querySeq) return;
        const pairMap = {};
        pairs.forEach(p => { pairMap[p.digitCode] = p; });
        const data = {
          shipmentCode: items[0].shipmentCode,
          firstBoundAt: items[items.length - 1].createdAt || items[0].createdAt,
          items: items,
          pairMap: pairMap
        };
        this.customComponent = '';
        this.relatedHits = null;
        this.result = { mode: 'shipbox', data: data, cached: false };
        this.upsertHistory(text, 'shipbox', data);
        return;
      }
      // 码对绑定（双向）：先按产品PVD码查，再按油墨追溯码反向查（一个油墨码挂多个
      // PVD，反查列出全部配对产品）；命中任一方向都带上「该产品码所在的出货箱」
      let pair = null;
      let labelPairs = null; // 油墨码反查的多配对结果（单配对时为 null，走 pair 字段展示）
      try {
        pair = await findPairByDigit(text);
        if (!pair) {
          const list = await findPairsByLabel(text);
          if (list.length === 1) {
            pair = list[0];
          } else if (list.length > 1) {
            labelPairs = list;
          }
        }
      } catch (e) {
        pair = null;
      }
      if (seq !== this._querySeq) return;
      if (pair || labelPairs) {
        // 每条配对带上各自产品码所在的出货箱（直绑一 PVD 一箱）
        const attachBox = async p => {
          try {
            return await findShipPairByDigit(p.digitCode);
          } catch (e) {
            return null;
          }
        };
        if (labelPairs) {
          for (let i = 0; i < labelPairs.length; i++) {
            labelPairs[i].shipBox = await attachBox(labelPairs[i]);
          }
        } else {
          pair.shipBox = await attachBox(pair);
        }
        if (seq !== this._querySeq) return;
        const data = {
          pair: pair,
          labelPairs: labelPairs,
          role: labelPairs || !pair
            ? 'label'
            : (String(text).toUpperCase() === String(pair.labelCode).toUpperCase() ? 'label' : 'digit'),
          shipBox: pair ? pair.shipBox : null
        };
        this.customComponent = '';
        this.relatedHits = null;
        this.result = { mode: 'pair', data: data, cached: false };
        this.upsertHistory(text, 'pair', data);
        return;
      }
      // 未建码对绑定的产品PVD码：反查出货直绑（这个产品可能直接装了箱）
      if (isPvdCode(text)) {
        let shipBox = null;
        try {
          shipBox = await findShipPairByDigit(text);
        } catch (e) {
          shipBox = null;
        }
        if (seq !== this._querySeq) return;
        if (shipBox) {
          const data = { pair: null, role: 'digit', shipBox: shipBox };
          this.customComponent = '';
          this.relatedHits = null;
          this.result = { mode: 'pair', data: data, cached: false };
          this.upsertHistory(text, 'pair', data);
          return;
        }
      }
      // 本机全部未命中：后台补查（局域网同步库，其他机器绑定的码）。
      // 后台不可达（未配置/超时/断网）静默降级，流程与仅本机模式完全一致
      const serverHit = await this.queryServer(text, seq);
      if (seq !== this._querySeq) return;
      if (serverHit) {
        this.customComponent = '';
        this.relatedHits = null;
        this.result = { mode: 'pair', data: serverHit.data, cached: false };
        this.upsertHistory(text, 'pair', serverHit.data);
        return;
      }
      // 最后回退内容模式解析（text/rule）：关联库全部未命中时才走到这里
      const parsed = parseQrContent(text);
      if (parsed.mode === 'unknown') {
        // 无法识别：展示原因并保留原始输入（输入框内容不动）
        this.result = { mode: 'unknown', error: parsed.error, cached: false };
        return;
      }
      this.customComponent = '';
      this.relatedHits = null;
      this.result = { mode: parsed.mode, data: parsed.data, cached: false };
      this.upsertHistory(text, parsed.mode, parsed.data);
      // 编码规则码：拆段展示之外回查本机批次关联记录
      if (parsed.mode === 'rule') this.fetchRelated(parsed.data);
    },

    /** 点击历史条目：优先直接展示缓存结果（无需重新解析），缓存缺失/损坏时回退重新解析 */
    openHistory (item) {
      this.inputText = item.text;
      if ((item.mode === 'text' || item.mode === 'rule' || item.mode === 'binding' ||
        item.mode === 'pair' || item.mode === 'shipbox') &&
        item.data && typeof item.data === 'object') {
        this.customComponent = '';
        this.relatedHits = null;
        this.result = { mode: item.mode, data: item.data, cached: true };
        this.upsertHistory(item.text, item.mode, item.data); // 置顶并刷新时间
        if (item.mode === 'rule') this.fetchRelated(item.data);
        return;
      }
      this.doQuery(); // 缓存不可用 → 回退重新解析
    },

    /**
     * 后台补查（本机各仓未命中后）：局域网同步库里查该码的绑定关系。
     * 依次查码对（双向）→ 出货直绑 → 出货码展开；任一命中即组装为与
     * 本机 pair/shipbox 同构的数据结构（fromServer 标记驱动「后台」徽标），
     * 失败/未命中返回 null（调用方继续走明文/规则码回退，不报错不弹窗）。
     * 后台数据只读展示不写回本机库——跨机数据是别人的绑定现场，回写引入同步环。
     */
    async queryServer (text, seq) {
      if (!(window.electronAPI && window.electronAPI.querySync)) return null; // 浏览器模式
      try {
        // ① 码对双向（PVD 码 / 油墨码）
        const r1 = await window.electronAPI.querySync('pair', text);
        if (r1 && r1.ok && r1.data && r1.data.pair) {
          const p = r1.data.pair;
          const data = {
            pair: {
              digitCode: p.digitCode,
              labelCode: p.labelCode,
              docId: null,
              docName: p.docName || '',
              createdAt: p.createdAt || ''
            },
            role: r1.data.role || 'digit',
            labelPairs: null,
            shipBox: null,
            fromServer: true
          };
          // 码对命中后顺带补查所在出货箱（与本机命中结果的展示结构对齐）
          try {
            const r2 = await window.electronAPI.querySync('ship', p.digitCode);
            if (r2 && r2.ok && r2.data && r2.data.shipBox) {
              data.shipBox = { shipmentCode: r2.data.shipBox.shipmentCode, createdAt: r2.data.shipBox.createdAt };
            }
          } catch (e) { /* 补查失败不影响主结果 */ }
          return { data: data };
        }
        // ② 出货码展开（扫 4 码查箱内全部产品）
        const r3 = await window.electronAPI.querySync('ship-expand', text);
        if (r3 && r3.ok && r3.data && r3.data.items && r3.data.items.length) {
          const pairMap = {};
          r3.data.items.forEach(it => {
            if (it.pair) pairMap[it.digitCode] = it.pair;
          });
          const data = {
            shipmentCode: r3.data.shipmentCode,
            firstBoundAt: r3.data.items[0].boundAt || '',
            items: r3.data.items.map(it => ({
              digitCode: it.digitCode,
              shipmentCode: it.shipmentCode,
              docName: (it.pair && it.pair.docName) || '',
              createdAt: it.boundAt || '',
              pair: it.pair
                ? { labelCode: it.pair.labelCode, docName: it.pair.docName || '' }
                : null
            })),
            pairMap: pairMap,
            fromServer: true
          };
          return { data: data };
        }
        // ③ 单 PVD 所在箱（PVD 码查出货直绑）
        const r4 = await window.electronAPI.querySync('ship', text);
        if (r4 && r4.ok && r4.data && r4.data.shipBox) {
          const box = r4.data.shipBox;
          const data = {
            pair: null,
            role: 'digit',
            labelPairs: null,
            shipBox: { shipmentCode: box.shipmentCode, createdAt: box.createdAt || '' },
            fromServer: true
          };
          return { data: data };
        }
      } catch (e) {
        return null; // 后台不可达：静默降级为仅本机模式
      }
      return null;
    },

    /**
     * 规则码关联记录回查：按完整码值检索本机批次库
     * （生成端批量生成时落库的「规则码 ↔ 记录」关联，即 Excel 中对应的那条检测数据）。
     * 完整码值优先用解析时保留的原码（d.code）；旧缓存无 code 时按段重组
     * （stageSegment 含「阶段名-」段，缺失时回退纯阶段码，兼容历史数据）。
     * 未命中仅提示（拆段含义始终可用），检索失败静默降级为未查状态。
     */
    async fetchRelated (d) {
      const code = d.code || (d.prefix + (d.stageSegment || d.stage.code) + d.color.code + d.supplier + d.raw + d.anode +
        d.year + d.month + d.day + d.serial);
      // 回查令牌：连续扫码时仅最新一次回查可写结果，旧回查慢返回直接丢弃
      const seq = this._relatedSeq = (this._relatedSeq || 0) + 1;
      this.relatedLoading = true;
      try {
        const hits = await findByRuleCode(code);
        if (seq !== this._relatedSeq) return;
        this.relatedHits = hits;
      } catch (e) {
        if (seq !== this._relatedSeq) return;
        this.relatedHits = null;
      }
      this.relatedLoading = false;
    },

    /** 规则码前缀歧义：按用户填写的组件名称重新拆分前缀并同步回历史缓存 */
    applyCustomComponent () {
      const comp = this.customComponent.trim();
      const d = this.result && this.result.data;
      if (!comp || !d || !d.prefix || !d.prefix.endsWith(comp) || d.prefix.length <= comp.length) {
        this.$message.warning('组件名称需为合并前缀的尾部子串，且短于前缀本身');
        return;
      }
      d.project = d.prefix.slice(0, d.prefix.length - comp.length);
      d.component = comp;
      d.prefixAmbiguous = false;
      this.upsertHistory(this.inputText.trim(), 'rule', JSON.parse(JSON.stringify(d)));
    },

    /* ==================== 查询历史（localStorage 离线缓存） ==================== */

    loadHistory () {
      try {
        const list = JSON.parse(localStorage.getItem(HISTORY_KEY) || '[]');
        this.history = Array.isArray(list) ? list : [];
      } catch (e) {
        this.history = []; // 缓存损坏：当作空列表，不影响查询功能
      }
    },
    persistHistory () {
      try {
        localStorage.setItem(HISTORY_KEY, JSON.stringify(this.history));
      } catch (e) {
        // 存储不可用（隐私模式/已满）：历史仅本次会话内存可用
      }
    },
    /** 写入/刷新一条历史：同码值去重置顶并刷新时间与结果，最多保留 20 条 */
    upsertHistory (text, mode, data) {
      const list = this.history.filter(h => h.text !== text);
      list.unshift({ text, time: this.nowStr(), mode, data });
      this.history = list.slice(0, HISTORY_MAX);
      this.persistHistory();
    },
    clearHistory () {
      this.$confirm('确定清空全部本机查询记录？', '清空历史', { type: 'warning' })
        .then(() => {
          this.history = [];
          this.persistHistory();
          this.$message.success('已清空查询历史');
        })
        .catch(() => {});
    },
    nowStr () {
      const d = new Date();
      return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()) + ' ' +
        pad2(d.getHours()) + ':' + pad2(d.getMinutes()) + ':' + pad2(d.getSeconds());
    },
    firstLine (text) {
      const line = String(text || '').split(/\r?\n/)[0];
      return line.length > 46 ? line.slice(0, 46) + '…' : line;
    },
    historyModeLabel (mode) {
      const map = {
        text: '明文文本',
        rule: '编码规则',
        binding: '扫码绑定',
        pair: '码对绑定',
        shipbox: '出货箱',
        unknown: '无法识别'
      };
      return map[mode] || mode;
    },
    historyTagType (mode) {
      const map = {
        text: '',
        rule: 'warning',
        binding: 'success',
        pair: 'success',
        shipbox: 'success',
        unknown: 'danger'
      };
      return map[mode] || 'info';
    },

    /* ==================== 摄像头扫码（公共组件 ScanDialog） ==================== */

    openScan () {
      this.scanVisible = true;
    },
    /** 扫码回填（摄像头/扫码枪共用）：识别成功后回填码值并触发查询 */
    onScanCode (code) {
      this.inputText = code;
      this.doQuery();
    },

    /* ==================== 展示辅助 ==================== */

    /** 年份末位 → 推断完整年份（取不超过当前年份且末位匹配者） */
    inferYear (code) {
      const last = Number(code);
      if (isNaN(last)) return '-';
      const cur = new Date().getFullYear();
      for (let y = cur; y > cur - 10; y--) {
        if (y % 10 === last) return String(y);
      }
      return String(2000 + last);
    }
  }
};
</script>

<style lang="less" scoped>
/* ==================== 码值输入区 ==================== */
.code-input {
  margin-bottom: 12px;

  /deep/ textarea {
    font-family: Consolas, monospace;
    font-size: 13px;
  }
}

.action-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
}

.action-tip {
  margin-left: 10px;
  font-size: 12px;
  color: #999;
}

/* ==================== 解析结果区 ==================== */
.mode-bar {
  display: flex;
  align-items: center;
  margin-bottom: 10px;
}

.cache-flag {
  margin-left: 10px;
  font-size: 12px;
  color: #1a7f37;
}

// 后台补查命中徽标：与缓存标记同位置，紫色区分「非本机数据」
.server-flag {
  margin-left: 10px;
  font-size: 12px;
  color: #6f42c1;
}

.guess-flag {
  margin-left: 10px;
  font-size: 12px;
  color: #b45309;
}

.raw-code {
  margin: 0 0 14px;
  padding: 10px 12px;
  font-family: Consolas, monospace;
  font-size: 12px;
  line-height: 1.7;
  color: #595959;
  background: #fafafa;
  border: 1px dashed #e8e8e8;
  border-radius: 4px;
  white-space: pre-wrap;
  word-break: break-all;
}

.unknown-box {
  padding: 14px 16px;
  font-size: 13px;
  color: #cf1322;
  background: #fff1f0;
  border: 1px solid #ffa39e;
  border-radius: 6px;
}

.record-grid {
  display: flex;
  flex-wrap: wrap;
}

.record-cell {
  width: calc(50% - 5px);
  margin-bottom: 10px;
  padding: 12px 14px;
  background: #fafbfc;
  border: 1px solid #ebeef5;
  border-radius: 6px;
  box-sizing: border-box;

  &:nth-child(odd) {
    margin-right: 10px;
  }

  .k {
    display: block;
    margin-bottom: 4px;
    font-size: 12px;
    color: #999;
  }

  .v {
    font-size: 16px;
    font-weight: 600;
    color: #333;
    word-break: break-all;

    &.txt-ok {
      color: #1a7f37;
    }

    &.txt-ng {
      color: #f5222d;
    }
  }
}

.sub-title {
  margin: 16px 0 10px;
  font-size: 14px;
  font-weight: 600;
  color: #333;
}

.measure-grid {
  display: flex;
  flex-wrap: wrap;
}

.measure-cell {
  width: calc(33.33% - 7px);
  margin-right: 10px;
  margin-bottom: 10px;
  padding: 10px 12px;
  background: #fafbfc;
  border: 1px solid #ebeef5;
  border-radius: 6px;
  box-sizing: border-box;

  &:nth-child(3n) {
    margin-right: 0;
  }

  .k {
    display: block;
    margin-bottom: 2px;
    font-size: 12px;
    color: #999;
  }

  .v {
    font-size: 14px;
    font-weight: 600;
    color: #333;
    word-break: break-all;
  }
}

.no-measure {
  margin: 10px 0 0;
  font-size: 13px;
  color: #999;
}

.rule-grid {
  display: flex;
  flex-wrap: wrap;
}

.rule-cell {
  width: calc(50% - 5px);
  margin-bottom: 10px;
  padding: 10px 12px;
  background: #fafbfc;
  border: 1px solid #ebeef5;
  border-radius: 6px;
  box-sizing: border-box;

  &:nth-child(odd) {
    margin-right: 10px;
  }

  .k {
    display: block;
    margin-bottom: 2px;
    font-size: 12px;
    color: #999;
  }

  .v {
    font-size: 14px;
    font-weight: 600;
    color: #333;
    word-break: break-all;
  }
}

.prefix-fix {
  display: flex;
  align-items: center;
  margin-top: 12px;
  padding: 10px 12px;
  background: #fffbe6;
  border: 1px solid #ffe58f;
  border-radius: 6px;
}

.prefix-fix-label {
  font-size: 13px;
  color: #874d00;
  white-space: nowrap;
}

.prefix-fix-input {
  width: 220px;
  margin: 0 8px;
}

/* ==================== 规则码关联记录区 ==================== */
.related-box {
  margin-top: 16px;
  min-height: 40px;
}

.related-item {
  margin-bottom: 12px;
  padding: 12px 14px;
  background: #f6ffed;
  border: 1px solid #b7eb8f;
  border-radius: 6px;
}

.related-batch {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  margin-bottom: 10px;
  font-size: 12px;
  color: #666;

  .b-file {
    font-weight: 600;
    color: #333;
    word-break: break-all;
  }
}

.no-related {
  margin: 8px 0 0;
  font-size: 13px;
  color: #999;
}

/* 油墨码多配对展示：提示行 + 配对产品表 */
.multi-pair-tip {
  margin: 8px 0 8px;
  font-size: 13px;
  color: #333;
  font-weight: 600;
}

.multi-pair-table {
  margin-bottom: 8px;
}

/* ==================== 最近查询区 ==================== */
.history-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}

.history-count {
  font-size: 12px;
  color: #999;
}

.history-list {
  margin: 0;
  padding: 0;
  list-style: none;
}

.history-item {
  display: flex;
  align-items: center;
  padding: 10px 12px;
  font-size: 13px;
  cursor: pointer;
  border-bottom: 1px solid #f0f0f0;

  &:hover {
    background: #f5f7fa;
  }

  &:last-child {
    border-bottom: none;
  }
}

.history-mode {
  flex-shrink: 0;
  margin-right: 10px;
}

.history-text {
  flex: 1;
  overflow: hidden;
  margin-right: 10px;
  color: #333;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-family: Consolas, monospace;
}

.history-time {
  flex-shrink: 0;
  margin-right: 6px;
  font-size: 12px;
  color: #999;
}

.history-empty {
  margin: 0;
  padding: 16px 0;
  font-size: 13px;
  color: #999;
  text-align: center;
}

/* ==================== 绑定来源提示 ==================== */
.bind-source {
  margin: 10px 0 0;
  font-size: 13px;
  color: #666;
}

.bind-manage-link {
  color: #409eff;
}

/* ==================== 聚合码与码对结果区 ==================== */
.agg-head {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  margin-bottom: 12px;
  font-size: 15px;
  color: #333;

  i {
    margin-right: 6px;
    color: #409eff;
  }

  .agg-sub {
    margin-left: 10px;
    font-size: 12px;
    font-weight: 400;
    color: #999;
  }
}

.agg-table {
  width: 100%;
}

.agg-item {
  margin-bottom: 8px;
  padding: 8px 12px;
  font-size: 13px;
  color: #333;
  background: #f0f5ff;
  border: 1px solid #adc6ff;
  border-radius: 6px;

  i {
    margin-right: 6px;
    color: #409eff;
  }

  .agg-sub {
    margin-left: 8px;
    font-size: 12px;
    color: #999;
  }
}

.pair-none {
  color: #bfbfbf;
}
</style>
