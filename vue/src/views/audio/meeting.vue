<template>
  <div class="meeting-page">
    <!-- 步骤条 -->
    <div class="steps-card">
      <el-steps :active="active" finish-status="success" align-center>
        <el-step title="上传音频"/>
        <el-step title="转写文稿"/>
        <el-step title="生成纪要"/>
      </el-steps>
    </div>

    <!-- 第一步: 上传 -->
    <div class="step-card">
      <div class="step-head">
        <span class="step-no">1</span>
        <span>上传会议音频</span>
      </div>
      <el-upload
          class="meeting-upload"
          drag
          action="#"
          accept=".mp3,.m4a,.wav,.ogg,.flac,.aac"
          :show-file-list="false"
          :http-request="handleUpload"
          :disabled="uploading"
      >
        <div class="upload-inner">
          <div class="upload-title">{{ uploading ? '上传并转码中...' : '点击或拖拽上传会议音频' }}</div>
          <div class="upload-tip">mp3 / m4a / wav / ogg / flac / aac</div>
        </div>
      </el-upload>
      <div v-if="asset" class="audio-block">
        <audio :src="mediaUrl(asset.originalPath)" controls class="audio"></audio>
        <div class="audio-meta">
          <span>#{{ asset.id }}</span>
          <span>{{ (asset.format || '').toUpperCase() }}</span>
          <span>{{ formatMs(asset.durationMs) }}</span>
          <span>{{ formatSize(asset.fileSize) }}</span>
        </div>
      </div>
    </div>

    <!-- 第二步: 转写 -->
    <div v-if="asset" class="step-card">
      <div class="step-head">
        <span class="step-no">2</span>
        <span>转写会议文稿</span>
      </div>
      <div class="action-row">
        <el-button type="primary" :loading="transcribing" @click="handleTranscribe">
          开始转写
        </el-button>
        <el-tag v-if="task" size="small" :type="statusType(task.status)">
          {{ statusText(task.status) }}
        </el-tag>
        <el-progress
            v-if="task && (task.status === 'pending' || task.status === 'running')"
            :percentage="task.progress || 0"
            :stroke-width="6"
            class="progress"
        />
      </div>
      <div v-if="task && task.errorMsg" class="error">{{ task.errorMsg }}</div>
      <el-collapse v-if="transcript" class="transcript-collapse">
        <el-collapse-item :title="`查看文稿 (${transcript.length} 字)`">
          <div class="transcript">{{ transcript }}</div>
        </el-collapse-item>
      </el-collapse>
    </div>

    <!-- 第三步: 纪要 -->
    <div v-if="transcript" class="step-card">
      <div class="step-head">
        <span class="step-no">3</span>
        <span>生成会议纪要</span>
      </div>
      <div class="action-row">
        <el-button type="primary" :loading="generating" @click="handleMinutes">
          生成纪要
        </el-button>
        <span class="hint">只依据转写文稿; 固定五节: 主题 / 结论 / 讨论 / 待办 / 风险</span>
      </div>
      <div v-if="minutes" class="minutes-wrap">
        <div class="minutes" v-html="renderMarkdown(minutes)"></div>
        <div class="minutes-actions">
          <el-button size="small" @click="copyMinutes">复制 Markdown</el-button>
          <el-button size="small" @click="downloadMinutes">下载 .md</el-button>
        </div>
      </div>
    </div>

    <div class="reset-row">
      <el-button link @click="reset">重新开始</el-button>
    </div>
  </div>
</template>

<script setup>
import {onUnmounted, ref} from 'vue'
import {ElMessage} from 'element-plus'
import {marked} from 'marked'
import {generateMinutes, getTask, mediaUrl, transcribe, uploadAudio} from '@/api/audio'

// 步骤: 0未开始 / 1已上传 / 2已转写 / 3已出纪要
const active = ref(0)
// 资产与任务
const asset = ref(null)
const task = ref(null)
const transcript = ref('')
const minutes = ref('')
// 加载状态
const uploading = ref(false)
const transcribing = ref(false)
const generating = ref(false)
// 轮询定时器
let timer = null

const renderMarkdown = (text) => marked.parse(text || '')

const formatSize = (n) => {
  if (!n && n !== 0) return ''
  if (n >= 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + ' MB'
  return Math.round(n / 1024) + ' KB'
}

const formatMs = (ms) => {
  if (!ms && ms !== 0) return ''
  const total = Math.round(ms / 1000)
  const m = Math.floor(total / 60)
  const s = total % 60
  return `${m}:${String(s).padStart(2, '0')}`
}

const statusText = (status) => ({
  pending: '排队',
  running: '转写中',
  done: '完成',
  failed: '失败'
}[status] || status)

const statusType = (status) => ({
  pending: 'info',
  running: 'warning',
  done: 'success',
  failed: 'danger'
}[status] || 'info')

// 上传: 成功后进入第二步
const handleUpload = async (options) => {
  uploading.value = true
  try {
    const res = await uploadAudio(options.file)
    asset.value = res.data
    task.value = null
    transcript.value = ''
    minutes.value = ''
    active.value = 1
    ElMessage.success('上传并归一化成功')
    options.onSuccess?.(res)
  } finally {
    uploading.value = false
  }
}

// 发起转写
const handleTranscribe = async () => {
  if (!asset.value || transcribing.value) return
  transcribing.value = true
  transcript.value = ''
  minutes.value = ''
  try {
    const res = await transcribe({assetId: asset.value.id})
    task.value = res.data
    startPolling(task.value.id)
  } finally {
    transcribing.value = false
  }
}

// 轮询转写任务
const startPolling = (taskId) => {
  stopPolling()
  timer = setInterval(async () => {
    const res = await getTask(taskId)
    const data = res.data
    task.value = data
    if (data.status === 'done') {
      transcript.value = data.result?.text || ''
      active.value = 2
      stopPolling()
    } else if (data.status === 'failed') {
      stopPolling()
    }
  }, 1500)
}

const stopPolling = () => {
  if (timer) {
    clearInterval(timer)
    timer = null
  }
}

// 生成纪要
const handleMinutes = async () => {
  if (!task.value || generating.value) return
  generating.value = true
  try {
    const res = await generateMinutes({taskId: task.value.id})
    minutes.value = res.data?.minutes || ''
    active.value = 3
    ElMessage.success('纪要已生成')
  } finally {
    generating.value = false
  }
}

// 复制 Markdown
const copyMinutes = async () => {
  try {
    await navigator.clipboard.writeText(minutes.value)
    ElMessage.success('已复制')
  } catch (e) {
    ElMessage.error('复制失败, 请手动选择文本')
  }
}

// 下载 .md
const downloadMinutes = () => {
  const blob = new Blob([minutes.value], {type: 'text/markdown;charset=utf-8'})
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = '会议纪要.md'
  a.click()
  URL.revokeObjectURL(url)
}

// 重新开始
const reset = () => {
  stopPolling()
  asset.value = null
  task.value = null
  transcript.value = ''
  minutes.value = ''
  active.value = 0
}

onUnmounted(stopPolling)
</script>

<style scoped>
.meeting-page {
  max-width: 1000px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.steps-card,
.step-card {
  background: #fff;
  border: 1px solid #ebeef5;
  border-radius: 8px;
  padding: 16px;
}

.steps-card {
  padding: 18px 40px;
}

.step-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 14px;
  font-size: 15px;
  color: #303133;
}

.step-no {
  width: 22px;
  height: 22px;
  border-radius: 50%;
  background: #409eff;
  color: #fff;
  font-size: 12px;
  display: flex;
  align-items: center;
  justify-content: center;
}

.meeting-upload :deep(.el-upload-dragger) {
  padding: 22px 10px;
  border-radius: 8px;
}

.upload-title {
  font-size: 14px;
  color: #303133;
}

.upload-tip {
  margin-top: 6px;
  font-size: 12px;
  color: #909399;
}

.audio-block {
  margin-top: 14px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.audio {
  width: 100%;
}

.audio-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 14px;
  font-size: 12px;
  color: #909399;
}

.action-row {
  display: flex;
  align-items: center;
  gap: 12px;
}

.progress {
  flex: 1;
  min-width: 160px;
}

.error {
  margin-top: 8px;
  font-size: 12px;
  color: #e8746b;
}

.hint {
  font-size: 12px;
  color: #909399;
}

.transcript-collapse {
  margin-top: 12px;
}

.transcript {
  max-height: 320px;
  overflow-y: auto;
  white-space: pre-wrap;
  word-break: break-word;
  line-height: 1.8;
  font-size: 13px;
  color: #303133;
}

.minutes-wrap {
  margin-top: 14px;
}

.minutes {
  border: 1px solid #ebeef5;
  border-radius: 8px;
  padding: 16px 20px;
  line-height: 1.8;
  font-size: 14px;
  color: #303133;
  background: #fcfcfd;
}

.minutes :deep(h1) {
  font-size: 20px;
  margin: 0 0 12px;
}

.minutes :deep(h2) {
  font-size: 16px;
  margin: 16px 0 8px;
  padding-bottom: 4px;
  border-bottom: 1px solid #f0f2f5;
}

.minutes :deep(p) {
  margin: 6px 0;
}

.minutes :deep(ul),
.minutes :deep(ol) {
  padding-left: 22px;
  margin: 6px 0;
}

.minutes :deep(li) {
  margin: 4px 0;
}

.minutes-actions {
  display: flex;
  gap: 10px;
  margin-top: 12px;
}

.reset-row {
  text-align: center;
  padding-bottom: 10px;
}
</style>