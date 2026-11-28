<template>
  <div class="asr-page">
    <!-- 左侧: 上传与音频资产 -->
    <aside class="asr-aside">
      <el-upload
          class="asr-upload"
          drag
          action="#"
          accept=".mp3,.m4a,.wav,.ogg,.flac,.aac"
          :show-file-list="false"
          :http-request="handleUpload"
          :disabled="uploading"
      >
        <div class="upload-inner">
          <div class="upload-title">{{ uploading ? '上传并转码中...' : '点击或拖拽上传音频' }}</div>
          <div class="upload-tip">mp3 / m4a / wav / ogg / flac / aac</div>
        </div>
      </el-upload>

      <div class="aside-head">
        <span>音频资产</span>
        <span class="aside-count">{{ assets.length }}</span>
      </div>
      <div class="asset-list">
        <div
            v-for="a in assets"
            :key="a.id"
            :class="['asset-item', {active: current && a.id === current.id}]"
            @click="selectAsset(a)"
        >
          <div class="asset-main">
            <span class="asset-format">{{ (a.format || '').toUpperCase() }}</span>
            <span class="asset-name">#{{ a.id }} · {{ formatMs(a.durationMs) }}</span>
          </div>
          <div class="asset-sub">{{ formatSize(a.fileSize) }} · {{ formatTime(a.createdAt) }}</div>
        </div>
        <div v-if="!assets.length" class="empty-small">还没有音频</div>
      </div>
    </aside>

    <!-- 右侧: 播放 + 转写 + 文稿 -->
    <section class="asr-main">
      <div class="player-card">
        <div v-if="current" class="player-body">
          <audio :src="mediaUrl(current.originalPath)" controls class="player"></audio>
          <div class="player-meta">
            <span>#{{ current.id }}</span>
            <span>{{ (current.format || '').toUpperCase() }}</span>
            <span>{{ formatMs(current.durationMs) }}</span>
            <span>{{ formatSize(current.fileSize) }}</span>
          </div>
        </div>
        <div v-else class="player-empty">先在左侧上传一段音频</div>
      </div>

      <div class="action-card">
        <div class="action-left">
          <el-button
              type="primary"
              :loading="transcribing"
              :disabled="!current"
              @click="handleTranscribe"
          >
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
        <div v-if="task && task.errorMsg" class="action-error">{{ task.errorMsg }}</div>
      </div>

      <div class="text-card">
        <div class="text-head">
          <span>转写文稿</span>
          <el-button v-if="transcript" link type="primary" size="small" @click="copyTranscript">
            复制全文
          </el-button>
        </div>
        <div v-if="transcript" class="transcript">{{ transcript }}</div>
        <div v-else class="text-empty">
          选一段音频点「开始转写」; 长音频会切片后并发转写
        </div>
      </div>

      <div v-if="segments.length" class="segments-card">
        <div class="segments-head">分段文稿 · {{ segments.length }} 段</div>
        <div v-for="seg in segments" :key="seg.index" class="segment">
          <div class="segment-time">{{ formatMs(seg.startMs) }} - {{ formatMs(seg.endMs) }}</div>
          <div class="segment-text">{{ seg.text || '（这一片没有识别到内容）' }}</div>
        </div>
      </div>
    </section>
  </div>
</template>

<script setup>
import {onMounted, onUnmounted, ref} from 'vue'
import {ElMessage} from 'element-plus'
import {getTask, listAssets, mediaUrl, transcribe, uploadAudio} from '@/api/audio'

// 音频资产
const assets = ref([])
const current = ref(null)
// 上传与转写状态
const uploading = ref(false)
const transcribing = ref(false)
// 当前任务与文稿
const task = ref(null)
const transcript = ref('')
const segments = ref([])
// 轮询定时器
let timer = null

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

const formatTime = (v) => {
  if (!v) return ''
  return new Date(v).toLocaleString()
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

// 加载音频资产
const loadAssets = async () => {
  const res = await listAssets({pageNum: 1, pageSize: 50})
  assets.value = res.data?.rows || []
  if (!current.value && assets.value.length) {
    current.value = assets.value[0]
  }
}

// 选中资产: 清空上一次文稿
const selectAsset = (asset) => {
  current.value = asset
  task.value = null
  transcript.value = ''
  segments.value = []
  stopPolling()
}

// 上传音频
const handleUpload = async (options) => {
  uploading.value = true
  try {
    const res = await uploadAudio(options.file)
    current.value = res.data
    await loadAssets()
    ElMessage.success('上传并归一化成功')
    options.onSuccess?.(res)
  } finally {
    uploading.value = false
  }
}

// 发起转写
const handleTranscribe = async () => {
  const asset = current.value
  if (!asset || transcribing.value) return
  transcribing.value = true
  transcript.value = ''
  segments.value = []
  try {
    const res = await transcribe({assetId: asset.id})
    task.value = res.data
    startPolling(task.value.id)
  } finally {
    transcribing.value = false
  }
}

// 轮询任务
const startPolling = (taskId) => {
  stopPolling()
  timer = setInterval(async () => {
    const res = await getTask(taskId)
    const data = res.data
    task.value = data
    if (data.status === 'done') {
      transcript.value = data.result?.text || ''
      segments.value = data.result?.segments || []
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

// 复制全文
const copyTranscript = async () => {
  try {
    await navigator.clipboard.writeText(transcript.value)
    ElMessage.success('已复制')
  } catch (e) {
    ElMessage.error('复制失败, 请手动选择文本')
  }
}

onMounted(loadAssets)
onUnmounted(stopPolling)
</script>

<style scoped>
.asr-page {
  display: flex;
  gap: 16px;
  height: calc(100vh - 110px);
  min-height: 560px;
}

/* 左侧 */
.asr-aside {
  width: 300px;
  flex: none;
  display: flex;
  flex-direction: column;
  background: #fff;
  border: 1px solid #ebeef5;
  border-radius: 8px;
  padding: 12px;
  overflow: hidden;
}

.asr-upload :deep(.el-upload-dragger) {
  padding: 18px 10px;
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

.aside-head {
  display: flex;
  justify-content: space-between;
  margin: 14px 2px 8px;
  font-size: 13px;
  color: #606266;
}

.aside-count {
  font-size: 12px;
  color: #909399;
}

.asset-list {
  flex: 1;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.asset-item {
  border: 1px solid #ebeef5;
  border-radius: 6px;
  padding: 8px 10px;
  cursor: pointer;
  background: #fafafa;
}

.asset-item.active {
  border-color: #409eff;
  background: #ecf5ff;
}

.asset-main {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 13px;
  color: #303133;
}

.asset-format {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 3px;
  background: #f0f2f5;
  color: #606266;
}

.asset-sub {
  margin-top: 4px;
  font-size: 11px;
  color: #909399;
}

.empty-small {
  padding: 20px 0;
  text-align: center;
  font-size: 12px;
  color: #c0c4cc;
}

/* 右侧 */
.asr-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
  overflow-y: auto;
}

.player-card,
.action-card,
.text-card,
.segments-card {
  background: #fff;
  border: 1px solid #ebeef5;
  border-radius: 8px;
  padding: 14px;
}

.player-body {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.player {
  width: 100%;
}

.player-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 14px;
  font-size: 12px;
  color: #909399;
}

.player-empty {
  height: 80px;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #c0c4cc;
  font-size: 13px;
}

.action-left {
  display: flex;
  align-items: center;
  gap: 12px;
}

.progress {
  flex: 1;
  min-width: 160px;
}

.action-error {
  margin-top: 8px;
  font-size: 12px;
  color: #e8746b;
}

.text-head,
.segments-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
  font-size: 14px;
  color: #303133;
}

.transcript {
  white-space: pre-wrap;
  word-break: break-word;
  line-height: 1.8;
  font-size: 14px;
  color: #303133;
}

.text-empty {
  padding: 24px 0;
  text-align: center;
  font-size: 13px;
  color: #c0c4cc;
}

.segment {
  border-top: 1px dashed #ebeef5;
  padding: 8px 0;
}

.segment-time {
  font-size: 11px;
  color: #909399;
}

.segment-text {
  margin-top: 4px;
  font-size: 13px;
  line-height: 1.7;
  color: #303133;
  white-space: pre-wrap;
  word-break: break-word;
}
</style>