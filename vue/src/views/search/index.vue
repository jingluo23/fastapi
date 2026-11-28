<template>
  <div class="se-page">
    <!-- 左侧搜索历史栏 -->
    <div class="se-aside">
      <div class="aside-header">
        <span>搜索历史</span>
      </div>
      <div class="aside-list">
        <div
            v-for="t in tasks"
            :key="t.id"
            :class="['task-item', {active: t.id === currentId}]"
            @click="openTask(t)"
        >
          <!-- 问题标题: 超长省略号 -->
          <div class="task-title">{{ t.question }}</div>
          <!-- 元信息行: 状态标签 + token账单 -->
          <div class="task-meta">
            <span :class="['status-tag', t.status]">{{ STATUS_TEXT[t.status] || t.status }}</span>
            <span v-if="t.tokens" class="task-tokens">{{ t.tokens }} tokens</span>
          </div>
        </div>
        <!-- 空态提示 -->
        <div v-if="!tasks.length" class="aside-empty">还没有搜索记录<br>在右侧提出第一个问题</div>
      </div>
    </div>

    <!-- 右侧工作台 -->
    <div class="se-main">
      <!-- 提问卡: 问题输入 + 执行按钮 -->
      <div class="ask-card">
        <el-input
            v-model="question"
            type="textarea"
            :rows="2"
            resize="none"
            placeholder="问一个需要联网的问题, AI 会先理解问题再搜索全网资料, Ctrl+Enter 搜索"
            @keydown.ctrl.enter="handleRun"
        />
        <div class="ask-row">
          <!-- 左侧占位: 与智能体检索页保持布局一致, 这里没有多选框 -->
          <div class="ask-tip">依赖最新信息的问题会联网搜索, 闲聊写作类问题直接回答</div>
          <div class="actions">
            <el-button v-if="!running" type="primary" :disabled="!question.trim()" @click="handleRun">开始搜索</el-button>
            <el-button v-else type="danger" plain @click="handleStop">停止</el-button>
          </div>
        </div>
        <!-- 示例问题快捷入口 -->
        <div class="samples">
          <span v-for="s in SAMPLES" :key="s" class="sample-chip" @click="question = s">{{ s }}</span>
        </div>
      </div>

      <!-- 执行区: 有搜索过程或回答时显示 -->
      <div v-if="hasTask" class="run-area">
        <!-- 搜索过程时间线 -->
        <div class="trace-card">
          <div class="card-head">搜索过程</div>
          <div class="events">
            <template v-for="(e, i) in events" :key="i">
              <!-- 理解卡: 是否联网 / 搜索词 / 时效窗口 / 理由 -->
              <div v-if="e.kind === 'understand'" class="event-card understand-card">
                <div class="event-title">
                  <span class="badge">理解</span>
                  <span :class="['verdict', e.needSearch ? 'ok' : 'neutral']">
                    {{ e.needSearch ? '联网搜索' : '直接回答' }}
                  </span>
                  <span v-if="e.freshDays" class="fresh-tag">时效 {{ e.freshDays }} 天</span>
                </div>
                <div v-if="e.query" class="event-line">搜索词: {{ e.query }}</div>
                <div v-if="e.reason" class="event-line muted">{{ e.reason }}</div>
              </div>

              <!-- 搜索卡: 搜索词与命中的候选网页 -->
              <div v-else-if="e.kind === 'search'" class="event-card search-card">
                <div class="event-title">
                  <span class="badge">搜索</span>
                  <span class="event-line inline">查询: {{ e.query }}</span>
                </div>
                <div v-if="e.items && e.items.length" class="hit-list">
                  <div v-for="item in e.items" :key="item.no" class="hit-item">
                    <div class="hit-head">
                      <span class="hit-no">[{{ item.no }}]</span>
                      <!-- 标题做成外链: 随时点开验证搜索结果 -->
                      <a class="hit-link" :href="item.url" target="_blank" rel="noopener">{{ item.title }}</a>
                      <span class="hit-site">{{ item.siteName || '未知站点' }}</span>
                      <span v-if="item.date" class="hit-date">{{ item.date }}</span>
                      <span class="hit-score">评分 {{ item.score }}</span>
                    </div>
                    <div class="hit-preview">{{ item.snippet }}</div>
                  </div>
                </div>
                <div v-else class="event-line muted">本轮没有搜到网页</div>
              </div>

              <!-- 精读卡: 重点网页的抓取成败与正文字数 -->
              <div v-else-if="e.kind === 'read'" class="event-card read-card">
                <div class="event-title">
                  <span class="badge">精读</span>
                  <span class="event-line inline">抓取重点网页正文</span>
                </div>
                <div v-if="e.items && e.items.length" class="read-list">
                  <div v-for="item in e.items" :key="item.no" class="read-item">
                    <span class="hit-no">[{{ item.no }}]</span>
                    <!-- 标题超长省略 -->
                    <span class="read-title">{{ item.title }}</span>
                    <span :class="['verdict', item.ok ? 'ok' : 'neutral']">
                      {{ item.ok ? '原文 ' + item.chars + ' 字' : '摘要兜底 ' + item.chars + ' 字' }}
                    </span>
                  </div>
                </div>
                <div v-else class="event-line muted">没有可精读的网页</div>
              </div>
            </template>
            <div v-if="running && !events.length" class="event-waiting">正在理解问题...</div>
          </div>
        </div>

        <!-- 回答卡: 流式输出最终回答 -->
        <div class="answer-card">
          <div class="card-head">
            搜索回答
            <span v-if="usage" class="usage">
              tokens {{ usage.total_tokens }}<template v-if="elapsedMs != null"> · 耗时 {{ elapsedMs }}ms</template>
            </span>
          </div>
          <div v-if="answer" class="answer-body md" v-html="renderMarkdown(answer)"></div>
          <div v-else-if="running" class="answer-waiting">回答生成后在这里输出...</div>
        </div>

        <!-- 引用卡: 回答引用的网页清单, 可点击溯源 -->
        <div v-if="citations.length" class="citation-card">
          <div class="card-head">引用网页</div>
          <div v-for="c in citations" :key="c.no" class="citation-item">
            <div class="hit-head">
              <span class="hit-no">[{{ c.no }}]</span>
              <a class="hit-link" :href="c.url" target="_blank" rel="noopener">{{ c.title }}</a>
              <span class="hit-site">{{ c.siteName || '未知站点' }}</span>
              <span v-if="c.date" class="hit-date">{{ c.date }}</span>
            </div>
            <div class="hit-preview">{{ c.snippet }}</div>
          </div>
        </div>
      </div>

      <!-- 空态: 还没有搜索时的欢迎页 -->
      <div v-else class="empty-welcome">
        <div class="welcome-icon">🌐</div>
        <p>我是AI搜索助手</p>
        <p class="welcome-tip">先理解要不要联网, 再搜索全网候选网页, 精读重点网页正文, 最后给出带引用编号的回答</p>
      </div>
    </div>
  </div>
</template>

<script setup>
// onMounted: 进页面拉历史; computed: 执行区显隐; ElMessage: 错误提示
import {computed, onMounted, ref} from 'vue'
import {ElMessage} from 'element-plus'
// 历史列表接口(执行流走 useSearchStream 的 fetch, 不走 axios)
import {listTasks} from '@/api/search'
// SSE 流式引擎: 帧分发/完成/错误三个回调
import {useSearchStream} from '@/composables/useSearchStream'
// marked: markdown 渲染引擎
import {marked} from "marked";

// ===== 页面状态 =====
// 问题输入框内容
const question = ref('')
// 搜索历史列表(后端按id倒序)
const tasks = ref([])
// 当前查看/执行的任务id
const currentId = ref(null)
// 搜索过程事件: 理解/搜索/精读
const events = ref([])
// 最近一次搜索帧的候选网页清单: 精读帧到达时按编号从这里挑引用(普通变量即可, 不参与渲染)
let lastSearchItems = []
// 最终回答(delta逐段拼接; 历史回看时整段填入)
const answer = ref('')
// 引用网页列表(实时流程由后端done前的资料累积, 历史回看从快照取)
const citations = ref([])
// token账单(done帧交账)
const usage = ref(null)
// 全程耗时(毫秒)
const elapsedMs = ref(null)

// 执行区显隐: 有过程事件或有回答就显示
const hasTask = computed(() => events.value.length > 0 || !!answer.value)

// 示例问题: 覆盖强时效/一般资讯/闲聊三条路径
const SAMPLES = [
  '最近一周 AI 领域有什么大新闻？',
  'DeepSeek Search API 怎么收费？',
  '你好，介绍一下你自己'
]

// 状态标签文案
const STATUS_TEXT = {running: '进行中', done: '完成', failed: '失败'}

// ===== 流式引擎接线 =====
const {running, run, stop} = useSearchStream(
    // onFrame: 过程帧按 kind 分发
    (f) => {
        if (f.kind === 'understand') {
            // 理解帧: 是否联网/搜索词/时效/理由
            events.value.push({kind: 'understand', needSearch: f.needSearch,
                               query: f.query, freshDays: f.freshDays || 0, reason: f.reason})
        } else if (f.kind === 'search') {
            // 搜索帧: 查询与候选网页列表
            events.value.push({kind: 'search', query: f.query, items: f.items || []})
            // 记住候选清单, 精读帧到达时好按编号挑引用
            lastSearchItems = f.items || []
        } else if (f.kind === 'read') {
            // 精读帧: 精读名单的成败与字数
            events.value.push({kind: 'read', items: f.items || []})
            // 被精读的编号集合
            const readNos = new Set((f.items || []).map(i => i.no))
            // 从候选清单里挑出被精读的网页作为引用列表(与后端落库口径一致)
            citations.value = lastSearchItems.filter(i => readNos.has(i.no))
        } else if (f.kind === 'delta') {
            // 回答增量
            answer.value += f.delta
        }
    },
    // onDone: 交总账 + 认领任务id + 刷新历史
    (payload) => {
        usage.value = payload.usage
        elapsedMs.value = payload.elapsedMs
        currentId.value = payload.taskId
        loadTasks()
    },
    // onError: 人话提示(失败任务也会落库, 历史照刷)
    (msg) => {
        ElMessage.error(msg)
        loadTasks()
    }
)

// ===== Markdown 渲染: 先转义再解析, 防止 XSS =====
const escapeHtml = (text) => {
    const map = {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}
    return text.replace(/[&<>"']/g, (ch) => map[ch])
}

const renderMarkdown = (text) => {
    if (!text) return ''
    return marked.parse(escapeHtml(text))
}

// ===== 交互 =====
// 开始搜索: 清空上一轮画面 -> 开流
const handleRun = () => {
    const q = question.value.trim()
    if (!q || running.value) return
    currentId.value = null
    events.value = []
    answer.value = ''
    citations.value = []
    usage.value = null
    elapsedMs.value = null
    question.value = ''
    run(q)
}

// 停止: 断流, 后端把任务标记为失败并保留半截答案
const handleStop = () => {
    stop()
    loadTasks()
}

// 回看历史: 用快照重画过程/回答/引用
const openTask = (t) => {
    if (running.value) stop()
    currentId.value = t.id
    events.value = (t.transcript?.events || []).map(e => ({...e}))
    citations.value = t.transcript?.citations || []
    answer.value = t.answer || ''
    usage.value = t.tokens != null ? {total_tokens: t.tokens} : null
    elapsedMs.value = t.elapsedMs
}

// 拉取搜索历史
const loadTasks = async () => {
    const res = await listTasks()
    tasks.value = res.data
}

// 页面加载: 拉一次历史
onMounted(async () => {
    loadTasks()
})
</script>

<style scoped>
/* 整页: 左右分栏 */
.se-page {
  display: flex;
  height: calc(100vh - 132px);
}

/* ===== 左侧历史栏 ===== */
.se-aside {
  width: 240px;
  border-right: 1px solid #e4e7ed;
  background: #fff;
  display: flex;
  flex-direction: column;
}

.aside-header {
  padding: 12px 14px;
  font-weight: bold;
  border-bottom: 1px solid #e4e7ed;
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
  justify-content: space-between;
  align-items: center;
  margin-top: 4px;
}

.status-tag {
  font-size: 11px;
  padding: 0 6px;
  border-radius: 3px;
  line-height: 18px;
}

.status-tag.running { background: #ecf5ff; color: #409eff; }
.status-tag.done { background: #f0f9eb; color: #67c23a; }
.status-tag.failed { background: #fef0f0; color: #f56c6c; }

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
.se-main {
  flex: 1;
  display: flex;
  flex-direction: column;
  background: #fafafa;
  overflow-y: auto;
  padding: 16px;
  gap: 14px;
}

.ask-card {
  background: #fff;
  border: 1px solid #e4e7ed;
  border-radius: 8px;
  padding: 12px;
}

.ask-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-top: 8px;
  gap: 12px;
}

.ask-tip {
  font-size: 12px;
  color: #909399;
  flex: 1;
}

.actions {
  white-space: nowrap;
}

.samples {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 8px;
}

.sample-chip {
  font-size: 12px;
  color: #409eff;
  background: #ecf5ff;
  border: 1px solid #d9ecff;
  border-radius: 10px;
  padding: 1px 10px;
  cursor: pointer;
}

.sample-chip:hover {
  background: #d9ecff;
}

.run-area {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

/* 卡片通用样式 */
.trace-card,
.answer-card,
.citation-card {
  background: #fff;
  border: 1px solid #e4e7ed;
  border-radius: 8px;
  padding: 12px;
}

.card-head {
  font-weight: bold;
  font-size: 14px;
  color: #303133;
  margin-bottom: 10px;
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.usage {
  font-size: 12px;
  font-weight: normal;
  color: #909399;
}

.events {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.event-card {
  border: 1px solid #ebeef5;
  border-radius: 6px;
  padding: 10px 12px;
  background: #fafcff;
}

/* 三种过程卡的底色: 蓝(理解) 绿(搜索) 黄(精读) */
.understand-card { background: #f4f8ff; border-color: #d9ecff; }
.search-card { background: #f7fbf5; border-color: #e1f3d8; }
.read-card { background: #fdfaf3; border-color: #faecd8; }

.event-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: #303133;
  flex-wrap: wrap;
}

.badge {
  font-size: 12px;
  font-weight: bold;
  color: #409eff;
}

.verdict {
  font-size: 12px;
  padding: 0 6px;
  border-radius: 3px;
  line-height: 18px;
}

.verdict.ok { background: #f0f9eb; color: #67c23a; }
.verdict.no { background: #fef0f0; color: #f56c6c; }
.verdict.neutral { background: #f4f4f5; color: #909399; }

.fresh-tag {
  font-size: 12px;
  padding: 0 6px;
  border-radius: 3px;
  line-height: 18px;
  background: #fdf6ec;
  color: #e6a23c;
}

.event-line {
  font-size: 12px;
  color: #606266;
  margin-top: 6px;
  word-break: break-all;
}

.event-line.inline {
  margin-top: 0;
}

.event-line.muted {
  color: #909399;
}

.hit-list {
  margin-top: 8px;
}

.hit-item {
  padding: 8px 0;
  border-top: 1px dashed #ebeef5;
}

.hit-head {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  flex-wrap: wrap;
}

.hit-no {
  color: #409eff;
  font-weight: bold;
}

/* 网页标题外链: 悬停下划线 */
.hit-link {
  color: #303133;
  text-decoration: none;
  border-bottom: 1px dashed #c0c4cc;
}

.hit-link:hover {
  color: #409eff;
  border-bottom-color: #409eff;
}

.hit-site {
  color: #909399;
}

.hit-date {
  color: #c0c4cc;
}

.hit-score {
  color: #67c23a;
  font-size: 11px;
}

.hit-preview {
  margin-top: 4px;
  font-size: 12px;
  color: #606266;
  line-height: 1.6;
}

.read-list {
  margin-top: 8px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.read-item {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  padding-top: 6px;
  border-top: 1px dashed #ebeef5;
}

.read-title {
  color: #303133;
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.event-waiting {
  font-size: 13px;
  color: #909399;
  padding: 10px 0;
}

.answer-body {
  font-size: 14px;
  line-height: 1.8;
  color: #303133;
  word-break: break-word;
}

.answer-waiting {
  font-size: 13px;
  color: #909399;
  padding: 12px 0;
}

.citation-item {
  padding: 8px 0;
  border-top: 1px dashed #ebeef5;
}

.citation-item:first-of-type {
  border-top: none;
}

.empty-welcome {
  flex: 1;
  display: flex;
  flex-direction: column;
  justify-content: center;
  align-items: center;
  color: #909399;
  gap: 6px;
}

.welcome-icon {
  font-size: 34px;
}

.welcome-tip {
  font-size: 13px;
  max-width: 460px;
  text-align: center;
  line-height: 1.7;
}

/* markdown 基础排版 */
.md :deep(p) {
  margin: 6px 0;
}

.md :deep(ul),
.md :deep(ol) {
  padding-left: 22px;
  margin: 6px 0;
}

.md :deep(pre) {
  background: #f5f7fa;
  padding: 10px;
  border-radius: 6px;
  overflow-x: auto;
}

.md :deep(code) {
  background: #f5f7fa;
  padding: 1px 4px;
  border-radius: 3px;
}

.md :deep(a) {
  color: #409eff;
}
</style>