<template>
  <div class="team-page">
    <!-- 左侧: 任务历史栏(团队委托单列表) -->
    <div class="team-aside">
      <!-- 头部: 标题(新建不需要按钮——执行任务时后端自动接单) -->
      <div class="aside-header">
        <span>任务历史</span>
      </div>
      <!-- 任务列表: 可滚动; 点整行回看该任务的协作时间线与报告 -->
      <div class="aside-list">
        <div
            v-for="t in tasks"
            :key="t.id"
            :class="['task-item', {active: t.id === currentId}]"
            @click="openTask(t)"
        >
          <!-- 任务标题: 超长省略号 -->
          <div class="task-title">{{ t.task }}</div>
          <!-- 元信息行: 状态标签 + token账单 -->
          <div class="task-meta">
            <span :class="['status-tag', t.status]">{{ STATUS_TEXT[t.status] || t.status }}</span>
            <span v-if="t.tokens" class="task-tokens">{{ t.tokens }} tokens</span>
          </div>
        </div>
        <!-- 空态: 一张委托单都没有时的友好提示 -->
        <div v-if="!tasks.length" class="aside-empty">还没有任务<br>在右侧下达第一个任务</div>
      </div>
    </div>

    <!-- 右侧: 工作台主区(下达任务 -> 看接力棒传递 -> 读报告) -->
    <div class="team-main">
      <!-- 任务输入卡: 常驻顶部, 随时可以下达新任务 -->
      <div class="task-input-card">
        <el-input
            v-model="taskText"
            type="textarea"
            :rows="2"
            resize="none"
            placeholder="描述一个任务交给多智能体团队, Ctrl+Enter 执行"
            @keydown.ctrl.enter="handleRun"
        />
        <div class="input-row">
          <!-- 示例任务快捷入口: 点一下填进输入框(招牌演示: 时间->计算->天气三连) -->
          <div class="samples">
            <span v-for="s in SAMPLES" :key="s" class="sample-chip" @click="taskText = s">{{ s }}</span>
          </div>
          <!-- 双按钮互斥: 平时"执行任务", 执行中切换成红色"停止" -->
          <el-button v-if="!running" type="primary" :disabled="!taskText.trim()" @click="handleRun">执行任务</el-button>
          <el-button v-else type="danger" plain @click="handleStop">停止</el-button>
        </div>
      </div>

      <!-- 执行区: 有任务才显示(执行中实时接力 / 历史回看重画) -->
      <div v-if="hasTask" class="run-area">
        <!-- ===== 团队成员条: 四名成员的工位牌, 谁在干活谁亮灯 ===== -->
        <div class="team-card">
          <div class="team-head">👥 团队成员</div>
          <div class="members">
            <div
                v-for="w in workers"
                :key="w.name"
                :class="['member-chip', w.name, {active: activeWorker === w.name}]"
            >
              <!-- 在干活的成员: 名字前加转圈 -->
              <el-icon v-if="activeWorker === w.name" class="spin"><Loading/></el-icon>
              <span class="member-label">{{ w.label }}</span>
              <span class="member-duty">{{ w.duty }}</span>
            </div>
          </div>
        </div>

        <!-- ===== 协作时间线卡: 派单卡与产出卡交替的"接力实录" ===== -->
        <div class="rounds-card">
          <div class="rounds-head">🔄 协作过程</div>
          <div class="rounds">
            <template v-for="(r, i) in rounds" :key="i">
              <!-- 派单卡: 调度员点将(蓝色系) -->
              <div v-if="r.kind === 'route'" class="round-card route-card">
                <div class="round-title">
                  <span class="round-no">第{{ r.roundNo }}轮</span>
                  <span class="role-badge supervisor">调度员</span>
                  <span class="route-arrow">派单 →</span>
                  <span :class="['role-badge', r.next]">{{ roleLabel(r.next) }}</span>
                </div>
                <!-- 派单指令: 调度员的原话 -->
                <div class="route-instruction">「{{ r.instruction }}」</div>
              </div>
              <!-- 产出卡: 工人交作业(各角色自己的配色) -->
              <div v-else class="round-card member-card" :class="r.worker">
                <div class="round-title">
                  <span class="role-badge" :class="r.worker">{{ roleLabel(r.worker) }}</span>
                  <!-- 撰写员的产出就是报告, 时间线里只亮提示不复读全文 -->
                  <span v-if="r.worker === 'writer'" class="member-note">报告已生成(见下方报告卡)</span>
                  <span v-else-if="r.elapsedMs != null" class="member-time">{{ r.elapsedMs }}ms</span>
                </div>
                <!-- 工人汇报正文(撰写员除外) -->
                <div v-if="r.worker !== 'writer'" class="member-content">{{ r.content }}</div>
                <!-- 工具调用痕迹: 这轮用了哪些工具(等宽字体, 逐行小字) -->
                <div v-if="r.trace && r.trace.length" class="member-trace">
                  <div v-for="(line, j) in r.trace" :key="j" class="trace-line">🔧 {{ line }}</div>
                </div>
              </div>
            </template>
            <!-- 接力进行中提示: 派单已到但产出未交 -->
            <div v-if="running && activeWorker && !rounds.length" class="round-waiting">团队集结中...</div>
          </div>
        </div>

        <!-- ===== 任务报告卡: 撰写员的流式输出 ===== -->
        <div class="report-card">
          <div class="report-head">
            📝 任务报告
            <!-- 账单条: 全程token总账+总耗时(done帧交账后才有) -->
            <span v-if="usage" class="usage">
              tokens {{ usage.total_tokens }}<template v-if="elapsedMs != null"> · 耗时 {{ elapsedMs }}ms</template>
            </span>
          </div>
          <!-- 报告正文: markdown渲染(先转义再解析, XSS策略与单智能体页同款) -->
          <div v-if="report" class="report-body md" v-html="renderMarkdown(report)"></div>
          <!-- 占位: 团队还没跑到撰写员时报告区先亮提示 -->
          <div v-else-if="running" class="report-waiting">撰写员最后一个上场, 报告生成后在这里输出...</div>
        </div>
      </div>

      <!-- 空态: 还没有任务时的欢迎页 -->
      <div v-else class="empty-welcome">
        <div class="welcome-icon">👥</div>
        <p>我是多智能体团队</p>
        <p class="welcome-tip">给我一个任务, 调度员会拆解派单, 专职工人接力执行, 撰写员交付报告</p>
      </div>
    </div>
  </div>
</template>

<script setup>
// onMounted: 进页面后拉任务历史; ElMessage: 错误提示; computed: hasTask派生状态
import {computed, onMounted, ref} from 'vue'
import {ElMessage} from 'element-plus'
// 任务历史接口(任务执行走useTeamStream的fetch流, 不走axios)
import {listTasks} from '@/api/team'
import {useTeamStream} from '@/composables/useTeamStream'
// marked: markdown渲染引擎(与单智能体页同款; 报告基本无代码, 不配hljs高亮, 保持轻量)
import {marked} from "marked";

// ===== 页面状态 =====
// 任务输入框内容
const taskText = ref('')
// 任务历史列表(后端按id倒序, 最新委托排最前)
const tasks = ref([])
// 当前查看的任务id(null=正在执行的新任务; 执行中的高亮在done帧拿到taskId后才对上号)
const currentId = ref(null)
// 团队成员名单(team帧/历史快照回填, 成员条的数据源)
const workers = ref([])
// 协作实录: 派单卡与产出卡交替的数组(时间线的数据源)
const rounds = ref([])
// 当前正在干活的成员名(route帧点亮, member帧熄灭; null=没人亮灯)
const activeWorker = ref(null)
// 最终报告(delta逐段拼出来; 历史回看时整段填入)
const report = ref('')
// 全程账单(done帧交账: {input_tokens, output_tokens, total_tokens...})
const usage = ref(null)
// 全程耗时毫秒(done帧交账)
const elapsedMs = ref(null)

// 执行区显隐: 有成员或有实录就亮(新任务team帧到达/历史回看都会点亮)
const hasTask = computed(() => workers.value.length > 0 || rounds.value.length > 0)

// 示例任务: 点一下填进输入框(第三个就是本阶段的招牌三连演示: 时间->计算->天气)
const SAMPLES = [
  '现在几点了？',
  '查一下北京现在的天气',
  '现在几点了？算算距离2027年元旦还有多少天，北京今天适合户外跑步吗？'
]

// 状态标签文案(历史列表的小标签; running只会在库里的"僵尸单"上出现, 如后端中途被杀)
const STATUS_TEXT = {running: '执行中', done: '完成', failed: '失败'}

// 成员名 -> 中文名(派单卡上"派单 → XX"要用)
const roleLabel = (name) => ({supervisor: '调度员', researcher: '调研员', analyst: '分析员', writer: '撰写员'}[name] || name)

// ===== 流式引擎接线: 六个回调对应六种帧 =====
const {running, run, stop} = useTeamStream(
    // onTeam 团队帧(第一帧): 成员名单到手, 画出成员条(全员待命灰灯)
    (team) => {
      workers.value = team.workers
    },
    // onRoute 派单帧: 调度员点将, 画一张派单卡并点亮被派成员的工位灯
    (r) => {
      rounds.value.push({kind: 'route', roundNo: r.roundNo, next: r.next, instruction: r.instruction})
      activeWorker.value = r.next
    },
    // onMember 完工帧: 工人交作业, 画一张产出卡并熄灭工位灯
    (m) => {
      rounds.value.push({kind: 'member', roundNo: m.roundNo, worker: m.worker,
                         content: m.content, trace: m.trace, elapsedMs: m.elapsedMs})
      activeWorker.value = null
    },
    // onDelta 报告增量帧: 打字机逐段拼接(撰写员的特权输出)
    (delta) => {
      report.value += delta
    },
    // onDone 结束帧: 交总账+认领任务id+刷新历史列表(新单已经落库, 拉回来置顶)
    (payload) => {
      usage.value = payload.usage
      elapsedMs.value = payload.elapsedMs
      currentId.value = payload.taskId
      loadTasks()
    },
    // onError 错误帧: 人话提示(历史列表照刷——失败的单也落库了)
    (msg) => {
      activeWorker.value = null
      ElMessage.error(msg)
      loadTasks()
    }
)

// ===== Markdown渲染管道(与单智能体页同款策略: 先转义再解析) =====
// XSS策略: 先把HTML标签全部转成实体, 任何标签都变纯文本, 再交给marked
const escapeHtml = (text) => {
  const map = {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}
  return text.replace(/[&<>"']/g, (ch) => map[ch]) // 命中谁换谁
}

const renderMarkdown = (text) => {
  if (!text) return '' // 空字符串直接给空串
  return marked.parse(escapeHtml(text)) // 先转义再解析, 两步走
}

// ===== 交互 =====
// 下达任务: 清空执行区(上一次的团队/实录/报告退场) -> 开流
const handleRun = () => {
  const task = taskText.value.trim()
  if (!task || running.value) return // 空任务或正在执行, 都不发
  // 执行区复位: 新任务从"一张白纸"开始画
  currentId.value = null
  workers.value = []
  rounds.value = []
  activeWorker.value = null
  report.value = ''
  usage.value = null
  elapsedMs.value = null
  taskText.value = '' // 清空输入框
  run(task) // 开流(不await: 边流边画)
}

// 停止任务: 断流即可(后端GeneratorExit时会把半截内容落库)
const handleStop = () => {
  stop()
  activeWorker.value = null
  loadTasks() // 刷新历史: 这张单在后端被标成failed
}

// 回看历史任务: 停旧流 -> 用库里的协作实录+报告重画执行区
const openTask = (t) => {
  if (running.value) stop() // 切换即中断(不然delta会写进旧任务的报告里!)
  currentId.value = t.id
  // 协作实录直接就是时间线结构(后端落库口径与实时帧同构), 原样入座
  workers.value = t.transcript?.workers || []
  rounds.value = (t.transcript?.rounds || []).map(r => ({...r}))
  activeWorker.value = null // 回看时没人干活, 工位灯全灭
  report.value = t.result || ''
  // 账单: 从任务的tokens/elapsedMs拼出账单条要的形状
  usage.value = t.tokens != null ? {total_tokens: t.tokens} : null
  elapsedMs.value = t.elapsedMs
}

// 拉任务历史(页面加载时/结单后/失败后都会刷)
const loadTasks = async () => {
  const res = await listTasks()
  tasks.value = res.data
}

// 页面一进来就拉历史(上次的委托单还在)
onMounted(() => {
  loadTasks()
})
</script>

<style scoped>
/* 整页: 左右分栏, 占满内容区(与单智能体页同款高度口径) */
.team-page {
  display: flex;
  height: calc(100vh - 132px);
}

/* ===== 左侧任务历史栏 ===== */
.team-aside {
  width: 240px;
  border-right: 1px solid #e4e7ed;
  background: #fff;
  display: flex;
  flex-direction: column;
}

.aside-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 12px 14px;
  font-weight: bold;
  border-bottom: 1px solid #e4e7ed;
}

.aside-list {
  flex: 1;
  overflow-y: auto;
}

/* 单张委托单: 标题+元信息两行 */
.task-item {
  padding: 10px 14px;
  cursor: pointer;
  border-bottom: 1px solid #f2f3f5;
}

.task-item:hover {
  background: #f5f7fa;
}

.task-item.active {
  background: #ecf5ff;
  border-right: 3px solid #409eff;
}

.task-title {
  font-size: 13px;
  color: #303133;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap; /* 标题超长省略号 */
}

.task-meta {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-top: 4px;
}

/* 状态标签: 三种状态三种颜色(绿=完成, 红=失败, 蓝=执行中) */
.status-tag {
  font-size: 11px;
  padding: 0 6px;
  border-radius: 3px;
  line-height: 18px;
}

.status-tag.done { background: #f0f9eb; color: #67c23a; }
.status-tag.failed { background: #fef0f0; color: #f56c6c; }
.status-tag.running { background: #ecf5ff; color: #409eff; }

.task-tokens {
  font-size: 11px;
  color: #c0c4cc;
}

.aside-empty {
  padding: 40px 16px;
  text-align: center;
  color: #909399;
  font-size: 13px;
  line-height: 1.8;
}

/* ===== 右侧主区 ===== */
.team-main {
  flex: 1;
  display: flex;
  flex-direction: column;
  background: #fafafa;
  overflow-y: auto; /* 主区整体滚动(输入卡固定在最上, 成员条+实录+报告往下长) */
  padding: 16px;
  gap: 14px;
}

/* 任务输入卡: 常驻顶部 */
.task-input-card {
  background: #fff;
  border: 1px solid #e4e7ed;
  border-radius: 8px;
  padding: 12px;
}

/* 输入卡底行: 示例chips居左, 执行按钮居右 */
.input-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-top: 8px;
}

.samples {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

/* 示例任务chip: 浅蓝底小标签, 点一下填进输入框 */
.sample-chip {
  font-size: 12px;
  color: #409eff;
  background: #ecf5ff;
  border: 1px solid #d9ecff;
  border-radius: 12px;
  padding: 2px 10px;
  cursor: pointer;
  max-width: 260px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap; /* 示例文案再长也一行, 超长省略号 */
}

.sample-chip:hover {
  background: #d9ecff;
}

/* ===== 团队成员条卡 ===== */
.team-card {
  background: #fff;
  border: 1px solid #e4e7ed;
  border-radius: 8px;
  padding: 12px 14px;
}

.team-head {
  font-weight: bold;
  font-size: 14px;
  margin-bottom: 10px;
}

/* 成员工位排: 一行四个, 窄了换行 */
.members {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
}

/* 单个工位牌: 名字+职责 */
.member-chip {
  display: flex;
  align-items: center;
  gap: 6px;
  border: 1px solid #e4e7ed;
  border-radius: 6px;
  padding: 6px 10px;
  background: #fafafa;
  transition: all 0.2s;
}

/* 正在干活的工位: 亮蓝描边(工位灯亮了) */
.member-chip.active {
  background: #ecf5ff;
  border-color: #409eff;
  box-shadow: 0 0 0 2px rgba(64, 158, 255, 0.15);
}

.member-label {
  font-size: 13px;
  font-weight: bold;
  color: #303133;
}

.member-duty {
  font-size: 12px;
  color: #909399;
}

/* 工位灯转圈: 与时间线的loading同款自转 */
.member-chip .spin {
  color: #409eff;
  font-size: 14px;
  animation: rotate 1s linear infinite;
}

@keyframes rotate {
  from { transform: rotate(0deg); }
  to { transform: rotate(360deg); }
}

/* ===== 协作时间线卡 ===== */
.rounds-card {
  background: #fff;
  border: 1px solid #e4e7ed;
  border-radius: 8px;
  padding: 12px 14px;
}

.rounds-head {
  font-weight: bold;
  font-size: 14px;
  margin-bottom: 10px;
}

.rounds {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

/* 单张卡: 派单卡与产出卡的公共骨架 */
.round-card {
  border-radius: 6px;
  padding: 8px 12px;
  border: 1px solid transparent;
}

.round-title {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

/* 轮次号: 灰字小标签 */
.round-no {
  font-size: 12px;
  color: #909399;
}

/* 角色徽章: 四种角色四种颜色(蓝调度/绿调研/橙分析/紫撰写) */
.role-badge {
  font-size: 12px;
  padding: 0 8px;
  border-radius: 10px;
  line-height: 20px;
  flex-shrink: 0;
}

.role-badge.supervisor { background: #ecf5ff; color: #409eff; }
.role-badge.researcher { background: #f0f9eb; color: #67c23a; }
.role-badge.analyst { background: #fdf6ec; color: #e6a23c; }
.role-badge.writer { background: #f9f0ff; color: #a855f7; }

/* 派单卡: 蓝色浅底(调度员的指令从这发出) */
.route-card {
  background: #f5f9ff;
  border-color: #e3efff;
}

.route-arrow {
  font-size: 12px;
  color: #409eff;
}

/* 派单指令: 调度员的原话, 引号包裹 */
.route-instruction {
  font-size: 13px;
  color: #303133;
  margin-top: 4px;
  word-break: break-all;
}

/* 产出卡: 各角色自己的浅色底 */
.member-card.researcher { background: #f7fcf4; border-color: #e1f3d8; }
.member-card.analyst { background: #fdfaf3; border-color: #faecd8; }
.member-card.writer { background: #fbf7ff; border-color: #efe3ff; }

/* 工人汇报正文 */
.member-content {
  font-size: 13px;
  color: #303133;
  margin-top: 4px;
  word-break: break-all;
  line-height: 1.6;
}

/* 撰写员产出提示/耗时小字 */
.member-note, .member-time {
  font-size: 12px;
  color: #909399;
}

/* 工具调用痕迹: 等宽字体逐行小字(这轮用了哪些工具一目了然) */
.member-trace {
  margin-top: 6px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.trace-line {
  font-family: Consolas, 'Courier New', monospace;
  font-size: 12px;
  color: #606266;
  word-break: break-all; /* 痕迹再长也换行, 不撑破卡片 */
}

/* 接力等待提示 */
.round-waiting {
  color: #c0c4cc;
  font-size: 13px;
  padding: 4px 0;
}

/* ===== 任务报告卡 ===== */
.report-card {
  background: #fff;
  border: 1px solid #e4e7ed;
  border-radius: 8px;
  padding: 12px 14px;
}

.report-head {
  font-weight: bold;
  font-size: 14px;
  margin-bottom: 8px;
  display: flex;
  justify-content: space-between;
  align-items: center;
}

/* 账单条: 灰色小字, tokens+耗时两件套 */
.usage {
  font-size: 12px;
  font-weight: normal;
  color: #c0c4cc;
}

/* 报告占位: 撰写员还没上场时的友好提示 */
.report-waiting {
  color: #c0c4cc;
  font-size: 13px;
  padding: 8px 0;
}

/* ===== 空态欢迎 ===== */
.empty-welcome {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  color: #909399;
}

.welcome-icon {
  font-size: 56px;
  margin-bottom: 14px;
}

.welcome-tip { font-size: 13px; }

/* ===== markdown渲染样式(v-html不带scoped标记, 用:deep()穿透) ===== */
.report-body.md :deep(p) { margin: 0 0 8px; }
.report-body.md :deep(p:last-child) { margin-bottom: 0; }
.report-body.md :deep(ul), .report-body.md :deep(ol) { padding-left: 20px; margin: 0 0 8px; }
.report-body.md :deep(h1), .report-body.md :deep(h2), .report-body.md :deep(h3) { margin: 10px 0 8px; }
.report-body.md :deep(blockquote) {
  margin: 0 0 8px;
  padding: 4px 12px;
  border-left: 3px solid #dcdfe6;
  color: #909399;
}
.report-body.md :deep(table) { border-collapse: collapse; }
.report-body.md :deep(th), .report-body.md :deep(td) { border: 1px solid #dcdfe6; padding: 4px 10px; }
/* 代码块: 深色底 + 横向滚动(不接hljs, 纯样式够用) */
.report-body.md :deep(pre) {
  background: #282c34;
  color: #abb2bf;
  padding: 12px;
  border-radius: 6px;
  overflow-x: auto;
  margin: 0 0 8px;
}
.report-body.md :deep(code) {
  font-family: Consolas, 'Courier New', monospace;
  font-size: 13px;
}
/* 行内`代码`: 浅灰底小圆角 */
.report-body.md :deep(code) {
  background: #f0f2f5;
  padding: 2px 5px;
  border-radius: 4px;
  font-size: 90%;
}
/* pre里的code不吃行内样式: 深底上不能叠浅灰底 */
.report-body.md :deep(pre code) {
  background: transparent;
  padding: 0;
}
</style>