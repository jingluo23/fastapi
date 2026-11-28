<template>
  <div class="iu-page">
    <!-- 左侧: 上传与历史图片 -->
    <aside class="iu-aside">
      <el-upload
          class="iu-upload"
          drag
          action="#"
          accept=".jpg,.jpeg,.png,.webp"
          :show-file-list="false"
          :http-request="handleUpload"
          :disabled="uploading"
      >
        <div class="iu-upload-inner">
          <div class="iu-upload-title">{{ uploading ? '上传中...' : '点击或拖拽上传图片' }}</div>
          <div class="iu-upload-tip">支持 JPG / PNG / WEBP, 最大 10MB</div>
        </div>
      </el-upload>

      <div class="iu-aside-head">
        <span>最近图片</span>
        <span class="iu-count">{{ assets.length }}</span>
      </div>
      <div class="iu-asset-list">
        <div
            v-for="a in assets"
            :key="a.id"
            :class="['iu-asset', {active: current && a.id === current.id}]"
            @click="selectAsset(a)"
        >
          <img :src="mediaUrl(a.thumbPath || a.filePath)" :alt="a.filePath">
          <div class="iu-asset-meta">
            <span>{{ (a.format || '').toUpperCase() }}</span>
            <span>{{ a.width }}×{{ a.height }}</span>
          </div>
        </div>
        <div v-if="!assets.length" class="iu-empty-small">还没有上传图片</div>
      </div>
    </aside>

    <!-- 右侧: 大图 + 提问 + 对话 -->
    <section class="iu-main">
      <div class="iu-viewer-card">
        <div v-if="current" class="iu-viewer">
          <img :src="mediaUrl(current.filePath)" :alt="current.filePath">
          <div class="iu-viewer-meta">
            <span>#{{ current.id }}</span>
            <span>{{ (current.format || '').toUpperCase() }}</span>
            <span>{{ current.width }}×{{ current.height }}</span>
            <span>{{ formatSize(current.fileSize) }}</span>
            <span>{{ formatTime(current.createdAt) }}</span>
          </div>
        </div>
        <div v-else class="iu-viewer-empty">先在左侧上传一张图片</div>
      </div>

      <div class="iu-ask-card">
        <el-input
            v-model="question"
            type="textarea"
            :rows="2"
            resize="none"
            placeholder="针对这张图提问, 比如: 图里有什么? 这张图是什么颜色? Ctrl+Enter 发送"
            @keydown.ctrl.enter="handleAsk"
        />
        <div class="iu-ask-row">
          <el-radio-group v-model="detail" size="small">
            <el-radio-button value="low">低细节(省 token)</el-radio-button>
            <el-radio-button value="original">原图</el-radio-button>
          </el-radio-group>
          <el-button
              type="primary"
              :loading="asking"
              :disabled="!current || !question.trim()"
              @click="handleAsk"
          >
            提问
          </el-button>
        </div>
      </div>

      <div class="iu-chat-card">
        <div v-for="(m, i) in messages" :key="i" :class="['iu-msg', m.role]">
          <div class="iu-msg-role">{{ m.role === 'user' ? '我' : 'AI' }}</div>
          <div class="iu-msg-body">{{ m.content }}</div>
          <div v-if="m.meta" class="iu-msg-meta">{{ m.meta }}</div>
        </div>
        <div v-if="!messages.length" class="iu-chat-empty">
          提问后这里显示回答; 换图会清空当前对话
        </div>
      </div>
    </section>
  </div>
</template>

<script setup>
import {onMounted, ref} from 'vue'
import {ElMessage} from 'element-plus'
import {listAssets, mediaUrl, understandImage, uploadImage} from '@/api/image'

// 上传过的图片资产
const assets = ref([])
// 当前选中的图片
const current = ref(null)
// 问题与细节级别
const question = ref('')
const detail = ref('low')
// 上传与提问的加载状态
const uploading = ref(false)
const asking = ref(false)
// 对话消息: user 提问, assistant 回答
const messages = ref([])

// 格式化文件大小
const formatSize = (n) => {
  if (!n && n !== 0) return ''
  if (n >= 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + ' MB'
  return Math.round(n / 1024) + ' KB'
}

// 格式化时间
const formatTime = (v) => {
  if (!v) return ''
  return new Date(v).toLocaleString()
}

// 加载上传过的图片, 最多 50 条
const loadAssets = async () => {
  const res = await listAssets({pageNum: 1, pageSize: 50, assetType: 'upload'})
  assets.value = res.data?.rows || []
  if (!current.value && assets.value.length) {
    current.value = assets.value[0]
  }
}

// 选中一张图: 清空上一张图的对话
const selectAsset = (asset) => {
  current.value = asset
  messages.value = []
}

// 自定义上传: 走 axios, 后端返回资产信息
const handleUpload = async (options) => {
  uploading.value = true
  try {
    const res = await uploadImage(options.file)
    current.value = res.data
    messages.value = []
    await loadAssets()
    ElMessage.success('上传成功')
    options.onSuccess?.(res)
  } finally {
    uploading.value = false
  }
}

// 提问: 把问题与回答追加到对话
const handleAsk = async () => {
  const q = question.value.trim()
  if (!current.value || !q || asking.value) return
  messages.value.push({role: 'user', content: q})
  question.value = ''
  asking.value = true
  try {
    const res = await understandImage({
      assetId: current.value.id,
      question: q,
      detail: detail.value
    })
    const data = res.data || {}
    const usage = data.usage || {}
    const meta = `tokens ${usage.total_tokens ?? 0} · ${data.elapsedMs ?? 0}ms · ` +
        `${data.image?.compressed ? '已压缩' : '未压缩'} · ${data.image?.detail || detail.value}`
    messages.value.push({role: 'assistant', content: data.content || '', meta})
  } catch (e) {
    messages.value.push({role: 'assistant', content: '这次请求失败了, 换个问题或重试。'})
  } finally {
    asking.value = false
  }
}

onMounted(loadAssets)
</script>

<style scoped>
.iu-page {
  display: flex;
  gap: 16px;
  height: calc(100vh - 110px);
  min-height: 560px;
}

/* 左侧栏 */
.iu-aside {
  width: 260px;
  flex: none;
  display: flex;
  flex-direction: column;
  background: #fff;
  border: 1px solid #ebeef5;
  border-radius: 8px;
  padding: 12px;
  overflow: hidden;
}

.iu-upload {
  flex: none;
}

.iu-upload :deep(.el-upload-dragger) {
  padding: 18px 10px;
  border-radius: 8px;
}

.iu-upload-title {
  font-size: 14px;
  color: #303133;
}

.iu-upload-tip {
  margin-top: 6px;
  font-size: 12px;
  color: #909399;
}

.iu-aside-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin: 14px 2px 8px;
  font-size: 13px;
  color: #606266;
}

.iu-count {
  font-size: 12px;
  color: #909399;
}

.iu-asset-list {
  flex: 1;
  overflow-y: auto;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  align-content: start;
}

.iu-asset {
  border: 2px solid transparent;
  border-radius: 6px;
  overflow: hidden;
  cursor: pointer;
  background: #fafafa;
}

.iu-asset.active {
  border-color: #409eff;
}

.iu-asset img {
  width: 100%;
  height: 78px;
  object-fit: cover;
  display: block;
}

.iu-asset-meta {
  display: flex;
  justify-content: space-between;
  padding: 4px 6px;
  font-size: 11px;
  color: #909399;
}

.iu-empty-small {
  grid-column: 1 / -1;
  padding: 20px 0;
  text-align: center;
  font-size: 12px;
  color: #c0c4cc;
}

/* 右侧主区 */
.iu-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.iu-viewer-card {
  flex: none;
  background: #fff;
  border: 1px solid #ebeef5;
  border-radius: 8px;
  padding: 12px;
}

.iu-viewer {
  display: flex;
  gap: 14px;
  align-items: flex-start;
}

.iu-viewer img {
  max-width: 460px;
  max-height: 260px;
  border-radius: 6px;
  object-fit: contain;
  background: #f5f7fa;
}

.iu-viewer-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 14px;
  font-size: 12px;
  color: #909399;
}

.iu-viewer-empty {
  height: 120px;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #c0c4cc;
  font-size: 13px;
}

.iu-ask-card {
  flex: none;
  background: #fff;
  border: 1px solid #ebeef5;
  border-radius: 8px;
  padding: 12px;
}

.iu-ask-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 10px;
}

.iu-chat-card {
  flex: 1;
  overflow-y: auto;
  background: #fff;
  border: 1px solid #ebeef5;
  border-radius: 8px;
  padding: 14px;
}

.iu-msg {
  margin-bottom: 14px;
}

.iu-msg-role {
  font-size: 12px;
  color: #909399;
  margin-bottom: 4px;
}

.iu-msg-body {
  display: inline-block;
  max-width: 86%;
  padding: 10px 12px;
  border-radius: 8px;
  line-height: 1.7;
  font-size: 14px;
  white-space: pre-wrap;
  word-break: break-word;
}

.iu-msg.user .iu-msg-body {
  background: #ecf5ff;
  color: #303133;
}

.iu-msg.assistant .iu-msg-body {
  background: #f5f7fa;
  color: #303133;
}

.iu-msg-meta {
  margin-top: 4px;
  font-size: 11px;
  color: #b1b3b8;
}

.iu-chat-empty {
  height: 100%;
  min-height: 120px;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #c0c4cc;
  font-size: 13px;
}
</style>