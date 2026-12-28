# AI 智能体全栈平台 API 接口文档

> 本文档依据当前代码实现整理, 覆盖 FastAPI 后端的全部对外接口(含 SSE 流式与 WebSocket)。
> 代码发生变更时请同步更新本文档。

---

## 一、总体说明

### 1.1 服务组成

| 服务 | 技术栈 | 默认地址 | 职责 |
| --- | --- | --- | --- |
| 后端 | FastAPI + SQLAlchemy 2.0 + Pydantic v2 + LangChain/LangGraph | `http://localhost:8080` | 认证权限、全部业务 CRUD、17 个 AI 能力模块的引擎与落库 |
| 前端 | Vue 3 + Vite + Element Plus + Pinia | `http://localhost:90` | 管理端与 AI 应用页面 |
| MCP 工具服务器 | fastmcp 独立进程 | 由后端以子进程自动拉起 | 对外提供工具(时间/计算器/天气/公告), 无需手动启动 |
| 数据库 | PostgreSQL + pgvector | `localhost:5432` | 25 张业务表; 知识块带 1024 维向量列 |
| 检查点库 | SQLite(langgraph-checkpoint-sqlite) | 本地文件 | Harness 智能体运行时的断点存档 |

调用关系:

```
浏览器(90) ──/base──▶ FastAPI(8080) ──HTTP──▶ DeepSeek / 百炼(对话/抽取/ASR/TTS/Embedding/Rerank/文生图/VL)
                     │
                     ├──子进程(stdio)──▶ MCP 工具服务器(时间/计算器/天气/公告)
                     ├──Playwright──▶ 浏览器内核(Computer Use)
                     └──SQL──▶ PostgreSQL / SQLite 检查点
```

- 开发环境 Vite 代理: `/base` → `http://localhost:8080`(去前缀转发)。
- 除探活、登录注册、模型连通性测试与静态资源外, 所有接口都需要登录。
- 模型接口均在服务层统一收口: `llm_client` / `embedding_client` / `rerank_client` 是唯一出口(重试、异常翻译、token 账单集中处理)。

### 1.2 认证机制

- 登录成功后返回 JWT token(HS256 签名), 前端保存在 `localStorage`。
- 后续请求统一在请求头携带:

```http
Authorization: Bearer {token}
```

- token 的 claims 里放 `user_key`(登录用户 JSON 快照, 内含毫秒级 `loginTime` / `expireTime`), 过期校验用快照里的 `expireTime` 与当前时间比大小; 有效期由 `.env` 的 `TOKEN_EXPIRE_TIME` 控制(默认 3000 分钟)。
- 密码使用 BCrypt 加密存储, 登录时 `matches()` 比对。
- 认证失败统一返回 **HTTP 401** + `{"code":401,"msg":"登录已过期, 请重新登录"}`。
- WebSocket 无法携带 HTTP Bearer 头, 连接握手时改为 query 参数 `?token=xxx` 手动校验, 校验失败以 `1008` 关闭连接。

### 1.3 统一响应格式

**普通响应(`ajax_success`)**

```json
{
  "code": 200,
  "msg": "操作成功",
  "data": {}
}
```

- `data` 仅在存在数据时出现; 特殊接口会追加顶层字段(登录的 `token`、头像上传的 `imgUrl`、角色菜单树的 `checkedKeys` + `menus`)。

**分页响应(`get_data_table`)**

```json
{
  "total": 100,
  "rows": [],
  "code": 200,
  "msg": "查询列表成功"
}
```

- 分页参数统一为查询串 `pageNum`(默认 1)、`pageSize`(默认 10), 非法值自动合理化(≤0 回落默认)。

### 1.4 异常响应对照

| 场景 | HTTP 状态码 | 响应体 |
| --- | --- | --- |
| 未登录 / token 无效 / token 过期 | 401 | `{"code":401,"msg":"登录已过期, 请重新登录"}` |
| 业务异常(参数为空、记录不存在、状态冲突等) | 200 | `{"code":500,"msg":"具体原因"}` |
| LLM 服务异常(密钥错误、限流重试耗尽、断网) | 200 | `{"code":503,"msg":"具体原因"}` |
| 请求体/查询参数校验失败(Pydantic) | 422 | `{"detail":[...]}`(FastAPI 默认格式, 无自定义翻译) |
| SSE 流内异常 | 200 | `data: {"error":"具体原因"}\n\n`(error 帧) |

> 约定: 前端只认 body 里的 `code`; 业务错误与 LLM 故障都是 HTTP 200, 用 500/503 区分"我自己写错了"与"依赖的 AI 服务出状况"。

### 1.5 公开接口清单

| 路径 | 说明 |
| --- | --- |
| `GET /` | 启动探活 |
| `GET /api/llm/ping` | 大模型连通性测试(返回回答+token 账单+耗时) |
| `GET /api/llm/sse-demo` | SSE 演示(每秒推 1 个数字共 5 个) |
| `POST /login` / `POST /register` | 登录 / 注册 |
| `/docs`、`/redoc` | Swagger / ReDoc 文档 |
| `/profile/**`、`/media/**` | 头像、图片、音频、机器人截图等静态资源 |

其余接口均需登录。

---

## 二、系统与权限模块

### 2.1 认证与账号

#### 2.1.1 登录

| 项目 | 内容 |
| --- | --- |
| 接口 | `POST /login` |
| 鉴权 | 否 |
| 说明 | 校验用户名密码, 返回 JWT token |

**请求体**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| userName | string | 是 | 用户名 |
| password | string | 是 | 密码(BCrypt 比对) |

```json
{ "userName": "admin", "password": "123456" }
```

**响应示例**

```json
{ "code": 200, "msg": "操作成功", "token": "eyJhbGciOiJIUzI1NiJ9..." }
```

失败提示: `用户名或密码为空`、`用户不存在`、`密码错误`。

---

#### 2.1.2 注册

| 项目 | 内容 |
| --- | --- |
| 接口 | `POST /register` |
| 鉴权 | 否 |

**请求体**: 同 2.1.1。失败提示: `用户名或密码为空`、`注册失败`、`用户名已存在`(重复注册)。

---

#### 2.1.3 获取当前登录用户信息

| 项目 | 内容 |
| --- | --- |
| 接口 | `GET /getInfo` |
| 鉴权 | 是 |

**响应示例**

```json
{
  "code": 200,
  "msg": "操作成功",
  "data": {
    "userId": 1, "userName": "admin", "sex": 1,
    "avatar": "/profile/avatar/xxx.jpg", "createTime": "2026-01-01 10:00:00",
    "roleId": 1, "roleName": "admin"
  }
}
```

---

### 2.2 用户管理(`​/system/user`)

| 接口 | 方法 | 说明 |
| --- | --- | --- |
| `/system/user/selectUserList` | GET | 分页查询用户, 查询参数 `pageNum`/`pageSize`/`userName`(模糊), 返回分页结构, 行内含 `roleName` |
| `/system/user/insertUser` | POST | 新增用户 |
| `/system/user/selectUserByUserId/{userId}` | GET | 按 ID 查用户 |
| `/system/user/updateUser` | PUT | 修改用户 |
| `/system/user/deleteUserByUserIds/{userIds}` | DELETE | 批量删除, 路径参数逗号分隔: `1,2,3` |

**UserBody 请求体(insert/update)**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| userId | int | 改必填 | 用户 ID |
| userName | string | 是 | 用户名 |
| password | string | 是 | 密码(BCrypt 加密入库) |
| sex | int | 否 | 性别 |
| avatar | string | 否 | 头像地址 |
| roleId | int | 否 | 角色 ID |

### 2.3 个人中心(`​/system/user/profile`)

| 接口 | 方法 | 说明 |
| --- | --- | --- |
| `/system/user/profile/avatar` | POST | 上传头像(multipart `file`), UUID 重命名落盘, 返回 `imgUrl` |
| `/system/user/profile` | PUT | 修改个人信息(userName / sex) |
| `/system/user/profile/updatePwd` | PUT | 重置密码 |

**updatePwd 请求体**: `oldPassword` / `newPassword` / `confirmPassword`。
失败提示: `新密码不能与旧密码相同`、`旧密码错误`、`修改密码失败, 请重新填写后提交`。

### 2.4 角色管理(`​/system/role`)

| 接口 | 方法 | 说明 |
| --- | --- | --- |
| `/system/role/selectAllRole` | GET | 全部角色(下拉框用, 不分页) |
| `/system/role/selectRoleList` | GET | 分页查询, 参数 `pageNum`/`pageSize`/`roleName`(模糊) |
| `/system/role/selectRoleByRoleId/{roleId}` | GET | 角色详情(含勾选的 `menuIds`) |
| `/system/role/insertRole` | POST | 新增角色并绑定菜单(先删后插, 单事务) |
| `/system/role/updateRole` | PUT | 修改角色并重建菜单绑定 |
| `/system/role/deleteRoleByRoleIds/{roleIds}` | DELETE | 批量删除, 逗号分隔 |

**RoleBody 请求体**: `roleId` / `roleName`(必填) / `roleSort` / `menuIds: int[]`。

### 2.5 菜单管理(`​/system/menu`)

| 接口 | 方法 | 说明 |
| --- | --- | --- |
| `/system/menu/selectMenuList` | GET | 菜单树; 管理员看全部, 其他角色按权限过滤; 参数 `menuName`(模糊) |
| `/system/menu/insertMenu` | POST | 新增菜单 |
| `/system/menu/selectMenuByMenuId/{menuId}` | GET | 菜单详情 |
| `/system/menu/updateMenu` | PUT | 修改菜单 |
| `/system/menu/deleteMenuByMenuId/{menuId}` | DELETE | 删除菜单 |
| `/system/menu/selectRoleMenusTree` | GET | 菜单下拉树 `{id,label,children}` |
| `/system/menu/selectRoleMenuTree/{roleId}` | GET | 角色授权: `checkedKeys`(已勾选菜单 ID 数组) + `menus`(完整树) |
| `/system/menu/getRouters` | GET | 当前用户动态路由(前端据此生成侧边栏与路由表) |

**MenuBody 请求体**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| menuId | int | 改必填 | 菜单 ID |
| menuName | string | 是 | 菜单名称 |
| parentId | int | 是 | 父菜单 ID, 顶级为 0 |
| menuSort | int | 否 | 排序 |
| path | string | 否 | 路由地址 |
| component | string | 否 | 组件路径 |
| menuType | string | 是 | `M` 目录 / `C` 菜单 |
| icon | string | 否 | 图标 |

---

## 三、AI 对话模块(`/api/chat`)

会话与消息双表管理; 支持四种对话形态: 纯对话 / 本地工具 / MCP 工具 / RAG 知识库增强(可叠加图谱增强)。上下文自动携带最近 10 轮(`MAX_ROUNDS=10`)。

| 接口 | 方法 | 说明 |
| --- | --- | --- |
| `/api/chat` | POST | 新建会话, 默认标题"新会话" |
| `/api/chat/list` | GET | 当前用户会话列表 |
| `/api/chat/{sessionId}/messages` | GET | 会话全部消息历史 |
| `/api/chat/{sessionId}/ask` | POST | 提问(非流式), 返回回答+账单 |
| `/api/chat/{sessionId}/stream` | POST | 提问(SSE 流式) |
| `/api/chat/{sessionId}` | DELETE | 删除会话(级联删消息) |

**AskBody 请求体(ask / stream 通用)**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| content | string | 是 | 用户问题, 1~8000 字 |
| temperature | float | 否 | 采样温度 0~2, 不传走服务层默认 |
| useTools | bool | 否 | 旧版工具开关(兼容字段) |
| toolMode | string | 否 | `none` 纯对话 / `local` 本地工具 / `mcp` MCP 工具; 未传时由 useTools 推算 |
| kbId | int | 否 | 知识库 ID; **传了就走 RAG 增强, 优先级高于 toolMode** |
| useGraph | bool | 否 | 是否叠加图谱增强(需 kbId) |

**会话出参**

```json
{ "id": 1, "title": "新会话", "userId": 2, "createAt": "...", "updateAt": "..." }
```

首条消息自动把标题改成问题前 20 字(`_auto_title`)。

**消息出参**

```json
{ "id": 31, "role": "user", "content": "...", "tokens": null }
```

### SSE 流式帧协议(`​/api/chat/{sessionId}/stream`)

响应 `Content-Type: text/event-stream`, 每帧 `data: {json}\n\n`。四种子模式共用一套帧类型:

| 帧 | 载荷 | 说明 |
| --- | --- | --- |
| `rewrite` | 改写后的检索问题 | RAG 模式且确实发生查询改写时才发 |
| `graph` | 图谱三元组线索 | 开了图谱增强且图上有命中才发 |
| `references` | 引用来源列表 | RAG 模式第一帧(先于回答流) |
| `delta` | 增量文本 | 打字机 |
| `tool` | `{name, args, result, source?}` | 工具实况(local/mcp 模式; `source` 标工具来自 MCP) |
| `done` | `{done:true, usage, }` | 结束帧(消息已完整落库, 含 token 账单) |
| `error` | 错误信息 | 断流/熔断/LLM 故障 |

```
data: {"references":[{"chunkId":1,"content":"...","score":0.83}]}
data: {"delta":"您好"}
data: {"tool":{"name":"get_current_time","args":{"timezone":"Asia/Shanghai"},"result":"...","source":"mcp"}}
data: {"done":true,"usage":{"input_tokens":120,"output_tokens":35,"total_tokens":155,"thinking_tokens":0}}
```

- 客户端中途断开(停止按钮/关页面): 服务端捕获 `GeneratorExit`, **已生成的半截内容照样落库**(标记中断), 安静退出。
- 服务器侧断流: 发 `error` 帧并保留部分回答。

---

## 四、智能抽取模块(`/api/extract`)

模板管理 + 抽取执行。模板 = 场景提示词 + JSON Schema 文本(运行时动态编译为 Pydantic 类)+ few-shot 示例; 内置四个种子场景: 简历(resume)/商品评论(comment)/合同要点(contract)/会议纪要(minutes)。

| 接口 | 方法 | 说明 |
| --- | --- | --- |
| `/api/extract/template` | POST | 新建模板(Schema 合法性校验, 场景重复拒收) |
| `/api/extract/template` | GET | 模板分页列表, 参数 `pageNum`/`pageSize`/`scene` |
| `/api/extract/template/{templateId}` | GET | 模板详情(编辑器回显) |
| `/api/extract/template/{templateId}` | PUT | 编辑模板(Schema 重新校验, 版本号自增) |
| `/api/extract/template/{templateId}/toggle` | PUT | 启用/停用翻转 |
| `/api/extract/template/{templateId}/trial` | POST | 试跑(停用也能试, 结果不落库) |
| `/api/extract/run` | POST | 正式抽取(只跑启用模板, 单条即时返回) |
| `/api/extract/template/seed` | POST | 内置四场景种子导入(可重复调用, 已存在跳过) |

**TemplateCreate 请求体**: `name`(1~64)/`scene`(1~32, 全库唯一)/`systemPrompt`(必填)/`schemaJson`(JSON Schema 文本)/`example`(few-shot)。
**TrialBody / RunBody**: `text`(1~8000 字); RunBody 另需 `templateId`。

**抽取结果出参(五段管线结果)**

```json
{
  "status": "valid",
  "data": { "name": "张三", "education": "本科", "skills": ["Python"], "years": 5 },
  "missing": [],
  "raw_content": "模型原始输出",
  "usage": { "input_tokens": 800, "output_tokens": 120, "total_tokens": 920, "thinking_tokens": 0 },
  "elapsed_ms": 2350,
  "trace": ["主调用: finish=stop, parsed=成功"]
}
```

| 字段 | 说明 |
| --- | --- |
| status | 定档: `valid` 一次过 / `repaired` 防线救回 / `failed` 全失败 |
| data | 抽取结果 dict; failed 为 null |
| missing | 值为 null 的字段清单(人工补录依据) |
| usage | 全程账单(主调用 + 可能的一次修复调用, 合并成一张发票) |
| trace | 证据链: 每段关键决策留痕 |

> 网络故障(`LLMServiceError`)不算 failed——那是系统故障, 原样上抛(503)。

---

## 五、RAG 知识库模块(`/api/rag`)

知识库 / 文档 / 知识块三级管理, pgvector 1024 维向量列; 同一知识块可再抽取实体关系建知识图谱。

| 接口 | 方法 | 说明 |
| --- | --- | --- |
| `/api/rag/kb` | POST | 新建知识库 |
| `/api/rag/kb` | GET | 知识库列表(附 docCount / chunkCount 统计) |
| `/api/rag/kb/{kbId}` | GET | 知识库详情 |
| `/api/rag/kb/{kbId}` | PUT | 编辑(改切分参数只影响之后上传的文档) |
| `/api/rag/kb/{kbId}` | DELETE | 删除(级联清掉文档/知识块/盘上文件) |
| `/api/rag/kb/{kbId}/doc` | POST | 上传文档(multipart `file`, ≤10MB; 解析→切分→向量化, 同步入库) |
| `/api/rag/kb/{kbId}/doc` | GET | 文档列表 |
| `/api/rag/doc/{docId}` | DELETE | 删除文档(连块带文件一起清) |
| `/api/rag/kb/{kbId}/retrieve` | POST | 检索测试 |
| `/api/rag/kb/{kbId}/graph/build` | POST | 构建知识图谱(大模型抽取实体/关系入 node/edge 表) |
| `/api/rag/kb/{kbId}/graph` | GET | 图谱视图(nodes + edges) |
| `/api/rag/kb/{kbId}/graph` | DELETE | 清空图谱 |

**KBCreate 请求体**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| name | string | 是 | 1~64 字, 全库唯一 |
| description | string | 否 | ≤500 字 |
| chunkSize | int | 否 | 切块长度 100~2000, 默认 500 |
| chunkOverlap | int | 否 | 相邻块重叠 0~500, 默认 50 |

**RetrieveBody 请求体(检索测试)**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| query | string | 是 | 检索问题 1~500 字 |
| topK | int | 否 | 1~10, 默认 4 |
| strategy | string | 否 | `vector`(默认)/ `hybrid` / `hybrid_rerank` / `graph` |
| hyde | bool | 否 | HyDE: 先让 LLM 编"假设答案", 拿假设答案的向量去检索 |

**检索策略说明**

| 策略 | 链路 |
| --- | --- |
| vector | 问题向量化 → pgvector 余弦近邻 |
| hybrid | 向量路 + 关键词路双路召回 |
| hybrid_rerank | 混合路捞 **20 条候选** → gte-rerank-v2 精排取前 topK; 精排失败自动降级回 hybrid 榜单 |
| graph | 实体识别 → 图谱"顺藤摸瓜"三元组线索 |

**文档出参状态**: `0` 解析中 / `1` 向量化中 / `2` 就绪 / `3` 失败(带 `errorMsg`)。

---

## 六、智能体模块

四个引擎全部 **SSE 流式执行 + 任务落库 + 历史回看**, 统一记录状态、token 总账、耗时与执行实录(transcript 快照)。

### 6.1 单智能体(`/api/agent`)

| 接口 | 说明 |
| --- | --- |
| `GET /api/agent/tasks` | 任务历史列表 |
| `POST /api/agent/run` | 流式执行(先建 running 任务再开流) |

**RunAgentBody**: `task`(1~2000 字)/`temperature`(可选)。

流程: 规划器出计划单 → 执行器逐步执行 → 失败自动重规划剩余计划 → 流式汇总报告。

**SSE 帧**: `plan{goal,steps[]}` → `stepStart{stepNo}` → `stepDone{stepNo,ok,result,elapsedMs}` → `replan{reason,steps}` → `delta` → `done{done:true,taskId,usage,elapsedMs}` → `error`。

计划单步骤: `{stepNo, description, toolName?, toolArgs, reason}`。

### 6.2 多智能体团队(`/api/team`)

| 接口 | 说明 |
| --- | --- |
| `GET /api/team/tasks` | 团队任务历史 |
| `POST /api/team/run` | 流式执行 |

**RunTeamBody**: `task` / `temperature`。流程: 调度员智能体派单 → 专职工人智能体执行并汇报 → 循环直到数据齐 → 撰写员生成报告。

**SSE 帧**: `team{workers[]}` → `route{roundNo,next,instruction}` → `member{roundNo,worker,content,trace,elapsedMs}` → `delta` → `done{taskId,usage,elapsedMs}` → `error`。

### 6.3 Harness 智能体运行时(`/api/harness`)— LangGraph 有状态图

| 接口 | 说明 |
| --- | --- |
| `GET /api/harness/tasks` | 任务历史(含 `threadId` 存档卡号) |
| `POST /api/harness/run` | 首发开档: 建 running 单 → 开 StateGraph 执行 |
| `POST /api/harness/approve` | 审批: `taskId` / `approved` / `reason`(拒绝时原话转告模型); 图从 `interrupt` 闸门用 Command(resume) 复活 |
| `POST /api/harness/resume` | 断点续跑: 凭 thread_id 翻 SQLite 检查点; 只救 `running` / `waiting_approval` 状态的单 |

**SSE 帧协议(九种)**

| 帧 | 载荷 | 说明 |
| --- | --- | --- |
| `harness` | `tools[]`(带 sensitive 敏感标记) | 首帧, 前端画工具条 |
| `agent` | `roundNo` | 新一轮思考 |
| `tool` | `roundNo, name, args, result, sensitive` | 工具实况 |
| `approval` | `roundNo, toolCalls` | 图停在闸门, 前端亮审批卡 |
| `approvalDone` | `roundNo, approved, reason` | 人的决定已生效 |
| `delta` | 增量文本 | 打字机 |
| `waiting` | `taskId, usage, elapsedMs` | 流到此为止, 任务停审批闸门(检查点已存档) |
| `done` | `taskId, usage, elapsedMs` | 交账(先落库再发) |
| `error` | 错误信息 | 断流/熔断 |

**内置熔断**: 全图超级步上限 `MAX_SUPER_STEPS=24`(agent+tools 各算 1 步, 约 11 轮点菜), 防工具调用死循环。
**敏感工具**: `send_notice`(发布公告)标记为敏感, 执行前强制走 `interrupt` 人工审批。
**续跑语义**: 客户端断开时**故意不落 failed**——任务大概率停在审批闸门, 检查点已存档, 前端历史里点"继续执行"凭 thread_id 救回。

### 6.4 AgenticRAG 智能检索(`/api/agentic-rag`)

| 接口 | 说明 |
| --- | --- |
| `GET /api/agentic-rag/tasks` | 检索历史 |
| `POST /api/agentic-rag/run` | 流式执行 |

**RunAgenticRagBody**: `question`(1~2000)/`kbIds`(可空, 空表示由智能体自动选库)。

流程(LangGraph): 分析问题 → 多知识库检索 → 评估资料充分性 → 不足则改写查询再次检索 → 生成带引用回答。

**SSE 帧**: `meta{kbs,auto}` → `analyze{needRetrieval,kbNames,query}` → `retrieve{roundNo,query,items}` → `grade{roundNo,sufficient,missing}` → `rewrite{roundNo,query}` → `delta` → `done` → `error`。

### 6.5 本地工具与 MCP 工具

对话 `toolMode=local` 走进程内工具表; `toolMode=mcp` 由后端以**子进程**拉起 `mcp_servers/tools_server.py`(fastmcp), 连接后动态发现工具菜单:

| 工具 | 说明 | 敏感 |
| --- | --- | --- |
| `get_current_time` | 指定时区当前时间(含星期) | 否 |
| `calculator` | 数学表达式安全求值(AST 白名单, 乘方指数上限 64 防炸弹) | 否 |
| `get_weather` | 天气查询 | 否 |
| `send_notice` | 发布公告 | **是**(Harness 中需人工审批) |

加/换工具只改 MCP 服务器文件, 后端零改动(即插即用)。

---

## 七、联网应用模块

### 7.1 AI 搜索(`/api/search`)

| 接口 | 说明 |
| --- | --- |
| `GET /api/search/tasks` | 搜索历史 |
| `POST /api/search/run` | 流式执行 |

**RunSearchBody**: `question`(1~2000)。流程: 理解问题(是否需要搜索/搜索词/时效窗口) → 联网搜索 → 精读网页 → 生成带引用回答。

**SSE 帧**: `understand{needSearch,query,freshDays,reason}` → `search{query,items}` → `read{items}` → `delta` → `done` → `error`。

### 7.2 DeepResearch 深度研究(`/api/research`)

| 接口 | 说明 |
| --- | --- |
| `GET /api/research/tasks` | 研究报告历史 |
| `POST /api/research/run` | 流式执行 |

**RunResearchBody**: `topic`(2~500)。流程: 研究规划(标题+章节大纲) → 按节采集 → 缺口反思补充采集 → 分节写作 → 全文组装。

**SSE 帧**: `plan{title,sections[]}` → `collect{roundNo,sectionNo,sectionTitle,queries,items}` → `read{roundNo,sectionNo,items}` → `reflect{roundNo,gaps,reason}` → `write{sectionNo,title}` → `delta{sectionNo,content}`(按章节拼接) → `done{taskId,report,citations,usage,elapsedMs}` → `error`。

> `done` 帧带报告全文与引用列表, 前端无需再拉一次历史。任务状态: `planning / collecting / writing / done / failed`。

---

## 八、多模态模块

### 8.1 图像工坊(`/api/image`)

| 接口 | 方法 | 说明 |
| --- | --- | --- |
| `/api/image/upload` | POST | 上传图片(multipart `file`, ≤10MB; 真伪校验+缩略图+入库) |
| `/api/image/assets` | GET | 资产分页列表, 参数 `pageNum`/`pageSize`/`assetType`(upload/generated) |
| `/api/image/understand` | POST | 看图问答 |
| `/api/image/generate` | POST | 文生图(百炼 wan2.6-t2i; 先落 pending 返回任务, 生成在 BackgroundTasks 后台执行) |
| `/api/image/tasks` | GET | 生成任务分页列表 |
| `/api/image/tasks/{taskId}` | GET | 任务详情(轮询用, 只能查自己的) |

**UnderstandImageBody**: `assetId` / `question`(1~1000)/ `detail`(`low` 省 token / `original` 保留原图)。

**GenerateImageBody**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| prompt | string | 是 | 正向提示词 1~2000 |
| size | string | 否 | 输出尺寸"宽*高", 默认 `1280*1280` |
| negativePrompt | string | 否 | 反向提示词 ≤500 |
| seed | int | 否 | 0~2147483647 |
| watermark / promptExtend | bool | 否 | 均默认关闭 |

### 8.2 语音工坊(`/api/audio`)

| 接口 | 方法 | 说明 |
| --- | --- | --- |
| `/api/audio/upload` | POST | 上传音频(PyAV 解码任意常见格式 → 16k 单声道 16 位 WAV 归一化, 原始文件与 WAV 双份落盘) |
| `/api/audio/assets` | GET | 音频资产分页列表 |
| `/api/audio/transcribe` | POST | 发起转写任务(切片 → DeepSeek ASR → 拼接全文, 后台执行) |
| `/api/audio/synthesize` | POST | 发起合成任务(DeepSeek TTS, 长文分段拼接) |
| `/api/audio/tasks` | GET | 语音任务分页列表, 参数 `taskType`(asr/tts) |
| `/api/audio/tasks/{taskId}` | GET | 任务详情(轮询用) |
| `/api/audio/minutes` | POST | 依据已完成的转写任务生成会议纪要, 回填 `result.minutes` |
| `WS /api/audio/tts/stream` | WebSocket | 流式朗读 |

**TranscribeBody**: `assetId`。
**SynthesizeBody**: `text`(1~10000)/ `voiceId`(`stella` / `tide`)。
**MinutesBody**: `taskId`(已完成的转写任务)。

**WebSocket 流式朗读协议**

- 连接: `ws://localhost:8080/api/audio/tts/stream?token={jwt}&voiceId=stella`; token 校验失败以 `1008` 关闭。
- 客户端先发一条 JSON: `{"text": "要朗读的文本"}`。
- 服务端逐块下发**二进制 PCM 帧**(24kHz), 合成完发 `{"event":"finish","code":"success"}`; 出错发 `{"event":"error","message":"..."}`。

---

## 九、网页机器人 Computer Use(`/api/cu`)

| 接口 | 方法 | 说明 |
| --- | --- | --- |
| `/api/cu/meta` | GET | 运行元信息: 演示凭据是否就绪 / 默认起始地址 / 视口 / 最大轮数 / 危险词清单(**绝不回真实账号密码**) |
| `/api/cu/tasks` | POST | 发起任务: 建单立刻返回, 计划与浏览器执行在后台线程, 前端轮询看进度 |
| `/api/cu/tasks` | GET | 任务分页列表(只回任务头) |
| `/api/cu/tasks/{taskId}` | GET | 任务详情 = 任务头 + 完整步骤时间线 |
| `/api/cu/tasks/{taskId}/approve` | POST | 审批危险动作: 进程内闸门直接唤醒执行线程; 服务重启过则落库并启动续跑段补执行 |
| `/api/cu/tasks/{taskId}/resume` | POST | 续跑: 从库里的 `lastUrl` + `storageState` 接着跑; 等待审批的任务必须先走 approve |

**StartCuTaskBody**

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| goal | string | 是 | 目标 1~1000 字(自动 strip) |
| startUrl | string | 否 | 起始地址, **只放行 http/https**(防 `file://` 读本机文件), ≤500 字; 不传用默认登录页 |

**ApproveCuBody**: `approved`(true 放行 / false 拒绝并结束任务)/ `reason`(≤500, 拒绝时写进步骤记录)。

**任务出参(任务头)**: `id, goal, startUrl, status, plan, result, errorMsg, tokens, elapsedMs, currentStep, lastUrl, lastScreenshot, resumeCount, createdAt`。

**步骤出参(时间线一格)**: `id, taskId, seq, roundNo, kind, status, title, detail, action, targetName, targetX, targetY, inputText(脱敏,只有***或占位符), danger, screenshotPath, pageUrl, pageTitle, changed, diffRatio, durationMs, errorMsg, createdAt`。

**执行流水线**: 计划 → Playwright 打开页面(Edge 优先, 失败回退 Chromium; 固定视口 1440×900, 截图坐标即鼠标坐标)→ 截图 → 视觉模型定位元素 → 决策下一步 → 危险动作(模型自称 + 关键词双保险判定)→ 人工审批 → 执行点击/填写 → 页面差异验证 → 循环直到达成目标或 12 轮上限。

**运行参数(.env / 默认值)**: 视口 1440×900; 最大轮数 12; 动作后等待 1500ms; 审批超时 1800 秒; 并发任务上限 2; 登录态(cookie/localStorage)持久化到公开目录之外的 `.cu_state`。

---

## 十、数据模型与枚举

### 10.1 数据表(25 张)

| 域 | 表 |
| --- | --- |
| 权限 | `user`、`user_role`、`role`、`role_menu`、`menu` |
| 对话 | `chat_session`、`chat_message` |
| RAG/图谱 | `knowledge_base`、`knowledge_doc`、`knowledge_chunk`(1024 维向量列)、`graph_node`、`graph_edge` |
| 抽取 | `extract_template`(含版本号/启停) |
| 智能体任务 | `agent_task`、`team_task`、`harness_task`(含 thread_id)、`agentic_rag_task`、`search_task`、`research_report` |
| 图像 | `image_asset`、`image_task` |
| 语音 | `audio_asset`、`audio_task` |
| 网页机器人 | `cu_task`、`cu_step` |

### 10.2 枚举值

| 名称 | 取值 | 说明 |
| --- | --- | --- |
| 菜单类型 menuType | M / C | M 目录, C 菜单 |
| 文档状态 status | 0 / 1 / 2 / 3 | 0 解析中, 1 向量化中, 2 就绪, 3 失败 |
| 检索策略 strategy | vector / hybrid / hybrid_rerank / graph | 检索测试与问答共用 |
| 引擎任务状态 | running / done / failed | agent/team/agentic_rag/search |
| Harness 状态 | running / **waiting_approval** / done / failed | waiting_approval = 停在审批闸门 |
| 研究状态 | planning / collecting / writing / done / failed | DeepResearch 专用 |
| 工具模式 toolMode | none / local / mcp | 对话四形态(加 kbId 为 RAG 形态) |
| 音色 voiceId | stella / tide | TTS |
| 任务类型 taskType | asr / tts; generate(图像) | 语音与图像任务 |
| 资产类型 assetType | upload / generated | 图像/音频资产 |

### 10.3 限制速查

| 项目 | 限制 |
| --- | --- |
| 对话内容 | 1~8000 字; 上下文最近 10 轮 |
| Agent/Team 任务描述 | 1~2000 字 |
| 搜索/智能检索问题 | 1~2000 字; 研究主题 2~500 字 |
| 知识库 | 名称 1~64 唯一; 切块 100~2000(默认 500); 重叠 0~500(默认 50) |
| 文档上传 | ≤10MB; 检索问题 ≤500 字, topK 1~10 |
| 抽取 | 文本 1~8000; 模板名 ≤64, 场景 ≤32 唯一 |
| 图片 | 上传 ≤10MB; 提示词 ≤2000; 反向提示词 ≤500; 缩略图最长边 512px |
| 语音 | TTS 文本 ≤10000; 会话标题取问题前 20 字 |
| CU | 目标 ≤1000; URL 仅 http/https; ≤12 轮; 审批超时 1800s; 并发 ≤2 |
| Harness | 超级步上限 24; 审批理由 ≤500 |
| Embedding | text-embedding-v4, 1024 维, 单批 10 条 |
| Rerank | gte-rerank-v2, 候选池 20 条 |
| token 有效期 | 默认 3000 分钟(.env 可配) |

---

## 附录: 典型调用链路

**对话(RAG 流式)**

```
Vue fetch ──POST /api/chat/{id}/stream {content, kbId}──▶ FastAPI
  校验归属 → 查改写 → 检索(含图谱线索) → 发 references 帧
  ──▶ llm_client.chat_stream(DeepSeek) → 逐帧 delta → done 前落库消息+账单
```

**Harness 审批与续跑**

```
POST /api/harness/run ──▶ SqliteSaver 发检查点(thread_id 落库)
  敏感工具 send_notice ──interrupt──▶ 发 approval 帧 → 任务停 waiting_approval
POST /api/harness/approve {approved} ──▶ Command(resume) 图从闸门复活
  服务重启后: POST /api/harness/resume 凭 thread_id 翻检查点接着跑
```

**知识库从上传到可检索**

```
POST /api/rag/kb/{id}/doc ──▶ 解析 → 切分(chunkSize/Overlap) → embedding(批10) → pgvector 入库
POST /api/rag/kb/{id}/graph/build ──▶ LLM 抽实体/关系 → node/edge 表
POST /api/rag/kb/{id}/retrieve {strategy:hybrid_rerank} ──▶ 双路召回20条 → rerank精排
```

**网页机器人**

```
POST /api/cu/tasks {goal, startUrl} ──▶ 建单即返, 后台线程执行
GET /api/cu/tasks/{id} 轮询 ──▶ 计划/截图/步骤时间线
危险动作 ──▶ POST /api/cu/tasks/{id}/approve ──▶ 进程内闸门唤醒 / 重启后补执行
```

**认证链路**

```
POST /login ──▶ 返回 token(JWT HS256, user_key 声明)
所有请求携带 Authorization: Bearer {token} ──▶ get_current_user 校验签名+毫秒过期时间
WebSocket /api/audio/tts/stream?token=xxx ──▶ 握手时手动校验
```
