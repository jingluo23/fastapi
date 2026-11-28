<template>
  <div class="tts-page">
    <!-- 左侧: 合成表单 -->
    <section class="tts-form">
      <div class="form-card">
        <div class="form-head">
          <span>语音合成</span>
          <span class="form-tip">stella / tide · 不支持语速</span>
        </div>
        <el-input
            v-model="text"
            type="textarea"
            :rows="9"
            resize="none"
            placeholder="输入要朗读的文本, 长文会自动分段合成"
        />
        <div class="form-row">
          <el-radio-group v-model="voiceId" size="small">
            <el-radio-button value="stella">stella 女声</el-radio-button>
            <el-radio-button value="tide">tide 男声</el-radio-button>
          </el-radio-group>
          <span :class="['billing', {over: billing > 10000}]">
            {{ billing }} / 10000 计费字符
          </span>
        </div>
        <div class="form-actions">
          <el-button
              type="primary"
              :loading="synthesizing"
              :disabled="!canSubmit"
              @click="handleSynthesize"
          >
            合成
          </el-button>
        </div>
        <div v-if="task" class="task-line">
          <el-tag size="small" :type="statusType(task.status)">{{ statusText(task.status) }}</el-tag>
          <el-progress
              v-if="task.status === 'pending' || task.status === 'running'"
              :percentage="task.progress || 0"
              :stroke-width="6"
              class="progress"
          />
          <span v-if="task.errorMsg" class="error">{{ task.errorMsg }}</span>
        </div>
        <div class="form-hint">
          两个音色; 单次最多 10,000 计费字符(汉字算2); 超过 4,500 汉字自动分段
        </div>
      </div>
    </section>

    <!-- 右侧: 合成结果 -->
    <section class="tts-result">
      <div class="player-card">
        <div v-if="current" class="player-body">
          <audio :src="mediaUrl(current.originalPath)" controls class="player"></audio>
          <div class="player-meta">
            <span>#{{ current.id }}</span>
            <span>{{ (current.format || '').toUpperCase() }}</span>
            <span>{{ formatMs(current.durationMs) }}</span>
            <span>{{ formatSize(current.fileSize) }}</span>
            <span>{{ formatTime(current.createdAt) }}</span>
          </div>
        </div>
        <div v-else class="player-empty">合成结果会出现在这里</div>
      </div>

      <div class="asset-card">
        <div class="asset-head">
          <span>合成音频</span>
          <span class="asset-count">{{ assets.length }}</span>
        </div>
        <div class="asset-list">
          <div
              v-for="a in assets"
              :key="a.id"
              :class="['asset-item', {active: current && a.id === current.id}]"
              @click="current = a"
          >
            <div class="asset-main">
              <span>#{{ a.id }} · {{ formatMs(a.durationMs) }}</span>
              <span class="asset-size">{{ formatSize(a.fileSize) }}</span>
            </div>
            <div class="asset-sub">{{ formatTime(a.createdAt) }}</div>
          </div>
          <div v-if="!assets.length" class="empty-small">还没有合成音频</div>
        </div>
      </div>
    </section>
  </div>
</template>

<script setup>
import {computed, onMounted, onUnmounted, ref} from 'vue'
import {getTask, listAssets, mediaUrl, synthesize} from '@/api/audio'
import {useAudioStream} from '@/composables/useAudioStream'

// 合成表单
const text = ref('你好，我是海星音色。今天我们来测试语音合成。')
const voiceId = ref('stella')
const synthesizing = ref(false)
// 当前任务与合成结果
const task = ref(null)
const assets = ref([])
const current = ref(null)
// 流式朗读
const {speaking, start, stop} = useAudioStream()
// 轮询定时器
let timer = null

// 计费字符: 汉字 2, 其他 1
const billing = computed(() => {
  let total = 0
  for (const ch of text.value) {
    total += ch.charCodeAt(0) > 127 ? 2 : 1
  }
  return total
})

const canSubmit = computed(() =>
    !!text.value.trim() && billing.value <= 10000 && !synthesizing.value && !speaking.value
)

const statusText = (status) => ({
  pending: '排队',
  running: '合成中',
  done: '完成',
  failed: '失败'
}[status] || status)

const statusType = (status) => ({
  pending: 'info',
  running: 'warning',
  done: 'success',
  failed: 'danger'
}[status] || 'info')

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

// 加载合成出来的音频
const loadAssets = async () => {
  const res = await listAssets({pageNum: 1, pageSize: 30, assetType: 'generated'})
  assets.value = res.data?.rows || []
}

// 发起合成
const handleSynthesize = async () => {
  if (!canSubmit.value) return
  synthesizing.value = true
  try {
    const res = await synthesize({text: text.value.trim(), voiceId: voiceId.value})
    task.value = res.data
    startPolling(task.value.id)
  } finally {
    synthesizing.value = false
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
      stopPolling()
      await loadAssets()
      current.value = assets.value.find(a => a.id === data.audioOutId) || assets.value[0] || null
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

// 流式朗读
const handleStream = async () => {
  if (!canSubmit.value) return
  await start(text.value.trim(), voiceId.value)
}

onMounted(loadAssets)
onUnmounted(() => {
  stopPolling()
  stop()
})
</script>

<style scoped>
.tts-page {
  display: flex;
  gap: 16px;
  min-height: calc(100vh - 110px);
}

/* 左侧表单 */
.tts-form {
  flex: 1;
  min-width: 0;
}

.form-card {
  background: #fff;
  border: 1px solid #ebeef5;
  border-radius: 8px;
  padding: 16px;
}

.form-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  margin-bottom: 12px;
  font-size: 15px;
  color: #303133;
}

.form-tip {
  font-size: 12px;
  color: #909399;
}

.form-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 12px;
}

.billing {
  font-size: 12px;
  color: #909399;
}

.billing.over {
  color: #e8746b;
}

.form-actions {
  display: flex;
  gap: 10px;
  margin-top: 14px;
}

.task-line {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 12px;
}

.progress {
  flex: 1;
  min-width: 120px;
}

.error {
  font-size: 12px;
  color: #e8746b;
}

.form-hint {
  margin-top: 12px;
  font-size: 12px;
  color: #c0c4cc;
  line-height: 1.6;
}

/* 右侧结果 */
.tts-result {
  width: 420px;
  flex: none;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.player-card,
.asset-card {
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

.asset-head {
  display: flex;
  justify-content: space-between;
  margin-bottom: 10px;
  font-size: 14px;
  color: #303133;
}

.asset-count {
  font-size: 12px;
  color: #909399;
}

.asset-list {
  max-height: 360px;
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
  justify-content: space-between;
  font-size: 13px;
  color: #303133;
}

.asset-size {
  font-size: 12px;
  color: #909399;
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
</style>