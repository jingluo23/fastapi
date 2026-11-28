<template>
  <div class="harness-page">
    <!-- 左侧: 任务历史栏(带存档卡号的委托单列表) -->
    <div class="harness-aside">
      <!-- 头部: 标题(新建不需要按钮——执行任务时后端自动接单) -->
      <div class="aside-header">
        <span>任务历史</span>
      </div>
      <!-- 任务列表: 可滚动; 点整行回看该任务的执行时间线与回答 -->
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
          <!-- 可续跑的任务: 历史条上直接给"继续执行"小按钮(断点续跑入口) -->
          <div v-if="canResume(t) && t.id !== currentId" class="task-resume" @click.stop="handleResume(t.id)">
            ⏵ 继续执行
          </div>
        </div>
        <!-- 空态: 一张委托单都没有时的友好提示 -->
        <div v-if="!tasks.length" class="aside-empty">还没有任务<br>在右侧下达第一个任务</div>
      </div>
    </div>

    <!-- 右侧: 工作台主区(下达任务 -> 看思考/工具/审批接力 -> 读回答) -->
    <div class="harness-main">
      <!-- 任务输入卡: 常驻顶部, 随时可以下达新任务 -->
      <div class="task-input-card">
        <el-input
            v-model="taskText"
            type="textarea"
            :rows="2"
            resize="none"
            placeholder="描述一个任务交给智能体运行时, 敏感操作会先经人工审批, Ctrl+Enter 执行"
            @keydown.ctrl.enter="handleRun"
        />
        <div class="input-row">
          <!-- 示例任务快捷入口: 点一下填进输入框(第三个是本阶段的招牌演示: 触发人工审批) -->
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
        <!-- ===== 工具条卡: 智能体腰间的工具belt, 敏感工具挂"需审批"标记 ===== -->
        <div class="tools-card">
          <div class="tools-head">🧰 工具清单</div>
          <div class="tools">
            <div
                v-for="tool in tools"
                :key="tool.name"
                :class="['tool-chip', {sensitive: tool.sensitive}]"
            >
              <span class="tool-label">{{ tool.label }}</span>
              <span v-if="tool.sensitive" class="tool-flag">敏感·需审批</span>
            </div>
          </div>
        </div>

        <!-- ===== 执行时间线卡: 思考/工具/审批事件交替的"运行实录" ===== -->
        <div class="events-card">
          <div class="events-head">🔄 运行过程</div>
          <div class="events">
            <template v-for="(e, i) in events" :key="i">
              <!-- 思考卡: 新一轮思考(灰色系) -->
              <div v-if="e.kind === 'agent'" class="event-card agent-card">
                <span class="round-no">第{{ e.roundNo }}轮</span>
                <span class="agent-badge">🧠 思考</span>
                <span class="agent-note">决定点菜还是收工</span>
              </div>
              <!-- 工具卡: 一道菜出锅(绿色系; 敏感菜带着审批批文) -->
              <div v-else-if="e.kind === 'tool'" class="event-card tool-card">
                <div class="event-title">
                  <span class="round-no">第{{ e.roundNo }}轮</span>
                  <span class="tool-badge">🔧 {{ toolLabel(e.name) }}</span>
                  <span v-if="e.sensitive" class="passed-flag">已过审批</span>
                </div>
                <div class="tool-detail">参数: {{ argsText(e.args) }}</div>
                <div class="tool-result">结果: {{ e.result }}</div>
              </div>
              <!-- 审批卡: 图停在闸门前(橙色系; 签字后盖章) -->
              <div v-else-if="e.kind === 'approval'" :class="['event-card approval-card', {decided: e.decided}]">
                <div class="event-title">
                  <span class="round-no">第{{ e.roundNo }}轮</span>
                  <span class="approval-badge">⏸ 人工审批</span>
                  <!-- 盖章区: 签字后亮"已批准/已拒绝", 没签字亮操作按钮 -->
                  <span v-if="e.decided" :class="['stamp', e.approved ? 'ok' : 'no']">
                    {{ e.approved ? '✓ 已批准' : '✗ 已拒绝' }}
                  </span>
                  <span v-else class="waiting-text">等待签字...</span>
                </div>
                <!-- 审批单正文: 敏感工具名+参数逐条列出 -->
                <div v-for="(tc, j) in e.toolCalls" :key="j" class="approval-item">
                  🔧 {{ toolLabel(tc.name) }} · 参数: {{ argsText(tc.args) }}
                </div>
                <!-- 未签字: 拒绝理由输入 + 批准/拒绝双按钮 -->
                <template v-if="!e.decided">
                  <el-input
                      v-model="rejectReason"
                      size="small"
                      placeholder="拒绝理由(拒绝时转告智能体, 可不填)"
                      class="reason-input"
                  />
                  <div class="approval-actions">
                    <el-button size="small" type="success" :disabled="running" @click="handleApprove(true)">批准执行</el-button>
                    <el-button size="small" type="danger" plain :disabled="running" @click="handleApprove(false)">拒绝</el-button>
                  </div>
                </template>
                <!-- 已签字: 理由展示 -->
                <div v-if="e.decided && e.reason" class="approval-reason">签字理由: {{ e.reason }}</div>
              </div>
            </template>
            <!-- 接力进行中提示 -->
            <div v-if="running && !events.length" class="event-waiting">智能体启动中...</div>
          </div>
        </div>
        <!-- ===== 任务回答卡: 最终回答的流式输出 ===== -->
        <div class="report-card">
          <div class="report-head">
            📝 任务回答
            <!-- 账单条: 全程token总账+总耗时(done帧交账后才有) -->
            <span v-if="usage" class="usage">
              tokens {{ usage.total_tokens }}<template v-if="elapsedMs != null"> · 耗时 {{ elapsedMs }}ms</template>
            </span>
          </div>
          <!-- 回答正文: markdown渲染(先转义再解析, XSS策略与多智能体页同款) -->
          <div v-if="report" class="report-body md" v-html="renderMarkdown(report)"></div>
          <!-- 占位: 审批还没签字时提示先去点按钮 -->
          <div v-else-if="pendingApproval" class="report-waiting">有审批单等待签字, 处理后智能体才能继续...</div>
          <div v-else-if="running" class="report-waiting">回答生成后在这里输出...</div>
        </div>
      </div>

      <!-- 空态: 还没有任务时的欢迎页 -->
      <div v-else class="empty-welcome">
        <div class="welcome-icon">🎮</div>
        <p>我是智能体运行时</p>
        <p class="welcome-tip">给我一个任务, 我会思考/调工具/请示审批, 每一步自动存档, 随时断点续跑</p>
      </div>
    </div>
  </div>
</template>

<script setup>
// onMounted: 进页面后拉任务历史; ElMessage: 错误提示; computed: hasTask/pendingApproval派生状态
import {computed, onMounted, ref} from 'vue'
import {ElMessage} from 'element-plus'
// 任务历史接口(首发/审批/续跑走useHarnessStream的fetch流, 不走axios)
import {listTasks} from '@/api/harness'
import {useHarnessStream} from '@/composables/useHarnessStream'
// marked: markdown渲染引擎(与多智能体页同款; 回答基本无代码, 不配hljs高亮, 保持轻量)
import {marked} from "marked";

// ===== 页面状态 =====
// 任务输入框内容
const taskText = ref('')
// 任务历史列表(后端按id倒序, 最新委托排最前)
const tasks = ref([])
// 当前查看/执行的任务id(null=正在执行的新任务; waiting帧/done帧拿到taskId后对上号)
const currentId = ref(null)
// 工具清单(harness帧/历史快照回填, 工具条的数据源)
const tools = ref([])
// 执行实录: 思考/工具/审批事件交替的数组(时间线的数据源)
const events = ref([])
// 最终回答(delta逐段拼出来; 历史回看时整段填入)
const report = ref('')
// 全程账单(done帧交账: {input_tokens, output_tokens, total_tokens...})
const usage = ref(null)
// 全程耗时毫秒(done帧交账)
const elapsedMs = ref(null)
// 拒绝理由输入框(审批卡共用一个输入)
const rejectReason = ref('')

// 执行区显隐: 有工具或有实录就亮(新任务harness帧到达/历史回看都会点亮)
const hasTask = computed(() => tools.value.length > 0 || events.value.length > 0)
// 是否有审批单还没签字(报告区占位提示用)
const pendingApproval = computed(() =>
    events.value.some(e => e.kind === 'approval' && !e.decided)
)

// 示例任务: 点一下填进输入框(第三个是本阶段招牌演示: 普通工具+敏感工具连环, 中途弹审批)
const SAMPLES = [
  '现在几点了？',
  '查一下北京现在的天气',
  '帮我发一条系统公告：今晚22点-24点系统维护，请提前保存工作',
  '现在几点了？顺便发一条公告提醒大家准时下班'
]

// 状态标签文案(历史列表的小标签; waiting_approval是"停在审批闸门"的单, running是可续跑的单)
const STATUS_TEXT = {running: '可续跑', waiting_approval: '待审批', done: '完成', failed: '失败'}

// 历史任务能否续跑: 停在审批闸门的单 / 断线残留的running单, 都能凭thread_id救回
const canResume = (t) => t.status === 'waiting_approval' || t.status === 'running'

// 工具名 -> 中文名(工具卡/审批单上显示)
const toolLabel = (name) => {
    const hit = tools.value.find(t => t.name === name)
    return hit ? hit.label : name
}

// 参数dict -> 一行文本(工具卡/审批单上的参数展示)
const argsText = (args) => JSON.stringify(args || {})

// ===== 流式引擎接线: 过程帧统一进onFrame按kind分发 =====
const {running, run, approve, resume, stop} = useHarnessStream(
    // onFrame 过程帧(七种): harness/agent/tool/approval/approvalDone/delta/waiting
    (f) => {
        if (f.kind === 'harness') {
            // 工具清单帧(第一帧): 画出工具条
            tools.value = f.tools
        } else if (f.kind === 'agent') {
            // 轮次帧: 画一张思考卡
            events.value.push({kind: 'agent', roundNo: f.roundNo})
        } else if (f.kind === 'tool') {
            // 工具实况帧: 画一张工具卡
            events.value.push({kind: 'tool', roundNo: f.roundNo, name: f.name,
                               args: f.args, result: f.result, sensitive: f.sensitive})
        } else if (f.kind === 'approval') {
            // 审批单帧: 画一张审批卡(亮出批准/拒绝按钮)
            events.value.push({kind: 'approval', roundNo: f.roundNo,
                               toolCalls: f.toolCalls, decided: false})
        } else if (f.kind === 'approvalDone') {
            // 审批回执帧: 给最后一张未签字的审批卡盖章
            const card = [...events.value].reverse().find(e => e.kind === 'approval' && !e.decided)
            if (card) {
                card.decided = true
                card.approved = f.approved
                card.reason = f.reason
            }
        } else if (f.kind === 'delta') {
            // 回答增量帧: 打字机逐段拼接
            report.value += f.delta
        } else if (f.kind === 'waiting') {
            // 等签字帧: 任务停在审批闸门, 认领任务id+刷新历史(新单已落库, 待审批角标亮起)
            currentId.value = f.taskId
            loadTasks()
        }
    },
    // onDone 结束帧: 交总账+认领任务id+刷新历史列表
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

// ===== Markdown渲染管道(与多智能体页同款策略: 先转义再解析) =====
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
// 下达任务: 清空执行区(上一次的工具/实录/回答退场) -> 开流
const handleRun = () => {
    const task = taskText.value.trim()
    if (!task || running.value) return // 空任务或正在执行, 都不发
    // 执行区复位: 新任务从"一张白纸"开始画
    currentId.value = null
    tools.value = []
    events.value = []
    report.value = ''
    usage.value = null
    elapsedMs.value = null
    rejectReason.value = ''
    taskText.value = '' // 清空输入框
    run(task) // 开流(不await: 边流边画)
}

// 审批: 把人的决定发回后端, 图从闸门复活接着跑
const handleApprove = (approved) => {
    if (!currentId.value || running.value) return // 没有任务id(异常)或正在执行, 都不发
    approve(currentId.value, approved, rejectReason.value) // 理由空着时后端兜底"未说明"
    rejectReason.value = '' // 用完即清, 下一张审批单从空理由开始
}

// 断点续跑: 凭存档卡号把任务救回来(停在闸门的重新弹审批卡, 停在半路的接着跑)
const handleResume = (taskId) => {
    if (running.value) return
    currentId.value = taskId
    resume(taskId) // 开续跑流(事件会接着库里已有实录往画面上追加)
}

// 停止流: 断流即可(后端不落failed, 检查点已存档, 历史里这单变成"可续跑")
const handleStop = () => {
    stop()
    loadTasks() // 刷新历史: 这张单在后端保持可续跑状态
}

// 回看历史任务: 停旧流 -> 用库里的实录+回答重画执行区
const openTask = (t) => {
    if (running.value) stop() // 切换即中断(不然delta会写进旧任务的回答里!)
    currentId.value = t.id
    // 执行实录直接就是时间线结构(后端落库口径与实时帧同构), 原样入座
    tools.value = t.transcript?.tools || []
    events.value = (t.transcript?.events || []).map(e => ({...e}))
    report.value = t.result || ''
    // 账单: 从任务的tokens/elapsedMs拼出账单条要的形状
    usage.value = t.tokens != null ? {total_tokens: t.tokens} : null
    elapsedMs.value = t.elapsedMs
    rejectReason.value = ''
}

// 拉任务历史(页面加载时/结单后/失败后/等签字后都会刷)
const loadTasks = async () => {
    const res = await listTasks()
    tasks.value = res.data
}

// 页面一进来就拉历史(上次的委托单还在, 待审批的单亮着角标等你回来签字)
onMounted(() => {
    loadTasks()
})
</script>

<style scoped>
/* 整页: 左右分栏, 占满内容区(与多智能体页同款高度口径) */
.harness-page {
  display: flex;
  height: calc(100vh - 132px);
}

/* ===== 左侧任务历史栏 ===== */
.harness-aside {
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
  overflow-y: auto; /* 列表自己滚, 头部标题不动 */
}

/* 单张委托单: 标题+元信息(+续跑按钮)三段 */
.task-item {
  padding: 10px 14px;
  cursor: pointer;
  border-bottom: 1px solid #f2f3f5;
}

.task-item:hover {
  background: #f5f7fa;
}

/* 当前查看/执行的任务: 蓝底+右侧蓝条(与多智能体页同款聚光灯) */
.task-item.active {
  background: #ecf5ff;
  border-right: 3px solid #409eff;
}

.task-title {
  font-size: 13px;
  color: #303133;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap; /* 任务描述超长省略号 */
}

.task-meta {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-top: 4px;
}

/* 状态标签: 四种状态四种颜色(蓝=可续跑, 橙=待审批, 绿=完成, 红=失败) */
.status-tag {
  font-size: 11px;
  padding: 0 6px;
  border-radius: 3px;
  line-height: 18px;
}

.status-tag.running { background: #ecf5ff; color: #409eff; }
.status-tag.waiting_approval { background: #fdf6ec; color: #e6a23c; }
.status-tag.done { background: #f0f9eb; color: #67c23a; }
.status-tag.failed { background: #fef0f0; color: #f56c6c; }

.task-tokens {
  font-size: 11px;
  color: #c0c4cc;
}

/* 续跑小按钮: 停在闸门/断线的单凭存档救回(蓝色小胶囊, 点行内的它不触发回看) */
.task-resume {
  display: inline-block;
  margin-top: 6px;
  font-size: 12px;
  color: #409eff;
  background: #ecf5ff;
  border: 1px solid #d9ecff;
  border-radius: 10px;
  padding: 1px 10px;
  cursor: pointer;
}

.task-resume:hover {
  background: #d9ecff;
}

.aside-empty {
  padding: 40px 16px;
  text-align: center;
  color: #909399;
  font-size: 13px;
  line-height: 1.8;
}

/* ===== 右侧主区: 整体滚动(输入卡常驻顶部, 执行区往下长) ===== */
.harness-main {
  flex: 1;
  display: flex;
  flex-direction: column;
  background: #fafafa;
  overflow-y: auto;
  padding: 16px;
  gap: 14px;
}

/* 任务输入卡 */
.task-input-card {
  background: #fff;
  border: 1px solid #e4e7ed;
  border-radius: 8px;
  padding: 12px;
}

/* 输入卡底行: 示例chips居左, 执行/停止按钮居右 */
.input-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-top: 8px;
}

.samples {
  display: flex;
  gap: 8px;
  flex-wrap: wrap; /* 示例多时允许换行, 不挤按钮 */
}

/* 示例任务chip: 浅蓝底小胶囊, 点一下填进输入框 */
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

/* ===== 执行区: 工具条卡+时间线卡+回答卡竖向接力 ===== */
.run-area {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

/* 工具条卡 */
.tools-card {
  background: #fff;
  border: 1px solid #e4e7ed;
  border-radius: 8px;
  padding: 12px 14px;
}

.tools-head {
  font-weight: bold;
  font-size: 14px;
  margin-bottom: 10px;
}

.tools {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

/* 单个工具chip: 普通工具灰底; 敏感工具橙色系(腰间挂"需审批"标) */
.tool-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  background: #f5f7fa;
  border: 1px solid #e4e7ed;
  border-radius: 4px;
  padding: 3px 8px;
}

/* 工具名: 等宽字体工单风 */
.tool-label {
  font-family: Consolas, 'Courier New', monospace;
  color: #606266;
}

.tool-chip.sensitive {
  background: #fdf6ec;
  border-color: #faecd8;
}

.tool-chip.sensitive .tool-label {
  color: #e6a23c;
}

/* "敏感·需审批"小标 */
.tool-flag {
  font-size: 11px;
  color: #e6a23c;
}

/* ===== 执行时间线卡 ===== */
.events-card {
  background: #fff;
  border: 1px solid #e4e7ed;
  border-radius: 8px;
  padding: 12px 14px;
}

.events-head {
  font-weight: bold;
  font-size: 14px;
  margin-bottom: 10px;
}

.events {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

/* 事件卡基类: 思考/工具/审批三种卡共用的圆角小卡 */
.event-card {
  border-radius: 6px;
  padding: 8px 12px;
  font-size: 13px;
}

/* 轮次号: 小灰字, 三种卡共用 */
.round-no {
  font-size: 11px;
  color: #c0c4cc;
}

/* 思考卡: 灰色系(新一轮思考一行带过) */
.agent-card {
  background: #f5f7fa;
  border: 1px solid #ebeef5;
  display: flex;
  align-items: center;
  gap: 8px;
}

.agent-badge {
  font-size: 12px;
  font-weight: bold;
  color: #606266;
}

.agent-note {
  font-size: 12px;
  color: #c0c4cc;
}

/* 事件标题行: 轮次+徽章+盖章/标记横排 */
.event-title {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

/* 工具事件卡: 绿色系(一道菜出锅) */
.tool-card {
  background: #f0f9eb;
  border: 1px solid #e1f3d8;
}

.tool-badge {
  font-size: 12px;
  font-weight: bold;
  color: #67c23a;
}

/* "已过审批"标记: 敏感菜带着批文 */
.passed-flag {
  font-size: 11px;
  color: #67c23a;
  background: #fff;
  border: 1px solid #e1f3d8;
  border-radius: 3px;
  padding: 0 5px;
}

/* 工具参数行: 等宽字体工单风 */
.tool-detail {
  font-family: Consolas, 'Courier New', monospace;
  font-size: 12px;
  color: #606266;
  margin-top: 4px;
  word-break: break-all; /* 参数再长也换行, 不撑破卡片 */
}

/* 工具结果行: 灰字摘要 */
.tool-result {
  font-size: 12px;
  color: #909399;
  margin-top: 4px;
  word-break: break-all;
}

/* 审批卡: 橙色系(图停在闸门前) */
.approval-card {
  background: #fdf6ec;
  border: 1px solid #faecd8;
}

/* 未签字的审批卡呼吸提醒: 橙色光圈一闪一闪, 签完字就停 */
.approval-card:not(.decided) {
  animation: pulse 1.6s ease-in-out infinite;
}

.approval-badge {
  font-size: 12px;
  font-weight: bold;
  color: #e6a23c;
}

/* 盖章: 签字后亮已批准(绿)/已拒绝(红) */
.stamp {
  font-size: 11px;
  border-radius: 3px;
  padding: 0 6px;
  line-height: 18px;
}

.stamp.ok { background: #f0f9eb; color: #67c23a; }
.stamp.no { background: #fef0f0; color: #f56c6c; }

.waiting-text {
  font-size: 12px;
  color: #e6a23c;
}

/* 审批单正文: 敏感工具名+参数逐条列出(等宽工单风) */
.approval-item {
  font-family: Consolas, 'Courier New', monospace;
  font-size: 12px;
  color: #606266;
  margin-top: 4px;
  word-break: break-all;
}

/* 拒绝理由输入框 */
.reason-input {
  margin-top: 8px;
}

/* 批准/拒绝双按钮行 */
.approval-actions {
  display: flex;
  gap: 8px;
  margin-top: 8px;
}

.approval-reason {
  font-size: 12px;
  color: #909399;
  margin-top: 6px;
}

@keyframes pulse {
  0%, 100% { box-shadow: 0 0 0 0 rgba(230, 162, 60, 0.25); }
  50% { box-shadow: 0 0 0 6px rgba(230, 162, 60, 0); }
}

/* 启动中提示 */
.event-waiting {
  text-align: center;
  color: #c0c4cc;
  font-size: 13px;
  padding: 12px 0;
}

/* ===== 任务回答卡 ===== */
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

/* 回答占位: 等审批/等输出时的友好提示 */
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