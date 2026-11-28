<template>
  <!-- 知识库管理页: 左边选书架, 右边管书, 抽屉里做检索实验 -->
  <!-- 阶段08进阶篇(第08课): 检索抽屉升级 策略下拉+HyDE开关+关键词高亮 -->
  <div class="kb-page">
    <!-- ===== 左侧: 知识库列表 ===== -->
    <div class="kb-aside">
      <!-- 头部: 标题 + 新建按钮 -->
      <div class="aside-header">
        <span>知识库</span>
        <el-button size="small" type="primary" plain @click="openCreateDialog">+ 新建</el-button>
      </div>
      <!-- 库列表: 可滚动; 一行一个库卡片 -->
      <div class="aside-list">
        <div
            v-for="kb in kbs"
            :key="kb.id"
            :class="['kb-item', {active: kb.id === currentKbId}]"
            @click="switchKb(kb.id)"
        >
          <!-- 库名 + 文档数角标 -->
          <div class="kb-name">{{ kb.name }}</div>
          <div class="kb-meta">{{ kb.docCount }}个文档 / {{ kb.chunkCount }}块</div>
        </div>
        <!-- 空态: 一个库都没有时的引导 -->
        <div v-if="!kbs.length" class="aside-empty">还没有知识库<br>点上方"新建"开始</div>
      </div>
    </div>

    <!-- ===== 右侧: 文档管理区 ===== -->
    <div class="kb-main">
      <!-- 没选库: 引导空态 -->
      <div v-if="!currentKb" class="main-empty">
        <div class="empty-icon">📚</div>
        <p>左侧选择或新建一个知识库</p>
        <p class="empty-tip">上传文档后, AI聊天时就能引用里面的知识</p>
      </div>

      <!-- 选中了库: 头部信息条 + 文档表格 -->
      <template v-else>
        <!-- 头部: 库名/描述/切分参数/检索策略 + 操作按钮 -->
        <div class="main-header">
          <div class="header-info">
            <span class="title">{{ currentKb.name }}</span>
            <span class="desc">{{ currentKb.description || '暂无描述' }}</span>
            <el-tag size="small" type="info">切块 {{ currentKb.chunkSize }} 字</el-tag>
            <el-tag size="small" type="info">重叠 {{ currentKb.chunkOverlap }} 字</el-tag>
          </div>
          <div class="header-actions">
            <el-button size="small" @click="openRetrieveDrawer">检索测试</el-button>
            <!-- 知识图谱(阶段09): 打开图谱抽屉看实体关系网 -->
            <el-button size="small" @click="openGraphDrawer">知识图谱</el-button>
            <el-button size="small" @click="openEditDialog">编辑</el-button>
            <el-button size="small" type="danger" plain @click="handleDeleteKb">删除库</el-button>
          </div>
        </div>

        <!-- 文档表格: 文件名/类型/入库状态/块数/失败原因/操作 -->
        <el-table :data="docs" v-loading="docsLoading" empty-text="还没有文档, 点右下角上传">
          <el-table-column label="文件名" prop="fileName" min-width="220" show-overflow-tooltip/>
          <el-table-column label="类型" prop="fileType" width="70"/>
          <el-table-column label="状态" width="100">
            <template #default="{row}">
              <!-- 状态码 -> 颜色标签: 2就绪绿/3失败红/0和1处理中蓝 -->
              <el-tag :type="statusType(row.status)" size="small">{{ statusText(row.status) }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="块数" prop="chunkCount" width="80"/>
          <el-table-column label="失败原因" min-width="180" show-overflow-tooltip>
            <template #default="{row}">
              <!-- 只有失败的文档才有errorMsg, 其余显示占位横线 -->
              <span :class="{err: row.status === 3}">{{ row.status === 3 ? row.errorMsg : '—' }}</span>
            </template>
          </el-table-column>
          <el-table-column label="上传时间" prop="createdAt" width="170"/>
          <el-table-column label="操作" width="80">
            <template #default="{row}">
              <el-button size="small" type="danger" link @click="handleDeleteDoc(row)">删除</el-button>
            </template>
          </el-table-column>
        </el-table>

        <!-- 上传区: 藏起来的file input + 触发按钮(不用el-upload组件, 手动控制更直观) -->
        <div class="upload-bar">
          <input ref="fileInputRef" type="file" accept=".txt,.md,.pdf" hidden @change="handleFileChange"/>
          <el-button type="primary" :loading="uploading" @click="fileInputRef?.click()">上传文档</el-button>
          <span class="upload-tip">支持 txt / md / pdf, 单个不超过10MB; 上传后自动切分并向量化入库</span>
        </div>
      </template>
    </div>

    <!-- ===== 新建/编辑知识库对话框 ===== -->
    <el-dialog v-model="dialogVisible" :title="editingKbId ? '编辑知识库' : '新建知识库'" width="480px">
      <el-form :model="form" label-width="90px">
        <el-form-item label="名称" required>
          <el-input v-model="form.name" maxlength="64" placeholder="如: 花菜编程网资料库"/>
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="form.description" type="textarea" :rows="2" maxlength="500" placeholder="这个库放什么(可选)"/>
        </el-form-item>
        <el-form-item label="切块长度">
          <!-- 切块参数给个滑杆: 100~2000字, 默认500 -->
          <el-slider v-model="form.chunkSize" :min="100" :max="2000" :step="50" show-input/>
        </el-form-item>
        <el-form-item label="块间重叠">
          <el-slider v-model="form.chunkOverlap" :min="0" :max="500" :step="10" show-input/>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="handleSaveKb">保存</el-button>
      </template>
    </el-dialog>

    <!-- ===== 检索测试抽屉(阶段08升级: 策略+HyDE+高亮) ===== -->
    <el-drawer v-model="drawerVisible" :title="`检索测试 - ${currentKb?.name || ''}`" size="520px">
      <!-- 输入区: 问题 + 策略 + topK + 查询按钮 -->
      <div class="retrieve-form">
        <el-input v-model="retrieveQuery" placeholder="输入问题, 如: 会员有哪几档?" @keydown.enter="handleRetrieve"/>
        <!-- 策略下拉(阶段08): 同一个问题换着玩法查, 直观对比不同策略的命中差异 -->
        <el-select v-model="retrieveStrategy" size="small" class="strategy-select">
          <el-option label="纯向量" value="vector"/>
          <el-option label="混合" value="hybrid"/>
          <el-option label="混合+重排" value="hybrid_rerank"/>
          <!-- 图谱策略(阶段09): 检索的不是"块"而是"三元组", 在图上顺藤摸瓜 -->
          <el-option label="图谱" value="graph"/>
        </el-select>
        <el-input-number v-model="retrieveTopK" :min="1" :max="10" size="small"/>
        <el-button type="primary" :loading="retrieving" @click="handleRetrieve">检索</el-button>
      </div>
      <!-- HyDE开关(阶段08): 开了以后先让LLM编一段"假设答案", 向量路拿假设答案去找块 -->
      <div class="hyde-bar">
        <el-switch v-model="retrieveHyde" size="small"/>
        <span class="hyde-tip">HyDE假设文档: 先编一段"假设答案"再拿它去找块, 更准但多一次LLM调用</span>
      </div>
      <!-- 结果区(块路): 命中块卡片, 相似度进度条直观展示"有多像" -->
      <div v-if="retrieveResults.length" class="retrieve-list">
        <div v-for="(r, i) in retrieveResults" :key="i" class="retrieve-card">
          <div class="card-head">
            <span class="card-src">📄 {{ r.docName }} · 第{{ r.chunkIndex }}块</span>
            <!-- 分数直接显示: 不同策略口径不同(余弦0~1 / trgm0~1 / RRF约0.03) -->
            <span class="card-score">{{ scoreText(r.score) }}</span>
          </div>
          <!-- 相似度进度条: 只对0~1口径的分数有意义(vector);
               hybrid的RRF分只有0.03量级, graph返回的是三元组压根没有分, 都不画改为留白 -->
          <el-progress v-if="retrieveStrategy !== 'hybrid' && retrieveStrategy !== 'graph'"
                       :percentage="Math.max(Math.min(r.score, 1) * 100, 1)" :stroke-width="8" :show-text="false"
                       :color="scoreColor(r.score)"/>
          <!-- 命中块内容: 按查询的2字滑窗片段高亮(v-html渲染, 内容已转义安全) -->
          <div class="card-content" v-html="highlightContent(r.content, retrieveQuery)"></div>
        </div>
      </div>
      <!-- 结果区(图谱路, 阶段09): 渲染三元组卡片"谁 怎么样 对谁" + 证据原文 -->
      <div v-else-if="graphResult && graphResult.triples.length" class="retrieve-list">
        <!-- 种子标签: 图检索是从这些实体出发顺藤摸瓜的, 亮出来心里有数 -->
        <div class="seed-bar">
          种子实体:
          <el-tag v-for="s in graphResult.seedNames" :key="s" size="small" type="warning" class="seed-tag">{{ s }}</el-tag>
        </div>
        <div v-for="(t, i) in graphResult.triples" :key="i" class="triple-card">
          <!-- 三元组主体: 实体名 + 关系箭头 + 实体名, 流水线样式一眼看懂 -->
          <div class="triple-main">
            <span class="triple-node">{{ t.source }}</span>
            <span class="triple-rel">--{{ t.relation }}--&gt;</span>
            <span class="triple-node">{{ t.target }}</span>
          </div>
          <!-- 证据原文: 这条关系从哪个块抽出来的(溯源, 灰字小号) -->
          <div class="triple-evidence">{{ t.evidence }}</div>
        </div>
      </div>
      <!-- 查过但没结果: 提示空库或问题不相关 -->
      <el-empty v-else-if="retrievedOnce" description="没有捞到相关内容(空库或问题不相关)"/>
    </el-drawer>

    <!-- ===== 知识图谱抽屉(阶段09): 统计条 + 构建/清空按钮 + ECharts力导向图 ===== -->
    <!-- @opened: 抽屉动画结束后DOM才就绪, 这时再初始化图表才不会量到0宽高的容器 -->
    <el-drawer v-model="graphDrawerVisible" :title="`知识图谱 - ${currentKb?.name || ''}`" size="70%" @opened="handleGraphOpened">
      <!-- 统计条: 图谱家底一眼看清(没建过图就是两个0) -->
      <div class="graph-stats">
        <el-tag type="primary">节点 {{ graphStats.nodeCount }}</el-tag>
        <el-tag type="success" class="stat-gap">关系 {{ graphStats.edgeCount }}</el-tag>
        <!-- 构建按钮: loading转圈期间是后端LLM在逐块抽取, 小库几秒到几十秒 -->
        <el-button type="primary" size="small" :loading="buildingGraph" @click="handleBuildGraph">构建图谱</el-button>
        <!-- 清空按钮: 删库级操作, 有确认框防手滑 -->
        <el-button size="small" type="danger" plain :disabled="!graphStats.edgeCount && !graphStats.nodeCount"
                   @click="handleClearGraph">清空</el-button>
      </div>
      <!-- 图表容器: ECharts往这个div里画canvas; 高度撑满抽屉剩余空间 -->
      <div ref="chartRef" class="graph-chart"></div>
      <!-- 空态: 没建过图时提示先构建 -->
      <div v-if="!graphStats.nodeCount && !buildingGraph" class="graph-empty">
        还没有图谱, 点上方"构建图谱"让AI从知识块里抽取实体和关系
      </div>
    </el-drawer>
  </div>
</template>

<script setup>
// 知识库管理页(阶段07第22课 + 阶段08进阶篇升级 + 阶段09图谱):
// 库CRUD + 文档上传管理 + 检索测试(策略切换/HyDE/高亮/图谱) + 知识图谱可视化
// nextTick: 等DOM更新; watch: 监听抽屉开合(关闭时释放图表)
import {computed, nextTick, onMounted, ref, watch} from 'vue'
import {ElMessage, ElMessageBox} from 'element-plus'
// api/rag.js 的封装(第21课九个 + 阶段09图谱三个), 页面只管调度不碰request细节
import {createKb, listKbs, updateKb, deleteKb, uploadDoc, listDocs, deleteDoc, retrieveKb,
        buildGraph, getGraph, clearGraph} from '@/api/rag'
// echarts(阶段09): 图表库全家桶, 一个import拿走全部能力, 省心不折腾
import * as echarts from 'echarts'

// ===== 左侧: 知识库列表 =====
// 全部知识库(带docCount/chunkCount统计)
const kbs = ref([])
// 当前选中的库id(它一变, 右侧文档表格必须重灌)
const currentKbId = ref(null)
// 当前库对象: 从列表里按id现场挑(省一次详情请求, 列表数据已够展示)
const currentKb = computed(() => kbs.value.find(k => k.id === currentKbId.value) || null)

// 拉知识库列表(新建/删除/上传后都会重拉, 保持统计数字新鲜)
const loadKbs = async () => {
  const res = await listKbs()
  kbs.value = res.data
  // 第一次进来且列表有货: 自动选中第一个库, 免得用户还得点一下
  if (!currentKbId.value && kbs.value.length) {
    currentKbId.value = kbs.value[0].id
    loadDocs()
  }
}

// 切换库: 换id + 重灌文档
const switchKb = (id) => {
  if (id === currentKbId.value) return // 点的就是当前库, 不折腾
  currentKbId.value = id
  loadDocs()
}

// ===== 右侧: 文档管理 =====
// 当前库的文档列表
const docs = ref([])
// 文档表格加载中标志(上传后重灌时表格转圈)
const docsLoading = ref(false)

// 拉当前库的文档列表
const loadDocs = async () => {
  if (!currentKbId.value) return
  docsLoading.value = true
  try {
    const res = await listDocs(currentKbId.value)
    docs.value = res.data
  } finally {
    docsLoading.value = false // 不管成败都关转圈
  }
}

// 状态码 -> 标签文案(与后端约定: 0解析中 1向量化中 2就绪 3失败)
const statusText = (s) => ({0: '解析中', 1: '向量化中', 2: '就绪', 3: '失败'})[s] || '未知'
// 状态码 -> 标签颜色(就绪绿/失败红/处理中蓝)
const statusType = (s) => ({0: 'primary', 1: 'primary', 2: 'success', 3: 'danger'})[s] || 'info'

// ===== 上传 =====
// 藏起来的file input的"真身"(模板里ref绑定)
const fileInputRef = ref(null)
// 上传中标志(按钮转圈, 防重复点)
const uploading = ref(false)

// 选完文件自动上传(onChange触发: input的value一变就开传)
const handleFileChange = async (e) => {
  // 拿到用户选的第一个文件(accept已限制txt/md/pdf)
  const file = e.target.files[0]
  // 用完立刻清空input的值: 不清的话下次选同一个文件不触发change
  e.target.value = ''
  if (!file) return // 取消选择
  if (!currentKbId.value) return // 没选库不该能看到上传按钮, 双保险

  uploading.value = true
  try {
    // 上传+入库一条龙(后端同步处理完才返回: 状态已是就绪或失败)
    const res = await uploadDoc(currentKbId.value, file)
    // 按最终状态给不同提示: 成功看块数, 失败看原因
    if (res.data.status === 2) {
      ElMessage.success(`上传成功, 切分并入库 ${res.data.chunkCount} 块`)
    } else {
      ElMessage.error(`入库失败: ${res.data.errorMsg}`)
    }
    // 重灌文档列表(新文档排最前) + 库列表(块数统计变了)
    await loadDocs()
    await loadKbs()
  } finally {
    uploading.value = false
  }
}

// 删文档: 确认框防手滑(删的是向量数据, 不可恢复)
const handleDeleteDoc = async (row) => {
  try {
    await ElMessageBox.confirm(`确定删除文档"${row.fileName}"吗? 它的全部知识块将一并删除`, '提示', {type: 'warning'})
  } catch {
    return // 点了取消, 什么都不做
  }
  await deleteDoc(row.id)
  ElMessage.success('已删除')
  await loadDocs()   // 文档列表重灌
  await loadKbs()    // 库统计(块数)也要刷新
}

// 删库: 更重的确认(整书架连书带向量全清)
const handleDeleteKb = async () => {
  try {
    await ElMessageBox.confirm(`确定删除知识库"${currentKb.value.name}"吗? 全部文档与知识块将一并删除`, '提示', {type: 'warning'})
  } catch {
    return
  }
  await deleteKb(currentKbId.value)
  ElMessage.success('已删除')
  // 当前库没了: 清空选中态, 列表重灌后会自动选第一个(或空态)
  currentKbId.value = null
  docs.value = []
  await loadKbs()
}

// ===== 新建/编辑对话框 =====
const dialogVisible = ref(false)  // 对话框开关
const saving = ref(false)         // 保存按钮转圈
const editingKbId = ref(null)     // 有值=编辑模式, null=新建模式
// 表单数据(驼峰字段名与后端KBCreate/KBUpdate约定一致)
const form = ref({name: '', description: '', chunkSize: 500, chunkOverlap: 50})

// 打开新建对话框: 表单回默认值
const openCreateDialog = () => {
  editingKbId.value = null
  form.value = {name: '', description: '', chunkSize: 500, chunkOverlap: 50}
  dialogVisible.value = true
}

// 打开编辑对话框: 表单回显当前库的值
const openEditDialog = () => {
  editingKbId.value = currentKbId.value
  form.value = {
    name: currentKb.value.name,
    description: currentKb.value.description,
    chunkSize: currentKb.value.chunkSize,
    chunkOverlap: currentKb.value.chunkOverlap,
  }
  dialogVisible.value = true
}

// 保存(新建/编辑二合一): 编辑模式调updateKb, 否则createKb
const handleSaveKb = async () => {
  // 名字必填: 后端也会拦, 前端先给个即时反馈
  if (!form.value.name.trim()) {
    ElMessage.warning('请填写知识库名称')
    return
  }
  saving.value = true
  try {
    if (editingKbId.value) {
      await updateKb(editingKbId.value, form.value) // 编辑: 全字段可选传了才改
      ElMessage.success('修改成功')
    } else {
      await createKb(form.value) // 新建
      ElMessage.success('新建成功')
    }
    dialogVisible.value = false // 关对话框
    await loadKbs()             // 列表刷新(新建的库如果排第一会被自动选中)
  } finally {
    saving.value = false
  }
}

// ===== 检索测试抽屉(阶段08升级) =====
const drawerVisible = ref(false)       // 抽屉开关
const retrieveQuery = ref('')          // 检索问题
const retrieveStrategy = ref('vector') // 检索策略(默认纯向量, 与后端默认一致; 想试进阶手动切换)
const retrieveHyde = ref(false)        // HyDE开关(默认关: 多一次LLM调用, 想看效果再开)
const retrieveTopK = ref(4)            // 捞几条(默认4, 与后端默认一致)
const retrieving = ref(false)          // 检索中标志
const retrieveResults = ref([])        // 命中块列表(块路: vector/hybrid/hybrid_rerank)
const graphResult = ref(null)          // 图谱路结果(阶段09): {triples, seedNames}, 与块结果互斥展示
const retrievedOnce = ref(false)       // 查过至少一次(区分"没查过"和"查了没结果")

// 打开抽屉: 清掉上一轮的问题和结果
const openRetrieveDrawer = () => {
  retrieveQuery.value = ''
  retrieveResults.value = []
  graphResult.value = null       // 图谱结果一并清掉(上轮切图谱查的旧三元组不能赖着不走)
  retrievedOnce.value = false
  drawerVisible.value = true
}

// 执行检索(阶段08): 按当前选择的策略+HyDE开关下发
const handleRetrieve = async () => {
  const q = retrieveQuery.value.trim()
  if (!q || retrieving.value) return // 空问题或正在查, 不发
  retrieving.value = true
  try {
    // 五参齐发: 库id/问题/topK/策略/HyDE开关(后端RetrieveBody一一对应)
    const res = await retrieveKb(currentKbId.value, q, retrieveTopK.value, retrieveStrategy.value, retrieveHyde.value)
    if (retrieveStrategy.value === 'graph') {
      // 图谱路: 返回{triples, seedNames}, 存图谱结果并清块结果(模板v-if/v-else-if互斥)
      graphResult.value = res.data
      retrieveResults.value = []
    } else {
      // 块路: [{content, docName, chunkIndex, score}], 存块结果并清图谱结果
      retrieveResults.value = res.data
      graphResult.value = null
    }
    retrievedOnce.value = true
  } finally {
    retrieving.value = false
  }
}

// ===== 关键词高亮(阶段08) =====
// HTML转义: content要进v-html, 先把危险字符变实体, 任何标签都变纯文本(与聊天页同款XSS策略)
const escapeHtml = (text) => {
  const map = {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}
  return String(text).replace(/[&<>"']/g, (ch) => map[ch])
}

// 把查询切成2字滑窗片段: "会员价格" -> [会员, 员价, 价格]
// 为什么是2字: 1字全是噪音(的/了/吗全高亮), 3字对短词漏配(查"价格"配不上"格"), 2字刚好
const buildFragments = (query) => {
  const q = query.replace(/\s+/g, '') // 去空白: 空格不参与组词
  const frags = new Set()             // Set去重: "呢呢呢"这种重复片段只留一份
  for (let i = 0; i < q.length - 1; i++) {
    frags.add(q.slice(i, i + 2))
  }
  if (q.length === 1) frags.add(q)    // 单字查询兜底: 只有它自己
  return [...frags]
}

// 命中块内容高亮渲染: 转义 -> 所有片段一次性包上<mark>标签
const highlightContent = (content, query) => {
  const escaped = escapeHtml(content) // 先转义保安全
  const frags = buildFragments(query || '')
  if (!frags.length) return escaped    // 没有可高亮的片段, 返回纯转义文本
  // 所有片段拼成"或"正则一次性替换: item1|item2|item3
  // 一次性替换的好处: 不会出现先替换的<mark>标签又被后面的片段二次匹配的嵌套问题
  const pattern = frags
      .map(f => f.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')) // 片段里的正则特殊字符转义
      .join('|')
  return escaped.replace(new RegExp(pattern, 'g'), (m) => `<mark>${m}</mark>`)
}

// ===== 分数与进度条的小函数(阶段08) =====
// 分数文案: 余弦分(0~1)按百分比展示, RRF分(约0.03量级)保留原值看精度
const scoreText = (score) => {
  if (retrieveStrategy.value === 'hybrid') return score.toFixed(4) // RRF融合分: 小数点后4位
  return (score * 100).toFixed(1) + '%'                            // 0~1口径: 换成百分比
}

// 相似度分数 -> 进度条颜色(高分绿/中分蓝/低分灰, 一眼看出命中质量)
const scoreColor = (score) => {
  if (score >= 0.75) return '#67c23a'
  if (score >= 0.5) return '#409eff'
  return '#c0c4cc'
}

// ===== 知识图谱抽屉(阶段09) =====
// 抽屉开关
const graphDrawerVisible = ref(false)
// 图谱统计{nodeCount, edgeCount}: 统计条的家底数字(没建过图就是两个0)
const graphStats = ref({nodeCount: 0, edgeCount: 0})
// 构建中标志(按钮转圈: 后端LLM正在逐块抽取, 小库几秒到几十秒)
const buildingGraph = ref(false)
// 图表容器的"真身"(模板里ref绑定, ECharts往这个div里画canvas)
const chartRef = ref(null)
// ECharts实例(非响应式: 挂在普通变量上, 响应式代理会干扰ECharts内部状态)
let chartInstance = null

// 打开图谱抽屉(数据加载挂在@opened事件上: 动画结束DOM就绪后再画图)
const openGraphDrawer = () => {
  graphDrawerVisible.value = true
}

// 抽屉动画结束: 此刻容器宽高已定, 拉数据+画图
const handleGraphOpened = async () => {
  await loadGraph()
}

// 拉图谱视图并刷新统计与画布
const loadGraph = async () => {
  if (!currentKbId.value) return
  const res = await getGraph(currentKbId.value)   // {nodes, edges, stats}后端已转好
  graphStats.value = res.data.stats
  // 等DOM刷新完(统计数字变化触发重渲染)再画, 保证容器尺寸最新
  await nextTick()
  renderChart(res.data)
}

// 力导向图渲染: 节点=实体卡, 边=关系线, 悬浮看介绍/高亮邻居
const renderChart = (data) => {
  if (!chartRef.value) return               // 容器没挂上(抽屉没开)不画
  if (!chartInstance) {
    chartInstance = echarts.init(chartRef.value)  // 首次创建实例, 之后复用(重复init会叠canvas)
  }

  // 分类(图例): 从节点的category动态去重生成, ECharts按分类自动配色+图例筛选
  const catNames = [...new Set(data.nodes.map(n => n.category))]
  const categories = catNames.map(name => ({name}))
  // 名字->索引查表: data[].category要的是索引号, 传名字ECharts不认
  const catIndex = Object.fromEntries(catNames.map((name, i) => [name, i]))

  chartInstance.setOption({
    // 悬浮提示: 节点亮"名字+类型+介绍", 边亮"谁--怎么样-->对谁"
    tooltip: {
      formatter: (p) => {
        if (p.dataType === 'edge') return `${p.data.source} --${p.data.value}--> ${p.data.target}`
        return `<b>${p.name}</b>(${p.data.catName})<br/>${p.data.desc || '暂无介绍'}`
      }
    },
    // 图例放底部: 点击分类可整类隐藏/显示(实体多时按类型筛选)
    legend: [{data: catNames, bottom: 0}],
    series: [{
      type: 'graph',
      layout: 'force',     // 力导向布局: 节点互斥+连线牵引, 自动铺开成关系网
      roam: true,          // 允许滚轮缩放+拖拽平移(图大了要挪着看)
      draggable: true,     // 节点可单独拖走(手动微调布局)
      // 节点数据: name用于连线关联, category索引用于配色, 另带介绍给tooltip
      data: data.nodes.map(n => ({
        name: n.name,
        category: catIndex[n.category] ?? 0,
        catName: n.category,          // 自定义字段: tooltip里展示类型名
        desc: n.description,          // 自定义字段: tooltip里展示介绍
      })),
      // 边数据: source/target用实体名关联(ECharts按name自动牵线), 关系名塞value
      links: data.edges.map(e => ({source: e.source, target: e.target, value: e.relation})),
      categories,
      // 力导向三参数: 斥力推开节点防叠字 / 目标连线长度 / 向心力把全网收拢不至于散飞
      force: {repulsion: 400, edgeLength: 120, gravity: 0.08},
      label: {show: true, position: 'right', fontSize: 12},   // 实体名标在节点右侧
      edgeLabel: {show: true, fontSize: 10, color: '#909399', // 关系名标在连线中间
                  formatter: (p) => p.data.value},
      lineStyle: {color: '#c0c4cc', curveness: 0},            // 浅灰直线: 不抢节点的戏
      emphasis: {focus: 'adjacency'},  // 悬浮节点时只亮它和邻居(顺藤摸瓜的可视化版)
    }],
  })
}

// 构建图谱: 同步等后端抽完(按钮转圈), 完成后刷新统计与画布
const handleBuildGraph = async () => {
  buildingGraph.value = true
  try {
    const res = await buildGraph(currentKbId.value)
    ElMessage.success(`图谱构建完成: ${res.data.nodeCount}个实体, ${res.data.edgeCount}条关系`)
    await loadGraph()   // 画新图
  } finally {
    buildingGraph.value = false
  }
}

// 清空图谱: 确认框防手滑(清了想用就得重建, 抽取要再花一次LLM调用)
const handleClearGraph = async () => {
  try {
    await ElMessageBox.confirm('确定清空该库的知识图谱吗? 节点和关系将全部删除', '提示', {type: 'warning'})
  } catch {
    return  // 点了取消, 什么都不做
  }
  await clearGraph(currentKbId.value)
  ElMessage.success('已清空')
  await loadGraph()  // 刷成空图(统计归零+画布清空)
}

// 抽屉关闭: dispose释放图表实例
// 为什么必须释放: ECharts的canvas和事件监听不会随DOM移除自动回收, 反复开关抽屉内存会一路涨
watch(graphDrawerVisible, (open) => {
  if (!open && chartInstance) {
    chartInstance.dispose()
    chartInstance = null   // 置null下次打开重新init(旧实例已废不能复用)
  }
})

// 页面一进来就拉库列表(选中+文档由loadKbs内部联动)
onMounted(loadKbs)
</script>

<style scoped>
/* 整页: 左右分栏, 占满内容区(与聊天页同款高度算法) */
.kb-page {
  display: flex;
  height: calc(100vh - 132px);
  background: #fff;
}

/* ===== 左侧库列表 ===== */
.kb-aside {
  width: 250px;
  border-right: 1px solid #e4e7ed;
  display: flex;
  flex-direction: column;
}

.aside-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 12px 14px;
  font-weight: bold;
  border-bottom: 1px solid #e4e7ed;
}

.aside-list {
  flex: 1;
  overflow-y: auto;
}

/* 单个库卡片: 名字+统计两行 */
.kb-item {
  padding: 10px 14px;
  cursor: pointer;
  border-bottom: 1px solid #f2f3f5;
}

.kb-item:hover {
  background: #f5f7fa;
}

/* 当前库: 浅蓝底+右侧蓝边, 一眼锁定 */
.kb-item.active {
  background: #ecf5ff;
  border-right: 3px solid #409eff;
}

.kb-name {
  font-weight: bold;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.kb-meta {
  font-size: 12px;
  color: #909399;
  margin-top: 2px;
}

.aside-empty {
  padding: 40px 16px;
  text-align: center;
  color: #909399;
  font-size: 13px;
  line-height: 1.8;
}

/* ===== 右侧文档区 ===== */
.kb-main {
  flex: 1;
  display: flex;
  flex-direction: column;
  padding: 16px;
  gap: 14px;
  overflow-y: auto;
}

/* 没选库的空态 */
.main-empty {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  color: #909399;
}

.empty-icon {
  font-size: 48px;
  margin-bottom: 12px;
}

.empty-tip {
  font-size: 13px;
}

/* 头部: 库名+标签 与 按钮组 两端对齐 */
.main-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}

.header-info {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.header-info .title {
  font-size: 17px;
  font-weight: bold;
}

.header-info .desc {
  font-size: 13px;
  color: #909399;
  max-width: 260px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 上传条: 按钮+说明文字 */
.upload-bar {
  display: flex;
  align-items: center;
  gap: 12px;
}

.upload-tip {
  font-size: 12px;
  color: #c0c4cc;
}

/* 失败原因红字 */
.err {
  color: #f56c6c;
  font-size: 12px;
}

/* ===== 检索抽屉 ===== */
.retrieve-form {
  display: flex;
  gap: 8px;
  margin-bottom: 10px;
}

.retrieve-form .el-input {
  flex: 1;
}

/* 策略下拉(阶段08): 固定宽度, 和数字框/按钮排一行 */
.strategy-select {
  width: 125px;
}

/* HyDE开关条(阶段08): 开关+说明文字 */
.hyde-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 16px;
}

.hyde-tip {
  font-size: 12px;
  color: #909399;
}

.retrieve-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

/* 命中块卡片: 来源+分数 / 进度条 / 内容预览 三段 */
.retrieve-card {
  border: 1px solid #e4e7ed;
  border-radius: 8px;
  padding: 10px 12px;
}

.card-head {
  display: flex;
  justify-content: space-between;
  margin-bottom: 6px;
}

.card-src {
  font-size: 13px;
  font-weight: bold;
  color: #303133;
}

.card-score {
  font-size: 13px;
  color: #409eff;
  font-weight: bold;
}

.card-content {
  margin-top: 8px;
  font-size: 13px;
  color: #606266;
  line-height: 1.7;
  /* 最多展示6行, 超出滚动; 完整内容入库了不丢 */
  max-height: 130px;
  overflow-y: auto;
}

/* 关键词高亮(阶段08): v-html内容不带scoped标记, 用:deep()穿透;
   黄底加粗: 荧光笔画重点的效果, 一眼看到"命中在哪几个字" */
.card-content :deep(mark) {
  background: #fde047;
  color: inherit;
  font-weight: bold;
  border-radius: 2px;
  padding: 0 1px;
}

/* ===== 图谱策略三元组卡片(阶段09) ===== */
/* 种子条: 一行展示"从哪些实体出发摸的瓜", 橙色小标签排队 */
.seed-bar {
  font-size: 12px;
  color: #909399;
  margin-bottom: 10px;
  line-height: 1.8;
}

.seed-tag {
  margin-right: 4px;
}

/* 单张三元组卡片: 与块卡片同骨架, 左侧加蓝色竖条区分(蓝=图谱结构, 无色边=普通块) */
.triple-card {
  border: 1px solid #e4e7ed;
  border-left: 3px solid #409eff;   /* 左侧蓝边: 与块卡片(无色边)区分 */
  border-radius: 8px;
  padding: 8px 12px;
}

/* 三元组主体: 实体 --关系--> 实体, 等宽字体像数据管道 */
.triple-main {
  font-family: Consolas, 'Courier New', monospace;
  font-size: 13px;
  line-height: 1.7;
  word-break: break-all;             /* 实体名长也强制换行, 不撑破卡片 */
}

.triple-node {
  color: #303133;
  font-weight: bold;
}

.triple-rel {
  color: #409eff;
  margin: 0 4px;
}

/* 证据原文: 灰字小号, 两行截断(全文已入库, 这里只露一眼) */
.triple-evidence {
  font-size: 12px;
  color: #909399;
  margin-top: 4px;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

/* ===== 知识图谱抽屉(阶段09) ===== */
/* 统计条: 数字标签+操作按钮一行排开 */
.graph-stats {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
}

.stat-gap {
  margin-right: 12px;   /* 数字与按钮组之间留个呼吸位 */
}

/* 图表容器: 撑满抽屉剩余高度(减去统计条; 底部图例由ECharts自己画) */
.graph-chart {
  height: calc(100vh - 220px);
  border: 1px solid #f2f3f5;
  border-radius: 8px;
}

/* 空态提示: 没建过图时的引导(叠在图表容器位置之上由v-if切换) */
.graph-empty {
  height: calc(100vh - 220px);
  display: flex;
  align-items: center;
  justify-content: center;
  color: #909399;
  font-size: 13px;
}
</style>