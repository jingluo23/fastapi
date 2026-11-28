<template>
  <div class="agent-page">
    <!-- 左侧: 任务历史栏(委托单列表) -->
    <div class="agent-aside">
      <!-- 头部: 标题(新建不需要按钮——执行任务时后端自动接单) -->
      <div class="aside-header">
        <span>任务历史</span>
      </div>
      <!-- 任务列表: 可滚动; 点整行回看该任务的时间线与报告 -->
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

    <!-- 右侧: 工作台主区(下达任务 -> 看计划点亮 -> 读报告) -->
    <div class="agent-main">
      <!-- 任务输入卡: 常驻顶部, 随时可以下达新任务 -->
      <div class="task-input-card">
        <el-input
            v-model="taskText"
            type="textarea"
            :rows="2"
            resize="none"
            placeholder="描述一个任务交给 Agent, Ctrl+Enter 执行"
            @keydown.ctrl.enter="handleRun"
        />
        <div class="input-row">
          <!-- 示例任务快捷入口: 点一下填进输入框(三连任务是本阶段的招牌演示) -->
          <div class="samples">
            <span v-for="s in SAMPLES" :key="s" class="sample-chip" @click="taskText = s">{{ s }}</span>
          </div>
          <!-- 双按钮互斥: 平时"执行任务", 执行中切换成红色"停止" -->
          <el-button v-if="!running" type="primary" :disabled="!taskText.trim()" @click="handleRun">执行任务</el-button>
          <el-button v-else type="danger" plain @click="handleStop">停止</el-button>
        </div>
      </div>

      <!-- 执行区: 有任务才显示(执行中实时点亮 / 历史回看重画) -->
      <div v-if="hasTask" class="run-area">
        <!-- ===== 计划时间线卡: Agent的"施工图" ===== -->
        <div class="plan-card">
          <div class="plan-head">
            📋 执行计划
            <!-- 任务目标: 规划器对任务的一句话复述 -->
            <span class="plan-goal">{{ goal }}</span>
          </div>
          <!-- 重规划横幅: 某步翻车后剩余步骤被整体替换, 亮出替换原因 -->
          <div v-if="replanInfo" class="replan-banner">🔄 已重规划: {{ replanInfo }}</div>
          <!-- 步骤列表: 每步一张小卡, 状态图标随帧变化(pending灰点/running转圈/done绿勾/failed红叉/skipped灰杠) -->
          <div class="steps">
            <div v-for="s in steps" :key="s.stepNo" :class="['step-item', s.status]">
              <!-- 状态图标: 五种状态五种长相, 一眼看出施工进度 -->
              <div class="step-icon">
                <span v-if="s.status === 'pending'" class="dot">○</span>
                <el-icon v-else-if="s.status === 'running'" class="spin"><Loading/></el-icon>
                <span v-else-if="s.status === 'done'" class="ok">✓</span>
                <span v-else-if="s.status === 'failed'" class="bad">✗</span>
                <span v-else class="dot">─</span>
              </div>
              <div class="step-body">
                <!-- 首行: 序号+描述+工具标签+状态文案 -->
                <div class="step-title">
                  <span class="step-no">{{ s.stepNo }}</span>
                  <span class="step-desc">{{ s.description }}</span>
                  <!-- 工具标签: 这一步要调哪个工具(绿色=查真实数据, 与聊天页工具卡片同色) -->
                  <span v-if="s.toolName" class="tool-tag">🔧 {{ s.toolName }}</span>
                  <!-- 状态文案: 转圈时"执行中", 完成亮耗时, 失败亮红字 -->
                  <span v-if="s.status === 'running'" class="running-text">执行中...</span>
                  <span v-else-if="s.status === 'done' && s.elapsedMs != null" class="done-text">{{ s.elapsedMs }}ms</span>
                  <span v-else-if="s.status === 'failed'" class="failed-text">失败</span>
                  <span v-else-if="s.status === 'skipped'" class="skipped-text">跳过</span>
                </div>
                <!-- 工具参数行: 规划器在计划单里提前填好的参数(等宽字体像工单) -->
                <div v-if="s.toolName" class="step-args">{{ formatArgs(s.toolArgs) }}</div>
                <!-- 步骤结果行: stepDone帧带回来的摘要(120字截断, 全文在后端快照里) -->
                <div v-if="s.result" class="step-result">↳ {{ cutText(s.result, 100) }}</div>
              </div>
            </div>
          </div>
        </div>

        <!-- ===== 任务报告卡: 汇总轮的流式输出 ===== -->
        <div class="report-card">
          <div class="report-head">
            📝 任务报告
            <!-- 账单条: 全程token总账+总耗时(done帧交账后才有) -->
            <span v-if="usage" class="usage">
              tokens {{ usage.total_tokens }}<template v-if="elapsedMs != null"> · 耗时 {{ elapsedMs }}ms</template>
            </span>
          </div>
          <!-- 报告正文: markdown渲染(先转义再解析, XSS策略与聊天页同款) -->
          <div v-if="report" class="report-body md" v-html="renderMarkdown(report)"></div>
          <!-- 占位: 步骤还没跑完时报告区先亮提示 -->
          <div v-else-if="running" class="report-waiting">步骤执行中, 报告生成后在这里输出...</div>
        </div>
      </div>

      <!-- 空态: 还没有任务时的欢迎页 -->
      <div v-else class="empty-welcome">
        <div class="welcome-icon">🤖</div>
        <p>我是单智能体 Agent</p>
        <p class="welcome-tip">给我一个任务, 我会先规划步骤, 再逐步执行, 最后交付报告</p>
      </div>
    </div>
  </div>
</template>

<script setup>
// onMounted: 进页面后拉任务历史; ElMessage: 错误提示; computed: hasTask派生状态
import {computed, onMounted, ref} from 'vue'
import {ElMessage} from 'element-plus'
// 任务历史接口(任务执行走useAgentStream的fetch流, 不走axios)
import {listTasks} from '@/api/agent'
import {useAgentStream} from '@/composables/useAgentStream'
// marked: markdown渲染引擎(与聊天页同款; 报告基本无代码, 不配hljs高亮, 保持轻量)
import {marked} from "marked";

// ===== 页面状态 =====
// 任务输入框内容
const taskText = ref('')
// 任务历史列表(后端按id倒序, 最新委托排最前)
const tasks = ref([])
// 当前查看的任务id(null=正在执行的新任务; 执行中的高亮在done帧拿到taskId后才对上号)
const currentId = ref(null)
// 计划单: 目标+步骤(时间线的数据源)
const goal = ref('')
const steps = ref([])
// 重规划信息(最近一次replan的原因; 没有重规划过就是null)
const replanInfo = ref(null)
// 最终报告(delta逐段拼出来; 历史回看时整段填入)
const report = ref('')
// 全程账单(done帧交账: {input_tokens, output_tokens, total_tokens...})
const usage = ref(null)
// 全程耗时毫秒(done帧交账)
const elapsedMs = ref(null)

// 执行区显隐: 有目标或有步骤就亮(新任务plan帧到达/历史回看都会点亮)
const hasTask = computed(() => !!goal.value || steps.value.length > 0)

// 示例任务: 点一下填进输入框(第三个就是本阶段的招牌三连演示: 时间->计算->天气)
const SAMPLES = [
  '现在几点了？',
  '查一下北京现在的天气',
  '现在几点了？算算距离2027年元旦还有多少天，北京今天适合户外跑步吗？'
]

// 状态标签文案(历史列表的小标签; running只会在库里的"僵尸单"上出现, 如后端中途被杀)
const STATUS_TEXT = {running: '执行中', done: '完成', failed: '失败'}

// ===== 流式引擎接线: 七个回调对应七种帧 =====
const {running, run, stop} = useAgentStream(
    // onPlan 计划帧(第一帧): 整张计划单到手, 时间线全部画成"待执行"灰点
    (plan) => {
      goal.value = plan.goal
      steps.value = plan.steps
    },
    // onStepStart 步骤开始帧: 找到该序号的步骤, 图标换成转圈
    (stepNo) => {
      const s = steps.value.find(x => x.stepNo === stepNo)
      if (s) s.status = 'running'
    },
    // onStepDone 步骤完成帧: 回写状态(绿勾/红叉)+结果摘要+单步耗时
    (d) => {
      const s = steps.value.find(x => x.stepNo === d.stepNo)
      if (s) {
        s.status = d.ok ? 'done' : 'failed'
        s.result = d.result
        s.elapsedMs = d.elapsedMs
      }
    },
    // onReplan 重规划帧: 已完成的步骤保留, 剩余步骤整体换血成新计划
    (r) => {
      steps.value = steps.value.filter(s => s.status === 'done' || s.status === 'failed').concat(r.steps)
      replanInfo.value = r.reason
    },
    // onDelta 报告增量帧: 打字机逐段拼接(报告体量不大, 直接拼不开rAF节流)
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
      ElMessage.error(msg)
      loadTasks()
    }
)

// ===== Markdown渲染管道(与聊天页同款策略: 先转义再解析) =====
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
// 下达任务: 清空执行区(上一次的计划/报告退场) -> 开流
const handleRun = () => {
  const task = taskText.value.trim()
  if (!task || running.value) return // 空任务或正在执行, 都不发
  // 执行区复位: 新任务从"一张白纸"开始画
  currentId.value = null
  goal.value = ''
  steps.value = []
  replanInfo.value = null
  report.value = ''
  usage.value = null
  elapsedMs.value = null
  taskText.value = '' // 清空输入框
  run(task) // 开流(不await: 边流边画)
}

// 停止任务: 断流即可(后端GeneratorExit时会把半截内容落库)
const handleStop = () => {
  stop()
  loadTasks() // 刷新历史: 这张单在后端被标成failed
}

// 回看历史任务: 停旧流 -> 用库里的计划快照+报告重画执行区
const openTask = (t) => {
  if (running.value) stop() // 切换即中断(不然delta会写进旧任务的报告里!)
  currentId.value = t.id
  // 计划快照直接就是时间线结构(后端落库口径与实时帧同构), 原样入座
  goal.value = t.plan?.goal || ''
  steps.value = (t.plan?.steps || []).map(s => ({...s}))
  replanInfo.value = null // 快照里没存重规划原因, 横幅不显示(过程信息, 与聊天页工具卡片同款取舍)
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

// ===== 小函数 =====
// 工具参数对象转短文本: {"city":"北京"} -> "city=北京", 多参数逗号隔开(工单一行放得下)
const formatArgs = (args) => Object.entries(args || {}).map(([k, v]) => `${k}=${v}`).join(', ')

// 文本截断: 超过max字只留前max字+省略号
const cutText = (text, max) => {
  const s = String(text ?? '')
  return s.length > max ? s.slice(0, max) + '...' : s
}
</script>

<style scoped>
/* 整页: 左右分栏, 占满内容区(与聊天页同款高度口径) */
.agent-page {
  display: flex;
  height: calc(100vh - 132px);
}

/* ===== 左侧任务历史栏 ===== */
.agent-aside {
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
.agent-main {
  flex: 1;
  display: flex;
  flex-direction: column;
  background: #fafafa;
  overflow-y: auto; /* 主区整体滚动(输入卡固定在最上, 计划+报告往下长) */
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

/* ===== 计划时间线卡 ===== */
.plan-card {
  background: #fff;
  border: 1px solid #e4e7ed;
  border-radius: 8px;
  padding: 12px 14px;
}

.plan-head {
  font-weight: bold;
  font-size: 14px;
  margin-bottom: 10px;
}

/* 任务目标: 灰字跟在标题后面, 规划器的一句话复述 */
.plan-goal {
  font-weight: normal;
  font-size: 13px;
  color: #909399;
  margin-left: 8px;
}

/* 重规划横幅: 橙色浅底(与聊天页"改写标签"同族, 橙=计划有变) */
.replan-banner {
  background: #fdf6ec;
  border: 1px solid #faecd8;
  color: #e6a23c;
  border-radius: 6px;
  padding: 6px 10px;
  font-size: 12px;
  margin-bottom: 10px;
  word-break: break-all;
}

/* 步骤列表: 竖向排列 */
.steps {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

/* 单个步骤: 图标+正文横排 */
.step-item {
  display: flex;
  gap: 10px;
  background: #fafafa;
  border: 1px solid #f0f2f5;
  border-radius: 6px;
  padding: 8px 10px;
}

/* 执行中的步骤: 蓝色描边高亮(时间线上的"聚光灯") */
.step-item.running {
  background: #ecf5ff;
  border-color: #d9ecff;
}

/* 失败的步骤: 红色浅底(红=翻车, 下一秒多半跟着replan横幅) */
.step-item.failed {
  background: #fef0f0;
  border-color: #fde2e2;
}

/* 状态图标列: 固定宽, 图标们在这里列队 */
.step-icon {
  width: 18px;
  flex-shrink: 0;
  text-align: center;
  line-height: 20px;
}

/* 图标五态: 灰点待执行/绿勾完成/红叉失败/灰杠跳过; 执行中是旋转的loading图标 */
.step-icon .dot { color: #c0c4cc; font-size: 14px; }
.step-icon .ok { color: #67c23a; font-weight: bold; }
.step-icon .bad { color: #f56c6c; font-weight: bold; }

/* loading图标自转: element的Loading图标默认不转, 自己上动画 */
.step-icon .spin {
  color: #409eff;
  font-size: 14px;
  animation: rotate 1s linear infinite;
}

@keyframes rotate {
  from { transform: rotate(0deg); }
  to { transform: rotate(360deg); }
}

/* 步骤正文: 撑满剩余宽度 */
.step-body {
  flex: 1;
  min-width: 0;
}

/* 步骤首行: 序号+描述+工具标签+状态文案 */
.step-title {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

/* 序号: 蓝底白字小圆片 */
.step-no {
  background: #409eff;
  color: #fff;
  font-size: 11px;
  width: 18px;
  height: 18px;
  border-radius: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.step-desc {
  font-size: 13px;
  color: #303133;
}

/* 工具标签: 绿色等宽字体(这一步要调哪个工具, 与聊天页工具卡片同色系) */
.tool-tag {
  font-family: Consolas, 'Courier New', monospace;
  font-size: 12px;
  color: #67c23a;
  background: #f0f9eb;
  border: 1px solid #e1f3d8;
  border-radius: 3px;
  padding: 0 5px;
}

.running-text { font-size: 12px; color: #409eff; }
.done-text { font-size: 12px; color: #67c23a; }
.failed-text { font-size: 12px; color: #f56c6c; font-weight: bold; }
.skipped-text { font-size: 12px; color: #c0c4cc; }

/* 工具参数行: 等宽字体的工单风 */
.step-args {
  font-family: Consolas, 'Courier New', monospace;
  font-size: 12px;
  color: #606266;
  margin-top: 4px;
  word-break: break-all; /* 参数再长也换行, 不撑破卡片 */
}

/* 步骤结果行: 灰字摘要(stepDone帧带回来的是120字截断版) */
.step-result {
  font-size: 12px;
  color: #909399;
  margin-top: 4px;
  word-break: break-all;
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

/* 报告占位: 步骤还没跑完时的友好提示 */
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