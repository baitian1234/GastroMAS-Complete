# GastroAgent 真实图谱 Agent 全量接入设计

## 1. 目标与完成标准

本次工作把当前只依赖合成场景的网页版和原生微信小程序，完整接入可独立运行的 GastroMAS 图谱 Agent 后端。默认业务链路不再读取前端假病例，也不会用固定分析结果冒充真实推理。

完成后的系统必须同时满足：

1. 患者能够创建匿名导诊、逐题保存、提交、查看患者安全投影，并在刷新、重启或网络中断后恢复。
2. 医生能够通过访问口令登录，查看真实候诊队列、完整图谱分析、开始接诊、自动保存、完成接诊和保存修订。
3. 后端使用真实的三层图谱：348 个节点、1599 条边和 2591 条知识文档。
4. 真正的多 Agent 模式执行 Evidence Agent → Mechanism Agent → Diagnosis Agent → Critic Agent，不把确定性 `full` 基线称为 LLM Agent。
5. 重新构建非空本地知识检索索引；索引缺失、数量异常或版本不一致时 readiness 必须失败，不能返回空检索后继续伪装成功。
6. 多 Agent 模式缺少模型密钥、外部 LLM 未明确启用或模型响应不合法时，任务明确失败，不静默退化到固定假数据或规则结果。
7. 患者端永远只得到科室、紧急程度、下一步行动、准备事项和安全提醒；诊断候选、机制、图谱路径、模型原始响应只对授权医生或后端审计可见。
8. 不读取或上传 `data 2`、医院病例、DOCX/OCR、医学影像和既有实验患者数据。系统只处理用户在新客户端主动填写的内容与公开/教材构建的 KG 资产。

## 2. 方案比较与最终选择

### 方案 A：前端直接调用实验脚本

让客户端或一个薄壳进程直接运行 `experiments/scripts/run_experiment.py`。优点是改动少；缺点是脚本面向批量实验文件，包含评测、命令行、硬编码旧路径和静默空检索，不具备鉴权、并发、幂等、持久化与患者/医生投影隔离。否决。

### 方案 B：后端依赖本机旧 checkout

新服务通过绝对路径导入另一个本机 GastroMAS checkout。优点是无需复制核心；缺点是 GitHub 仓库无法独立运行，机器迁移即失效，且容易越界读取实验与病例目录。否决。

### 方案 C：抽取真实推理核心并建立独立服务（采用）

在 `GastroAgent/backend` 中保留经过实验验证的 KG 匹配、路径评分和四阶段 Prompt 逻辑，复制只读的 merged KG 资产，新增可验证的本地检索索引、FastAPI 服务、SQLite 事务仓库、后台任务执行器与双端 API adapter。该方案改动较大，但能够独立运行、测试和部署，且能明确安全边界。

## 3. 总体架构

```text
React Web ───────────────┐
                        ├── HTTPS /api/v1 ── FastAPI
WeChat Mini Program ────┘                     │
                                              ├── Auth / rate and size limits
                                              ├── Case service + projections
                                              ├── SQLite repository
                                              ├── Persistent analysis job worker
                                              └── GastroMAS runtime
                                                   ├── Safety gate
                                                   ├── 348-node / 1599-edge KG
                                                   ├── 2591-doc local hash index
                                                   ├── Evidence Agent
                                                   ├── Mechanism Agent
                                                   ├── Diagnosis Agent
                                                   └── Critic Agent
```

后端是唯一可信状态源。网页版鉴权使用同源 `HttpOnly; Secure; SameSite=Lax` cookie 和 CSRF token，浏览器 `localStorage` 只保存匿名 case id、当前问题 id、ETag 和操作幂等键，不保存 bearer token、患者回答或医生分析。微信小程序因平台 cookie/跨域限制，在微信本地存储中保存短期 patient/doctor bearer token、case/job id、未成功同步的编辑草稿和 API 配置，不保存完整医生分析副本。

## 4. 后端技术栈与目录

- Python 3.12
- FastAPI + Uvicorn
- Pydantic v2
- SQLite（标准库 `sqlite3`，显式事务与 WAL）
- NumPy 字符 n-gram 哈希向量索引
- HTTPX/OpenAI-compatible JSON API 客户端
- Pytest + FastAPI TestClient

目录职责：

```text
backend/
├── pyproject.toml
├── .env.example
├── data/kg/                       # 只读 merged KG 资产
├── scripts/build_knowledge_index.py
├── gastromas_api/
│   ├── config.py                  # 环境配置与启动校验
│   ├── contracts.py               # API、领域和投影模型
│   ├── security.py                # patient token、doctor session、脱敏
│   ├── repository.py              # SQLite schema 与事务 CRUD
│   ├── service.py                 # 状态机、幂等与投影
│   ├── worker.py                  # 可恢复任务队列
│   ├── main.py                    # FastAPI factory 与路由
│   └── agent/
│       ├── engine.py              # 经验证的 KG 评分与四 Agent 逻辑
│       ├── retrieval.py           # 同空间索引构建与查询
│       └── runtime.py             # 分阶段执行、进度与输出归一化
└── tests/
```

## 5. 配置与运行模式

`.env.example` 只包含占位值，不提交任何密钥。

关键配置：

- `GASTROMAS_ENV=development|production`，默认 `development`。
- `GASTROMAS_AGENT_MODE=agents|kg_only`，默认 `agents`。`kg_only` 只用于离线验收和故障定位，响应中明确标记模式。
- `GASTROMAS_EXTERNAL_LLM_ENABLED=false|true`，默认 `false`。`agents` 模式只有在该值为 `true` 且密钥存在时才 ready。
- `GASTROMAS_LLM_PROVIDER=deepseek|openai_compatible`，默认 `deepseek`。
- `GASTROMAS_LLM_BASE_URL=https://api.deepseek.com`。
- `GASTROMAS_LLM_MODEL=deepseek-v4-flash`。
- `GASTROMAS_LLM_API_KEY`，必填但只从进程环境读取。
- `GASTROMAS_LLM_TIMEOUT_SECONDS=120`。
- `GASTROMAS_LLM_MAX_RETRIES=3`。
- `GASTROMAS_ANALYSIS_WORKERS=2`。
- `GASTROMAS_DOCTOR_ACCESS_CODE`，医生首次换取 session token 的口令；生产环境禁止默认值。
- `GASTROMAS_DOCTOR_DISPLAY_NAME=陈医生`。
- `GASTROMAS_PATIENT_TOKEN_TTL_HOURS=72`。
- `GASTROMAS_DOCTOR_SESSION_TTL_HOURS=8`。
- `GASTROMAS_DATABASE_PATH=backend/var/gastromas.sqlite3`。
- `GASTROMAS_KG_DIR=backend/data/kg`。
- `GASTROMAS_INDEX_DIR=backend/var/knowledge-index`。
- `GASTROMAS_ALLOWED_ORIGINS=http://127.0.0.1:5173,http://localhost:5173`。

服务不会在 `agents` 配置错误时自动改用 `kg_only`。`/health/live` 可以返回存活，`/health/ready` 会返回 503 和精确缺失项。

## 6. 真实 KG 与检索设计

复制以下只读资产，不复制病例或实验输出：

- `nodes.jsonl`
- `edges.jsonl`
- `node_index.json`
- `gastro_docs.csv`
- `graph_summary.json`

索引构建使用与现有运行器查询端一致的 1536 维字符 unigram/bigram/trigram 哈希向量。区别是文档、实体、机制社区和查询全部由同一实现重新编码，避免把 GraphRAG 的 `text-embedding-3-small` 索引与自制查询向量混用。

索引包含：

- `text_units`：2591 条 `gastro_docs.csv` 文档。
- `entities`：348 个 KG 节点，文本由名称、别名、类型、scope 和 description 组成。
- `communities`：按 Mechanism 节点生成，聚合与其相连的 Evidence 和 Decision 摘要。

构建产物包含向量矩阵、元数据 JSON 和 manifest。manifest 保存源文件 SHA-256、向量维度、三类记录数和构建版本。启动 readiness 校验：

- 图谱计数恰为 manifest 声明值；
- 三类检索集合均非空；
- query vector 维度一致；
- 源文件校验值一致；
- 一条固定中文探针至少返回一条带 title/text 的文档结果。

## 7. Agent 执行链

### 7.1 输入整理与脱敏

客户端不收集姓名、身份证、手机号和地址。后端仍对自由文本执行防御性脱敏：大陆手机号、身份证号、邮箱、住院号/门诊号/病案号和明显姓名标签会在发送外部 LLM 前替换。原始患者回答只供授权医生查看；KG、RAG 与 LLM 只接收脱敏后的 `case_text`。

`case_text` 包含年龄、性别、主要不适、持续时间、危险信号、既往史、长期用药和补充描述。最大 8000 个 Unicode 字符，单项最大 2000 字符。

### 7.2 确定性安全门

外部模型调用前检查危险信号。呕血或大量便血、晕厥或无法站立、明显呼吸困难/胸痛、意识改变等命中时，患者立即得到急诊行动建议；分析任务仍在后台继续，医生队列立刻出现该病例并标记“分析中”。LLM 结果不能降低该紧急级别。

### 7.3 四阶段推理

1. KG alias 匹配并计算 Evidence → Mechanism → Decision 路径。
2. 本地索引返回 text units、entities 和 communities。
3. Evidence Agent 输出阳性/阴性证据与缺失证据。
4. Mechanism Agent 输出机制、支持/冲突证据与不确定性。
5. Diagnosis Agent 输出诊断候选、鉴别、检查、处置、科室与 reasoning paths。
6. Critic Agent 输出 safety/reasoning/missing/conflict/overdiagnosis flags、补问和闭环动作。
7. Pydantic 严格验证并归一化；不合法响应重试，最终失败则任务状态为 `failed`。

当前研究代码并没有真正执行 Critic 返回的 `rollback_required`、`rewrite_required`、`closed_nodes` 或 `cut_edges`，因此本版本把这些字段明确作为“复核建议”，不会宣称已经完成自动回滚闭环。命中这些动作或 `can_conclude=false` 时，病例标记为 `needs_clinician_review`，患者只得到保守就医建议，医生端显示需要人工复核。

任务进度阶段固定为 `queued`、`redacting`、`retrieving`、`evidence`、`mechanism`、`diagnosis`、`critic`、`finalizing`、`succeeded|failed|cancelled`。任务中断后，服务启动时把旧 `running` 恢复为 `queued` 并按尝试次数继续。

## 8. 数据模型与状态机

核心表：

- `cases`：case id、状态、紧急程度、匿名 profile、原始/脱敏 case text、revision、创建/更新时间。
- `answers`：case id、question id、JSON value、更新时间。
- `analysis_jobs`：job id、幂等键、状态、阶段、进度、尝试次数、错误码、时间戳。
- `analyses`：规范化 Agent 输出、KG 命中、检索证据、模型/图谱/index 版本、脱敏计数。
- `consultations`：医生记录、assessment、plan、version、保存/完成时间。
- `revisions`：字段、前值、后值、医生、时间。
- `feedback`：case id、类型、评论、时间。
- `doctor_sessions`：token hash、医生显示名、过期/撤销时间。

病例状态：

```text
draft -> submitted -> analyzing -> waiting -> in_consultation -> completed
                         │
                         └-> analysis_failed -> analyzing (retry)
```

紧急病例提交后可在 Agent 完成前进入医生队列，但医生页面必须显式显示分析进行中，不能把部分结果当成完整结果。

所有写接口使用 `expected_revision` 做乐观并发控制；冲突返回 HTTP 409 和最新 revision。提交分析与完成接诊支持 `Idempotency-Key`，重复请求返回原资源。

## 9. HTTP API v1

### 系统

- `GET /api/v1/health/live`
- `GET /api/v1/health/ready`
- `GET /api/v1/meta`：API、question schema、KG、index 与 agent 版本，不返回密钥。

### 患者

- `POST /api/v1/patient/cases` → `{caseId, patientToken?, revision, status, questionnaireVersion, questions}`；Web 通过 Set-Cookie 建立会话，小程序得到 `patientToken`。
- `GET /api/v1/patient/cases/{caseId}/answers`。
- `PUT /api/v1/patient/cases/{caseId}/answers`，body 含 `answers`、`expectedRevision`。
- `POST /api/v1/patient/cases/{caseId}/submit`，必须有 `Idempotency-Key`，返回 job 与患者当前投影。
- `GET /api/v1/patient/cases/{caseId}`。
- `GET /api/v1/patient/analysis-jobs/{jobId}`。
- `POST /api/v1/patient/analysis-jobs/{jobId}/retry`。

患者接口在 Web 使用同源 HttpOnly session cookie，在小程序使用 `Authorization: Bearer <patientToken>`；token 只授权单个 case。Web mutation 还必须携带 CSRF header。

### 医生认证与工作台

- `POST /api/v1/doctor/sessions`，body `{accessCode}`，返回短期 session token 和医生信息。
- `DELETE /api/v1/doctor/sessions/current`。
- `GET /api/v1/doctor/cases?status=&urgency=`。
- `GET /api/v1/doctor/cases/{caseId}`。
- `POST /api/v1/doctor/cases/{caseId}/start`。
- `PUT /api/v1/doctor/cases/{caseId}/consultation`。
- `POST /api/v1/doctor/cases/{caseId}/complete`。
- `POST /api/v1/doctor/cases/{caseId}/revisions`。
- `POST /api/v1/doctor/cases/{caseId}/feedback`。

所有错误使用 `{error: {code, message, retryable, requestId, details?}}`。日志只记录 request id、case id、job id、阶段、耗时和错误类别，不记录病例文本、回答、token 或模型原始输出。

## 10. 网页版接入

新增 `ApiTriageService` 与 `ApiClient`，`ServiceProvider` 默认使用 API；`MockTriageService` 只在测试显式注入，不再作为运行时默认值。Vite 开发环境把 `/api` 代理到 `http://127.0.0.1:8000`，生产使用同源 `/api/v1` 或 `VITE_GASTROMAS_API_BASE_URL`。

Web 不把患者或医生 token 写入 JavaScript 可读存储；登录与患者会话由同源 HttpOnly cookie 维护，mutation 使用服务端下发的 CSRF token。增加医生口令登录页和后端不可用/分析进行中/分析失败页面状态。问题定义、稳定选项 code、排他规则和危险信号标记来自创建 session 返回的版本化 questionnaire。`AnswerReview` 显示真实阶段进度，紧急病例立即跳转患者安全结果，其余病例轮询 job，指数退避上限 3 秒，10 分钟客户端超时不取消服务端任务。

增加年龄、性别和既往史输入，不改变现有视觉语言。生产入口隐藏“场景示例”；只有 `VITE_ENABLE_SYNTHETIC_FIXTURES=true` 时才暴露 `/demo`。

医生反馈不再 `async () => undefined`，真实写入后端。医生分析区显示 Agent 模式、KG/index 版本、来源数量与 Critic 缺口，但不显示外部模型 chain-of-thought 或原始 reasoning content。

## 11. 微信小程序接入

新增 Promise 风格 `WxApiClient` 和 `createApiTriageService`。`app.js` 默认使用 API service；原本的本地 service 改名为 test fixture，仅由 Node 测试注入。微信本地存储 v2 只保存 token、case/session id、未同步草稿和 API endpoint。

开发者工具使用 `http://127.0.0.1:8000/api/v1` 且 `urlCheck=false`。真机/上线必须配置 HTTPS 合法域名；README 明确开发者工具、局域网真机和正式域名三种方式。请求默认 15 秒，分析轮询单次 10 秒；页面隐藏不会取消后端 job，重新显示时按 case/job id 恢复。

增加医生口令页；401 清理医生 session 并返回登录。场景示例只在 `enableSyntheticFixtures=true` 时显示。患者危险信号仍立即给出本地安全反馈，但同时提交后端并记录真实 case。

## 12. 错误、重试和并发

- 网络断开：保留答案草稿，恢复后按 revision 重传。
- 409 revision 冲突：读取最新服务端资源；未同步患者答案提示用户选择重新提交，医生自动保存保留本地文本并提示冲突。
- 401：患者提示本机凭证失效，不泄露病例是否存在；医生回登录页。
- 422：字段级错误映射到当前问题。
- 429：读取 `Retry-After`，UI 显示稍后重试。
- 503 not ready：展示缺失配置或索引异常，不切换假数据。
- Agent transient error：后端指数退避；达到上限后记录失败，可由原 job retry endpoint 创建新尝试。
- 客户端重复点击：幂等键保证只有一个分析 job/完成操作。
- 医生多端编辑：revision 冲突保护，不采用最后写入静默覆盖。

## 13. 测试策略

### 后端

- KG 节点/边端点、计数、source traceability 和 manifest 校验。
- 索引三类集合非空、向量同空间、固定探针可检索。
- Evidence/Mechanism/Diagnosis/Critic 阶段使用协议级 fake client，验证顺序、输入隔离、输出验证和进度。
- 缺密钥、未启用外部 LLM、索引损坏、模型非法 JSON、超时、429/5xx 均明确失败。
- 患者 token case scope、医生 session、过期、撤销、无枚举泄露。
- 脱敏规则和日志不含病历文本/密钥/token。
- 状态机、幂等、任务恢复、revision 冲突和投影字段白名单。
- FastAPI 端点契约与 OpenAPI schema。

### 网页版

- `ApiClient` 状态码、超时、错误 envelope 与 token header。
- `ApiTriageService` 创建、保存、提交、轮询、恢复、401/409/503。
- 患者投影不包含医生字段；医生投影正确映射 evidence/mechanism/decision/critic。
- 医生登录、反馈、自动保存冲突、完成与修订。
- Playwright 运行真实本地后端的患者→医生端到端链路；测试 Agent 使用后端协议 fake，不使用前端假 service。

### 微信小程序

- `wx.request` adapter 的成功、非 2xx、超时、abort 和重试。
- token/storage v2、API service 全链路、页面隐藏恢复和 401 登录回退。
- 患者提交、紧急分流、医生队列、自动保存、完成、修订与反馈。
- 官方开发者工具编译和模拟器人工验收。

## 14. 验收边界

验收时必须同时给出：

1. 后端全测试、Web 全测试/Lint/TypeScript/build/E2E、小程序 tests/check 全绿。
2. `/health/ready` 在 `kg_only` 本地模式返回真实 graph/index counts；在未配置 agents 密钥时明确 503；配置协议 fake provider 的测试环境可完整跑四阶段。
3. 一个全新患者从两个客户端任一端提交后，同一个 SQLite 数据源中的医生队列可看到，并能完成接诊与修订。
4. Git tree 不包含密钥、真实医院病例、实验 run、`data 2`、构建产物或本地数据库。
5. README 包含一条命令启动后端和 Web、一套微信开发者工具联调步骤，以及生产 HTTPS/合法域名/外部 LLM 数据处理警告。

代码仓库和 `gastro_docs.csv` 当前均未发现明确 LICENSE。实现和本地验收可以继续，但在把 KG 文档资产推送到公开 GitHub、对外部署或向第三方提供检索片段前，必须由项目方确认代码许可和教材/知识来源的分发权限。本任务不会自动推送这些资产。

## 15. 自主决策说明

用户明确要求不走逐段确认流程，并授权不确定处按工程判断推进。因此本设计直接采用方案 C。所有会改变医疗安全、隐私或数据外发边界的决策均采用更保守默认值：外部 LLM 默认关闭、无静默降级、匿名患者、医生鉴权、患者/医生投影隔离、日志不记录临床文本。
