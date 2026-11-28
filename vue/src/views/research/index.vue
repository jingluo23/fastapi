<template>
  <div class="rs-page">
    <!-- 左侧研究历史栏 -->
    <div class="rs-aside">
      <div class="aside-header">
        <span>研究历史</span>
      </div>
      <div class="aside-list">
        <div
            v-for="t in tasks"
            :key="t.id"
            :class="['task-item', {active: t.id === currentId}]"
            @click="openTask(t)"
        >
          <!-- 主题标题: 超长省略号 -->
          <div class="task-title">{{ t.topic }}</div>
          <!-- 元信息行: 状态标签 + token账单 -->
          <div class="task-meta">
            <span :class="['status-tag', t.status]">{{ STATUS_TEXT[t.status] || t.status }}</span>
            <span v-if="t.tokens" class="task-tokens">{{ t.tokens }} tokens</span>
          </div>
        </div>
        <!-- 空态提示 -->
        <div v-if="!tasks.length" class="aside-empty">还没有研究记录<br>在右侧输入主题开始</div>
      </div>
    </div>

    <!-- 右侧工作台 -->
    <div class="rs-main">
      <!-- 新建研究卡: 主题输入 + 执行按钮 -->
      <div class="ask-card">
        <el-input
            v-model="topic"
            type="textarea"
            :rows="2"
            resize="none"
            placeholder="输入一个研究主题, 我会先规划大纲再逐节调研并写成报告, Ctrl+Enter 开始"
            @keydown.ctrl.enter="handleRun"
        />
        <div class="ask-row">
          <div class="ask-tip">规划章节大纲, 按节搜索与精读, 反思缺口补搜, 最后分节写作组装成带引用的报告</div>
          <div class="actions">
            <el-button v-if="!running" type="primary" :disabled="!topic.trim()" @click="handleRun">开始研究
            </el-button>
            <el-button v-else type="danger" plain @click="handleStop">停止</el-button>
          </div>
        </div>
        <!-- 示例主题快捷入口 -->
        <div class="samples">
          <span v-for="s in SAMPLES" :key="s" class="sample-chip" @click="topic = s">{{ s }}</span>
        </div>
      </div>

      <!-- 执行区: 有研究过程或报告时显示 -->
      <div v-if="hasTask" class="run-area">
        <!-- 研究大纲卡 -->
        <div v-if="plan" class="plan-card">
          <div class="card-head">
            研究大纲
            <span class="plan-title">{{ plan.title }}</span>
          </div>
          <div v-for="s in plan.sections" :key="s.no" class="section-item">
            <div class="section-head">
              <span class="section-no">{{ s.no }}</span>
              <span class="section-title">{{ s.title }}</span>
            </div>
            <!-- 章节要点 -->
            <div v-if="s.points && s.points.length" class="section-points">
              <span v-for="(p, i) in s.points" :key="i" class="point-chip">{{ p }}</span>
            </div>
            <!-- 检索计划 -->
            <div v-if="s.queries && s.queries.length" class="section-queries">
              检索词:
              <span v-for="(q, i) in s.queries" :key="i" class="query-chip">{{ q }}</span>
            </div>
          </div>
        </div>

        <!-- 研究过程时间线 -->
        <div class="trace-card">
          <div class="card-head">研究过程</div>
          <div class="events">
            <template v-for="(e, i) in events" :key="i">
              <!-- 采集卡: 检索词与候选网页 -->
              <div v-if="e.kind === 'collect'" class="event-card collect-card">
                <div class="event-title">
                  <span class="badge">采集</span>
                  <span class="round-tag">第{{ e.roundNo }}轮</span>
                  <span class="event-line inline">第{{ e.sectionNo }}章 {{ e.sectionTitle }}</span>
                </div>
                <div class="event-line">检索: {{ (e.queries || []).join(' / ') }}</div>
                <div v-if="e.items && e.items.length" class="hit-list">
                  <div v-for="(h, idx) in e.items.slice(0, 6)" :key="idx" class="hit-item">
                    <div class="hit-head">
                      <span class="hit-no">#{{ idx + 1 }}</span>
                      <!-- 标题做成外链: 随时点开验证搜索结果 -->
                      <a class="hit-link" :href="h.url" target="_blank" rel="noopener">{{ h.title }}</a>
                      <span class="hit-site">{{ h.siteName || '未知站点' }}</span>
                      <span v-if="h.date" class="hit-date">{{ h.date }}</span>
                      <span class="hit-score">评分 {{ h.score }}</span>
                    </div>
                    <div class="hit-preview">{{ h.snippet }}</div>
                  </div>
                </div>
                <div v-else class="event-line muted">本轮没有搜到网页</div>
              </div>

              <!-- 精读卡: 材料的编号与字数 -->
              <div v-else-if="e.kind === 'read'" class="event-card read-card">
                <div class="event-title">
                  <span class="badge">精读</span>
                  <span class="round-tag">第{{ e.roundNo }}轮</span>
                  <span class="event-line inline">第{{ e.sectionNo }}章材料</span>
                </div>
                <div v-if="e.items && e.items.length" class="read-list">
                  <div v-for="item in e.items" :key="item.no" class="read-item">
                    <span class="hit-no">[{{ item.no }}]</span>
                    <span class="read-title">{{ item.title }}</span>
                    <span :class="['verdict', item.ok ? 'ok' : 'neutral']">
                      {{ item.ok ? '原文 ' + item.chars + ' 字' : '摘要兜底 ' + item.chars + ' 字' }}
                    </span>
                  </div>
                </div>
                <div v-else class="event-line muted">本节没有可精读的网页</div>
              </div>

              <!-- 反思卡: 缺口与补搜词 -->
              <div v-else-if="e.kind === 'reflect'" class="event-card reflect-card">
                <div class="event-title">
                  <span class="badge">反思</span>
                  <span class="event-line inline">{{ e.reason || '检查材料缺口' }}</span>
                </div>
                <div v-if="e.gaps && e.gaps.length" class="read-list">
                  <div v-for="(g, idx) in e.gaps" :key="idx" class="read-item">
                    <span class="hit-no">第{{ g.sectionNo }}章</span>
                    <span class="read-title">{{ g.sectionTitle }}</span>
                    <span class="verdict neutral">补搜 "{{ g.query }}"</span>
                  </div>
                </div>
                <div v-else class="event-line muted">材料已足够, 不需要补搜</div>
              </div>
            </template>
            <div v-if="running && !events.length" class="event-waiting">正在规划研究大纲...</div>
          </div>
        </div>

        <!-- 章节草稿卡: 写作过程中实时输出 -->
        <div v-if="drafts.length && !report" class="write-card">
          <div class="card-head">
            章节草稿
            <span class="usage">{{ drafts.length }} / {{ plan ? plan.sections.length : '-' }} 节</span>
          </div>
          <div v-for="d in drafts" :key="d.no" class="draft-item">
            <div class="draft-title">{{ d.no }}. {{ d.title }}</div>
            <div class="draft-body md" v-html="renderMarkdown(d.content)"></div>
          </div>
        </div>

        <!-- 研究报告卡 -->
        <div v-if="report" class="report-card">
          <div class="card-head">
            研究报告
            <span v-if="usage" class="usage">
              tokens {{ usage.total_tokens }}
              <template v-if="elapsedMs != null"> · 耗时 {{ elapsedMs }}ms</template>
            </span>
          </div>
          <div class="report-body md" v-html="renderMarkdown(report)"></div>
        </div>

        <!-- 参考来源卡: 全部材料的链接清单 -->
        <div v-if="citations.length" class="citation-card">
          <div class="card-head">参考来源</div>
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

      <!-- 空态: 还没有研究时的欢迎页 -->
      <div v-else class="empty-welcome">
        <div class="welcome-icon">📚</div>
        <p>我是DeepResearch研究助手</p>
        <p class="welcome-tip">
          输入一个研究主题, 我会先规划章节大纲, 再逐节搜索与精读资料, 反思缺口后补搜, 最后写出一份带引用编号的研究报告</p>
      </div>
    </div>
  </div>
</template>

<script setup>
// onMounted: 进页面拉历史; computed: 执行区显隐; ElMessage: 错误提示
import {computed, onMounted, ref} from 'vue'
import {ElMessage} from 'element-plus'
// 历史列表接口(执行流走 useResearchStream 的 fetch, 不走 axios)
import {listTasks} from '@/api/research'
// SSE 流式引擎: 帧分发/完成/错误三个回调
import {useResearchStream} from '@/composables/useResearchStream'
// marked: markdown 渲染引擎
import {marked} from "marked";

// ===== 页面状态 =====
// 主题输入框内容
const topic = ref('')
// 研究历史列表(后端按id倒序)
const tasks = ref([])
// 当前查看/执行的任务id
const currentId = ref(null)
// 研究大纲: {title, sections}
const plan = ref(null)
// 研究过程事件: 采集/精读/反思
const events = ref([])
// 章节草稿: [{no, title, content}] 写作过程中实时拼接
const drafts = ref([])
// 最终报告(done帧整段填入; 历史回看从记录取)
const report = ref('')
// 参考来源列表
const citations = ref([])
// token账单
const usage = ref(null)
// 全程耗时(毫秒)
const elapsedMs = ref(null)

// 执行区显隐: 有过程事件/大纲/报告就显示
const hasTask = computed(() => !!plan.value || events.value.length > 0 || !!report.value)

// 示例主题: 覆盖行业趋势/技术路线/具体技术三个方向
const SAMPLES = [
  '2026 年国内大模型应用趋势',
  'AI 编程助手的技术路线与市场格局',
  'PostgreSQL pgvector 在 RAG 中的应用现状'
]

// 状态标签文案
const STATUS_TEXT = {
  planning: '规划中',
  collecting: '采集中',
  writing: '写作中',
  done: '完成',
  failed: '失败'
}

// ===== 流式引擎接线 =====
const {running, run, stop} = useResearchStream(
    // onFrame: 过程帧按 kind 分发
    (f) => {
      if (f.kind === 'plan') {
        // 规划帧: 报告标题与章节大纲
        plan.value = {title: f.title, sections: f.sections || []}
      } else if (f.kind === 'collect') {
        // 采集帧: 轮次/章节/检索词/候选网页
        events.value.push({
          kind: 'collect', roundNo: f.roundNo, sectionNo: f.sectionNo,
          sectionTitle: f.sectionTitle, queries: f.queries || [], items: f.items || []
        })
      } else if (f.kind === 'read') {
        // 精读帧: 章节材料的成败与字数
        events.value.push({kind: 'read', roundNo: f.roundNo, sectionNo: f.sectionNo, items: f.items || []})
      } else if (f.kind === 'reflect') {
        // 反思帧: 缺口清单与原因
        events.value.push({kind: 'reflect', roundNo: f.roundNo, gaps: f.gaps || [], reason: f.reason || ''})
      } else if (f.kind === 'write') {
        // 开始写某节: 建草稿槽
        if (!drafts.value.find(d => d.no === f.sectionNo)) {
          drafts.value.push({no: f.sectionNo, title: f.title, content: ''})
        }
      } else if (f.kind === 'delta') {
        // 写作增量: 按章节序号拼进对应草稿
        let d = drafts.value.find(x => x.no === f.sectionNo)
        if (!d) {
          d = {no: f.sectionNo, title: '', content: ''}
          drafts.value.push(d)
        }
        d.content += f.content
      }
    },
    // onDone: 交报告全文/来源/账单 + 认领任务id + 刷新历史
    (payload) => {
      report.value = payload.report || ''
      citations.value = payload.citations || []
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
// 开始研究: 清空上一轮画面 -> 开流
const handleRun = () => {
  const q = topic.value.trim()
  if (!q || running.value) return
  currentId.value = null
  plan.value = null
  events.value = []
  drafts.value = []
  report.value = ''
  citations.value = []
  usage.value = null
  elapsedMs.value = null
  topic.value = ''
  run(q)
}

// 停止: 断流, 后端把任务标记为失败
const handleStop = () => {
  stop()
  loadTasks()
}

// 回看历史: 用大纲/轨迹/报告快照重画
const openTask = (t) => {
  if (running.value) stop()
  currentId.value = t.id
  // 大纲: 优先取 plan 字段, 兜底从轨迹里找规划事件
  plan.value = t.plan || (t.transcript?.events || []).find(e => e.kind === 'plan') || null
  // 过程事件: 规划事件单独用大纲卡展示, 这里过滤掉
  events.value = (t.transcript?.events || []).filter(e => e.kind !== 'plan').map(e => ({...e}))
  citations.value = t.transcript?.citations || []
  report.value = t.report || ''
  // 历史回看直接看成品, 不重放写作草稿
  drafts.value = []
  usage.value = t.tokens != null ? {total_tokens: t.tokens} : null
  elapsedMs.value = t.elapsedMs
}

// 拉取研究历史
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
.rs-page {
  display: flex;
  height: calc(100vh - 132px);
}

/* ===== 左侧历史栏 ===== */
.rs-aside {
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

.status-tag.planning { background: #f4f4f5; color: #909399; }
.status-tag.collecting { background: #ecf5ff; color: #409eff; }
.status-tag.writing { background: #fdf6ec; color: #e6a23c; }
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
.rs-main {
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
.plan-card,
.trace-card,
.write-card,
.report-card,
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

/* ===== 大纲卡 ===== */
.plan-card {
  background: #f7fbff;
  border-color: #d9ecff;
}

.plan-title {
  font-size: 13px;
  font-weight: normal;
  color: #409eff;
}

.section-item {
  padding: 8px 0;
  border-top: 1px dashed #d9ecff;
}

.section-item:first-of-type {
  border-top: none;
}

.section-head {
  display: flex;
  align-items: center;
  gap: 8px;
}

.section-no {
  width: 18px;
  height: 18px;
  line-height: 18px;
  text-align: center;
  border-radius: 50%;
  background: #409eff;
  color: #fff;
  font-size: 11px;
  flex-shrink: 0;
}

.section-title {
  font-size: 13px;
  color: #303133;
  font-weight: bold;
}

.section-points {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 6px;
}

.point-chip {
  font-size: 11px;
  color: #606266;
  background: #fff;
  border: 1px solid #ebeef5;
  border-radius: 3px;
  padding: 1px 6px;
}

.section-queries {
  font-size: 12px;
  color: #909399;
  margin-top: 6px;
}

.query-chip {
  color: #409eff;
  margin-right: 8px;
}

/* ===== 过程时间线 ===== */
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

.collect-card { background: #f7fbf5; border-color: #e1f3d8; }
.read-card { background: #fdfaf3; border-color: #faecd8; }
.reflect-card { background: #f8f5ff; border-color: #e6e0ff; }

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

.round-tag {
  font-size: 11px;
  padding: 0 6px;
  border-radius: 3px;
  line-height: 18px;
  background: #f4f4f5;
  color: #909399;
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

.verdict {
  font-size: 12px;
  padding: 0 6px;
  border-radius: 3px;
  line-height: 18px;
}

.verdict.ok { background: #f0f9eb; color: #67c23a; }
.verdict.neutral { background: #f4f4f5; color: #909399; }

.event-waiting {
  font-size: 13px;
  color: #909399;
  padding: 10px 0;
}

/* ===== 写作与报告 ===== */
.draft-item {
  padding: 10px 0;
  border-top: 1px dashed #ebeef5;
}

.draft-item:first-of-type {
  border-top: none;
}

.draft-title {
  font-size: 13px;
  font-weight: bold;
  color: #303133;
  margin-bottom: 6px;
}

.draft-body {
  font-size: 13px;
  line-height: 1.8;
  color: #606266;
  word-break: break-word;
}

.report-body {
  font-size: 14px;
  line-height: 1.8;
  color: #303133;
  word-break: break-word;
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

.md :deep(h1),
.md :deep(h2),
.md :deep(h3) {
  color: #303133;
  margin: 12px 0 6px;
}
</style>