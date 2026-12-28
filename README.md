# AI 智能体全栈平台 — 项目介绍文档

> 一个基于 **FastAPI + Vue3 + LangGraph** 的企业级 AI 智能体全栈平台，涵盖 RBAC 权限系统、多轮对话、RAG 知识库、单/多智能体、Agentic RAG、AI 搜索、深度研究、图像/语音多模态与 Computer Use 网页机器人共 **17 个业务模块**。

---

## 1. 项目概览

| 项目 | 说明 |
| --- | --- |
| 后端 | Python 3.x + FastAPI 0.141 + SQLAlchemy 2.0 + Pydantic v2 |
| 前端 | Vue 3.5 + Vite 7 + Element Plus + Pinia + ECharts |
| 数据库 | PostgreSQL + pgvector 向量扩展 |
| 智能体框架 | LangChain 1.4 + LangGraph 1.2（StateGraph / Checkpoint / interrupt） |
| 大模型 | DeepSeek（对话/结构化抽取/ASR/TTS）+ 阿里云百炼（Embedding / Rerank / 文生图 / 视觉理解） |
| 认证 | JWT 令牌 + BCrypt 密码加密 + 基于角色的动态菜单路由 |
| 实时通信 | SSE 流式输出（对话/智能体）+ WebSocket（语音流式朗读） |
| 浏览器自动化 | Playwright（Computer Use 网页机器人） |

---

## 2. 功能模块全景

### 2.1 系统基础（RBAC 权限体系）

- **登录认证**（`login`）：JWT 令牌签发/校验，令牌内嵌用户信息与过期时间
- **用户管理**（`user`）：用户 CRUD、BCrypt 密码加密、用户-角色关联
- **角色管理**（`role`）：角色 CRUD、角色-菜单授权
- **菜单管理**（`menu`）：菜单树 CRUD，后端下发动态路由，前端按角色渲染侧边栏
- **个人中心**（`profile`）：头像上传，挂载 `/profile` 静态资源

### 2.2 AI 能力模块

| 模块 | 路由 | 核心能力 |
| --- | --- | --- |
| **多轮对话** | `chat` | 会话/消息双表管理、会话自动命名、SSE 流式回答 |
| **智能抽取** | `extract` | 模板管理（JSON Schema 动态编译为 Pydantic 类）、五段抽取管线、三级定档（valid / repaired / failed） |
| **RAG 知识库** | `rag` | 知识库/文档/知识块三级管理、PDF 解析与分块、pgvector 向量检索、**四种检索策略**：向量 / 混合 / 混合+重排 / 知识图谱 |
| **单智能体** | `agent` | 规划器出计划单 → 执行器逐步执行 → 失败自动重规划 → 流式输出报告 |
| **多智能体团队** | `team` | 调度员智能体派单 → 专职工人智能体执行汇报 → 循环直到数据齐全 → 撰写员生成报告 |
| **智能体运行时** | `harness` | LangGraph StateGraph 工具调用循环、SqliteSaver 断点续跑、`interrupt` 人工审批、超级步熔断防死循环 |
| **Agentic RAG** | `agentic_rag` | 分析问题 → 多知识库检索 → 评估资料充分性 → 不足则改写查询再检索 → 生成带引用回答 |
| **AI 搜索** | `search` | 理解问题 → 联网搜索 → 精读网页 → 生成带引用回答 |
| **深度研究** | `research` | 研究规划 → 按节采集 → 缺口反思补充采集 → 分节写作 → 全文组装为长报告 |
| **图像** | `image` | 图片上传校验/缩略图、百炼 wan2.6 文生图、deepseek-flash 图片理解（VL） |
| **语音** | `audio` | PyAV 解码任意格式 → 16k WAV 归一化、DeepSeek ASR 转写、TTS 合成（长文分段拼接）、WebSocket 流式朗读 |
| **网页机器人** | `cu` | Computer Use：计划 → 打开浏览器 → 截图视觉识别 → 决策 → 人工审批 → 执行 → 验证，任务可落库、可续跑 |

### 2.3 MCP 工具服务器

`mcp_servers/tools_server.py` 以独立 MCP 服务器进程对外提供工具（时间/计算器/天气），由后端 MCP 客户端自动拉起子进程接入——**加换工具只改这一个文件，后端零改动**。

### 2.4 前端页面

系统管理（用户/角色/菜单/个人中心）+ 12 个 AI 应用页面（对话、知识库、抽取、智能体、团队、运行时、Agentic RAG、AI 搜索、研究台、图片画廊/理解、语音三件套、网页机器人），配套 **8 个流式渲染 composable**（`useChatStream` / `useAgentStream` / `useTeamStream` / `useHarnessStream` / `useSearchStream` / `useResearchStream` / `useAgenticRagStream` / `useAudioStream`），统一处理 SSE 接入、Markdown 渲染（marked）与代码高亮（highlight.js）。

---

## 3. 架构图

### 3.1 总体架构

```mermaid
flowchart TB
    subgraph Client["浏览器"]
        VUE["Vue3 前端<br/>(Element Plus / Pinia / 动态路由)"]
    end

    subgraph Backend["FastAPI 后端 (uvicorn)"]
        RT["Routers 路由层 ×17<br/>(认证/系统/AI 能力)"]
        SC["Schemas (Pydantic v2)<br/>入参校验/出参模型"]
        SV["Services 业务层<br/>(引擎/客户端/流水线)"]
        MW["中间件<br/>CORS / 全局异常处理 / JWT 依赖"]
    end

    subgraph Infra["数据与外部服务"]
        PG[("PostgreSQL + pgvector<br/>25 张业务表 / 向量列")]
        SQLITE[("SQLite<br/>LangGraph Checkpoint")]
        DS["DeepSeek API<br/>对话/抽取/ASR/TTS/VL"]
        BL["阿里云百炼<br/>Embedding/Rerank/文生图"]
        MCP["MCP 工具服务器<br/>(子进程拉起)"]
        PW["Playwright 浏览器<br/>(Computer Use)"]
    end

    VUE -- "HTTP / SSE / WebSocket" --> MW --> RT --> SV
    SV --> PG
    SV --> SQLITE
    SV --> DS
    SV --> BL
    SV --> MCP
    SV --> PW
```

### 3.2 分层设计与请求流

```mermaid
flowchart LR
    A["前端 request.js<br/>axios 拦截器携带 JWT"] --> B["FastAPI Router<br/>参数校验 / 依赖注入"]
    B --> C["Depends(get_db)<br/>数据库会话"]
    B --> D["TokenService<br/>JWT 解析鉴权"]
    B --> E["Service 业务层<br/>纯业务逻辑"]
    E --> F["Models (SQLAlchemy ORM)"]
    F --> G[("PostgreSQL")]
    E -- "LLM 调用" --> H["llm_client / embedding_client<br/>统一出口 + 重试"]
    B -- "SSE" --> I["StreamingResponse<br/>流式回传前端"]
```

> 设计要点：Router 只做协议与鉴权，Service 只做业务，LLM/向量/重排各自收敛为**唯一客户端入口**，全项目模型调用都走同一个出口（重试、异常翻译、账单统计集中在一处）。

### 3.3 智能体引擎体系

```mermaid
flowchart TB
    subgraph Agent["单智能体 (agent)"]
        a1["规划器 → 计划单"] --> a2["执行器逐步执行"] --> a3{"失败?"}
        a3 -- 是 --> a4["重新规划剩余计划"]
        a4 --> a2
        a3 -- 否 --> a5["流式汇总报告"]
    end

    subgraph Team["多智能体团队 (team)"]
        t1["调度员派单"] --> t2["工人智能体执行"] --> t3["汇报/循环"] --> t4["撰写员出报告"]
    end

    subgraph Harness["LangGraph 运行时 (harness)"]
        h1["StateGraph<br/>agent ⇄ tools 循环"] --> h2["SqliteSaver<br/>断点续跑"]
        h1 --> h3["interrupt<br/>人工审批"]
        h1 --> h4["超级步熔断<br/>(MAX 24 步)"]
    end
```

### 3.4 RAG 检索流水线

```mermaid
flowchart TB
    subgraph Ingest["入库流水线"]
        up["文档上传 (PDF)"] --> load["document_loader<br/>解析/清洗"] --> split["text-splitters<br/>分块"] --> emb["embedding_client<br/>1024 维向量"] --> chunk[("knowledge_chunk<br/>pgvector 列")]
        chunk --> kg["graph_builder<br/>实体关系抽取"] --> graph[("graph_node / graph_edge")]
    end

    subgraph Query["检索问答"]
        q["用户提问"] --> rw["query_rewrite<br/>查询改写"]
        rw --> st{"检索策略"}
        st -- vector --> v["向量检索<br/>pgvector L2"]
        st -- hybrid --> hy["向量 + 关键词<br/>双路召回"]
        st -- hybrid_rerank --> rr["双路召回<br/>→ gte-rerank 精排"]
        st -- graph --> gs["图谱检索<br/>三元组线索"]
        v --> gen["LLM 生成回答"]
        hy --> gen
        rr --> gen
        gs --> gen
    end
```

### 3.5 Computer Use 网页机器人

```mermaid
flowchart LR
    create["创建任务"] --> plan["LLM 生成计划"] --> open["Playwright 打开页面<br/>(Edge/Chromium 回退)"]
    open --> shot["固定视口 1440×900 截图"] --> see["VL 看图定位元素"] --> decide["LLM 决策下一步动作"]
    decide --> approve{"需要人工审批?"}
    approve -- "是" --> wait["等待审批<br/>(超时 1800s 收尾)"]
    approve -- "否" --> act["执行点击/填写"]
    wait --> act
    act --> verify["页面差异验证"] --> done{"达成目标?"}
    done -- "否" --> shot
    done -- "是" --> save["结果落库<br/>cu_task / cu_step"]
```

---

## 4. 数据库设计（25 张表）

| 领域 | 表 |
| --- | --- |
| 权限系统 | `user`、`user_role`、`role_menu`、`menu` |
| 对话 | `chat_session`、`chat_message` |
| RAG / 图谱 | `knowledge_base`、`knowledge_doc`、`knowledge_chunk`（pgvector 1024 维）、`graph_node`、`graph_edge` |
| 智能抽取 | `extract_template` |
| 智能体任务 | `agent_task`、`team_task`、`harness_task`、`agentic_rag_task`、`search_task`、`research_report` |
| 多模态 | `image_asset`、`image_task`、`audio_asset`、`audio_task` |
| 网页机器人 | `cu_task`、`cu_step`（每步截图/动作/审批全留痕） |

所有模型继承统一的 `Base(DeclarativeBase)`（`models/base.py` 单独成文件，避免循环导入），任务类表统一记录状态、耗时、token 账单与执行证据链。

---

## 5. 部署指南

### 5.1 环境要求

- Python ≥ 3.11，Node.js ≥ 18，PostgreSQL ≥ 14（需启用 pgvector 扩展）
- 外部密钥：DeepSeek API Key、阿里云百炼 API Key

### 5.2 数据库准备

```sql
CREATE DATABASE fastapi;
-- 连接后启用向量扩展（RAG 模块必需）
CREATE EXTENSION IF NOT EXISTS vector;
```

### 5.3 后端启动

```bash
# 1. 安装依赖
pip install -r requirements.txt

# 2. 配置环境变量（参照 .env.example 复制为 .env）
#    必填: DB_* / TOKEN_SECRET / DEEPSEEK_API_KEY / EMBEDDING_API_KEY
copy .env.example .env

# 3. 启动（MCP 工具服务器由后端自动以子进程拉起，无需手动启动）
uvicorn main:app --host 0.0.0.0 --port 8080

# 4. 若需网页机器人功能，先安装浏览器内核
playwright install chromium
```

启动成功后：

- 接口文档（Swagger）：`http://localhost:8080/docs`
- ReDoc：`http://localhost:8080/redoc`

### 5.4 前端启动

```bash
cd vue
npm install
npm run dev        # 开发环境，代理 /base 到后端
npm run build      # 生产构建，产物在 dist/
```

生产部署时修改 `vue/.env.production` 中 `VITE_APP_BASE_API` 为后端实际地址，构建产物交由 Nginx 托管并将 `/base` 反向代理到 FastAPI。

### 5.5 关键配置项（.env）

| 配置 | 说明 |
| --- | --- |
| `DB_HOST / DB_PORT / DB_NAME / DB_USER / DB_PASSWORD` | PostgreSQL 连接信息 |
| `SERVER_PORT` | 后端端口（默认 8080） |
| `TOKEN_HEADER / TOKEN_SECRET / TOKEN_EXPIRE_TIME` | JWT 字段名 / 密钥 / 有效期（分钟） |
| `DEEPSEEK_API_KEY / DEEPSEEK_BASE_URL` | DeepSeek 对话/抽取/ASR/TTS/VL |
| `EMBEDDING_API_KEY / EMBEDDING_MODEL` | 百炼向量模型（text-embedding-v4，1024 维） |
| `RERANK_MODEL` | 百炼 gte-rerank 精排模型 |
| `CU_DEMO_USERNAME / CU_DEMO_PASSWORD` | 网页机器人演示账号（仅存于 .env，代码与日志全程脱敏） |

---

## 6. 技术亮点

### 6.1 统一的模型接入层
`llm_client` / `embedding_client` / `rerank_client` 是全项目唯一的 LLM/向量/重排出口：网络级重试、异常翻译（`LLMServiceError` 区分"模型答错"与"系统故障"）、token 账单与耗时统计全部收敛在一处，任何一个模块的调用行为可预测、可审计。

### 6.2 五段抽取管线 + 三级定档
智能抽取把"文本+模板 → 结果"拆为组装提示词 → 结构化调用 → 解析 → `robust_parse` 兜底修复 → 结果定档五段；一次抽取可能产生两笔账单（主调用 + 修复调用），按 valid / repaired / failed 三档定档并全程留 `trace` 证据链。模板的 JSON Schema 文本可在运行时动态编译为 Pydantic 类（`compile_schema`），新场景零代码上线。

### 6.3 四策略可插拔检索
RAG 问答支持向量、混合（向量+关键词双路）、混合+重排（gte-rerank 二段精排）、图谱（实体三元组线索）四种策略，前端检索抽屉一键切换；入库时同一知识块同时生成向量与知识图谱两套索引。

### 6.4 LangGraph 工程化运行时
- **harness**：StateGraph 工具循环 + SqliteSaver 检查点（断点续跑）+ `interrupt` 人工审批 + 超级步熔断（MAX_SUPER_STEPS=24，防点菜死循环）
- **agentic_rag / team / research**：检索质量自评反思改写、调度员-工人多角色分工、分节采集-缺口反思-分节写作的研究编排，全部基于 LangGraph `get_stream_writer` 实现细粒度流式回传

### 6.5 Computer Use 全链路闭环
计划 → 截图 → VL 定位 → 决策 → **人工审批门** → 执行 → 页面差异验证的完整闭环；固定视口保证模型回报坐标可直接映射鼠标坐标；浏览器登录态（cookie/localStorage）持久化到公开目录之外实现免重复登录；并发上限（默认 2）+ 审批超时（1800s）防止浏览器线程堆积；每一步截图、动作、审批意见落库，任务可随时续跑。

### 6.6 前端流式体验工程化
8 个流式 composable 把 SSE 解析、分片缓冲、Markdown 渲染、代码高亮封装成统一范式，12 个 AI 页面接入成本极低；动态路由 + 菜单树按角色下发，权限粒度到按钮级菜单。

### 6.7 安全与健壮性细节
- 密码 BCrypt 加密；WebSocket 连接无法走 HTTP Bearer，在握手时手动校验 query token
- 数据库连接 `pool_pre_ping` + `pool_recycle` 防断连；`autocommit/autoflush` 关闭保证事务安全
- 演示凭据只进 `.env`，代码、日志、数据库全程脱敏
- CORS 使用正则 + `allow_credentials` 组合，预检缓存 1800 秒

---

## 7. 目录结构

```
fastapi/
├── main.py               # 应用入口：路由注册 / CORS / 静态挂载 / lifespan
├── constants.py          # 全局常量
├── core/                 # 配置 / JWT / 鉴权依赖 / 全局异常 / 日志
├── db/                   # SQLAlchemy 引擎与会话工厂
├── models/               # 25 张表的 ORM（base.py 统一 Base 防循环导入）
├── schemas/              # Pydantic 出入参模型
├── routers/              # 17 个业务路由
├── services/             # 业务引擎与统一客户端（核心代码所在地）
├── utils/                # 分页 / 密码加密 / 容错 JSON 解析
├── mcp_servers/          # MCP 工具服务器（子进程独立运行）
├── sql/                  # 建表脚本
└── vue/                  # Vue3 前端（api / composables / stores / views）
```

---

*文档生成于 2026-12，随项目完结交付。*
