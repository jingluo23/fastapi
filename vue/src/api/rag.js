import request from "@/utils/request";

// 每个函数对应后端 routers/rag.py 的一个接口, 字段名与后端schema约定一致

//新建知识库: 后端做重名校验+重叠校验, 返回新建后的完整知识库对象
export function createKb(data) {
    return request({
        url: '/api/rag/kb',
        method: 'post',
        data: data // {name, description, chunkSize, chunkOverlap}
    })
}

//知识库列表: 附带每个库的文档数docCount和知识块数chunkCount统计
export function listKbs() {
    return request({
        url: '/api/rag/kb',
        method: 'get'
    })
}

//知识库详情: 编辑对话框回显用
export function getKb(kbId) {
    return request({
        url: '/api/rag/kb/' + kbId,
        method: 'get'
    })
}

//编辑知识库: 全字段可选, 传了才改(改切分参数只影响之后上传的文档)
export function updateKb(kbId, data) {
    return request({
        url: '/api/rag/kb/' + kbId,
        method: 'put',
        data: data
    })
}

//删除知识库: 后端级联清掉全部文档/知识块/盘上文件
export function deleteKb(kbId) {
    return request({
        url: '/api/rag/kb/' + kbId,
        method: 'delete'
    })
}

//上传文档: FormData multipart上传, 同步入库(小文档秒级返回最终状态)
export function uploadDoc(kbId, file) {
    // FormData: 浏览器原生构造multipart/form-data请求体, 文件必须走这套
    const form = new FormData()
    form.append('file', file) // 字段名file与后端UploadFile = File(...)参数名一致
    return request({
        url: '/api/rag/kb/' + kbId + '/doc',
        method: 'post',
        data: form,
        headers: {'Content-Type': 'multipart/form-data'} // 上传文件的专属Content-Type
    })
}

//文档列表: 某知识库下的全部文档, 新上传的排最前
export function listDocs(kbId) {
    return request({
        url: '/api/rag/kb/' + kbId + '/doc',
        method: 'get'
    })
}

//删除文档: 后端级联清掉它的全部知识块和盘上文件
export function deleteDoc(docId) {
    return request({
        url: '/api/rag/doc/' + docId,
        method: 'delete'
    })
}

//检索测试: 问题向量化后按余弦相似度捞topK块(检索调试抽屉用)
export function retrieveKb(kbId, query, topK, strategy = "vector", hyde = false) {
    return request({
        url: '/api/rag/kb/' + kbId + '/retrieve',
        method: 'post',
        data: {query: query, topK: topK, strategy: strategy, hyde: hyde} // 字段名与后端RetrieveBody约定一致
    })
}

//构建知识图谱: 后端LLM逐块抽取实体关系存进graph_node/graph_edge两张表
//同步构建(小库秒级); 重复构建幂等(节点吃唯一约束/边ON CONFLICT静默跳过)
export function buildGraph(kbId) {
    return request({
        url: '/api/rag/kb/' + kbId + '/graph/build',
        method: 'post'
    })
}

//知识图谱视图: 返回ECharts直接开吃的{nodes, edges, stats}结构(力导向图的数据源)
export function getGraph(kbId) {
    return request({
        url: '/api/rag/kb/' + kbId + '/graph',
        method: 'get'
    })
}

//清空知识图谱: 该库的节点和边全部删除("清空重建"入口, 想重抽先清空)
export function clearGraph(kbId) {
    return request({
        url: '/api/rag/kb/' + kbId + '/graph',
        method: 'delete'
    })
}