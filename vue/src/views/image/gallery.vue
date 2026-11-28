<template>
  <div class="ga-page">
    <!-- 筛选与刷新 -->
    <div class="ga-toolbar">
      <el-radio-group v-model="assetType" size="small" @change="handleFilter">
        <el-radio-button value="">全部</el-radio-button>
        <el-radio-button value="upload">上传</el-radio-button>
        <el-radio-button value="generated">生成</el-radio-button>
      </el-radio-group>
      <el-button size="small" :loading="loading" @click="loadAssets">刷新</el-button>
    </div>

    <!-- 生成区 -->
    <div class="ga-generate">
      <div class="ga-generate-head">
        <span class="ga-generate-title">文生图</span>
        <span class="ga-generate-tip">wan2.6-t2i · 一次一张 · 0.2 元/张</span>
      </div>
      <el-input
          v-model="prompt"
          type="textarea"
          :rows="2"
          resize="none"
          placeholder="描述画面: 主体 + 场景 + 风格 + 构图 + 光线, Ctrl+Enter 生成"
          @keydown.ctrl.enter="handleGenerate"
      />
      <div class="ga-generate-row">
        <el-select v-model="size" size="small" style="width: 150px">
          <el-option label="1:1 1280×1280" value="1280*1280"/>
          <el-option label="3:4 1104×1472" value="1104*1472"/>
          <el-option label="4:3 1472×1104" value="1472*1104"/>
          <el-option label="9:16 960×1696" value="960*1696"/>
          <el-option label="16:9 1696×960" value="1696*960"/>
        </el-select>
        <el-input
            v-model="negativePrompt"
            size="small"
            placeholder="反向提示词: 低质量, 模糊, 变形"
            class="ga-negative"
        />
        <el-button
            type="primary"
            size="small"
            :loading="generating"
            :disabled="!prompt.trim()"
            @click="handleGenerate"
        >
          生成
        </el-button>
      </div>
      <div v-if="tasks.length" class="ga-tasks">
        <div v-for="t in tasks" :key="t.id" class="ga-task" :title="t.errorMsg || ''">
          <el-tag size="small" :type="statusType(t.status)">{{ statusText(t.status) }}</el-tag>
          <span class="ga-task-prompt">{{ t.prompt }}</span>
          <span class="ga-task-meta">{{ t.elapsedMs ? t.elapsedMs + 'ms' : t.progress + '%' }}</span>
        </div>
      </div>
    </div>

    <!-- 图片网格 -->
    <div v-loading="loading" class="ga-grid-wrap">
      <div v-if="assets.length" class="ga-grid">
        <div v-for="a in assets" :key="a.id" class="ga-card" @click="openDetail(a)">
          <img :src="mediaUrl(a.thumbPath || a.filePath)" :alt="a.filePath">
          <el-tag class="ga-card-tag" size="small" :type="a.assetType === 'generated' ? 'success' : 'info'">
            {{ a.assetType === 'generated' ? '生成' : '上传' }}
          </el-tag>
          <div class="ga-card-body">
            <div class="ga-card-title">#{{ a.id }} · {{ (a.format || '').toUpperCase() }}</div>
            <div class="ga-card-meta">{{ a.width }}×{{ a.height }} · {{ formatSize(a.fileSize) }}</div>
          </div>
        </div>
      </div>
      <el-empty v-else description="还没有图片"/>
    </div>

    <div class="ga-pager">
      <el-pagination
          v-model:current-page="pageNum"
          background
          layout="total, prev, pager, next"
          :total="total"
          :page-size="pageSize"
          @current-change="loadAssets"
      />
    </div>

    <!-- 详情抽屉 -->
    <el-drawer v-model="drawer" size="520px" :title="active ? '图片 #' + active.id : '图片详情'">
      <div v-if="active" class="ga-detail">
        <img class="ga-detail-img" :src="mediaUrl(active.filePath)" :alt="active.filePath">
        <el-descriptions :column="1" border size="small">
          <el-descriptions-item label="类型">
            {{ active.assetType === 'generated' ? '生成图' : '上传图' }}
          </el-descriptions-item>
          <el-descriptions-item label="格式">{{ (active.format || '').toUpperCase() }}</el-descriptions-item>
          <el-descriptions-item label="尺寸">{{ active.width }} × {{ active.height }}</el-descriptions-item>
          <el-descriptions-item label="大小">{{ formatSize(active.fileSize) }}</el-descriptions-item>
          <el-descriptions-item label="创建时间">{{ formatTime(active.createdAt) }}</el-descriptions-item>
          <el-descriptions-item v-if="active.sourceTaskId" label="来源任务">
            #{{ active.sourceTaskId }}
          </el-descriptions-item>
        </el-descriptions>
        <div v-if="promptOf(active)" class="ga-detail-block">
          <div class="ga-detail-label">提示词</div>
          <div class="ga-detail-text">{{ promptOf(active) }}</div>
        </div>
        <a :href="mediaUrl(active.filePath)" target="_blank" rel="noopener" class="ga-detail-link">
          打开原图
        </a>
      </div>
    </el-drawer>
  </div>
</template>

<script setup>
import {computed, onMounted, onUnmounted, ref} from 'vue'
import {ElMessage} from 'element-plus'
import {generateImage, listAssets, listTasks, mediaUrl} from '@/api/image'

// 资产分页与筛选
const assets = ref([])
const total = ref(0)
const pageNum = ref(1)
const pageSize = ref(12)
const assetType = ref('')
const loading = ref(false)
// 生成表单
const prompt = ref('')
const size = ref('1280*1280')
const negativePrompt = ref('低质量, 模糊, 变形')
const generating = ref(false)
// 最近任务
const tasks = ref([])
// 详情抽屉
const drawer = ref(false)
const active = ref(null)
// 轮询定时器
let timer = null

// 加载资产
const loadAssets = async () => {
  loading.value = true
  try {
    const res = await listAssets({
      pageNum: pageNum.value,
      pageSize: pageSize.value,
      assetType: assetType.value || undefined
    })
    assets.value = res.data?.rows || []
    total.value = res.data?.total || 0
  } finally {
    loading.value = false
  }
}

// 加载最近任务
const loadTasks = async () => {
  const res = await listTasks({pageNum: 1, pageSize: 5})
  tasks.value = res.data?.rows || []
  return tasks.value
}

// 发起生成
const handleGenerate = async () => {
  const text = prompt.value.trim()
  if (!text || generating.value) return
  generating.value = true
  try {
    await generateImage({
      prompt: text,
      size: size.value,
      negativePrompt: negativePrompt.value
    })
    ElMessage.success('任务已提交, 正在后台生成')
    await loadTasks()
    startPolling()
  } finally {
    generating.value = false
  }
}

// 轮询任务: 没有进行中的任务就停下来刷新列表
const startPolling = () => {
  stopPolling()
  timer = setInterval(async () => {
    const rows = await loadTasks()
    const running = rows.some(t => t.status === 'pending' || t.status === 'running')
    if (!running) {
      stopPolling()
      await loadAssets()
    }
  }, 2000)
}

const stopPolling = () => {
  if (timer) {
    clearInterval(timer)
    timer = null
  }
}

// 切换筛选: 回到第一页
const handleFilter = () => {
  pageNum.value = 1
  loadAssets()
}

// 打开详情
const openDetail = (asset) => {
  active.value = asset
  drawer.value = true
}

// 任务ID -> 任务, 用于展示生成图的提示词
const taskMap = computed(() => Object.fromEntries(tasks.value.map(t => [t.id, t])))

const promptOf = (asset) => {
  if (!asset?.sourceTaskId) return ''
  return taskMap.value[asset.sourceTaskId]?.prompt || ''
}

const statusText = (status) => ({
  pending: '排队',
  running: '生成中',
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

const formatTime = (v) => {
  if (!v) return ''
  return new Date(v).toLocaleString()
}

onMounted(async () => {
  await loadAssets()
  const rows = await loadTasks()
  if (rows.some(t => t.status === 'pending' || t.status === 'running')) {
    startPolling()
  }
})

onUnmounted(stopPolling)
</script>

<style scoped>
.ga-page {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-height: calc(100vh - 110px);
}

.ga-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

/* 生成区 */
.ga-generate {
  background: #fff;
  border: 1px solid #ebeef5;
  border-radius: 8px;
  padding: 14px;
}

.ga-generate-head {
  display: flex;
  align-items: baseline;
  gap: 10px;
  margin-bottom: 10px;
}

.ga-generate-title {
  font-size: 15px;
  color: #303133;
}

.ga-generate-tip {
  font-size: 12px;
  color: #909399;
}

.ga-generate-row {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 10px;
}

.ga-negative {
  flex: 1;
}

.ga-tasks {
  margin-top: 10px;
  border-top: 1px dashed #ebeef5;
  padding-top: 8px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.ga-task {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: #606266;
}

.ga-task-prompt {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.ga-task-meta {
  color: #909399;
}

/* 图片网格 */
.ga-grid-wrap {
  flex: 1;
  background: #fff;
  border: 1px solid #ebeef5;
  border-radius: 8px;
  padding: 14px;
  min-height: 260px;
}

.ga-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(190px, 1fr));
  gap: 12px;
}

.ga-card {
  position: relative;
  border: 1px solid #ebeef5;
  border-radius: 8px;
  overflow: hidden;
  cursor: pointer;
  transition: box-shadow .2s;
}

.ga-card:hover {
  box-shadow: 0 4px 14px rgba(0, 0, 0, .08);
}

.ga-card img {
  width: 100%;
  height: 150px;
  object-fit: cover;
  display: block;
  background: #f5f7fa;
}

.ga-card-tag {
  position: absolute;
  top: 8px;
  right: 8px;
}

.ga-card-body {
  padding: 8px 10px;
}

.ga-card-title {
  font-size: 13px;
  color: #303133;
}

.ga-card-meta {
  margin-top: 3px;
  font-size: 11px;
  color: #909399;
}

.ga-pager {
  display: flex;
  justify-content: flex-end;
}

/* 详情 */
.ga-detail-img {
  width: 100%;
  max-height: 360px;
  object-fit: contain;
  border-radius: 6px;
  background: #f5f7fa;
  margin-bottom: 12px;
}

.ga-detail-block {
  margin-top: 14px;
}

.ga-detail-label {
  font-size: 13px;
  color: #606266;
  margin-bottom: 6px;
}

.ga-detail-text {
  padding: 10px 12px;
  background: #f5f7fa;
  border-radius: 6px;
  font-size: 13px;
  line-height: 1.7;
  color: #303133;
  white-space: pre-wrap;
  word-break: break-word;
}

.ga-detail-link {
  display: inline-block;
  margin-top: 14px;
  font-size: 13px;
  color: #409eff;
  text-decoration: none;
}
</style>