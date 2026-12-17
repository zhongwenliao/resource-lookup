<template>
  <demo-page title="码对绑定" description="产品PVD码（1码）支持从表格文件按行顺序自动带出（绑定成功自动下延到下一个未绑定码），也可扫码/手动输入；再扫油墨追溯码（2码）完成配对，装箱场景切换「出货直绑」直接绑出货码（4码），一箱装多件逐对绑定，第③步扫油墨追溯码（一次保留）随每件直绑自动配对油墨。绑定清单/出货直绑清单均可导出 Excel 文档。">
    <!-- 后台同步状态条：绑定数据自动上传局域网服务器（配置地址后启用）；积压/断连醒目提示 -->
    <div class="sync-bar" :class="{ 'sync-warn': syncPending > 0 || (!syncOk && syncBaseUrl) }">
      <i :class="syncBaseUrl ? (syncOk ? 'el-icon-upload el-icon-success' : 'el-icon-warning') : 'el-icon-info'"></i>
      <span v-if="!syncBaseUrl">后台同步未配置（填服务器地址后绑定数据自动集中存储）</span>
      <span v-else-if="syncOk">已连接同步服务（{{ syncBaseUrl }}），待上传 {{ syncPending }} 条</span>
      <span v-else>同步服务不可达（{{ syncBaseUrl }}），绑定先存本机、恢复后自动补传；待上传 {{ syncPending }} 条</span>
      <el-button v-if="syncPending > 0" type="text" size="mini" @click="flushSync">立即上传</el-button>
      <el-popover trigger="click" width="360">
        <el-button slot="reference" type="text" size="mini">设置</el-button>
        <div class="sync-cfg">
          <p class="sync-cfg-label">同步服务器地址（留空 = 仅本机模式）</p>
          <el-input v-model="syncBaseUrlInput" size="small" placeholder="如 http://192.168.1.100:8899" clearable />
          <p class="sync-cfg-label">本机标识</p>
          <p class="sync-cfg-client">{{ syncClientId || '获取中…' }}</p>
          <p v-if="syncLastResult" class="sync-cfg-last">{{ syncLastResult }}</p>
          <el-button type="primary" size="mini" :loading="syncSaving" @click="saveSyncConfig">保存</el-button>
        </div>
      </el-popover>
    </div>
    <!-- 区块 1：扫码配对（1码=产品PVD码，2码=油墨追溯码/4码=出货码，两码齐自动保存） -->
    <demo-block :index="1" title="扫码配对" description="产品PVD码可从表格文件按行顺序自动带出（绑定成功自动下延），也可扫码枪/摄像头扫描或手动输入；再按绑定模式扫油墨追溯码或出货码，两码齐后自动保存（重绑即覆盖）。出货直绑可加扫第③步油墨追溯码（一次保留），每件直绑自动写入油墨配对；直绑先于油墨码完成时，油墨码录入后自动补配。">
      <!-- 产品PVD码表格数据源（按绑定模式各自记忆）：桌面版实时读取（轮询 mtime 自动刷新），
           浏览器降级为上传快照；切换绑定模式自动恢复该模式上次选的表格 -->
      <div v-if="hasExcelApi" class="source-bar">
        <el-button type="primary" size="small" icon="el-icon-folder-opened" @click="pickFile">
          选择{{ bindMode === 'pair' ? '油墨' : '出货' }}PVD表格</el-button>
        <el-button size="small" icon="el-icon-refresh" :loading="reading" @click="reloadSource(true)">立即刷新</el-button>
        <el-switch v-model="liveOn" active-text="实时监听"></el-switch>
        <el-button v-if="sourcePath" size="small" icon="el-icon-close" @click="clearSource">清除</el-button>
        <span v-if="sourcePath" class="source-path" :title="sourcePath">{{ sourcePath }}</span>
        <span v-if="pvdProgress" class="source-progress">进度 {{ pvdProgress }}</span>
        <span v-if="sourceErr || pvdErr" class="source-err">{{ sourceErr || pvdErr }}</span>
      </div>
      <div v-else class="source-bar">
        <el-upload action="#" accept=".xlsx,.xls" :auto-upload="false" :show-file-list="false"
          :on-change="onFileChange" class="source-upload">
          <el-button size="small" icon="el-icon-upload2">上传{{ bindMode === 'pair' ? '油墨' : '出货' }}PVD表格</el-button>
        </el-upload>
        <span v-if="sourceName" class="source-path" :title="sourceName">{{ sourceName }}</span>
        <span v-if="pvdErr" class="source-err">{{ pvdErr }}</span>
      </div>
      <div class="doc-row">
        <span class="row-label">所属文档</span>
        <el-select v-model="docInput" filterable allow-create default-first-option clearable
          class="doc-select" size="small" placeholder="选择或输入文档名（如：2026-11-19 A线批次）">
          <el-option v-for="d in docs" :key="d.id" :value="d.name" :label="d.name" />
        </el-select>
      </div>
      <div class="mode-row">
        <span class="row-label">绑定模式</span>
        <el-radio-group v-model="bindMode" size="small" @change="onModeChange">
          <el-radio-button label="pair">油墨配对（1↔2）</el-radio-button>
          <el-radio-button label="ship">出货直绑（1↔4）</el-radio-button>
        </el-radio-group>
      </div>
      <!-- 油墨时效管控：pair 模式管控第 ② 步油墨码录入；ship 模式管控第 ③ 步自动配对油墨码录入 -->
      <div v-if="inkBarVisible" class="ink-bar" :class="inkExpired ? 'ink-warn' : 'ink-ok'">
        <i :class="inkExpired ? 'el-icon-warning' : 'el-icon-circle-check'"></i>
        <span v-if="!inkChangedAt">首次使用请先确认油墨状态：更换油墨后点击右侧按钮开始 4 小时时效计时</span>
        <span v-else-if="inkExpired">油墨已超过 4 小时，请更换油墨后点击「已更换油墨」确认，否则无法录入油墨追溯码</span>
        <span v-else>油墨时效正常（剩余 {{ inkRemainText }}）</span>
        <el-button v-if="inkExpired || !inkChangedAt" type="danger" size="mini" @click="confirmInk">已更换油墨</el-button>
        <el-button v-else type="text" size="mini" class="ink-reset" @click="confirmInk">已更换油墨？点击重置计时</el-button>
      </div>
      <!-- 步骤行：当前待扫码步骤高亮；有表格时第①步自动带出队头码（只读展示），扫码枪/摄像头
           此步扫到第②步码型直接按第②步处理；无表格时保持原手动输入流程 -->
      <div class="code-row" :class="{ active: step === 'digit' }">
        <span class="row-label step-tag">① 产品PVD码</span>
        <template v-if="nextPvdRow">
          <el-input :value="nextPvdRow.code" size="small" class="code-input" readonly>
            <template slot="append">#{{ nextPvdRow.pos + 1 }}</template>
          </el-input>
          <span v-if="digitInput && digitInput !== nextPvdRow.code" class="off-queue-tip">
            当前录入 {{ digitInput }}（跳序），<el-button type="text" size="mini"
              @click="bindMode === 'ship' ? backToHead() : clearPair()">回到队头</el-button>
          </span>
        </template>
        <el-input v-else v-model="digitInput" size="small" class="code-input"
          placeholder="产品PVD码（字母/数字组合），扫码或手动输入" @keyup.enter.native="saveCurrent" />
        <el-button size="small" icon="el-icon-camera" @click="openScan('digit')">摄像头</el-button>
      </div>
      <div class="code-row" :class="{ active: step === 'label' }">
        <span class="row-label step-tag">② {{ bindMode === 'pair' ? '油墨追溯码' : '出货码' }}</span>
        <el-input v-model="labelInput" size="small" class="code-input"
          :placeholder="bindMode === 'pair' ? '油墨追溯码，扫码或手动输入' : '出货码（4码），扫码或手动输入'"
          :disabled="bindMode === 'pair' && inkExpired" @keyup.enter.native="saveCurrent" />
        <el-button size="small" icon="el-icon-camera" :disabled="bindMode === 'pair' && inkExpired"
          @click="openScan('label')">摄像头</el-button>
        <!-- 第②步保留提示：保存成功后码值留在框内，换新码才需要清空 -->
        <el-button v-if="labelRetained" type="text" size="mini" class="label-clear"
          @click="bindMode === 'ship' ? clearLabelOnly() : clearPair()">{{ bindMode === 'ship' ? '换新出货码' : '换新码' }}</el-button>
      </div>
      <!-- 第③步（仅出货直绑）：油墨追溯码一次保留，随每件直绑自动写入油墨配对；
           4 小时时效管控与配对模式一致，超时锁定录入 -->
      <div v-if="bindMode === 'ship'" class="code-row" :class="{ active: !inkInput.trim() }">
        <span class="row-label step-tag">③ 油墨追溯码（自动配对）</span>
        <el-input v-model="inkInput" size="small" class="code-input"
          placeholder="油墨追溯码，扫码或手动输入（一次保留，随直绑自动配对）"
          :disabled="inkExpired" @keyup.enter.native="fillInkStep(inkInput)" />
        <el-button size="small" icon="el-icon-camera" :disabled="inkExpired"
          @click="openScan('ink')">摄像头</el-button>
        <el-button v-if="inkRetained" type="text" size="mini" class="label-clear"
          @click="clearInkInput">换新油墨码</el-button>
      </div>
      <div class="btn-row">
        <el-button type="primary" size="small" :loading="saving" @click="saveCurrent">
          {{ bindMode === 'pair' ? '保存配对' : '保存直绑' }}</el-button>
        <el-button size="small" @click="clearPair">清空重扫</el-button>
        <span class="tip-text">扫码枪在页面任意位置扫码；{{ bindMode === 'pair' ? '油墨码保存后保留，扫下一个产品PVD码即自动配对' : '出货码、油墨码保存后均保留，扫下一个产品PVD码即自动装箱并配对油墨' }}</span>
      </div>
      <div v-if="lastMsg.text" class="pair-msg" :class="'msg-' + lastMsg.type">{{ lastMsg.text }}</div>
      <!-- 自动连绑状态条：扫一次油墨码/出货码后整表自动绑定，可随时停止 -->
      <div v-if="autoRun" class="pair-msg msg-ok auto-run-bar">
        <i class="el-icon-loading"></i>
        <span>{{ autoRunText }}</span>
        <el-button type="danger" size="mini" plain @click="stopAutoRun">停止连绑</el-button>
      </div>
      <!-- 队列全部绑定完成提示（有表格且当前模式全部绑完时展示） -->
      <div v-if="pvdCodes.length && !nextPvdRow" class="pair-msg msg-ok">表格队列已全部绑定完成，可更换表格文件继续（切换绑定模式后队列按新模式重新计算）</div>
    </demo-block>

    <!-- 区块 2：绑定清单（需求 2：两码体现在文档上，可导出 Excel） -->
    <demo-block :index="2" title="绑定清单" description="按文档筛选本机全部配对，可导出 Excel 对照表。">
      <div class="rec-bar">
        <el-select v-model="filterDocId" size="small" class="filter-select" clearable placeholder="全部文档">
          <el-option v-for="d in docs" :key="d.id" :value="d.id" :label="d.name" />
        </el-select>
        <el-button type="primary" plain size="small" icon="el-icon-download" :loading="exporting"
          :disabled="!filteredPairs.length" @click="exportExcel('pair')">导出 Excel</el-button>
        <span class="rec-count">共 {{ filteredPairs.length }} 条配对</span>
      </div>
      <el-table :data="pagedPairs" size="mini" border>
        <el-table-column type="index" :index="indexAt" label="#" width="60" align="center" />
        <el-table-column prop="digitCode" label="产品PVD码" min-width="140" />
        <el-table-column prop="labelCode" label="油墨追溯码" min-width="180" :show-overflow-tooltip="true" />
        <el-table-column label="所属文档" width="180">
          <template slot-scope="{ row }">{{ row.docName || '未分组' }}</template>
        </el-table-column>
        <el-table-column prop="createdAt" label="绑定时间" width="170" />
        <el-table-column label="操作" width="80" align="center">
          <template slot-scope="{ row }">
            <el-button type="text" size="mini" class="danger-link" @click="removePair(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-pagination v-if="filteredPairs.length > PAGE_SIZE" class="rec-page" small
        layout="prev, pager, next" :total="filteredPairs.length" :page-size="PAGE_SIZE"
        :current-page.sync="page" />
    </demo-block>

    <!-- 区块 3：出货直绑清单（v8：产品装箱场景，1码 ↔ 4码 直绑记录） -->
    <demo-block :index="3" title="出货直绑清单" description="产品装箱直绑记录（产品PVD码 → 出货码）；直绑独立于油墨配对链路，互不影响；溯源查询页扫出货码即展开箱内全部产品码。">
      <div class="rec-bar">
        <el-select v-model="filterDocId" size="small" class="filter-select" clearable placeholder="全部文档">
          <el-option v-for="d in docs" :key="d.id" :value="d.id" :label="d.name" />
        </el-select>
        <el-button type="primary" plain size="small" icon="el-icon-download" :loading="exporting"
          :disabled="!filteredShipPairs.length" @click="exportExcel('ship')">导出 Excel</el-button>
        <span class="rec-count">共 {{ filteredShipPairs.length }} 条直绑</span>
      </div>
      <el-table :data="pagedShipPairs" size="mini" border>
        <el-table-column type="index" :index="indexAtShip" label="#" width="60" align="center" />
        <el-table-column prop="digitCode" label="产品PVD码" min-width="140" />
        <el-table-column prop="shipmentCode" label="出货码（4码）" min-width="150" :show-overflow-tooltip="true" />
        <el-table-column label="所属文档" width="180">
          <template slot-scope="{ row }">{{ row.docName || '未分组' }}</template>
        </el-table-column>
        <el-table-column prop="createdAt" label="绑定时间" width="170" />
        <el-table-column label="操作" width="80" align="center">
          <template slot-scope="{ row }">
            <el-button type="text" size="mini" class="danger-link" @click="removeShipPair(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-pagination v-if="filteredShipPairs.length > PAGE_SIZE" class="rec-page" small
        layout="prev, pager, next" :total="filteredShipPairs.length" :page-size="PAGE_SIZE"
        :current-page.sync="shipPage" />
    </demo-block>

    <scan-dialog :visible.sync="scanVisible" :continuous="true"
      :tip="scanTarget === 'ink' ? '对准油墨追溯码，一次保留随直绑自动配对' : (step === 'digit' ? '对准产品PVD码，识别后自动配对/装箱' : (bindMode === 'pair' ? '对准油墨追溯码，识别后自动完成本对保存' : '对准出货码，识别后自动完成本件直绑'))"
      @scan="onScanCode" />
  </demo-page>
</template>

<script>
/**
 * 码对绑定页（双输入框两步配对 + 出货直绑 + 油墨时效管控）
 *
 * 业务：产品 PVD 码（1码，字母/数字组合）与油墨追溯码（2码）配对（一个油墨码连续挂
 * 多个 PVD，喷油墨后逐件配对），归属文档，清单可导出 Excel；装箱场景切换「出货直绑」
 * 模式：扫 PVD 码直接绑出货码（4码），一个 PVD 同时只在一个箱（ship-pairs 仓，重绑即
 * 覆盖），一箱可装多个 PVD 码；出货直绑第③步扫油墨追溯码（一次保留，可跳过），
 * 每件直绑落库时同笔自动写入油墨配对（pair-bindings），免回配对模式重复扫码。
 *
 * 油墨时效管控（仅油墨配对模式）：喷码油墨须每 4 小时更换，操作工点「已更换油墨」
 * 记录时间戳（localStorage 单机计时），超时（或首次未确认）锁定第 ② 步油墨追溯码
 * 录入（输入框/摄像头禁用、扫码枪/摄像头扫码拒绝），确认后重新计时解锁。
 *
 * 产品PVD码表格读取（按顺序下延）：选择 PVD 表格后按内容识别 PVD 码列（字母/数字
 * 组合，不限位数，如 HN0116B23H；OK/NG 判定值与纯数字序号按噪声排除）并按行顺序
 * 提取码值队列，第 ① 步自动带出「队列中第一个未绑定」
 * 的码（配对模式查 pair-bindings、直绑模式查 ship-pairs，两条链路的「已绑」互不干扰）；保存成功后队列自动下延到
 * 下一个未绑定码，全程只需扫第 ② 步。已绑定码自动跳过，删除绑定后该码回到队头；
 * 桌面版轮询 mtime 实时读取（检测设备持续导出自动刷新），浏览器降级为上传快照。
 * 手动扫码/输入仍可覆盖队头（重绑特定码场景），「回到队头」按钮一键恢复顺序。
 *
 * 交互约定：
 * - 绑定模式 radio 切换「油墨配对（1↔2）」/「出货直绑（1↔4）」，切换即清空重扫
 * - 第 ② 步码保存后保留（同一油墨码连续配对多件 / 同一出货码连续装多件）：
 *   保存只清第 ① 步，扫到下一个产品PVD码即自动保存，无需重扫油墨码/箱码、
 *   也无需点保存按钮；「换新码」按钮（或清空重扫）才清第 ② 步
 * - 有表格时第 ① 步自动带出队头码，扫到不在队列中的码视为第 ② 步码（连续扫码节奏）；
 *   第 ② 步扫到表格队列中的码必是误扫 PVD，拒绝并提示
 * - 扫码枪/摄像头扫码按当前步骤（step）填入对应输入框；两码齐自动保存并进入下一对/件
 * - 手动输入可点「保存配对/保存直绑」；「清空重扫」重置两框
 * - 文档为「选择或输入名称」：已存在则归属，新名称自动创建（输入即建，无需先管理文档）
 * - 重绑即覆盖：savePairBinding 只删同 PVD 码旧关系（油墨码不清，一码挂多 PVD）；
 *   saveShipPair 只删同 PVD 码旧直绑再写入（一个 PVD 同时只在一个箱）
 */
import XLSX from 'xlsx';
import DemoPage from '@/components/DemoPage';
import DemoBlock from '@/components/DemoBlock';
import ScanDialog from '@/components/ScanDialog';
// PVD/数字码判定与规则码拆段：多页共用的唯一判定（src/common/qc-code-rules.js）
import { isPvdCode, isDigitCode, splitRuleCode } from '@/common/qc-code-rules';
// Excel 解析管线（多页共用的唯一实现，防止解析规则漂移；历史消费页已下线）：
// PairBind 只借用其读表与列识别结果，在原始 rows 上自识别 PVD 码列
import { parseQcExcel } from '@/common/qc-excel';
// 绑定关系后台同步：落库成功后异步投递（断网续传，不阻塞产线操作）
import { queueBinding, flush as flushQueue, getQueueState } from '@/common/sync-queue';
// 扫码枪（USB/蓝牙 HID 键盘模式）全局输入监听，与溯源查询页共用同一实现
import { createScannerGun } from '@/common/scanner-gun';
import {
  saveDoc, listDocs, findPairByDigit,
  savePairBinding, listPairBindings, deletePairBinding,
  saveShipPair, listShipPairBindings, deleteShipPairBinding
} from '@/common/qc-db';

const PAGE_SIZE = 100;
const INK_WINDOW_MS = 4 * 60 * 60 * 1000; // 油墨时效窗口：4 小时
const INK_LS_KEY = 'qc-ink-changed-at'; // 上次更换油墨时间戳（localStorage，单机计时）
// 实时监听轮询间隔（ms）：stat 只探测 mtime，变化才重读全文件
const POLL_INTERVAL = 3000;
// 码对页数据源路径记忆键（JSON map：bindMode → 路径）：
// 油墨配对与出货直绑各自选各自的 PVD 表格（产线与装箱用的表不同），互不覆盖
const PVD_SOURCE_PATH_KEY = 'qc-pair-source-paths';

// PVD 列识别噪声排除：位数放开后 OK/NG 判定值（纯字母）与纯数字序号也会命中
// isPvdCode，列识别时把它们排除，防止判定/序号列被误认成 PVD 码列
const isJudgeNoise = s => /^(OK|NG)$/i.test(s) || isDigitCode(s);

// 跨机补配重试间隔（ms）：1号机扫油墨配对 → 上报（入队即触发上传）→ 2号机反查命中，15s 内收敛
const SYNC_INK_RETRY_MS = 15000;
// 跨机补配放弃时限（ms）：30 分钟内服务器始终没有该 PVD 的配对（纯 inkless 产品）即停止重试，
// 防止整表 inkless 装箱场景下待查清单每 15s 无限打服务器
const SYNC_INK_GIVEUP_MS = 30 * 60 * 1000;

export default {
  components: { DemoPage, DemoBlock, ScanDialog },
  data () {
    return {
      PAGE_SIZE,
      docs: [], // 既有文档（下拉选项）
      docInput: '', // 所属文档名（可输入创建）
      bindMode: 'pair', // 绑定模式：pair 油墨配对（1↔2）/ ship 出货直绑（1↔4）
      digitInput: '', // ① 产品PVD码（字母/数字组合，两模式共用）
      labelInput: '', // ② 油墨追溯码（pair 模式）/ 出货码（ship 模式）
      step: 'digit', // 当前扫码步骤：digit 待扫 PVD 码 / label 待扫第 ② 步码（③ 油墨码为保留式录入，不占步骤态）
      scanVisible: false,
      scanTarget: 'digit', // 摄像头扫码目标步骤（digit/label/ink），扫码枪不经过此分发
      saving: false,
      inkInput: '', // ③ 油墨追溯码（仅 ship 模式）：一次保留，随每件直绑自动写入油墨配对
      pendingInkDigits: [], // ship 待补配油墨的 PVD（先直绑后录油墨码的会话内精确清单）
      pendingSyncInkDigits: [], // ship 跨机补配待查清单：直绑时服务器暂无该 PVD 配对，定时反查收敛
      pendingSyncInkAt: {}, // 待查清单入队时间戳 map（digit → ms），超时放弃防无限重试
      pairs: [], // 配对记录全量（按时间倒序，本地分页）
      shipPairs: [], // 直绑记录全量（按时间倒序，本地分页）
      filterDocId: null, // null=全部文档 / 文档 id（配对与直绑清单共用）
      page: 1,
      shipPage: 1,
      exporting: false,
      inkChangedAt: 0, // 上次更换油墨时间戳（ms）；0=未确认过
      inkNow: Date.now(), // 当前时间（定时刷新，驱动时效状态条与剩余时间）
      lastMsg: { type: '', text: '' }, // 最近一次配对/直绑反馈（成功/警告）

      /* ---- 产品PVD码表格数据源（按顺序下延） ---- */
      sourcePath: '', // 当前数据源文件绝对路径（桌面版实时读取模式）
      sourceName: '', // 数据源展示名（文件名，浏览器上传模式也用于展示）
      lastMtime: 0, // 上次成功读取的 mtimeMs（轮询对比，未变不重读）
      reading: false, // 读取/解析进行中（防重入）
      liveOn: true, // 实时监听开关
      sourceErr: '', // 文件访问错误（被移动/删除等），空串正常
      pvdErr: '', // 表格解析/PVD列识别错误，空串正常
      pvdCodes: [], // 表格按行顺序提取的 PVD 码队列 [{ code, pos }]（pos=行序，展示用）
      autoRun: false, // 自动连绑进行中（扫一次油墨码/出货码后整表自动逐条绑定）
      lastRefreshAt: '', // 上次成功刷新时间（提示用）

      /* ---- 后台同步（绑定关系上传局域网服务器） ---- */
      syncBaseUrl: '', // 已保存的服务器地址（空串 = 未配置，仅本机模式）
      syncBaseUrlInput: '', // 设置弹层输入框（保存时才生效）
      syncClientId: '', // 本机标识（授权机器码，上报来源标注用）
      syncOk: false, // 服务器连通状态（定时探测）
      syncPending: 0, // 待上传条数（队列快照）
      syncLastResult: '', // 最近一次上传结果描述
      syncSaving: false // 保存配置中（防重复点击）
    };
  },
  computed: {
    /** 油墨时效是否过期（或首次未确认）——锁定 pair 模式第 ② 步油墨追溯码录入 */
    inkExpired () {
      return !this.inkChangedAt || (this.inkNow - this.inkChangedAt) >= INK_WINDOW_MS;
    },
    /** 时效内剩余时间文案（驱动状态条；由 inkNow 每 30s 刷新重算） */
    inkRemainText () {
      const left = INK_WINDOW_MS - (this.inkNow - this.inkChangedAt);
      if (left <= 0) return '';
      const min = Math.floor(left / 60000);
      const h = Math.floor(min / 60);
      const m = min % 60;
      return h > 0 ? h + '小时' + m + '分' : m + '分钟';
    },
    /** 按文档筛选后的清单（导出与分页共用）；clearable 清空后值为 ''，一并视为全部 */
    filteredPairs () {
      if (this.filterDocId == null || this.filterDocId === '') return this.pairs;
      return this.pairs.filter(p => p.docId === this.filterDocId);
    },
    pagedPairs () {
      const start = (this.page - 1) * PAGE_SIZE;
      return this.filteredPairs.slice(start, start + PAGE_SIZE);
    },
    /** 直绑清单同样按文档筛选（与配对清单共用筛选器） */
    filteredShipPairs () {
      if (this.filterDocId == null || this.filterDocId === '') return this.shipPairs;
      return this.shipPairs.filter(p => p.docId === this.filterDocId);
    },
    pagedShipPairs () {
      const start = (this.shipPage - 1) * PAGE_SIZE;
      return this.filteredShipPairs.slice(start, start + PAGE_SIZE);
    },
    /** 桌面版实时读取能力（浏览器 dev 模式无 electronAPI，降级为上传快照） */
    hasExcelApi () {
      return !!(window.electronAPI && window.electronAPI.pickExcelFile &&
        window.electronAPI.readExcelFile && window.electronAPI.statExcelFile);
    },
    /**
     * 当前模式已绑定的 PVD 码集合（O(1) 查表）：配对模式看 pair-bindings、
     * 直绑模式看 ship-pairs——两条链路独立，「已绑」判定互不影响，
     * 同一表格可先做完配对再切直绑从头再走一遍
     */
    boundDigitSet () {
      const set = {};
      const list = this.bindMode === 'pair' ? this.pairs : this.shipPairs;
      for (let i = 0; i < list.length; i++) {
        const d = String((list[i] && list[i].digitCode) || '').trim();
        if (d) set[d] = true;
      }
      return set;
    },
    /**
     * 顺序队头：表格行序中第一个未绑定的 PVD 码（保存成功自动下延到此，
     * 删除绑定后该码自动回到队头，无需额外进度存储——「已绑」实时查本机库）。
     * 返回 { code, pos }，pos 为表格行序（0 起，展示 # 序号）
     */
    nextPvdRow () {
      if (!this.pvdCodes.length) return null;
      const bound = this.boundDigitSet;
      for (let i = 0; i < this.pvdCodes.length; i++) {
        const item = this.pvdCodes[i];
        if (!bound[item.code]) return item;
      }
      return null; // 全部绑完：队头为空，界面提示可换表/清空
    },
    /** 表格队列进度文案（已绑 / 总数，当前模式的绑定数） */
    pvdProgress () {
      if (!this.pvdCodes.length) return '';
      let done = 0;
      const bound = this.boundDigitSet;
      for (let i = 0; i < this.pvdCodes.length; i++) {
        if (bound[this.pvdCodes[i].code]) done++;
      }
      return done + ' / ' + this.pvdCodes.length;
    },
    /**
     * 第 ② 步是否为「保留码」状态：保存成功后码值留在框内等待配下一件，
     * 展示「换新码」入口（清空重扫），避免误以为还在等待第 ② 步扫码
     */
    labelRetained () {
      return !!this.labelInput.trim() && this.step === 'digit';
    },
    /** 第 ③ 步油墨码保留态（仅 ship 有意义）：直绑保存不清油墨码，换墨才需要清 */
    inkRetained () {
      return this.bindMode === 'ship' && !!this.inkInput.trim();
    },
    /** 油墨时效条可见性：pair 常显；ship 在已录油墨码或已过期时显示
     *（过期必须显示：否则「已更换油墨」按钮无处可点，第③步录入会死锁） */
    inkBarVisible () {
      return this.bindMode === 'pair' || !!this.inkInput.trim() || this.inkExpired;
    },
    /** 自动连绑状态条文案（autoRun 为 true 时展示在消息区上方） */
    autoRunText () {
      if (!this.autoRun) return '';
      const next = this.nextPvdRow ? this.nextPvdRow.code : '';
      return next
        ? '自动连绑进行中：' + (this.bindMode === 'pair' ? '油墨码' : '出货码') + ' ' +
          this.labelInput.trim() + '，正在绑 ' + next + '…点击「停止连绑」可中断'
        : '自动连绑完成：表格队列已全部绑定';
    }
  },
  watch: {
    /** 实时监听开关：关闭暂停轮询；重新打开立即探测一次（尽快感知暂停期间的积压变更） */
    liveOn (on) {
      if (on && this.sourcePath && this.hasExcelApi) {
        this.startPolling();
        this.pollTick();
      } else if (!on) {
        this.stopPolling();
      }
    }
  },
  async created () {
    try {
      this.inkChangedAt = Number(localStorage.getItem(INK_LS_KEY)) || 0;
    } catch (e) {
      this.inkChangedAt = 0; // localStorage 不可用时视为未确认，走「已更换油墨」初始化
    }
    this.inkNow = Date.now();
    await this.refreshAll();
    // 恢复上次使用的 PVD 表格（重进页面自动回到实时读取状态）
    this.restoreSource();
    this.initSync();
  },
  mounted () {
    // 扫码枪全局监听（键盘 HID 模式）：页面任意位置扫码即填，不依赖输入框聚焦
    this._stopGun = createScannerGun(this.onGunCode);
    // 油墨时效每 30s 刷新一次（剩余时间文案与过期判定，精度足够）
    this._inkTimer = setInterval(() => {
      this.inkNow = Date.now();
    }, 30000);
    // 跨机补配定时器：ship 模式下周期性向服务器反查待补 PVD 的油墨配对
    // （其他工位先扫油墨后直绑时，配对事件晚于直绑到达，靠重试收敛）
    this._syncInkTimer = setInterval(() => {
      this.retrySyncInkBackfill();
    }, SYNC_INK_RETRY_MS);
  },
  beforeDestroy () {
    if (this._stopGun) {
      this._stopGun();
      this._stopGun = null;
    }
    clearInterval(this._inkTimer);
    this._inkTimer = null;
    clearInterval(this._syncInkTimer);
    this._syncInkTimer = null;
    clearInterval(this._syncTimer);
    this._syncTimer = null;
    this.stopPolling(); // 路由切走清理轮询定时器，避免后台空转
    this.autoRun = false; // 组件销毁即中断自动连绑（循环体每轮检查该标志后退出）
  },
  methods: {
    indexAt (i) {
      return (this.page - 1) * PAGE_SIZE + i + 1;
    },
    say (type, text) {
      this.lastMsg = { type: type, text: text };
    },
    nowStr () {
      const d = new Date();
      const p2 = n => (n < 10 ? '0' + n : '' + n);
      return d.getFullYear() + '-' + p2(d.getMonth() + 1) + '-' + p2(d.getDate()) + ' ' +
        p2(d.getHours()) + ':' + p2(d.getMinutes()) + ':' + p2(d.getSeconds());
    },
    indexAtShip (i) {
      return (this.shipPage - 1) * PAGE_SIZE + i + 1;
    },
    async refreshAll () {
      try {
        const [docs, pairs, shipPairs] = await Promise.all([
          listDocs(), listPairBindings(1000), listShipPairBindings(1000)
        ]);
        this.docs = docs;
        this.pairs = pairs;
        this.shipPairs = shipPairs;
        this.clampPage();
        this.clampShipPage();
      } catch (e) {
        this.say('warn', '读取配对数据失败：' + e.message);
      }
    },
    clampPage () {
      const max = Math.max(1, Math.ceil(this.filteredPairs.length / PAGE_SIZE));
      if (this.page > max) this.page = max;
    },
    clampShipPage () {
      const max = Math.max(1, Math.ceil(this.filteredShipPairs.length / PAGE_SIZE));
      if (this.shipPage > max) this.shipPage = max;
    },
    /* ==================== 产品PVD码表格数据源（实时读取） ==================== */

    /** 选择 PVD 表格文件（系统对话框）：记住路径并立即读取，随后进入实时监听 */
    async pickFile () {
      let r = null;
      try {
        r = await window.electronAPI.pickExcelFile();
      } catch (e) {
        r = { ok: false, error: '打开文件选择框失败：' + (e && e.message) };
      }
      if (!r || !r.ok) {
        if (r && r.canceled) return; // 用户取消属正常操作，不打扰
        this.$message.error((r && r.error) || '选择文件失败');
        return;
      }
      this.setSource(r.path);
    },
    /** 设定数据源：按当前绑定模式记忆路径并强制重读，随后进入实时监听 */
    setSource (path) {
      this.sourcePath = path;
      this.sourceName = this.baseName(path);
      this.lastMtime = 0; // 归零强制下一次读取（换文件后旧 mtime 无意义）
      this.sourceErr = '';
      try {
        const map = this.loadSourceMap();
        map[this.bindMode] = path;
        localStorage.setItem(PVD_SOURCE_PATH_KEY, JSON.stringify(map));
      } catch (e) { /* 存储不可用：仅本次会话记忆路径，不影响功能 */ }
      this.reloadSource(true);
      this.startPolling();
    },
    /** 读取数据源路径记忆 map（localStorage 不可用或损坏时返回空 map） */
    loadSourceMap () {
      try {
        const raw = localStorage.getItem(PVD_SOURCE_PATH_KEY);
        if (raw) {
          const map = JSON.parse(raw);
          return (map && typeof map === 'object') ? map : {};
        }
        // 旧版单值键迁移：v2.0 早期两模式共用一个表格记忆（qc-pair-source-path），
        // 升级后读不到会静默丢表格——一次性搬进新 map 的当前模式档位
        const legacy = localStorage.getItem('qc-pair-source-path');
        if (legacy) {
          localStorage.setItem(PVD_SOURCE_PATH_KEY, JSON.stringify({ pair: legacy }));
          localStorage.removeItem('qc-pair-source-path');
          return { pair: legacy };
        }
        return {};
      } catch (e) {
        return {};
      }
    },
    /** 恢复当前绑定模式上次使用的 PVD 表格（重进页面/切模式自动回到实时读取状态） */
    restoreSource () {
      if (!this.hasExcelApi) return;
      const path = this.loadSourceMap()[this.bindMode] || '';
      if (path) this.setSource(path);
    },
    /**
     * 读取数据源文件并解析（manual 为 true 表示用户手动刷新，失败需给出提示）。
     * 设备写入瞬间独占锁定导致的读取失败属暂态：静默等下一轮轮询重试，
     * 不清空已提取的 PVD 队列打断正在进行的绑定。
     */
    async reloadSource (manual) {
      if (!this.sourcePath || this.reading) return;
      this.reading = true;
      try {
        const r = await window.electronAPI.readExcelFile(this.sourcePath);
        if (!r || !r.ok) {
          if (manual) this.$message.warning((r && r.error) || '读取失败，请稍后重试');
          return; // lastMtime 不更新 → 下一轮轮询自动重试
        }
        this.lastMtime = r.mtimeMs;
        this.applyPvdTable(r.data, this.sourceName);
      } catch (e) {
        if (manual) this.$message.warning('读取失败：' + (e && e.message));
      } finally {
        this.reading = false;
      }
    },
    /** 轮询探测：mtime 变化才重读全文件（避免每 3 秒全量 IPC 传输） */
    async pollTick () {
      if (!this.sourcePath || !this.liveOn || this.reading) return;
      let st = null;
      try {
        st = await window.electronAPI.statExcelFile(this.sourcePath);
      } catch (e) {
        st = null;
      }
      if (!st || !st.ok) {
        // stat 失败说明文件已被移动/删除：暂停监听并提示（已读队列保留，可重选文件恢复）
        this.stopPolling();
        this.sourceErr = (st && st.error) || '无法访问数据源文件，实时监听已暂停';
        return;
      }
      this.sourceErr = '';
      if (st.mtimeMs !== this.lastMtime) this.reloadSource(false);
    },
    startPolling () {
      this.stopPolling();
      // 定时器句柄不进 data：无需响应式，避免 Vue 递归 observe 开销
      this._pollTimer = setInterval(this.pollTick, POLL_INTERVAL);
    },
    stopPolling () {
      if (this._pollTimer) {
        clearInterval(this._pollTimer);
        this._pollTimer = null;
      }
    },
    /** 浏览器降级：上传文件读为二进制后走同一解析管线（一次性快照，不实时） */
    onFileChange (file) {
      const raw = file && file.raw;
      if (!raw) return;
      const reader = new FileReader();
      reader.onload = e => {
        this.sourceName = raw.name;
        this.applyPvdTable(new Uint8Array(e.target.result), raw.name);
      };
      reader.readAsArrayBuffer(raw);
    },
    /**
     * 解析表格并提取 PVD 码队列（按行顺序）。借用 parseQcExcel 的读表与列识别，
     * 在原始 rows 上自识别「PVD 码列」：统计每列命中 isPvdCode（字母/数字组合，
     * 如 HN0116B23H）且非 OK/NG/纯数字序号的非空单元格数，取最多的一列——并列时
     * 比该列命中单元格的总字符长度（PVD 码长号 vs 序号短号）。中文表头列/规则码列
     * （含符号）不会命中，识别不到时提示但不报错（可手动扫码绑定）。
     */
    applyPvdTable (u8, name) {
      let parsed = null;
      try {
        parsed = parseQcExcel(u8, name);
      } catch (e) {
        this.pvdErr = '解析失败：' + ((e && e.message) || '文件格式不支持');
        this.lastMtime = 0; // 内容不完整（设备写一半）：归零让下一轮轮询强制重读
        return;
      }
      const rows = parsed.rows || [];
      const maxCol = rows.reduce((m, r) => Math.max(m, r.length), 0);
      let bestCol = -1;
      let bestCount = 0;
      let bestLen = 0;
      for (let c = 0; c < maxCol; c++) {
        let count = 0;
        let lenSum = 0;
        for (let r = 0; r < rows.length; r++) {
          const v = rows[r][c];
          if (v === null || v === undefined || String(v).trim() === '') continue;
          const s = String(v).trim();
          // 位数放开后判定值 OK/NG 也是纯字母、序号是纯数字，都会命中 isPvdCode，
          // 列识别必须排除这两类噪声，否则判定/序号列可能抢走 PVD 列
          if (isPvdCode(s) && !isJudgeNoise(s)) {
            count++;
            lenSum += s.length;
          }
        }
        // 命中更多者优先；并列时总长更长者为 PVD 列（长码 vs 序号短号）
        if (count > bestCount || (count === bestCount && count > 0 && lenSum > bestLen)) {
          bestCount = count;
          bestCol = c;
          bestLen = lenSum;
        }
      }
      if (bestCol < 0 || bestCount === 0) {
        this.pvdCodes = [];
        this.pvdErr = '表格中未识别到产品PVD码列（字母/数字组合，可含连字符，如 HN0116B23H），请核对文件内容';
        return;
      }
      const queue = [];
      for (let r = 0; r < rows.length; r++) {
        const v = rows[r][bestCol];
        if (v === null || v === undefined) continue;
        const s = String(v).trim();
        if (isPvdCode(s) && !isJudgeNoise(s)) queue.push({ code: s, pos: queue.length });
      }
      if (!queue.length) {
        this.pvdCodes = [];
        this.pvdErr = '表格中未识别到产品PVD码列（字母/数字组合，可含连字符，如 HN0116B23H），请核对文件内容';
        return;
      }
      this.pvdErr = '';
      this.pvdCodes = queue;
      this.lastRefreshAt = this.nowStr();
    },
    /** 路径取文件名（Windows 与 POSIX 分隔符都兼容） */
    baseName (path) {
      const parts = String(path || '').split(/[\\/]/);
      return parts[parts.length - 1] || path;
    },

    /* ---------- 后台同步（绑定关系上传局域网服务器） ---------- */
    /** 初始化同步状态：读配置 → 启动 20s 连通/队列状态轮询 */
    initSync () {
      if (!(window.electronAPI && window.electronAPI.getSyncConfig)) return; // 浏览器模式跳过
      this.refreshSyncState();
      this._syncTimer = setInterval(() => { this.refreshSyncState(); }, 20000);
    },
    /** 刷新同步状态条：配置、连通性、待上传队列快照 */
    refreshSyncState () {
      window.electronAPI.getSyncConfig().then(res => {
        if (res && res.ok) {
          this.syncBaseUrl = res.baseUrl || '';
          this.syncClientId = res.clientId || '';
          // 输入框仅在为空（首次）时同步已存值，避免覆盖用户正在编辑的内容
          if (!this.syncBaseUrlInput) this.syncBaseUrlInput = this.syncBaseUrl;
        }
      }).catch(() => {});
      const st = getQueueState();
      this.syncPending = st.pending;
      this.syncLastResult = st.lastResult;
      if (this.syncBaseUrl) {
        window.electronAPI.getSyncStatus().then(res => {
          this.syncOk = !!(res && res.ok);
          // 服务器恢复在线即解除跨机补配的查询熔断，恢复反查
          if (this.syncOk) this._syncInkFailAt = 0;
        }).catch(() => { this.syncOk = false; });
      } else {
        this.syncOk = false;
      }
    },
    /** 保存服务器地址：写配置即生效（空串 = 仅本机模式），保存后立即探测 */
    saveSyncConfig () {
      if (this.syncSaving) return;
      this.syncSaving = true;
      window.electronAPI.setSyncConfig(this.syncBaseUrlInput.trim()).then(res => {
        this.syncSaving = false;
        if (res && res.ok) {
          this.syncBaseUrl = this.syncBaseUrlInput.trim().replace(/\/+$/, '');
          this.$message.success(this.syncBaseUrl ? '同步服务器已保存' : '已切换为仅本机模式');
          this.refreshSyncState();
        } else {
          this.$message.error((res && res.error) || '保存失败');
        }
      }).catch(e => {
        this.syncSaving = false;
        this.$message.error('保存失败：' + (e && e.message ? e.message : '未知错误'));
      });
    },
    /** 手动触发立即上传（积压时状态条入口） */
    flushSync () {
      flushQueue();
      setTimeout(() => { this.refreshSyncState(); }, 1500);
    },

    /** 清除数据源：停轮询、清队列与记忆（回到纯手动模式，localStorage 记忆一并删除）；
     * 连绑循环检测到队列清空会自动退出；记忆按绑定模式分别删除 */
    clearSource () {
      this.stopPolling();
      this.autoRun = false;
      this.sourcePath = '';
      this.sourceName = '';
      this.lastMtime = 0;
      this.sourceErr = '';
      this.pvdErr = '';
      this.pvdCodes = [];
      try {
        // 只删当前模式的记忆：另一模式选过的表格保留（两模式表格本就各自独立）
        const map = this.loadSourceMap();
        delete map[this.bindMode];
        localStorage.setItem(PVD_SOURCE_PATH_KEY, JSON.stringify(map));
      } catch (e) { /* 存储不可用：仅本次会话生效 */ }
    },

    /* ---------- 绑定模式与油墨时效 ---------- */
    /** 切换绑定模式：中断连绑、清空重扫，并恢复该模式自己上次选的 PVD 表格
     *（油墨配对与出货直绑表格各自独立，切过去就是该模式上次的工作状态） */
    onModeChange () {
      this.autoRun = false;
      this.clearPair(); // 连带清空 ③ 油墨码（inkInput），两模式录入现场互不残留
      this.pendingInkDigits = []; // 待补配清单随模式切换清空（跨模式补配无意义）
      this.pendingSyncInkDigits = []; // 跨机待同步清单同理清空（重进 ship 模式后由新直绑重建）
      this.pendingSyncInkAt = {}; // 入队时间戳一并清空（放弃时限按新会话重新起算）
      this.stopPolling();
      this.sourcePath = '';
      this.sourceName = '';
      this.sourceErr = '';
      this.pvdErr = '';
      this.pvdCodes = [];
      this.lastMtime = 0;
      this.restoreSource();
    },
    /** 记录「已更换油墨」：写 localStorage 开始/重置 4 小时时效，解锁第 ② 步录入 */
    confirmInk () {
      const now = Date.now();
      this.inkChangedAt = now;
      this.inkNow = now;
      try {
        localStorage.setItem(INK_LS_KEY, String(now));
      } catch (e) {
        // localStorage 不可用（隐私模式等）：仅本次会话内生效，不阻断绑定
      }
      this.$message.success('已确认更换油墨，4 小时时效重新计时');
      if (this.bindMode === 'pair' && this.step === 'label') {
        this.say('ok', '油墨时效已更新，请扫油墨追溯码');
      }
    },
    /* ---------- 扫码填入（三通道共用） ---------- */
    openScan (target) {
      // 摄像头目标步骤（digit/label/ink）：第③步油墨码有专用入口，扫码结果按目标步骤分发
      this.scanTarget = target || 'digit';
      this.scanVisible = true;
    },
    onGunCode (code) {
      this.fillByStep(code);
    },
    onScanCode (code) {
      // 按打开摄像头时的目标步骤分发（扫码枪全局扫描不经过此处，仍按当前步骤语义处理）
      if (this.scanTarget === 'ink') return this.fillInkStep(code);
      this.fillByStep(code);
    },
    /**
     * 按当前步骤填码：
     * - 第 ② 步码（油墨码/出货码）保存后保留：同一油墨码连续配对多个产品、
     *   同一出货码连续装多件，扫下一个产品PVD码即自动保存（免点按钮）
     * - 有表格（顺序下延模式）：第 ① 步队头自动带出，码值按「是否在 PVD 队列」分流——
     *   ① 在队列且未绑定：队头码视为确认、非队头码允许跳序（warn 提示）；
     *     第 ② 步已有保留码时直接自动保存（连扫节奏：PVD → 油墨 → PVD → 油墨…）
     *   ② 在队列但已绑定：拒绝（重绑请先在绑定清单删除）；
     *   ③ 不在队列：非 PVD 码转 ②/③ 缺失步骤分流（ship 三码节奏见 fillLabelStep；
     *     pair 视为第 ② 步码），队头码自动补位
     * - 无表格（手动模式）：digit 步只收 isPvdCode 且结构上非规则码的码
     *   （splitRuleCode 命中即拒绝，防止把纯字母数字的规则码误当 PVD）
     * pair 模式下油墨时效过期（或未确认）时第 ② 步录入一律拒绝。
     * ship 模式：扫码枪全局扫码保持「非 PVD 码 = 出货码」语义（两条链路码型相同不可
     * 区分，避免把先扫的油墨码误存为出货码）；油墨码走第 ③ 步专用入口（见 fillInkStep）
     */
    fillByStep (raw) {
      const code = String(raw || '').trim();
      if (!code) return;
      // 自动连绑进行中忽略人工扫码：循环正在逐条写库，人工介入会产生并发保存
      // 与错序绑定；先点「停止连绑」再手动操作
      if (this.autoRun) {
        return this.say('warn', '自动连绑进行中，已忽略本次扫码；如需手动操作请先点击「停止连绑」');
      }
      if (this.step === 'digit') {
        // 有表格：队头已带出，按队列成员关系分流（详见方法注释）
        if (this.nextPvdRow) {
          const inQueue = this.pvdCodes.some(p => p.code === code);
          if (inQueue && this.boundDigitSet[code]) {
            return this.say('warn', '该产品PVD码已绑定，重绑请先在绑定清单中删除：' + code);
          }
          if (inQueue) {
            this.digitInput = code;
            if (this.labelInput.trim()) {
              // 第 ② 步保留码还在：扫到新产品PVD码即自动完成本对/件（免点保存按钮）
              return this.saveCurrent();
            }
            this.step = 'label';
            if (code === this.nextPvdRow.code) {
              return this.say('ok', '产品PVD码已确认：' + code + '，请扫' +
                (this.bindMode === 'pair' ? '油墨追溯码' : '出货码（③ 油墨码可先在下方录入，一次保留自动配对）'));
            }
            return this.say('warn', '已跳序录入（不在队头）：' + code + '，请扫出货码');
          }
          // 不在队列：连续扫码节奏下必是第 ② 步码，队头码自动补位后按第 ② 步处理
          this.digitInput = this.nextPvdRow.code;
          return this.fillLabelStep(code);
        }
        // 无表格：手动模式，PVD 判定 = 字母/数字组合且不是规则码
        if (!isPvdCode(code) || splitRuleCode(code)) {
          return this.say('warn', '第 ① 步应扫产品PVD码（字母/数字组合，如 HN0116B23H），已忽略：' + code);
        }
        this.digitInput = code;
        if (this.labelInput.trim()) {
          // 第 ② 步保留码还在：扫到新产品PVD码即自动完成本对/件（免点保存按钮）
          return this.saveCurrent();
        }
        this.step = 'label';
        this.say('ok', '产品PVD码已录入：' + code + '，请扫出货码（③ 油墨码可先在下方录入，一次保留自动配对）');
        return;
      }
      this.fillLabelStep(code);
    },
    /**
     * 第 ② 步统一入口（digit 步转发与 label 步扫码共用）：
     * 收油墨追溯码/出货码，两码齐即自动保存（扫码连扫节奏无需再点按钮）；
     * 扫到表格队列中的码必是误扫 PVD；纯数字码按领域规则不可能是油墨追溯码
     *（油墨码非纯数字），也按疑似 PVD 拒绝
     */
    fillLabelStep (raw) {
      const code = String(raw || '').trim();
      if (!code) return;
      if (this.bindMode === 'pair' && this.inkExpired) {
        return this.say('warn', '油墨已超过 4 小时（或未确认），请更换油墨并点击「已更换油墨」后继续绑定');
      }
      if (this.bindMode === 'ship' && code.indexOf('\n') >= 0) {
        return this.say('warn', '出货码应为单行码，请核对后重扫');
      }
      if (this.pvdCodes.some(p => p.code === code)) {
        return this.say('warn', '第 ② 步应扫' +
          (this.bindMode === 'pair' ? '油墨追溯码' : '出货码') + '，扫到的是表格中的产品PVD码，已忽略：' + code);
      }
      if (isDigitCode(code)) {
        return this.say('warn', '第 ② 步应扫' +
          (this.bindMode === 'pair' ? '油墨追溯码' : '出货码') + '，扫到的是纯数字码（疑似产品PVD码），已忽略：' + code);
      }
      if (code === this.digitInput.trim()) {
        return this.say('warn', (this.bindMode === 'pair' ? '油墨追溯码' : '出货码') +
          '与产品PVD码相同，请扫' + (this.bindMode === 'pair' ? '标签上的码' : '箱上的码'));
      }
      // ship：枪扫码值与已保留的③油墨码完全一致——油墨码与出货码码型不可区分，
      // 但与刚录入的油墨码逐字符相同几乎必是误扫油墨标签，拦截防止覆盖出货码
      if (this.bindMode === 'ship' && this.inkInput.trim() && code === this.inkInput.trim()) {
        return this.say('warn', '扫到的是已保留的油墨追溯码（③ 已录入），出货码请扫箱上的码：' + code);
      }
      this.labelInput = code;
      this.saveCurrent(); // 两码齐自动保存（保存成功后启动自动连绑，见 savePair/saveDirect）
    },
    /**
     * 第 ③ 步专用入口（仅 ship 模式：专用摄像头扫码 / ③输入框回车确认共用）：
     * 收油墨追溯码一次保留（不自动触发保存，等下一件 PVD 码带来时随直绑同笔配对）；
     * 校验与 ② 同标准：非队列 PVD、非纯数字、不与 PVD/出货码重复、时效内。
     * 与已保留值相同视为「回车确认」（v-model 手输场景）：不重复提示，仅补跑待补配
     */
    fillInkStep (raw) {
      const code = String(raw || '').trim();
      if (!code) return;
      if (this.autoRun) {
        return this.say('warn', '自动连绑进行中，已忽略本次录入；如需换油墨码请先点击「停止连绑」');
      }
      if (this.inkExpired) {
        return this.say('warn', '油墨已超过 4 小时（或未确认），请更换油墨并点击「已更换油墨」后再扫油墨追溯码');
      }
      if (this.pvdCodes.some(p => p.code === code)) {
        return this.say('warn', '扫到的是表格中的产品PVD码，不是油墨追溯码，已忽略：' + code);
      }
      if (isDigitCode(code)) {
        return this.say('warn', '油墨追溯码不能为纯数字码（疑似产品PVD码），已忽略：' + code);
      }
      if (code === this.digitInput.trim() || code === this.labelInput.trim()) {
        return this.say('warn', '油墨追溯码与产品PVD码/出货码相同，请核对后重扫');
      }
      if (code !== this.inkInput.trim()) {
        this.inkInput = code;
        this.say('ok', '油墨追溯码已录入（保留）：' + code + '，扫产品PVD码即自动装箱并配对油墨');
      } else {
        // 手输回车确认路径（v-model 已先行写入）：给一条与扫码路径对等的确认反馈
        this.say('ok', '油墨追溯码已确认（保留）：' + code);
      }
      // 油墨码到账即补配：先直绑后录油墨的待补 PVD 立即补上（异步不阻塞录入；确认场景幂等）
      this.backfillInkPairs(code).then(n => {
        if (n > 0) this.say('ok', '已自动补配油墨 ' + n + ' 件（此前直绑未配油墨的记录）');
      });
    },
    /* ---------- 自动连绑（扫一次油墨码/出货码后整表自动逐条绑定） ---------- */
    /**
     * 启动自动连绑：第 ② 步保留码不变，表格队列逐条「队头 PVD ↔ 保留码」自动保存。
     * 循环体串行 async：每轮等 savePair/saveDirect 落库刷新完成后再取新队头；
     * 退出条件（任一满足即停）：队列绑完 / 油墨时效过期（pair 模式）/ 保存失败 /
     * 用户点「停止连绑」或「清空重扫」（autoRun 置 false）/ 切换绑定模式 / 表格被清空。
     * 每轮间隔让出主线程（await 本身即让出），UI 可实时刷新队头与进度。
     */
    async startAutoRun () {
      if (this.autoRun) return;
      this.autoRun = true;
      while (this.autoRun) {
        // 退出条件：无表格队列 / 无保留的第 ② 步码 / 油墨超时（pair 锁 ②、ship 锁 ③ 自动配对油墨）
        if (!this.pvdCodes.length || !this.labelInput.trim() ||
          (this.bindMode === 'pair' && this.inkExpired) ||
          (this.bindMode === 'ship' && this.inkInput.trim() && this.inkExpired)) {
          this.autoRun = false;
          break;
        }
        const target = this.nextPvdRow;
        if (!target) break; // 队列已全部绑定：连绑完成
        this.digitInput = target.code; // 队头码进第 ① 步（UI 可见当前正在绑的码）
        const ok = this.bindMode === 'pair'
          ? await this.savePair()
          : await this.saveDirect();
        if (!ok) break; // 保存失败（含被校验拒绝）：停止连绑，保留现场人工处理
      }
      this.autoRun = false;
      if (this.pvdCodes.length && !this.nextPvdRow) {
        this.say('ok', '自动连绑完成：表格队列已全部绑定');
      }
    },
    /** 停止自动连绑（停止后保留第 ② 步码与队头现场，可手动继续或换码） */
    stopAutoRun () {
      this.autoRun = false;
    },
    /* ---------- 保存分流 ---------- */
    saveCurrent () {
      if (this.bindMode === 'pair') return this.savePair();
      return this.saveDirect();
    },
    /* ---------- 配对保存（需求 1 + 2） ---------- */
    clearPair () {
      this.autoRun = false; // 清空重扫即中断自动连绑
      this.digitInput = '';
      this.labelInput = '';
      this.inkInput = ''; // 出货直绑第③步自动配对油墨码一并清空（单清 ②/③ 用下方专用方法）
      this.step = 'digit';
      this.say('', '');
    },
    /** 回到队头（ship 跳序场景）：只清第 ① 步录入，保留 ② 出货码 / ③ 油墨码继续连扫 */
    backToHead () {
      this.digitInput = '';
      this.step = 'digit';
      this.say('', '');
    },
    /** 换新出货码（ship ② 保留态）：只清 ② 出货码，③ 油墨码保留（换箱不换墨） */
    clearLabelOnly () {
      this.labelInput = '';
      this.step = 'label';
      this.say('ok', '出货码已清空，请扫新出货码');
    },
    /** 换新油墨码（ship ③ 保留态）：只清 ③ 油墨码，换墨后重扫 */
    clearInkInput () {
      this.inkInput = '';
      this.say('ok', '油墨追溯码已清空，请扫新油墨码');
    },
    /**
     * 补配油墨（ship 模式）串行入口：连续扫入不同油墨码时按序排队补配，
     * 避免两轮循环并发读写 pendingInkDigits 互相覆盖（运行期间新入队项会被
     * 上一轮的结果赋值抹掉，导致该直绑永远漏配油墨）
     */
    backfillInkPairs (ink) {
      const run = () => this.runBackfill(ink);
      // 共享链保证多轮补配串行（上一轮失败也继续下一轮，fillInkStep 不 await 各自排队）；
      // 返回值挂在本轮 run 之后——调用方（fillInkStep）拿到的是自己这轮的补配条数，
      // 而非链上最后一轮的结果；错误统一转 0，链路不因单轮异常中断
      const p = this._inkChain ? this._inkChain.then(run, run) : run();
      this._inkChain = p.then(() => 0, () => 0);
      return p.then(n => n || 0, () => 0);
    },
    /**
     * 补配油墨单轮执行：把「先直绑、油墨码后录入」期间积攒的待补 PVD
     * （pendingInkDigits，仅本会话内精确记录，不回溯历史）逐条补写油墨配对，
     * 新配对沿用各直绑记录的文档归属，保持两条链路文档一致。
     * 返回本轮补配成功的条数（单条失败不中断，保留在待补清单下轮可再补）
     */
    async runBackfill (ink) {
      if (!this.pendingInkDigits.length) return 0;
      // 快照后逐条处理：本轮只补快照内的项；运行期间新入队的待补项
      // （如并发 inkless 直绑）保留进下一轮，不会被本轮结果赋值抹掉
      const snapshot = this.pendingInkDigits.slice();
      const byDigit = {};
      for (let i = 0; i < this.shipPairs.length; i++) {
        const p = this.shipPairs[i];
        const d = String((p && p.digitCode) || '').trim();
        if (d && !byDigit[d]) byDigit[d] = p; // 同 PVD 直绑唯一（重绑覆盖），取首条即可
      }
      const remain = [];
      let done = 0;
      for (let i = 0; i < snapshot.length; i++) {
        const digit = snapshot[i];
        const sp = byDigit[digit];
        // 直绑记录已不存在（被删除）：直接出队不再补
        if (!sp) continue;
        try {
          await savePairBinding({
            digitCode: digit,
            labelCode: ink,
            docId: sp.docId,
            docName: sp.docName,
            createdAt: this.nowStr()
          });
          queueBinding('pair-save', { digitCode: digit, labelCode: ink, docId: sp.docId, docName: sp.docName });
          done++;
        } catch (e) {
          remain.push(digit); // 单条失败保留待补，不中断其余补配
        }
      }
      // 快照长度之后的追加项 = 本轮运行期间新入队的待补项，并入保留清单
      const during = this.pendingInkDigits.slice(snapshot.length);
      this.pendingInkDigits = remain.concat(during);
      if (done) await this.refreshAll();
      return done;
    },
    /* ---------- 跨机自动补配油墨（ship 模式） ---------- */
    /**
     * 直绑落库后反查该 PVD 的油墨配对并补齐本机三码链路。
     * 场景：油墨配对在其他工位完成（先扫 PVD↔油墨码），本机装箱直绑时第③步未扫油墨码。
     * 查找顺序：本机优先 → 服务器补空白。
     *   本机优先：操作工在本机扫的 ③ 油墨码 / 本机既有配对是本机操作事实，
     *   绝不允许被镜像值覆盖（服务器值只填「本机没有」的空白，后写赢口径不被破坏）。
     *   他机重绑新油墨后本机旧值的收敛：下一次同 PVD 重绑直绑时按当时事实重查。
     *   服务器命中（本机无此配对）→ 镜像写入本机 pair-bindings（沿用直绑文档归属；
     *   不回投 pair-save，该值本来就来自服务器，重复上报徒增事件量）。
     * @param {string} digit 产品PVD码
     * @param {object} doc 本次直绑归属的文档 { docId, docName }（镜像落库归属用）
     * @returns {Promise<object|null>} { label, source: 'local'|'server' }；未命中/不可用返回 null
     */
    async syncInkFromServer (digit, doc) {
      // 本机优先：已有配对直接采用（操作工扫的码/此前镜像，均不重写不覆盖）
      try {
        const local = await findPairByDigit(digit);
        if (local && local.labelCode) {
          return { label: String(local.labelCode), source: 'local' };
        }
      } catch (e) { /* 本机查询失败继续走服务器，不阻断直绑 */ }
      // 服务器反查：仅 Electron 且已配置同步服务时可用；网络级连续失败后熔断跳过
      // （服务器宕机时避免每件直绑/每轮重试都干等 3s 查询超时，拖慢自动连绑节奏）
      if (!(window.electronAPI && window.electronAPI.querySync) || !this.syncBaseUrl) return null;
      if (this._syncInkFailAt && Date.now() - this._syncInkFailAt < 60000) return null;
      try {
        const r = await window.electronAPI.querySync('pair', digit);
        // role='digit'：必须是「该码作为产品PVD码」的配对（防扫到油墨码视角的误镜像）
        if (!(r && r.ok && r.data && r.data.pair && r.data.role === 'digit')) return null;
        const label = String(r.data.pair.labelCode || '').trim();
        if (!label) return null;
        // TOCTOU 防覆盖：反查期间操作工可能刚扫了 ③（写库已发生）——镜像前重读本机，
        // 出现本机配对即放弃镜像（操作工本机输入优先于跨机镜像，后写赢口径不被破坏）
        try {
          const recheck = await findPairByDigit(digit);
          if (recheck && recheck.labelCode) {
            return { label: String(recheck.labelCode), source: 'local' };
          }
        } catch (e2) { /* 重读失败按无本机配对继续镜像 */ }
        // 镜像落库：沿用本次直绑的文档归属（同一件产品的三条绑定归同一文档）；
        // 写库失败按未命中返回空，调用方保持待补状态（清单在，下轮重试）
        await savePairBinding({
          digitCode: digit,
          labelCode: label,
          docId: doc.docId,
          docName: doc.docName,
          createdAt: this.nowStr()
        });
        return { label: label, source: 'server' };
      } catch (e) {
        // 网络级失败记录时间戳触发 60s 熔断；写库失败同样走熔断（下轮重试再试）
        this._syncInkFailAt = Date.now();
        return null;
      }
    },
    /**
     * 定时跨机补配：对「直绑时服务器暂无配对」的 PVD 周期性反查
     *（1号机后扫油墨的时序——配对事件晚于直绑到达服务器）。
     * 串行执行防并发重入；单条失败保留下一轮再试；命中或超时限即出队。
     * 返回本轮同步成功条数。
     */
    async runSyncInkBackfill () {
      if (!this.pendingSyncInkDigits.length) return 0;
      const snapshot = this.pendingSyncInkDigits.slice();
      const remain = [];
      let done = 0;
      for (let i = 0; i < snapshot.length; i++) {
        const digit = snapshot[i];
        // 直绑记录已不存在（被删除/换箱重绑走了别的链路）：出队不再补
        const sp = this.shipPairs.find(p => String(p && p.digitCode) === digit);
        if (!sp) continue;
        const got = await this.syncInkFromServer(digit, { docId: sp.docId, docName: sp.docName });
        if (got && got.label) {
          // 本机兜底命中的场景（如操作工已事后扫③）同样视为已收敛，出队停止重试
          done++;
          delete this.pendingSyncInkAt[digit];
        } else {
          // 超时放弃（纯 inkless 产品服务器上永远不会出现）：释放重试压力
          const queuedAt = this.pendingSyncInkAt[digit] || 0;
          if (queuedAt && Date.now() - queuedAt > SYNC_INK_GIVEUP_MS) {
            delete this.pendingSyncInkAt[digit];
          } else {
            remain.push(digit);
          }
        }
      }
      // 快照长度之后的追加项 = 本轮运行期间新入队的待补项，并入保留清单
      const during = this.pendingSyncInkDigits.slice(snapshot.length);
      this.pendingSyncInkDigits = remain.concat(during);
      if (done) await this.refreshAll();
      return done;
    },
    /**
     * 跨机补配串行入口：与 runBackfill（操作工扫③补配）共用同一条 _inkChain，
     * 两条补配通道串行执行——同一 PVD 可能同时在两个待补清单里，
     * 并发写 pair-bindings 会互相覆盖（谁后写谁赢不确定）且上报口径分裂。
     * 定时器每 15s 触发一轮，多轮触发自动排队。
     */
    retrySyncInkBackfill () {
      // 仅 ship 模式 + 配置了服务器 + 在线时执行；离线静默（清单保留，恢复后自动收敛）
      if (this.bindMode !== 'ship' || !this.syncBaseUrl || !this.syncOk) return 0;
      const run = () => this.runSyncInkBackfill();
      const p = this._inkChain ? this._inkChain.then(run, run) : run();
      this._inkChain = p.then(() => 0, () => 0);
      return p.then(n => n || 0, () => 0);
    },
    /**
     * 保存配对。返回 true=已落库（自动连绑循环据此继续）、false=空输入/校验拒绝/保存失败。
     * 成功后油墨码保留、只清第 ① 步；有表格队列时自动启动/延续连绑
     *（首对由扫码/手动触发，后续各对全部自动，直到队列绑完或被中断）。
     */
    async savePair () {
      let digit = this.digitInput.trim();
      const label = this.labelInput.trim();
      // 表格模式：第 ① 步未录入（只读展示未经过扫码确认）时自动取队头码，
      // 手动输入第 ② 步码后直接回车/点保存也能按顺序完成绑定
      if (!digit && this.nextPvdRow) digit = this.nextPvdRow.code;
      if (!digit && !label) return false;
      if (!digit || !label) {
        this.say('warn', digit ? '还差油墨追溯码，请扫第 ② 步' : '还差产品PVD码，请扫第 ① 步');
        return false;
      }
      if (!isPvdCode(digit) || splitRuleCode(digit)) {
        this.say('warn', '产品PVD码应为字母/数字组合（可含连字符，如 HN0116B23H）：' + digit);
        return false;
      }
      if (digit === label) {
        this.say('warn', '两个码相同，请核对后重扫');
        return false;
      }
      if (this.inkExpired) {
        this.say('warn', '油墨已超过 4 小时（或未确认），请更换油墨并点击「已更换油墨」后保存');
        return false;
      }
      this.saving = true;
      try {
        const doc = await this.resolveDoc();
        // 重绑即覆盖：savePairBinding 只删同 PVD 码旧关系（油墨码不清，一码挂多 PVD）
        await savePairBinding({
          digitCode: digit,
          labelCode: label,
          docId: doc.docId,
          docName: doc.docName,
          createdAt: this.nowStr()
        });
        // 先刷新再取「下一个」：nextPvdRow 依赖本机绑定列表，顺序反了会提示刚绑完的码
        await this.refreshAll();
        // 本机落库成功：投递后台同步（异步不阻塞，失败自动重试）
        queueBinding('pair-save', { digitCode: digit, labelCode: label, docId: doc.docId, docName: doc.docName });
        // 油墨码保留（同一油墨连续配对多件）：只清第 ① 步、回到第 ① 步
        this.digitInput = '';
        this.step = 'digit';
        if (this.nextPvdRow) {
          // 队列还有未绑定码：提示下一个并启动/延续自动连绑（首对成功即开始整表连绑）
          this.say('ok', '配对成功：' + digit + ' ↔ ' + label +
            (doc.docName ? '（' + doc.docName + '）' : '') + '，下一个：' + this.nextPvdRow.code);
          if (!this.autoRun) this.startAutoRun();
        } else {
          this.say('ok', '配对成功：' + digit + ' ↔ ' + label +
            (doc.docName ? '（' + doc.docName + '）' : '') +
            (this.pvdCodes.length ? '，表格队列已全部绑定' : ''));
        }
        return true;
      } catch (e) {
        this.say('warn', '保存失败：' + e.message);
        return false;
      } finally {
        this.saving = false;
      }
    },
    /* ---------- 出货直绑保存（v8：1码 ↔ 4码 装箱直绑 + ③油墨自动配对） ---------- */
    /**
     * 保存出货直绑。返回 true=已落库（自动连绑循环据此继续）、false=校验拒绝或保存失败。
     * 成功后出货码、油墨码均保留（同一箱连续装多件 / 同一油墨连续配对）、只清第 ① 步；
     * 有表格队列时自动启动/延续连绑。
     * ③ 油墨码有保留值时随本件直绑同笔自动写入油墨配对（pair-bindings + pair-save 同步）：
     * 一个 PVD 同时只在一个箱、只配一个油墨码，直绑覆盖时油墨配对同步覆盖，两链路一致；
     * 不扫 ③ 则仅直绑（油墨配对可跳过，兼容不需要油墨链路的场景）
     */
    async saveDirect () {
      let digit = this.digitInput.trim();
      const ship = this.labelInput.trim();
      const ink = this.inkInput.trim();
      // 表格模式：第 ① 步未录入（只读展示未经过扫码确认）时自动取队头码，
      // 手动输入第 ② 步码后直接回车/点保存也能按顺序完成绑定
      if (!digit && this.nextPvdRow) digit = this.nextPvdRow.code;
      if (!digit && !ship && !ink) return false;
      if (!digit || !ship) {
        this.say('warn', digit ? '还差出货码，请扫第 ② 步' : '还差产品PVD码，请扫第 ① 步');
        return false;
      }
      if (!isPvdCode(digit) || splitRuleCode(digit)) {
        this.say('warn', '产品PVD码应为字母/数字组合（可含连字符，如 HN0116B23H）：' + digit);
        return false;
      }
      if (ship.indexOf('\n') >= 0) {
        this.say('warn', '出货码应为单行码，请核对后重扫');
        return false;
      }
      if (digit === ship) {
        this.say('warn', '两个码相同，请核对后重扫');
        return false;
      }
      // 油墨配对附加校验：码值不得与 PVD/出货码相同（与 savePair 同标准）
      if (ink && (ink === digit || ink === ship)) {
        this.say('warn', '油墨追溯码与产品PVD码/出货码相同，请核对后重扫');
        return false;
      }
      // 油墨时效闸门（与 savePair 同标准）：已扫 ③ 进入油墨链路后，超时不得产生新油墨配对；
      // 未扫 ③（inkless 装箱）不受限。提示操作工确认换墨并扫新油墨码
      if (ink && this.inkExpired) {
        this.say('warn', '油墨已超过 4 小时（或未确认），请更换油墨、点「已更换油墨」并扫新油墨码后再保存');
        return false;
      }
      this.saving = true;
      try {
        const doc = await this.resolveDoc();
        // 重绑即覆盖：saveShipPair 内部先删同 PVD 码旧直绑再写入（一个 PVD 同时只在一个箱）
        await saveShipPair({
          digitCode: digit,
          shipmentCode: ship,
          docId: doc.docId,
          docName: doc.docName,
          createdAt: this.nowStr()
        });
        // 记录本件直绑是否已实际写入油墨配对（区分「有油墨码但写库失败」的待补场景）
        let inkInked = false;
        // 跨机同步来的油墨码（来源为服务器反查命中）：不上报 pair-save（服务器已有）
        let inkSynced = '';
        // ③ 油墨码保留值随本件直绑自动配对；savePairBinding 只删同 PVD 旧关系，
        // 与直绑「重绑即覆盖」口径一致，两链路对同一 PVD 始终指向同一箱/同一油墨；
        // 未配油墨（inkless）时走跨机自动补配：先本机后服务器反查该 PVD 的油墨配对
        // （其他工位可能已在油墨配对机上扫过这对码并上报），命中即镜像落库三码齐；
        // 油墨配对失败不回滚直绑（直绑已落库，回滚会产生更复杂的补偿逻辑）：
        // 单独提示 + 记入待补清单，油墨码下次录入/定时重试时自动补配
        if (ink) {
          try {
            await savePairBinding({
              digitCode: digit,
              labelCode: ink,
              docId: doc.docId,
              docName: doc.docName,
              createdAt: this.nowStr()
            });
            inkInked = true;
          } catch (inkErr) {
            if (!this.pendingInkDigits.some(d => d === digit)) this.pendingInkDigits.push(digit);
            this.say('warn', '直绑已保存，油墨配对写入失败（稍后自动补配）：' + ((inkErr && inkErr.message) || '未知错误'));
          }
        } else {
          // inkless 直绑：立即反查一次（其他工位可能已先配好油墨并上报），
          // 未命中则同时进两个待补清单——
          //   pendingSyncInkDigits：定时器 15s 反查（覆盖「1号机后扫油墨」时序）
          //   pendingInkDigits：操作工事后扫③油墨码时的本地补配（原链路不能丢）
          const synced = await this.syncInkFromServer(digit, doc);
          if (synced && synced.label) {
            inkInked = true;
            // 仅服务器镜像来源才标「跨机同步」；本机已有配对不算同步（提示不误导）
            inkSynced = synced.source === 'server' ? synced.label : '';
          } else {
            if (!this.pendingInkDigits.some(d => d === digit)) this.pendingInkDigits.push(digit);
            if (!this.pendingSyncInkDigits.some(d => d === digit)) {
              this.pendingSyncInkDigits.push(digit);
              this.$set(this.pendingSyncInkAt, digit, Date.now());
            }
          }
        }
        // ③ 已扫但油墨配对写入失败：也入跨机待查清单（服务器可能有该 PVD 的配对可镜像救回）
        if (ink && !inkInked && !this.pendingSyncInkDigits.some(d => d === digit)) {
          this.pendingSyncInkDigits.push(digit);
          this.$set(this.pendingSyncInkAt, digit, Date.now());
        }
        // 先刷新再取「下一个」：nextPvdRow 依赖本机绑定列表，顺序反了会提示刚绑完的码
        await this.refreshAll();
        // 本机落库成功：投递后台同步（异步不阻塞，失败自动重试）；
        // 油墨配对仅在本机写入成功时上报（写入失败走待补清单，补配成功后由补配流程上报）；
        // 跨机同步来的配对不上报（服务器已有该配对，重复上报无副作用但徒增事件量）
        queueBinding('ship-save', { digitCode: digit, shipmentCode: ship, docId: doc.docId, docName: doc.docName });
        if (inkInked && !inkSynced) queueBinding('pair-save', { digitCode: digit, labelCode: ink, docId: doc.docId, docName: doc.docName });
        // 出货码、油墨码均保留（同一箱连续装多件）：只清第 ① 步、回到第 ① 步
        this.digitInput = '';
        this.step = 'digit';
        if (this.nextPvdRow) {
          // 队列还有未绑定码：提示下一个并启动/延续自动连绑（首件成功即开始整表连绑）
          this.say('ok', '直绑成功：' + digit + ' → ' + ship + (ink ? '（油墨：' + ink + '）' : (inkSynced ? '（油墨：' + inkSynced + '，跨机同步）' : '（未配油墨）')) +
            (doc.docName ? '（' + doc.docName + '）' : '') + '，下一个：' + this.nextPvdRow.code);
          if (!this.autoRun) this.startAutoRun();
        } else {
          this.say('ok', '直绑成功：' + digit + ' → ' + ship + (ink ? '（油墨：' + ink + '）' : (inkSynced ? '（油墨：' + inkSynced + '，跨机同步）' : '（未配油墨）')) +
            (doc.docName ? '（' + doc.docName + '）' : '') +
            (this.pvdCodes.length ? '，表格队列已全部绑定' : ''));
        }
        return true;
      } catch (e) {
        this.say('warn', '保存失败：' + e.message);
        return false;
      } finally {
        this.saving = false;
      }
    },
    /**
     * 文档归属共用（配对与直绑）：名称已存在则归属，新名称自动创建；
     * 创建后 refreshAll 会顺带刷新两份清单，调用方无需重复处理
     */
    async resolveDoc () {
      const name = this.docInput.trim();
      if (!name) return { docId: null, docName: '' };
      const exist = this.docs.find(d => d.name === name);
      if (exist) return { docId: exist.id, docName: exist.name };
      const docId = await saveDoc({ name: name, createdAt: this.nowStr() });
      await this.refreshAll();
      // 新文档同步后台（仅创建时投递；归属已有文档无需上报）
      queueBinding('doc-create', { docId: String(docId), name: name });
      return { docId: docId, docName: name };
    },
    /* ---------- 绑定清单 ---------- */
    removePair (row) {
      this.$confirm('删除配对：' + row.digitCode + ' ↔ ' + row.labelCode + '？', '解绑', { type: 'warning' })
        .then(() => deletePairBinding(row.id))
        .then(() => {
          // 删除同步后台（按 digitCode 业务键软删；重绑覆盖场景由 pair-save 全量覆盖）
          queueBinding('pair-delete', { digitCode: row.digitCode });
          return this.refreshAll();
        })
        .then(() => this.$message.success('已删除'))
        .catch(e => {
          if (e && e.message) this.$message.error(e.message);
        });
    },
    removeShipPair (row) {
      this.$confirm('删除直绑：' + row.digitCode + ' → ' + row.shipmentCode + '？', '解绑', { type: 'warning' })
        .then(() => deleteShipPairBinding(row.id))
        .then(() => {
          // 删除同步后台（按 digitCode 业务键软删）
          queueBinding('ship-delete', { digitCode: row.digitCode });
          return this.refreshAll();
        })
        .then(() => this.$message.success('已删除'))
        .catch(e => {
          if (e && e.message) this.$message.error(e.message);
        });
    },
    /* ---------- Excel 对照表导出（需求 2：配对清单 + 直绑清单共用落盘逻辑） ---------- */
    async exportExcel (kind) {
      // 事件绑定统一传 'pair'/'ship'；直绑清单字段与配对清单同构，仅列名/仓不同
      const isShip = kind === 'ship';
      const list = isShip ? this.filteredShipPairs : this.filteredPairs;
      if (!list.length) return;
      this.exporting = true;
      try {
        const docLabel = (this.filterDocId == null || this.filterDocId === '')
          ? '全部文档'
          : (this.currentFilterDocName() || '未分组');
        const listName = isShip ? '出货直绑清单' : '码对绑定清单';
        const secondCol = isShip ? '出货码（4码）' : '油墨追溯码';
        // AOA 组表：标题行（系统名）+ 信息行（文档/导出时间）+ 明细——两码均在列
        const rows = [
          ['华源湘条码追溯系统 —— ' + listName],
          ['文档', docLabel, '导出时间', this.nowStr()],
          ['序号', '产品PVD码', secondCol, '所属文档', '绑定时间']
        ];
        list.forEach((p, i) => {
          const second = isShip ? p.shipmentCode : p.labelCode;
          rows.push([i + 1, p.digitCode, second, p.docName || '未分组', p.createdAt]);
        });
        const wb = XLSX.utils.book_new();
        XLSX.utils.book_append_sheet(wb, XLSX.utils.aoa_to_sheet(rows), listName);
        const stamp = this.nowStr().replace(/[-: ]/g, '');
        const fileName = listName + '-' + docLabel + '-' + stamp + '.xlsx';
        // 桌面版经主进程保存对话框写盘；浏览器 dev 无 electronAPI，降级为浏览器下载
        if (window.electronAPI && window.electronAPI.exportExcelFile) {
          const u8 = new Uint8Array(XLSX.write(wb, { bookType: 'xlsx', type: 'array' }));
          const r = await window.electronAPI.exportExcelFile(fileName, u8);
          if (r && r.ok) this.$message.success('已导出：' + r.path);
          else if (r && !r.canceled) this.$message.error((r && r.error) || '导出失败');
        } else {
          XLSX.writeFile(wb, fileName);
          this.$message.success('已导出（浏览器下载）：' + fileName);
        }
      } catch (e) {
        this.$message.error('导出失败：' + e.message);
      } finally {
        this.exporting = false;
      }
    },
    currentFilterDocName () {
      const doc = this.docs.find(d => d.id === this.filterDocId);
      return doc ? doc.name : '';
    }
  }
};
</script>

<style lang="less" scoped>
.doc-row,
.mode-row,
.code-row,
.btn-row {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
  flex-wrap: wrap;
}

/* 油墨时效状态条：正常绿色 / 超时红色（超时锁定第 ② 步录入） */
.ink-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 12px;
  border-radius: 4px;
  font-size: 13px;
  margin-bottom: 10px;
  flex-wrap: wrap;

  &.ink-ok {
    background: #f6ffed;
    color: #389e0d;
    border: 1px solid #b7eb8f;
  }

  &.ink-warn {
    background: #fff1f0;
    color: #cf1322;
    border: 1px solid #ffa39e;
  }

  .ink-reset {
    color: #389e0d;
  }
}

.row-label {
  flex: none;
  width: 104px;
  text-align: right;
  font-size: 13px;
  color: #666;
}

/* 后台同步状态条：正常浅蓝、积压/断连浅黄提醒 */
.sync-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 6px 12px;
  margin-bottom: 10px;
  font-size: 12px;
  color: #4a6b8a;
  background: #f0f7ff;
  border: 1px solid #d4e6f7;
  border-radius: 4px;

  &.sync-warn {
    color: #8c6d1f;
    background: #fdf6ec;
    border-color: #f5dab1;
  }
}

.sync-cfg {
  .sync-cfg-label {
    margin: 8px 0 4px;
    font-size: 12px;
    color: #909399;
  }

  .sync-cfg-client {
    margin: 0 0 8px;
    font-family: Consolas, monospace;
    font-size: 12px;
    color: #409eff;
    user-select: all;
  }

  .sync-cfg-last {
    margin: 0 0 8px;
    font-size: 12px;
    color: #c0c4cc;
  }
}

/* 数据源栏：路径等宽字体展示、进度与错误提示紧凑排列 */
.source-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
  flex-wrap: wrap;

  .source-upload {
    display: inline-block;
  }

  .source-path {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-size: 12px;
    font-family: Consolas, 'Courier New', monospace;
    color: #666;
  }

  .source-progress {
    flex: none;
    font-size: 12px;
    color: #096dd9;
  }

  .source-err {
    flex: none;
    font-size: 12px;
    color: #cf1322;
  }
}

/* 跳序录入提示：队头码与录入码不一致时展示 */
.off-queue-tip {
  font-size: 12px;
  color: #d48806;

  .danger-link {
    padding: 0;
  }
}

/* 第②步「换新码」入口：保留码状态下展示，避免误解为还在等待第②步扫码 */
.label-clear {
  padding: 0;
  color: #cf1322;
}

/* 自动连绑状态条：与消息条同布局，动作按钮靠右 */
.auto-run-bar {
  .el-button {
    margin-left: auto;
  }
}

.doc-select {
  width: 320px;
}

/* 步骤行：当前待扫码步骤高亮（扫码枪自动填入目标） */
.code-row {
  padding: 8px 10px;
  border-radius: 6px;
  border: 1px solid transparent;

  &.active {
    background: #e6f7ff;
    border-color: #91d5ff;
  }

  .step-tag {
    color: #333;
    font-weight: 600;
  }

  .code-input {
    width: 380px;
  }
}

.btn-row {
  .tip-text {
    font-size: 12px;
    color: #999;
  }
}

.pair-msg {
  padding: 8px 12px;
  border-radius: 4px;
  font-size: 13px;
  word-break: break-all;

  &.msg-ok {
    background: #f6ffed;
    color: #389e0d;
    border: 1px solid #b7eb8f;
  }

  &.msg-warn {
    background: #fff1f0;
    color: #cf1322;
    border: 1px solid #ffa39e;
  }
}

.rec-bar {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 10px;
  flex-wrap: wrap;

  .filter-select {
    width: 200px;
  }

  .rec-count {
    font-size: 13px;
    color: #666;
  }
}

.rec-page {
  margin-top: 10px;
  text-align: right;
}

.danger-link {
  color: #f5222d;
}
</style>
