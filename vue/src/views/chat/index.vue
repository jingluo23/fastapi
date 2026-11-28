<template>
  <div class="chat-page">
    <!-- 左侧: 会话栏(列表/新建/切换/删除) -->
    <div class="chat-aside">
      <!-- 头部: 标题 + 新建按钮 -->
      <div class="aside-header">
        <span>会话</span>
        <el-button size="small" type="primary" plain @click="handleNewSession">+ 新建</el-button>
      </div>
      <!-- 会话列表: 可滚动 -->
      <div class="aside-list">
        <!-- 一行一个会话: 点整行切换; active高亮当前会话 -->
        <div
            v-for="s in sessions"
            :key="s.id"
            :class="['session-item', {active: s.id === sessionId}]"
            @click="switchSession(s.id)"
        >
          <!-- 标题: 超长省略号 -->
          <span class="session-title">{{ s.title }}</span>
          <!-- ⋯下拉菜单: @click.stop拦住冒泡, 不然点它会先触发整行的切换 -->
          <el-dropdown trigger="click" @command="(cmd) => handleCommand(cmd, s)">
            <span class="session-more" @click.stop>⋯</span>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="delete">删除会话</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
        <!-- 空态: 一个会话都没有时的友好提示 -->
        <div v-if="!sessions.length" class="aside-empty">还没有会话<br>点上方"新建"开始</div>
      </div>
    </div>
    <!-- 右侧: 聊天区 -->
    <div class="chat-main">
      <!-- 消息列表: 可滚动区; ref把滚动容器交给scrollToBottom -->
      <div ref="messageListRef" class="message-list">
        <!-- 空态欢迎 -->
        <div v-if="!messages.length && !streaming" class="empty-welcome">
          <div class="welcome-icon">AI</div>
          <p>你好, 我是 AI 助手</p>
          <p class="welcome-tip">选个会话或直接提问, 回答支持 Markdown</p>
        </div>
        <!-- v-for渲染每条消息; :class把role拼进类名, CSS靠它区分左右站位 -->
        <div v-for="msg in messages" :key="msg.id" :class="['message-item', msg.role]">
          <!-- 头像: 用户显示"我"(绿), AI显示"AI"(蓝); error是系统插话, 不配头像 -->
          <div v-if="msg.role !== 'error'" class="avatar">{{ msg.role === 'user' ? '我' : 'AI' }}</div>
          <!-- assistant消息: 改写标签+工具卡片组+气泡+引用来源卡片包一层wrap, 竖向堆叠 -->
          <div v-if="msg.role === 'assistant'" class="bubble-wrap">
            <!-- 改写标签(阶段08进阶篇): RAG模式下AI回复前先亮出"实际拿去检索的问题" -->
            <!-- 场景: 用户第二轮问"它呢?", 后端改写成独立问题去检索, 这里把改写结果展示出来 -->
            <!-- (历史消息没有rewritten字段, 刷新后不显示——改写过程不落库, 与工具/引用同款教学决策) -->
            <div v-if="msg.rewritten" class="rewrite-tag">
              <span class="rewrite-label">✏️ 已改写检索问题</span>
              <span class="rewrite-text">{{ msg.rewritten }}</span>
            </div>
            <!-- 工具调用卡片: 开启工具模式后AI先"点菜"再回答, 每次工具调用一张卡片 -->
            <!-- (历史消息没有tools字段, 刷新后卡片不显示——工具过程不落库, 第11课的教学决策) -->
            <div v-if="msg.tools && msg.tools.length" class="tool-steps">
              <div v-for="(t, i) in msg.tools" :key="i" class="tool-card">
                <!-- MCP徽标: source为mcp时点亮, 一眼分清这道菜是远程MCP厨房做的 -->
                <div class="tool-title">🔧 <span v-if="t.source === 'mcp'" class="mcp-badge">MCP</span> {{ t.name }}({{ formatArgs(t.args) }})</div>
                <div class="tool-result">↳ {{ cutText(t.result, 80) }}</div>
              </div>
            </div>
            <!-- 气泡: 消息正文 -->
            <div class="bubble md" v-html="renderMarkdown(msg.content)"></div>
            <!-- 图谱线索卡片(阶段09): 开了图谱增强时, 先亮出图上摸到的三元组关系骨架 -->
            <!-- (历史消息没有graphTriples字段, 刷新后不显示——与引用/工具同款"过程不落库"口径) -->
            <div v-if="msg.graphTriples && msg.graphTriples.length" class="graph-clue">
              <div class="graph-clue-title">🕸️ 知识图谱线索 {{ msg.graphTriples.length }} 条</div>
              <div v-for="(t, i) in msg.graphTriples" :key="i" class="graph-clue-item">
                {{ t.source }} <span class="clue-rel">--{{ t.relation }}--&gt;</span> {{ t.target }}
              </div>
            </div>
            <!-- 引用来源卡片(阶段07第24课): RAG模式回答下方展示"开卷考试的试卷来源" -->
            <!-- (历史消息没有references字段, 刷新后不显示——引用过程不落库, 与工具卡片同款教学决策) -->
            <div v-if="msg.references && msg.references.length" class="ref-steps">
              <!-- 折叠面板: 默认收起一行摘要, 点开看每块的预览与相似度 -->
              <el-collapse>
                <el-collapse-item>
                  <template #title>
                    <span class="ref-title">📚 引用来源 {{ msg.references.length }} 条(点击展开)</span>
                  </template>
                  <div v-for="(r, i) in msg.references" :key="i" class="ref-card">
                    <div class="ref-head">
                      <span class="ref-src">{{ r.docName }} · 第{{ r.chunkIndex }}块</span>
                      <span class="ref-score">{{ (r.score * 100).toFixed(1) }}%</span>
                    </div>
                    <div class="ref-preview">{{ r.preview }}</div>
                  </div>
                </el-collapse-item>
              </el-collapse>
            </div>
          </div>
          <!-- user/error消息: 纯文本气泡 -->
          <div v-else class="bubble">{{ msg.content }}</div>
        </div>
      </div>
      <!-- 参数条: 温度随请求下发; 工具模式开关; 知识库选择(阶段07第24课) -->
      <div class="param-bar">
        <span class="param-label">温度 {{ temperature.toFixed(1) }}</span>
        <el-slider v-model="temperature" :min="0" :max="2" :step="0.1" :show-tooltip="false" class="param-slider"/>
        <!-- 竖分隔线: 把温度和工具开关隔开 -->
        <el-divider direction="vertical"/>
        <!-- 工具菜单来源三态选择(选了知识库时禁用: RAG与工具互斥, 后端按kbId优先分发) -->
        <span class="param-label">工具模式</span>
        <el-radio-group v-model="toolMode" size="small" :disabled="!!selectedKbId">
          <el-radio-button value="none">纯对话</el-radio-button>
          <el-radio-button value="local">本地工具</el-radio-button>
          <el-radio-button value="mcp">MCP工具</el-radio-button>
        </el-radio-group>
        <!-- 竖分隔线 -->
        <el-divider direction="vertical"/>
        <!-- 知识库下拉(阶段07第24课): 不选=普通聊天, 选了=RAG开卷考试 -->
        <span class="param-label">知识库</span>
        <el-select v-model="selectedKbId" clearable placeholder="不使用" size="small" class="kb-select">
          <el-option v-for="kb in kbList" :key="kb.id" :label="kb.name" :value="kb.id"/>
        </el-select>
        <!-- 图谱增强开关(阶段09): 选了知识库才可用; 开了RAG检索多走一路图谱, 回答带关系线索 -->
        <span class="param-label" :class="{'label-disabled': !selectedKbId}">图谱增强</span>
        <el-switch v-model="useGraphEnhance" size="small" :disabled="!selectedKbId"/>
        <!-- 提示文案随模式切换: 让用户一眼知道当前怎么答题 -->
        <span class="param-tip">{{ modeTip }}</span>
      </div>
      <!-- 输入区: 固定底栏 -->
      <div class="input-area">
        <!-- 输入框: Ctrl+Enter快捷发送 -->
        <el-input
            v-model="inputText"
            type="textarea"
            :rows="3"
            resize="none"
            placeholder="输入问题, Ctrl+Enter 发送"
            @keydown.ctrl.enter="handleSend"
        />
        <!-- 双按钮互斥: 平时"发送", 生成中切换成红色"停止生成" -->
        <el-button v-if="!streaming" type="primary" :disabled="!inputText.trim()" @click="handleSend">发送</el-button>
        <el-button v-else type="danger" plain @click="handleStop">停止生成</el-button>
      </div>
    </div>
  </div>
</template>

<script setup>
// onMounted: 进页面后拉会话列表; watch: 监听知识库选择变化(阶段07); ElMessage/ElMessageBox: 提示与确认框
import {computed, nextTick, onMounted, ref, watch} from 'vue'
import {ElMessage, ElMessageBox} from 'element-plus'
// 侧边栏要用的四个接口(ask非流式封装已退役: 阶段08起对话一律流式)
import {createSession, deleteSession, getMessages, listSessions} from '@/api/chat'
// 知识库列表接口(阶段07第24课: 下拉框的选项来源)
import {listKbs} from '@/api/rag'
import {useChatStream} from '@/composables/useChatStream'
import {marked} from "marked";
// highlight.js: 代码高亮引擎. 用lib/core只带骨架, 语言按需注册, 避免全量打包过大
import hljs from 'highlight.js/lib/core'
// 按需注册AI回答里最常见的语言, 以后缺什么照葫芦画瓢加一行
import javascript from 'highlight.js/lib/languages/javascript'
import typescript from 'highlight.js/lib/languages/typescript'
import xml from 'highlight.js/lib/languages/xml'        // html/vue 都归它
import css from 'highlight.js/lib/languages/css'
import python from 'highlight.js/lib/languages/python'
import java from 'highlight.js/lib/languages/java'
import c from 'highlight.js/lib/languages/c'
import cpp from 'highlight.js/lib/languages/cpp'
import csharp from 'highlight.js/lib/languages/csharp'
import go from 'highlight.js/lib/languages/go'
import php from 'highlight.js/lib/languages/php'
import sql from 'highlight.js/lib/languages/sql'
import json from 'highlight.js/lib/languages/json'
import bash from 'highlight.js/lib/languages/bash'
import powershell from 'highlight.js/lib/languages/powershell'
import yaml from 'highlight.js/lib/languages/yaml'
import markdown from 'highlight.js/lib/languages/markdown'
import ini from 'highlight.js/lib/languages/ini'        // 别名含 toml
import dockerfile from 'highlight.js/lib/languages/dockerfile'
// atom-one-dark主题: 背景正好是#282c34, 与代码块现有深色底无缝衔接
import 'highlight.js/styles/atom-one-dark.css'

// 语言注册: 名字 -> 定义, 注册后hljs才认识它们
Object.entries({javascript, typescript, xml, css, python, java, c, cpp, csharp, go, php, sql, json, bash, powershell, yaml, markdown, ini, dockerfile})
    .forEach(([name, def]) => hljs.registerLanguage(name, def))

// 消息列表(打字机=不断往最后一条assistant消息的content追加)
const messages = ref([])  // 空数组开局, 历史由openSession重灌
// 输入框内容
const inputText = ref('')
// 当前会话id(侧边栏点击/新建时更新; 它一变, messages必须重灌)
const sessionId = ref(null)

// 六能力: 流式发送/停止/生成状态/工具实况/引用来源/改写后的问题(阶段08)
const {streaming, send, stop} = useChatStream(
    // onDelta: 增量先攒缓冲, 每帧最多渲染一次(rAF节流, 长回答不卡)
    (delta) => {
      pendingDelta += delta
      if (rafId === null) rafId = requestAnimationFrame(flushDelta)
    },
    // onDone: 一轮结束(账单先不展示, 第16课参数面板用)
    () => scrollToBottom(),
    // onError: 追加一条红色提示消息
    (msg) => {
      messages.value.push({id: Date.now(), role: 'error', content: msg})
      scrollToBottom()
    },
    // onTool: 工具调用实况——挂到正在生长的assistant消息上, 渲染工具卡片
    (tool) => {
      const last = messages.value[messages.value.length - 1]  // 最后一条(正在生长的气泡)
      if (last && last.role === 'assistant') {
        if (!last.tools) last.tools = []  // 该消息首次收到tool帧: 开个卡片数组
        last.tools.push(tool)             // 追加一张工具卡片
        scrollToBottom()
      }
    },
    // onReferences: 引用来源(阶段07第24课)——RAG开流第一帧到的知识块清单
    // 与onTool同款挂法: 挂到正在生长的assistant消息上, 气泡下方渲染引用卡片
    (references) => {
      const last = messages.value[messages.value.length - 1]  // 最后一条(正在生长的气泡)
      if (last && last.role === 'assistant') {
        last.references = references  // 整组一次性挂上(引用帧只来一次, 不像delta一条条挤)
        scrollToBottom()
      }
    },
    // onRewrite(阶段08进阶篇): 改写后的检索问题——RAG模式最先到的先导帧
    // 挂法与references同款: 挂到正在生长的assistant消息上, 气泡上方渲染改写标签
    (rewritten) => {
      const last = messages.value[messages.value.length - 1]  // 最后一条(正在生长的气泡)
      if (last && last.role === 'assistant') {
        last.rewritten = rewritten  // 改写帧只来一次, 直接覆盖挂上
        scrollToBottom()
      }
    },
    // onGraph(阶段09): 图谱线索三元组——开着图谱增强时, 排在references帧之前的先导帧
    // 挂法同款: 挂到正在生长的assistant消息上, 气泡下方渲染"关系骨架"卡片组
    (graphTriples) => {
      const last = messages.value[messages.value.length - 1]  // 最后一条(正在生长的气泡)
      if (last && last.role === 'assistant') {
        last.graphTriples = graphTriples  // 图谱帧只来一次, 整组一次性挂上
        scrollToBottom()
      }
    }
)

// ===== Markdown渲染管道 =====
// XSS策略: 转义优先——先把HTML标签全部转成实体, 任何标签都变纯文本, 再交给marked
const escapeHtml = (text) => {
  // 五个危险字符 -> 对应HTML实体; markdown语法字符(* # `等)不在表里, 功能无损
  const map = {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}
  return text.replace(/[&<>"']/g, (ch) => map[ch])  // 命中谁换谁
}

// 反转义: renderer拿到的code是escapeHtml转义过的, 喂给hljs前要还原成真实代码
const unescapeHtml = (text) => {
  const map = {'&amp;': '&', '&lt;': '<', '&gt;': '>', '&quot;': '"', '&#39;': "'"}
  return text.replace(/&(amp|lt|gt|quot|#39);/g, (m) => map[m])
}

// 接管marked的代码块渲染: 默认只吐<pre><code>纯文本, 换成hljs高亮后的HTML
marked.use({
  renderer: {
    code({text, lang}) {                       // marked v13+传token对象, 解构出正文与语言
      const raw = unescapeHtml(text)           // 还原成真实代码
      let html, langName
      if (lang && hljs.getLanguage(lang)) {    // 标了语言且认识: 精确按它高亮
        langName = lang
        // ignoreIllegals: 流式生成中途代码残缺时也不抛异常
        html = hljs.highlight(raw, {language: lang, ignoreIllegals: true}).value
      } else {                                 // 没标语言: 自动探测
        const r = hljs.highlightAuto(raw)
        langName = r.language || ''
        html = r.value
      }
      // hljs输出自带HTML转义且只有span标签, v-html安全
      return `<pre><code class="hljs language-${langName}">${html}</code></pre>`
    }
  }
})

// 只渲染assistant消息; user/error保持纯文本
const renderMarkdown = (text) => {
  if (!text) return ''  // 空字符串直接给空串(空气泡阶段不渲染)
  return marked.parse(escapeHtml(text))  // 先转义再解析, 两步走
}

// 滚动到底部(新内容出现时贴底)
const messageListRef = ref(null)  // 消息列表容器的"真身", 模板里靠ref绑定
const scrollToBottom = async () => {
  await nextTick()             // 等DOM更新完再滚, 不然滚的是旧高度
  const el = messageListRef.value
  if (el) el.scrollTop = el.scrollHeight  // 滚动条按到最底
}

// ===== rAF节流三件套 =====
let pendingDelta = ''       // 待渲染增量缓冲
let rafId = null            // 帧调度句柄(null=无排队)
const flushDelta = () => {
  rafId = null  // 句柄清空, 允许下一帧重新排队
  const last = messages.value[messages.value.length - 1]  // 最后一条(正在生长的气泡)
  if (last && pendingDelta) {
    last.content += pendingDelta  // 攒的增量一次性补进去
    pendingDelta = ''             // 缓冲清零
  }
  scrollToBottom()
}
// 停止生成: 断流 + 把攒着的尾巴立即上屏(一个字都不丢)
const handleStop = () => {
  stop()  // 先断流
  if (rafId !== null) {          // 还有排队的帧
    cancelAnimationFrame(rafId)  // 取消排队(它带的那次flush不会再跑)
    flushDelta()                 // 自己动手冲刷, 尾巴立刻上屏
  }
}

// ===== 会话管理 =====
// 会话列表(后端按updated_at倒序返回, 最近聊的在前)
const sessions = ref([])

// 拉会话列表
const loadSessions = async () => {
  const res = await listSessions()
  sessions.value = res.data  // 后端返回的数组直接入座
}

// 新建会话(唯一的建会话入口: 按钮/首问都走这)
const handleNewSession = async () => {
  const res = await createSession()
  sessions.value.unshift(res.data)     // 新会话插到列表最前(unshift=从头部插入)
  await openSession(res.data.id)       // 顺手把它打开
}

// 打开(切换)会话: 停旧流 -> 清屏 -> 拉历史
const openSession = async (id) => {
  // 切换即中断: 流还挂在旧会话上, 不停的话delta会写进新会话的消息!
  if (streaming.value) stop()
  sessionId.value = id        // 认领新会话
  messages.value = []         // 清屏(旧会话的消息退场)
  const res = await getMessages(id)
  messages.value = res.data            // 后端{role,content}与前端消息同构, 直接用
  await scrollToBottom()      // 历史可能很长, 拉到底看最新
}

const switchSession = (id) => {
  if (id === sessionId.value) return  // 点的就是当前会话, 不折腾
  openSession(id)
}

// 下拉菜单命令(目前只有删除)
const handleCommand = async (cmd, s) => {
  if (cmd !== 'delete') return
  // 确认框: 用户点取消会抛异常, 接住直接返回
  try {
    await ElMessageBox.confirm(`确定删除会话"${s.title}"吗? 全部消息将一并删除`, '提示', {type: 'warning'})
  } catch {
    return  // 点了取消, 什么都不做
  }
  await deleteSession(s.id)  // 后端级联删掉该会话的全部消息
  sessions.value = sessions.value.filter(x => x.id !== s.id)  // 列表里移掉它
  // 删的是当前会话: 聊天区一并清空
  if (s.id === sessionId.value) {
    sessionId.value = null
    messages.value = []
  }
  ElMessage.success('已删除')
}

// ===== 知识库选择(阶段07第24课) =====
// 全部知识库(下拉框选项)
const kbList = ref([])
// 当前选中的知识库id(null=不使用, 走普通聊天)
const selectedKbId = ref(null)
// 图谱增强开关(阶段09): 选了库才有意义; 后端开了会在向量检索外多走一路图检索
const useGraphEnhance = ref(false)

// 拉知识库列表(页面一进来就拉, 下拉框要有货可选)
const loadKbList = async () => {
  const res = await listKbs()
  kbList.value = res.data
}

// 选了知识库: 工具模式强制回"纯对话"(RAG与工具互斥, 后端也按kbId优先分发)
// 清空知识库: 图谱增强开关一并复位(开关离开了RAG模式就没有意义)
watch(selectedKbId, (val) => {
  if (val) toolMode.value = 'none'
  else useGraphEnhance.value = false
})

// 提示文案三态: 优先显示RAG提示, 其次工具模式提示
const modeTip = computed(() => {
  if (selectedKbId.value) {
    const kb = kbList.value.find(k => k.id === selectedKbId.value)
    return `RAG模式: 回答将引用"${kb?.name || ''}"中的知识`
  }
  return TOOL_TIPS[toolMode.value]
})

// 页面一进来就拉会话列表+知识库列表
onMounted(() => {
  loadSessions()
  loadKbList()  // 知识库下拉的选项
})

// 发送
const handleSend = async () => {
  const content = inputText.value.trim()
  if (!content || streaming.value) return  // 空内容或正在生成, 都不发
  // 没有会话先建(复用侧边栏的唯一入口)
  if (!sessionId.value) {
    await handleNewSession()
  }
  // 先画两条消息: 用户的问 + AI的空气泡(等delta来填)
  // 空气泡是打字机的关键: 先占位, delta来了往里填字
  messages.value.push({id: Date.now(), role: 'user', content: content})
  messages.value.push({id: Date.now() + 1, role: 'assistant', content: ''})  // +1避免和上一条id撞车
  inputText.value = ''       // 清空输入框
  await scrollToBottom()     // 先滚一把, 让空气泡进视野
  // 开流(不await: 边流边画, 打字机); 第四参toolMode随选择下发; 第五参kbId(阶段07: 选了知识库就带上)
  // 第六参useGraph(阶段09): 图谱增强开关随RAG模式一起下发(没选库时传undefined不带)
  send(sessionId.value, content, temperature.value, toolMode.value,
       selectedKbId.value || undefined, selectedKbId.value ? useGraphEnhance.value : undefined)
}

// ===== 参数面板 =====
const temperature = ref(0.7)    // 温度滑杆(随请求下发)
// 工具菜单来源三态
// 取代阶段05的useTools布尔开关——工具从哪来升级成三选一
const toolMode = ref('none')

// 三态各自的提示文案: 随选择切换, 让用户一眼知道当前模式的工具从哪来
const TOOL_TIPS = {
  none: '纯对话, 不调用任何工具',
  local: '工具写在后端本地, 可查时间/算数/天气',
  mcp: '工具由MCP服务器远程供给, 可查时间/算数/天气'
}

// ===== 工具卡片小函数(阶段05第15课) =====
// 工具参数对象转短文本: {city:"北京"} -> "city=北京", 多参数逗号隔开(卡片一行放得下)
const formatArgs = (args) => Object.entries(args || {}).map(([k, v]) => `${k}=${v}`).join(', ')

// 工具结果截断: 超过max字只留前max字+省略号(完整结果看后端trace证据链)
const cutText = (text, max) => {
  const s = String(text ?? '')
  return s.length > max ? s.slice(0, max) + '...' : s
}
</script>

<style scoped>
/* 整页: 左右分栏, 占满内容区(减去顶部导航与标签页高度) */
.chat-page {
  display: flex;
  height: calc(100vh - 132px);
}

/* 左侧会话栏: 固定宽 */
.chat-aside {
  width: 240px;
  border-right: 1px solid #e4e7ed;
  background: #fff;
  display: flex;
  flex-direction: column;
}

/* 侧边栏头部: 标题与新建按钮两端对齐 */
.aside-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 12px 14px;
  font-weight: bold;
  border-bottom: 1px solid #e4e7ed;
}

/* 会话列表: 弹性占满剩余高度, 可滚动 */
.aside-list {
  flex: 1;
  overflow-y: auto;
}

/* 单个会话行: 标题与⋯菜单两端对齐 */
.session-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 11px 14px;
  cursor: pointer;
  border-bottom: 1px solid #f2f3f5;
}

.session-item:hover {
  background: #f5f7fa;
}

/* 当前会话: 浅蓝底 + 右侧3px蓝边, 一眼锁定 */
.session-item.active {
  background: #ecf5ff;
  border-right: 3px solid #409eff;
}

.session-title {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap; /* 标题超长省略号 */
}

.session-more {
  padding: 0 4px;
  color: #909399;
  font-weight: bold;
}

.session-more:hover {
  color: #409eff;
}

.aside-empty {
  padding: 40px 16px;
  text-align: center;
  color: #909399;
  font-size: 13px;
  line-height: 1.8;
}

/* 右侧聊天区: 上下分栏 */
.chat-main {
  flex: 1;
  display: flex;
  flex-direction: column;
  background: #fafafa;
}

/* 消息列表: 弹性占据剩余空间, 超出滚动 */
.message-list {
  flex: 1;
  overflow-y: auto;
  padding: 20px;
}

/* 单条消息: 头像+气泡横排 */
.message-item {
  display: flex;
  gap: 10px;
  margin-bottom: 18px;
}

.message-item.user {
  flex-direction: row-reverse; /* 用户消息镜像到右侧 */
}

.avatar {
  width: 36px;
  height: 36px;
  border-radius: 50%;
  background: #409eff;
  color: #fff;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.message-item.user .avatar {
  background: #67c23a;
}

.bubble {
  max-width: 70%;
  padding: 10px 14px;
  border-radius: 8px;
  background: #fff;
  border: 1px solid #e4e7ed;
  line-height: 1.6;
  white-space: pre-wrap; /* 保留换行 */
}

/* 错误提示: 居中红字轻气泡 */
.message-item.error {
  justify-content: center;
}

.message-item.error .bubble {
  color: #f56c6c;
  background: #fef0f0;
  border-color: #fde2e2;
  max-width: 90%;
}

/* 输入区: 固定底栏 */
.input-area {
  display: flex;
  gap: 12px;
  padding: 14px 16px;
  border-top: 1px solid #e4e7ed;
  background: #fff;
}

.input-area .el-input {
  flex: 1;
}

/* markdown渲染样式: v-html内容不带scoped标记, 必须用:deep()穿透 */
.bubble.md :deep(pre) {
  background: #282c34;
  color: #abb2bf;
  padding: 12px;
  border-radius: 6px;
  overflow-x: auto;
}
.bubble.md :deep(code) {
  font-family: Consolas, 'Courier New', monospace;
  font-size: 13px;
}
.bubble.md :deep(p) { margin: 0 0 8px; }
.bubble.md :deep(p:last-child) { margin-bottom: 0; }
.bubble.md :deep(ul), .bubble.md :deep(ol) { padding-left: 20px; margin: 0 0 8px; }
.bubble.md :deep(h1), .bubble.md :deep(h2), .bubble.md :deep(h3) { margin: 10px 0 8px; }
.bubble.md :deep(blockquote) {
  margin: 0 0 8px;
  padding: 4px 12px;
  border-left: 3px solid #dcdfe6;
  color: #909399;
}
.bubble.md :deep(table) { border-collapse: collapse; }
.bubble.md :deep(th), .bubble.md :deep(td) { border: 1px solid #dcdfe6; padding: 4px 10px; }

/* 空态欢迎 */
.empty-welcome {
  height: 100%;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  color: #909399;
}
.welcome-icon {
  width: 64px;
  height: 64px;
  border-radius: 50%;
  background: #409eff;
  color: #fff;
  font-size: 24px;
  display: flex;
  align-items: center;
  justify-content: center;
  margin-bottom: 14px;
}
.welcome-tip { font-size: 13px; }
/* 参数条 */
.param-bar {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 6px 16px;
  border-top: 1px solid #e4e7ed;
  background: #fff;
}
.param-label { font-size: 13px; color: #606266; }
.param-slider { flex: 1; max-width: 220px; }
/* 模式提示语: 更小更灰, 不抢主参数的戏 */
.param-tip { font-size: 12px; color: #c0c4cc; }
/* 知识库下拉(阶段07): 固定宽度, 别把参数条挤爆 */
.kb-select { width: 150px; }
/* 参数标签禁用态(阶段09): 没选知识库时"图谱增强"变灰, 与开关disabled视觉同步 */
.label-disabled { color: #c0c4cc; }

/* ===== 图谱线索卡片(阶段09) ===== */
/* 卡片组: 蓝色浅底一族(蓝=翻了书/摸了图), 与引用卡片同族不同款 */
.graph-clue {
  background: #ecf5ff;
  border: 1px solid #d9ecff;
  border-radius: 6px;
  padding: 6px 10px;
  font-size: 12px;
  line-height: 1.8;
}

/* 标题行: 蓝色小标, 后跟条数(和引用来源折叠面板同一视觉语言) */
.graph-clue-title {
  color: #409eff;
  font-weight: bold;
  margin-bottom: 2px;
}

/* 单条三元组: 等宽字体的数据管道风, 一行一条关系 */
.graph-clue-item {
  font-family: Consolas, 'Courier New', monospace;
  color: #606266;
  word-break: break-all;   /* 实体名再长也换行, 不撑破卡片 */
}

/* 关系名: 蓝色高亮, "谁--关系-->谁"里的中段一眼可辨 */
.clue-rel {
  color: #409eff;
}

/* MCP来源徽标: 蓝底白字小标签, 嵌在工具卡片首行 */
.mcp-badge {
  display: inline-block;
  padding: 0 5px;
  margin-right: 4px;
  border-radius: 3px;
  background: #409eff;
  color: #fff;
  font-size: 10px;
  line-height: 16px;
  vertical-align: 1px; /* 轻微上抬, 和文字基线对齐 */
}

/* ===== 工具卡片(阶段05第15课) ===== */
/* assistant消息容器: 改写标签+工具卡片组+气泡+引用卡片竖向堆叠, 一起跟在头像右边 */
.bubble-wrap {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-width: 70%;
}

/* wrap已限宽70%, 里面的气泡不必再限(否则越套越窄) */
.bubble-wrap .bubble {
  max-width: 100%;
}

/* 工具卡片组: 一次回答可能连点几道菜, 每道菜一张卡片竖着摞 */
.tool-steps {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

/* 单张工具卡片: 绿色浅底小圆角——绿色=AI查到了真实数据 */
.tool-card {
  background: #f0f9eb;
  border: 1px solid #e1f3d8;
  border-radius: 6px;
  padding: 6px 10px;
  font-size: 12px;
  line-height: 1.6;
}

/* 卡片首行: 工具名(参数), 等宽字体像控制台输出 */
.tool-title {
  font-family: Consolas, 'Courier New', monospace;
  color: #67c23a;
  font-weight: bold;
}

/* 卡片次行: 结果摘要, 灰字(80字截断, 完整结果看后端trace) */
.tool-result {
  color: #909399;
}

/* ===== 改写标签(阶段08进阶篇) ===== */
/* 橙色浅底小条: 区别于工具卡片(绿=查数据)和引用卡片(蓝=翻了书), 橙=改了问题 */
.rewrite-tag {
  display: flex;
  align-items: baseline;
  gap: 8px;
  background: #fdf6ec;
  border: 1px solid #faecd8;
  border-radius: 6px;
  padding: 6px 10px;
  font-size: 12px;
  line-height: 1.6;
}

/* 标签头: 橙色小标, 一眼知道这一条是"改写情报" */
.rewrite-label {
  color: #e6a23c;
  font-weight: bold;
  flex-shrink: 0;
}

/* 改写后的问题正文: 深灰, 超长换行(改写后的问题可能比原话长不少) */
.rewrite-text {
  color: #606266;
  word-break: break-all;
}

/* ===== 引用来源卡片(阶段07第24课) ===== */
/* 折叠面板收进一张轻卡片里: 默认只占一行, 点开看全部来源 */
.ref-steps :deep(.el-collapse) {
  border-top: none;
  border-bottom: none;
}

/* 面板标题行: 蓝色小字, 像论文的参考文献入口 */
.ref-title {
  font-size: 12px;
  color: #409eff;
}

/* 单条引用卡片: 蓝色浅底(区别于工具卡片的绿色: 蓝=翻了书, 绿=查了数据) */
.ref-card {
  background: #ecf5ff;
  border: 1px solid #d9ecff;
  border-radius: 6px;
  padding: 6px 10px;
  margin-bottom: 6px;
  font-size: 12px;
  line-height: 1.6;
}

.ref-head {
  display: flex;
  justify-content: space-between;
}

.ref-src {
  font-weight: bold;
  color: #409eff;
}

.ref-score {
  color: #67c23a;
  font-weight: bold;
}

/* 引用预览: 灰字, 后端已截断到120字 */
.ref-preview {
  color: #909399;
  margin-top: 2px;
}

/* 代码块: 深色底 + 横向滚动 */
.bubble.md :deep(pre) {
  background: #282c34;
  color: #abb2bf;
  padding: 12px;
  border-radius: 6px;
  overflow-x: auto;
  margin: 0 0 8px;
}
/* hljs主题自带padding和背景, 叠在pre里会双重内边距: 归零, 交给pre统一控制 */
.bubble.md :deep(pre code.hljs) {
  padding: 0;
  background: transparent;
}
.bubble.md :deep(code) {
  font-family: Consolas, 'Courier New', monospace;
  font-size: 13px;
}
/* 行内`代码`: 浅灰底小圆角(代码块有.hljs类, 行内没有, 用:not隔开) */
.bubble.md :deep(code:not(.hljs)) {
  background: #f0f2f5;
  padding: 2px 5px;
  border-radius: 4px;
  font-size: 90%;
}
</style>