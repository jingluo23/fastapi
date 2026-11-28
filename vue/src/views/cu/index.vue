<template>
  <div class="cu-page">
    <!-- 左侧任务历史: 只放任务头, 点开再拉完整时间线 -->
    <aside class="cu-aside">
      <div class="aside-header">
        <span>任务历史</span>
        <el-button link size="small" @click="handleRefresh">刷新</el-button>
      </div>
      <div class="aside-list">
        <div
            v-for="t in tasks"
            :key="t.id"
            :class="['task-item', {active: t.id === currentId}]"
            @click="openTask(t)"
        >
          <div class="task-title">{{ t.goal }}</div>
          <div class="task-meta">
            <el-tag size="small" :type="statusType(t.status)">{{ statusText(t.status) }}</el-tag>
            <span class="task-time">{{ formatTime(t.createdAt) }}</span>
          </div>
          <div v-if="t.tokens" class="task-tokens">{{ t.tokens }} tokens</div>
        </div>
        <div v-if="!tasks.length" class="aside-empty">
          还没有任务<br>在右侧下达第一个目标
        </div>
      </div>
      <div v-if="total > pageSize" class="aside-pager">
        <el-pagination
            v-model:current-page="pageNum"
            background
            layout="prev, pager, next"
            :pager-count="3"
            :total="total"
            :page-size="pageSize"
            @current-change="loadTasks"
        />
      </div>
    </aside>

    <!-- 右侧工作台: 输入目标 -> 看计划/截图/时间线/审批 -->
    <main class="cu-main">
      <div class="input-card">
        <div class="input-head">
          <span class="input-title">网页机器人</span>
          <span class="input-tip">目标 → 计划 → 截图识别 → 决策 → 执行 → 验证；危险动作会暂停等审批</span>
        </div>

        <!-- 只提示"是否配置", 不读取/显示 .env 的值 -->
        <div v-if="meta && !meta.demoCredentialReady" class="credential-warning">
          演示账号未配置：请在后端 .env 设置 CU_DEMO_USERNAME / CU_DEMO_PASSWORD 并重启后端。本页不会读取或显示密码。
        </div>

        <el-input
            v-model="goal"
            type="textarea"
            :rows="2"
            resize="none"
            placeholder="例如：用演示账号登录系统；请勿在目标里写账号密码"
            @keydown.ctrl.enter="handleStart"
        />
        <div class="input-row">
          <el-input v-model="startUrl" placeholder="起始地址，例如 http://localhost:90/login"/>
          <el-button type="primary" :loading="starting" :disabled="!goal.trim()" @click="handleStart">
            开始任务
          </el-button>
        </div>
        <div class="samples">
          <span v-for="s in samples" :key="s" class="sample-chip" @click="goal = s">{{ s }}</span>
        </div>
        <div v-if="meta?.dangerKeywords?.length" class="danger-hint">
          危险动作自动暂停：{{ meta.dangerKeywords.join('、') }}
        </div>
      </div>

      <template v-if="task">
        <!-- 任务头: 目标/状态/账单/续跑入口 -->
        <div class="detail-card header-card">
          <div class="goal-block">
            <div class="goal">{{ task.goal }}</div>
            <div class="task-sub">
              <span>#{{ task.id }}</span>
              <span>{{ formatTime(task.createdAt) }}</span>
              <span v-if="task.tokens">{{ task.tokens }} tokens</span>
              <span v-if="task.elapsedMs != null">执行 {{ formatDuration(task.elapsedMs) }}</span>
              <span v-if="task.resumeCount">续跑 {{ task.resumeCount }} 次</span>
            </div>
          </div>
          <div class="header-actions">
            <span v-if="pendingApproval" class="pending-hint">有审批单等待签字</span>
            <el-tag :type="statusType(task.status)">{{ statusText(task.status) }}</el-tag>
            <el-button v-if="task.status === 'failed'" size="small" :loading="resuming" @click="handleResume">
              续跑
            </el-button>
            <el-button size="small" @click="handleRefresh">刷新</el-button>
          </div>
        </div>

        <div v-if="task.errorMsg" class="error-banner">{{ task.errorMsg }}</div>
        <div v-if="task.result" :class="['result-banner', {rejected: task.status === 'rejected'}]">
          {{ task.result }}
        </div>

        <!-- 计划 + 最新截图 -->
        <div class="top-grid">
          <div class="detail-card plan-card">
            <div class="card-head">
              执行计划
              <span v-if="planSteps.length" class="muted">{{ planSteps.length }} 步</span>
            </div>
            <div v-if="planSteps.length" class="plan-list">
              <div v-for="(item, i) in planSteps" :key="i" class="plan-item">
                <span class="plan-no">{{ i + 1 }}</span>
                <span>{{ item }}</span>
              </div>
            </div>
            <div v-else class="muted">计划生成中...</div>
            <div v-if="task.plan?.successCriteria" class="criteria">
              成功判据：{{ task.plan.successCriteria }}
            </div>
          </div>

          <div class="detail-card shot-card">
            <div class="card-head">
              当前画面
              <span class="muted url-text">{{ latestPageUrl }}</span>
            </div>
            <el-image
                v-if="latestScreenshot"
                class="shot-image"
                :src="mediaUrl(latestScreenshot)"
                :preview-src-list="[mediaUrl(latestScreenshot)]"
                preview-teleported
                fit="contain"
            />
            <el-empty v-else description="执行后这里显示最新截图" :image-size="60"/>
          </div>
        </div>

        <!-- 时间线: 计划/观察/决策/审批/执行/续跑/完成/失败 -->
        <div v-if="steps.length" class="detail-card timeline-card">
          <div class="card-head">
            执行时间线
            <span class="muted">{{ steps.length }} 步</span>
          </div>
          <div class="timeline">
            <div v-for="step in steps" :key="step.id" :class="['step-card', 'kind-' + step.kind]">
              <div class="step-head">
                <span class="step-seq">#{{ step.seq }}</span>
                <span class="step-kind">{{ stepKindText(step.kind) }}</span>
                <span class="step-title">{{ step.title }}</span>
                <span class="step-time">{{ formatTime(step.createdAt) }}</span>
              </div>

              <div v-if="step.kind === 'plan'" class="step-body">
                <span v-if="step.detail?.plan?.steps">计划已生成：{{ step.detail.plan.steps.length }} 步</span>
                <span v-else>计划已生成</span>
              </div>

              <div v-else-if="step.kind === 'observe'" class="step-body">
                <div>识别到 <strong>{{ step.detail?.count ?? 0 }}</strong> 个可操作元素</div>
                <details v-if="step.detail?.elements?.length" class="elements-details">
                  <summary>查看元素与坐标</summary>
                  <div class="element-chips">
                    <span v-for="(el, i) in step.detail.elements" :key="i" class="element-chip">
                      {{ i + 1 }}. {{ el.name }} <em>({{ el.x }}, {{ el.y }})</em>
                    </span>
                  </div>
                </details>
              </div>

              <div v-else-if="step.kind === 'decision'" class="step-body">
                <div>
                  动作：<strong>{{ actionText(step.detail?.decision?.action || step.action) }}</strong>
                  <template v-if="step.targetName"> · 目标：{{ step.targetName }}</template>
                  <template v-if="step.targetX != null"> ({{ step.targetX }}, {{ step.targetY }})</template>
                </div>
                <div v-if="step.detail?.decision?.reason">理由：{{ step.detail.decision.reason }}</div>
                <div v-if="step.detail?.decision?.expect">预期：{{ step.detail.decision.expect }}</div>
                <div v-if="step.detail?.decision?.text">填写内容：{{ step.detail.decision.text }}</div>
                <div v-if="step.danger" class="danger-line">风险动作 · {{ step.detail?.dangerReason }}</div>
              </div>

              <div v-else-if="step.kind === 'approval'" class="step-body approval-body">
                <div class="approval-action">
                  <strong>{{ actionText(step.detail?.action?.action) }}</strong>
                  <span v-if="step.detail?.action?.targetName"> {{ step.detail.action.targetName }}</span>
                  <span v-if="step.detail?.action?.x != null">
                    ({{ step.detail.action.x }}, {{ step.detail.action.y }})
                  </span>
                </div>
                <div v-if="step.detail?.action?.textDisplay">填写内容：{{ step.detail.action.textDisplay }}</div>
                <div v-if="step.detail?.dangerReason" class="danger-line">
                  风险原因：{{ step.detail.dangerReason }}
                </div>
                <template v-if="step.status === 'pending'">
                  <el-input v-model="rejectReason" size="small" placeholder="拒绝理由（可选，拒绝时会记录）"/>
                  <div class="approval-actions">
                    <el-button type="success" size="small" :loading="approving" @click="handleApprove(true)">
                      批准执行
                    </el-button>
                    <el-button type="danger" plain size="small" :loading="approving" @click="handleApprove(false)">
                      拒绝
                    </el-button>
                  </div>
                </template>
                <div v-else-if="step.status === 'approved'" class="stamp ok">✓ 已批准</div>
                <div v-else-if="step.status === 'rejected'" class="stamp no">✗ 已拒绝</div>
                <div v-else-if="step.status === 'failed'" class="stamp no">审批未完成</div>
                <div v-if="step.detail?.decisionReason" class="approval-reason">
                  理由：{{ step.detail.decisionReason }}
                </div>
              </div>

              <div v-else-if="step.kind === 'action'" class="step-body">
                <div>
                  {{ actionText(step.action) }}
                  <span v-if="step.targetName"> {{ step.targetName }}</span>
                  <span v-if="step.targetX != null"> ({{ step.targetX }}, {{ step.targetY }})</span>
                </div>
                <div>
                  页面变化：<strong :class="step.changed ? 'changed' : 'not-changed'">
                  {{ step.changed ? '是' : '否' }}</strong>
                  <span v-if="step.diffRatio != null"> · 差异 {{ diffPercent(step.diffRatio) }}</span>
                  <span v-if="step.durationMs != null"> · 耗时 {{ formatDuration(step.durationMs) }}</span>
                </div>
                <div v-if="step.detail?.textDisplay">填写内容：{{ step.detail.textDisplay }}</div>
                <div v-if="step.detail?.approvalSeq">已通过审批 #{{ step.detail.approvalSeq }}</div>
              </div>

              <div v-else-if="step.kind === 'resume'" class="step-body">
                <div>第 {{ step.detail?.resumeCount ?? 1 }} 次续跑</div>
                <div v-if="step.detail?.lastUrl" class="muted">从 {{ step.detail.lastUrl }} 接着跑</div>
              </div>

              <div v-else-if="step.kind === 'done'" class="step-body">
                <div>{{ step.detail?.result || task.result || '任务完成' }}</div>
                <div v-if="step.detail?.successCriteria" class="muted">
                  成功判据：{{ step.detail.successCriteria }}
                </div>
              </div>

              <div v-else-if="step.kind === 'error'" class="step-body">
                <div class="error-text">{{ step.errorMsg || step.detail?.message || '任务失败' }}</div>
              </div>

              <!-- 有截图就展示: 观察=执行前, 动作=执行后, 完成/失败=最终现场 -->
              <el-image
                  v-if="step.screenshotPath"
                  class="step-shot"
                  :src="mediaUrl(step.screenshotPath)"
                  :preview-src-list="[mediaUrl(step.screenshotPath)]"
                  preview-teleported
                  fit="contain"
              />
            </div>
          </div>
        </div>
      </template>

      <div v-else class="empty-welcome">
        <div class="welcome-icon">🤖</div>
        <p>网页机器人</p>
        <p class="welcome-tip">
          输入目标后，我会打开浏览器、截图识别元素、做出决策并执行；每一步都会落库，危险动作会暂停等你审批。
        </p>
      </div>
    </main>
  </div>
</template>

<script setup>
// computed: 任务/步骤/计划/最新截图等派生数据; onMounted/onUnmounted: 首屏加载与轮询清理
import {computed, onMounted, onUnmounted, ref} from 'vue'
import {ElMessage} from 'element-plus'
import {
  approveCuTask,
  getCuMeta,
  getCuTask,
  listCuTasks,
  mediaUrl,
  resumeCuTask,
  startCuTask
} from '@/api/cu'

// ===== 列表状态 =====
const tasks = ref([])
const total = ref(0)
const pageNum = ref(1)
const pageSize = ref(20)

// ===== 当前任务与详情 =====
const currentId = ref(null)
const detail = ref(null)
const meta = ref(null)

// ===== 表单/操作状态 =====
const goal = ref('')
// 没拿到 meta 前先用当前页面同源登录页兜底, 用户在页面里仍可改
const startUrl = ref(window.location.origin + '/login')
const starting = ref(false)
const approving = ref(false)
const resuming = ref(false)
const rejectReason = ref('')

// 示例目标: 第二个用于演示危险动作审批(退出登录)
const samples = [
  '用演示账号登录系统',
  '用演示账号登录系统，然后点击退出登录',
  '打开登录页，点击立即注册链接，看到注册页就结束'
]

// ===== 派生数据 =====
const task = computed(() => detail.value?.task || null)
const steps = computed(() => detail.value?.steps || [])
const planSteps = computed(() => task.value?.plan?.steps || [])
const pendingApproval = computed(() =>
    steps.value.find(step => step.kind === 'approval' && step.status === 'pending') || null
)
// 最新截图/页面地址: 时间线从后往前找, 没有步骤时退回任务头字段
const latestScreenshot = computed(() => {
  for (let i = steps.value.length - 1; i >= 0; i--) {
    if (steps.value[i].screenshotPath) return steps.value[i].screenshotPath
  }
  return task.value?.lastScreenshot || ''
})
const latestPageUrl = computed(() => {
  for (let i = steps.value.length - 1; i >= 0; i--) {
    if (steps.value[i].pageUrl) return steps.value[i].pageUrl
  }
  return task.value?.lastUrl || ''
})

// ===== 轮询: 运行中/生成计划/待审批每2秒刷一次 =====
let timer = null
let polling = false

const isActiveStatus = (status) => ['pending', 'running', 'waiting_approval'].includes(status)

const stopPolling = () => {
  if (timer) {
    clearInterval(timer)
    timer = null
  }
}

const startPolling = () => {
  stopPolling()
  timer = setInterval(async () => {
    if (polling || !currentId.value) return
    // 已经到终态就不用再刷了, 否则页面一直发请求
    if (!isActiveStatus(task.value?.status)) {
      stopPolling()
      return
    }
    polling = true
    try {
      await loadDetail(currentId.value)
      await loadTasks()
    } finally {
      polling = false
      if (!isActiveStatus(task.value?.status)) stopPolling()
    }
  }, 2000)
}

// ===== 数据加载 =====
const loadMeta = async () => {
  try {
    const res = await getCuMeta()
    meta.value = res.data
    if (res.data?.defaultStartUrl) startUrl.value = res.data.defaultStartUrl
  } catch (e) {
    // 元信息失败不影响页面基本使用; axios 拦截器已经提示
  }
}

const loadTasks = async () => {
  try {
    const res = await listCuTasks({pageNum: pageNum.value, pageSize: pageSize.value})
    tasks.value = res.data?.rows || []
    total.value = res.data?.total || 0
  } catch (e) {
    tasks.value = []
    total.value = 0
  }
}

const loadDetail = async (taskId) => {
  if (!taskId) return
  try {
    const res = await getCuTask(taskId)
    // 用户可能已经切到别的任务, 慢请求回来不能覆盖当前页面
    if (currentId.value === taskId) detail.value = res.data
  } catch (e) {
    // 列表页/轮询中的错误由 axios 提示, 这里保留上一次详情
  }
}

// ===== 交互 =====
const openTask = async (t) => {
  currentId.value = t.id
  // 先用列表里的任务头占位, 避免点开瞬间空白; 再拉完整时间线
  detail.value = {task: t, steps: []}
  rejectReason.value = ''
  await loadDetail(t.id)
  if (isActiveStatus(task.value?.status)) startPolling()
  else stopPolling()
}

const handleRefresh = async () => {
  await loadTasks()
  if (currentId.value) {
    await loadDetail(currentId.value)
    if (isActiveStatus(task.value?.status)) startPolling()
    else stopPolling()
  }
}

const handleStart = async () => {
  const text = goal.value.trim()
  if (!text || starting.value) return
  const url = startUrl.value.trim()
  if (!/^https?:\/\//.test(url)) {
    ElMessage.warning('起始地址只支持 http:// 或 https://')
    return
  }
  starting.value = true
  try {
    const res = await startCuTask({goal: text, startUrl: url})
    const created = res.data
    currentId.value = created.id
    detail.value = {task: created, steps: []}
    ElMessage.success('任务已创建，后台正在生成计划')
    await loadTasks()
    await loadDetail(created.id)
    startPolling()
  } catch (e) {
    // axios 拦截器已经弹出错误, 这里只恢复按钮
  } finally {
    starting.value = false
  }
}

const handleApprove = async (approved) => {
  if (!currentId.value || approving.value) return
  approving.value = true
  try {
    await approveCuTask(currentId.value, {approved, reason: rejectReason.value})
    ElMessage.success(approved ? '已批准，机器人继续执行' : '已拒绝，任务结束')
    rejectReason.value = ''
    await loadDetail(currentId.value)
    await loadTasks()
    if (isActiveStatus(task.value?.status)) startPolling()
  } catch (e) {
    // axios 拦截器已经提示
  } finally {
    approving.value = false
  }
}

const handleResume = async () => {
  if (!currentId.value || resuming.value) return
  resuming.value = true
  try {
    await resumeCuTask(currentId.value)
    ElMessage.success('已续跑，机器人从上次页面继续')
    await loadDetail(currentId.value)
    await loadTasks()
    startPolling()
  } catch (e) {
    // axios 拦截器已经提示
  } finally {
    resuming.value = false
  }
}

// ===== 展示格式 =====
const actionText = (action) => ({
  click: '点击', fill: '填写', wait: '等待', done: '完成', fail: '放弃'
}[action] || action || '')

const stepKindText = (kind) => ({
  plan: '计划', observe: '观察', decision: '决策', approval: '审批',
  action: '执行', resume: '续跑', done: '完成', error: '失败'
}[kind] || kind)

const statusText = (status) => ({
  pending: '生成计划中', running: '执行中', waiting_approval: '待审批',
  done: '已完成', failed: '失败', rejected: '已拒绝'
}[status] || status)

const statusType = (status) => ({
  pending: 'info', running: 'warning', waiting_approval: 'warning',
  done: 'success', failed: 'danger', rejected: 'info'
}[status] || 'info')

const formatTime = (value) => value ? new Date(value).toLocaleString() : ''
const formatDuration = (ms) => {
  if (ms == null) return ''
  return ms >= 1000 ? (ms / 1000).toFixed(1) + 's' : ms + 'ms'
}
const diffPercent = (ratio) => ratio == null ? '' : (ratio * 100).toFixed(2) + '%'

onMounted(async () => {
  await loadMeta()
  await loadTasks()
  // 默认打开最近一条任务, 让用户一进来就能看到上次执行到哪
  if (tasks.value.length) await openTask(tasks.value[0])
})

onUnmounted(stopPolling)
</script>

<style scoped>
/* 整页左右分栏, 高度口径与智能体运行时页一致 */
.cu-page {
  display: flex;
  height: calc(100vh - 132px);
}

/* ===== 左侧任务历史 ===== */
.cu-aside {
  width: 260px;
  flex-shrink: 0;
  border-right: 1px solid #e4e7ed;
  background: #fff;
  display: flex;
  flex-direction: column;
}

.aside-header {
  padding: 12px 14px;
  font-weight: bold;
  border-bottom: 1px solid #e4e7ed;
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.aside-list {
  flex: 1;
  overflow-y: auto;
}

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
  white-space: nowrap;
}

.task-meta {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  margin-top: 5px;
}

.task-time {
  font-size: 11px;
  color: #a8abb2;
  white-space: nowrap;
}

.task-tokens {
  margin-top: 3px;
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

.aside-pager {
  padding: 6px 8px;
  border-top: 1px solid #f2f3f5;
  display: flex;
  justify-content: center;
}

/* ===== 右侧工作台 ===== */
.cu-main {
  flex: 1;
  min-width: 0;
  overflow-y: auto;
  padding: 14px;
  background: #f6f8fa;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.detail-card,
.input-card {
  background: #fff;
  border: 1px solid #ebeef5;
  border-radius: 8px;
  padding: 14px;
}

.input-head {
  display: flex;
  align-items: baseline;
  gap: 10px;
  margin-bottom: 10px;
  flex-wrap: wrap;
}

.input-title {
  font-size: 17px;
  font-weight: bold;
  color: #303133;
}

.input-tip {
  font-size: 12px;
  color: #909399;
}

.credential-warning {
  margin-bottom: 10px;
  padding: 8px 10px;
  background: #fdf6ec;
  border: 1px solid #faecd8;
  border-radius: 6px;
  color: #b88230;
  font-size: 12px;
  line-height: 1.6;
}

.input-row {
  display: flex;
  gap: 10px;
  margin-top: 10px;
}

.samples {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 10px;
}

.sample-chip {
  font-size: 12px;
  color: #409eff;
  background: #ecf5ff;
  border: 1px solid #d9ecff;
  border-radius: 12px;
  padding: 2px 10px;
  cursor: pointer;
}

.sample-chip:hover {
  background: #d9ecff;
}

.danger-hint {
  margin-top: 8px;
  font-size: 11px;
  color: #c0c4cc;
  line-height: 1.6;
}

/* ===== 任务头 ===== */
.header-card {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.goal-block {
  min-width: 0;
}

.goal {
  font-size: 16px;
  color: #303133;
  line-height: 1.5;
  word-break: break-word;
}

.task-sub {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin-top: 6px;
  font-size: 12px;
  color: #909399;
}

.header-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
  flex-wrap: wrap;
  justify-content: flex-end;
}

.pending-hint {
  font-size: 12px;
  color: #e6a23c;
}

.error-banner {
  background: #fef0f0;
  border: 1px solid #fde2e2;
  color: #f56c6c;
  border-radius: 6px;
  padding: 8px 12px;
  font-size: 13px;
  word-break: break-word;
}

.result-banner {
  background: #f0f9eb;
  border: 1px solid #e1f3d8;
  color: #529b2e;
  border-radius: 6px;
  padding: 8px 12px;
  font-size: 13px;
  word-break: break-word;
}

.result-banner.rejected {
  background: #fdf6ec;
  border-color: #faecd8;
  color: #b88230;
}

/* ===== 计划 + 截图 ===== */
.top-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1.1fr);
  gap: 12px;
}

.card-head {
  font-size: 14px;
  font-weight: bold;
  color: #303133;
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin-bottom: 10px;
}

.muted {
  font-size: 12px;
  font-weight: normal;
  color: #909399;
}

.plan-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.plan-item {
  display: flex;
  gap: 8px;
  font-size: 13px;
  color: #606266;
  line-height: 1.5;
}

.plan-no {
  flex-shrink: 0;
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: #ecf5ff;
  color: #409eff;
  font-size: 11px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  margin-top: 2px;
}

.criteria {
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px dashed #ebeef5;
  font-size: 12px;
  color: #909399;
  line-height: 1.6;
}

.url-text {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  min-width: 0;
}

.shot-image {
  width: 100%;
  max-height: 320px;
  background: #f5f7fa;
  border-radius: 6px;
  display: block;
}

/* ===== 时间线 ===== */
.timeline {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.step-card {
  border: 1px solid #ebeef5;
  border-left: 3px solid #dcdfe6;
  border-radius: 6px;
  padding: 10px 12px;
  background: #fff;
}

/* 不同类型给不同的左侧色条, 时间线一眼能区分阶段 */
.step-card.kind-plan { border-left-color: #909399; }
.step-card.kind-observe { border-left-color: #409eff; }
.step-card.kind-decision { border-left-color: #9b59b6; }
.step-card.kind-approval { border-left-color: #e6a23c; background: #fffdf8; }
.step-card.kind-action { border-left-color: #67c23a; }
.step-card.kind-resume { border-left-color: #909399; }
.step-card.kind-done { border-left-color: #67c23a; }
.step-card.kind-error { border-left-color: #f56c6c; background: #fffafa; }

.step-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.step-seq {
  font-size: 11px;
  color: #c0c4cc;
}

.step-kind {
  font-size: 11px;
  color: #606266;
  background: #f4f4f5;
  border-radius: 3px;
  padding: 1px 6px;
}

.step-title {
  font-size: 13px;
  color: #303133;
  font-weight: bold;
}

.step-time {
  margin-left: auto;
  font-size: 11px;
  color: #c0c4cc;
}

.step-body {
  margin-top: 7px;
  font-size: 13px;
  color: #606266;
  line-height: 1.7;
  word-break: break-word;
}

.danger-line {
  color: #e6a23c;
}

.changed { color: #67c23a; }
.not-changed { color: #909399; }

.error-text {
  color: #f56c6c;
}

.elements-details {
  margin-top: 6px;
}

.elements-details summary {
  cursor: pointer;
  font-size: 12px;
  color: #409eff;
}

.element-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 6px;
}

.element-chip {
  font-size: 12px;
  color: #606266;
  background: #f5f7fa;
  border-radius: 4px;
  padding: 2px 8px;
}

.element-chip em {
  font-style: normal;
  color: #909399;
}

.approval-action {
  font-size: 14px;
  color: #303133;
}

.approval-body .el-input {
  margin-top: 8px;
}

.approval-actions {
  display: flex;
  gap: 8px;
  margin-top: 8px;
}

.approval-reason {
  margin-top: 6px;
  font-size: 12px;
  color: #909399;
}

.stamp {
  display: inline-block;
  margin-top: 8px;
  font-size: 13px;
  font-weight: bold;
}

.stamp.ok { color: #67c23a; }
.stamp.no { color: #f56c6c; }

.step-shot {
  width: 100%;
  max-height: 260px;
  margin-top: 8px;
  background: #f5f7fa;
  border-radius: 6px;
  display: block;
}

/* ===== 空态 ===== */
.empty-welcome {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  color: #909399;
  text-align: center;
  padding: 40px;
}

.welcome-icon {
  font-size: 54px;
}

.empty-welcome p {
  margin: 8px 0 0;
  font-size: 16px;
  color: #606266;
}

.welcome-tip {
  max-width: 560px;
  font-size: 13px !important;
  color: #909399 !important;
  line-height: 1.8;
}

@media (max-width: 1200px) {
  .top-grid {
    grid-template-columns: 1fr;
  }
}
</style>
