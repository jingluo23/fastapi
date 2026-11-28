<template>
  <div class="ar-page">
    <!-- 左侧检索历史栏 -->
    <div class="ar-aside">
      <div class="aside-header">
        <span>检索历史</span>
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
        <div v-if="!tasks.length" class="aside-empty">还没有检索记录<br>在右侧提出第一个问题</div>
      </div>
    </div>

    <!-- 右侧工作台 -->
    <div class="ar-main">
      <!-- 提问卡: 问题输入 + 知识库多选 + 执行按钮 -->
      <div class="ask-card">
        <el-input
            v-model="question"
            type="textarea"
            :rows="2"
            resize="none"
            placeholder="问一个需要查知识库的问题, 不选知识库时由智能体自动选库, Ctrl+Enter 执行"
            @keydown.ctrl.enter="handleRun"
        />
        <div class="ask-row">
          <div class="kb-picker">
            <span class="kb-label">知识库</span>
            <el-select
                v-model="selectedKbs"
                multiple
                collapse-tags
                collapse-tags-tooltip
                clearable
                placeholder="不选则自动选库"
                class="kb-select"
            >
              <el-option v-for="kb in kbs" :key="kb.id" :label="kb.name" :value="kb.id"/>
            </el-select>
          </div>
          <div class="actions">
            <el-button v-if="!running" type="primary" :disabled="!question.trim()" @click="handleRun">开始检索</el-button>
            <el-button v-else type="danger" plain @click="handleStop">停止</el-button>
          </div>
        </div>
        <!-- 示例问题快捷入口 -->
        <div class="samples">
          <span v-for="s in SAMPLES" :key="s" class="sample-chip" @click="question = s">{{ s }}</span>
        </div>
      </div>

      <!-- 执行区: 有检索过程或回答时显示 -->
      <div v-if="hasTask" class="run-area">
        <!-- 检索过程时间线 -->
        <div class="trace-card">
          <div class="card-head">检索过程</div>
          <div class="events">
            <template v-for="(e, i) in events" :key="i">
              <!-- 分析卡: 是否检索 / 选中的库 / 首轮查询 -->
              <div v-if="e.kind === 'analyze'" class="event-card analyze-card">
                <div class="event-title">
                  <span class="badge">分析</span>
                  <span :class="['verdict', e.needRetrieval ? 'ok' : 'neutral']">
                    {{ e.needRetrieval ? '需要检索' : '直接回答' }}
                  </span>
                </div>
                <div v-if="e.kbNames && e.kbNames.length" class="event-line">
                  知识库: {{ e.kbNames.join('、') }}
                </div>
                <div v-if="e.query" class="event-line">首轮查询: {{ e.query }}</div>
              </div>

              <!-- 检索卡: 本轮查询与命中的证据 -->
              <div v-else-if="e.kind === 'retrieve'" class="event-card retrieve-card">
                <div class="event-title">
                  <span class="round-no">第{{ e.roundNo }}轮</span>
                  <span class="badge">检索</span>
                  <span class="event-line inline">查询: {{ e.query }}</span>
                </div>
                <div v-if="e.items && e.items.length" class="hit-list">
                  <div v-for="item in e.items" :key="item.no" class="hit-item">
                    <div class="hit-head">
                      <span class="hit-no">[{{ item.no }}]</span>
                      <span class="hit-doc">{{ item.docName }} 第{{ item.chunkIndex }}块</span>
                      <span class="hit-score">相似度 {{ item.score }}</span>
                    </div>
                    <div class="hit-preview">{{ item.preview }}</div>
                  </div>
                </div>
                <div v-else class="event-line muted">本轮没有检索到资料</div>
              </div>

              <!-- 评估卡: 资料是否足够 -->
              <div v-else-if="e.kind === 'grade'" class="event-card grade-card">
                <div class="event-title">
                  <span class="round-no">第{{ e.roundNo }}轮</span>
                  <span class="badge">评估</span>
                  <span :class="['verdict', e.sufficient ? 'ok' : 'no']">
                    {{ e.sufficient ? '资料足够' : '资料不足' }}
                  </span>
                </div>
                <div v-if="!e.sufficient && e.missing" class="event-line muted">缺少: {{ e.missing }}</div>
              </div>

              <!-- 改写卡: 下一轮查询 -->
              <div v-else-if="e.kind === 'rewrite'" class="event-card rewrite-card">
                <div class="event-title">
                  <span class="round-no">第{{ e.roundNo }}轮</span>
                  <span class="badge">改写查询</span>
                </div>
                <div class="event-line">{{ e.query }}</div>
              </div>
            </template>
            <div v-if="running && !events.length" class="event-waiting">正在分析问题...</div>
          </div>
        </div>

        <!-- 回答卡: 流式输出最终回答 -->
        <div class="answer-card">
          <div class="card-head">
            检索回答
            <span v-if="usage" class="usage">
              tokens {{ usage.total_tokens }}<template v-if="elapsedMs != null"> · 耗时 {{ elapsedMs }}ms</template>
            </span>
          </div>
          <div v-if="answer" class="answer-body md" v-html="renderMarkdown(answer)"></div>
          <div v-else-if="running" class="answer-waiting">回答生成后在这里输出...</div>
        </div>

        <!-- 引用卡: 回答引用的资料清单 -->
        <div v-if="citations.length" class="citation-card">
          <div class="card-head">引用资料</div>
          <div v-for="c in citations" :key="c.no" class="citation-item">
            <div class="hit-head">
              <span class="hit-no">[{{ c.no }}]</span>
              <span class="hit-doc">{{ c.docName }} 第{{ c.chunkIndex }}块</span>
              <span class="hit-score">相似度 {{ c.score }}</span>
            </div>
            <div class="hit-preview">{{ c.preview }}</div>
          </div>
        </div>
      </div>

      <!-- 空态: 还没有检索时的欢迎页 -->
      <div v-else class="empty-welcome">
        <div class="welcome-icon">🔎</div>
        <p>我是智能检索助手</p>
        <p class="welcome-tip">先判断要不要查库, 再检索并评估资料, 不足就改写查询继续找, 最后给出带引用的回答</p>
      </div>
    </div>
  </div>
</template>

<script setup>
// onMounted: 进页面拉历史与知识库; computed: 执行区显隐; ElMessage: 错误提示
import {computed, onMounted, ref} from 'vue'
import {ElMessage} from 'element-plus'
// 历史列表接口(执行流走 useAgenticRagStream 的 fetch, 不走 axios)
import {listTasks} from '@/api/agenticRag'
// 知识库列表接口: 页面下拉框的数据源
import {listKbs} from '@/api/rag'
import {useAgenticRagStream} from '@/composables/useAgenticRagStream'
// marked: markdown 渲染引擎
import {marked} from "marked";

// ===== 页面状态 =====
// 问题输入框内容
const question = ref('')
// 检索历史列表(后端按id倒序)
const tasks = ref([])
// 当前查看/执行的任务id
const currentId = ref(null)
// 可用知识库清单(页面加载与 meta 帧都会更新)
const kbs = ref([])
// 用户选中的知识库id列表(空数组表示自动选库)
const selectedKbs = ref([])
// 检索过程事件: 分析/检索/评估/改写
const events = ref([])
// 最终回答(delta逐段拼接; 历史回看时整段填入)
const answer = ref('')
// 引用资料列表(实时流程从检索帧累积, 历史回看从快照取)
const citations = ref([])
// token账单(done帧交账)
const usage = ref(null)
// 全程耗时(毫秒)
const elapsedMs = ref(null)

// 执行区显隐: 有过程事件或有回答就显示
const hasTask = computed(() => events.value.length > 0 || !!answer.value)

// 示例问题
const SAMPLES = [
  '花菜编程网的会员分为哪几档？',
  '知识库里的产品手册讲了哪些功能？',
  '你好，介绍一下你自己'
]

// 状态标签文案
const STATUS_TEXT = {running: '进行中', done: '完成', failed: '失败'}

// ===== 流式引擎接线 =====
const {running, run, stop} = useAgenticRagStream(
    // onFrame: 过程帧按 kind 分发
    (f) => {
        if (f.kind === 'meta') {
            // 首帧: 更新可选知识库清单
            kbs.value = f.kbs || []
        } else if (f.kind === 'analyze') {
            // 分析帧
            events.value.push({kind: 'analyze', needRetrieval: f.needRetrieval,
                               kbNames: f.kbNames || [], query: f.query})
        } else if (f.kind === 'retrieve') {
            // 检索帧: 同时把证据累积到引用列表
            events.value.push({kind: 'retrieve', roundNo: f.roundNo, query: f.query,
                               items: f.items || []})
            citations.value.push(...(f.items || []))
        } else if (f.kind === 'grade') {
            // 评估帧
            events.value.push({kind: 'grade', roundNo: f.roundNo,
                               sufficient: f.sufficient, missing: f.missing})
        } else if (f.kind === 'rewrite') {
            // 改写帧
            events.value.push({kind: 'rewrite', roundNo: f.roundNo, query: f.query})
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
// 开始检索: 清空上一轮画面 -> 开流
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
    run(q, selectedKbs.value)
}

// 停止: 断流, 后端把任务标记为失败并保留半截答案
const handleStop = () => {
    stop()
    loadTasks()
}

// 回看历史: 用快照重画过程与回答
const openTask = (t) => {
    if (running.value) stop()
    currentId.value = t.id
    events.value = (t.transcript?.events || []).map(e => ({...e}))
    citations.value = t.transcript?.citations || []
    answer.value = t.answer || ''
    usage.value = t.tokens != null ? {total_tokens: t.tokens} : null
    elapsedMs.value = t.elapsedMs
}

// 拉取检索历史
const loadTasks = async () => {
    const res = await listTasks()
    tasks.value = res.data
}

// 页面加载: 并行拉历史与知识库清单
onMounted(async () => {
    loadTasks()
    const res = await listKbs()
    kbs.value = res.data || []
})
</script>

<style scoped>
/* 整页: 左右分栏 */
.ar-page {
  display: flex;
  height: calc(100vh - 132px);
}

/* ===== 左侧历史栏 ===== */
.ar-aside {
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
.ar-main {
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

.kb-picker {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 1;
}

.kb-label {
  font-size: 13px;
  color: #606266;
  white-space: nowrap;
}

.kb-select {
  flex: 1;
  max-width: 360px;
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

.analyze-card { background: #f4f8ff; border-color: #d9ecff; }
.retrieve-card { background: #f7fbf5; border-color: #e1f3d8; }
.grade-card { background: #fdfaf3; border-color: #faecd8; }
.rewrite-card { background: #fbf7fd; border-color: #f3e5f5; }

.event-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: #303133;
}

.badge {
  font-size: 12px;
  font-weight: bold;
  color: #409eff;
}

.round-no {
  font-size: 12px;
  color: #909399;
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

.hit-list,
.citation-item {
  margin-top: 8px;
}

.hit-item {
  padding: 8px 0;
  border-top: 1px dashed #ebeef5;
}

.citation-item {
  padding: 8px 0;
  border-top: 1px dashed #ebeef5;
}

.hit-head {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
}

.hit-no {
  color: #409eff;
  font-weight: bold;
}

.hit-doc {
  color: #303133;
}

.hit-score {
  color: #909399;
}

.hit-preview {
  margin-top: 4px;
  font-size: 12px;
  color: #606266;
  line-height: 1.6;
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
</style>