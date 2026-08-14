# GastroAgent

> 本目录来自 GastroMAS Complete 的 code-only 交付。KG、知识语料、向量索引、病例和 SQLite 运行状态均未包含；启动前请先阅读根目录 `DATA_BOUNDARY.md` 和 `backend/DATA_SETUP.md`。

GastroAgent 是一个完整的本地可运行中文消化健康导诊与医生接诊系统：同一套真实病例状态、合并医学知识图谱、知识检索与 Agent 分析同时服务于网页版和原生微信小程序。

## 系统组成

```text
GastroAgent/
├── backend/              # FastAPI、SQLite、真实 KG/索引、分析 worker 与 Agent
├── web/                  # React + TypeScript 患者端 / 医生端
├── wechat-mini-program/  # 原生微信小程序患者端 / 医生端
└── docs/                 # 接口与实现说明
```

真实数据流如下：

```text
患者注册 / 登录与个人资料
  → 每位患者独立的多病例历史
  → 患者动态问卷
  → 版本化病例与安全门控
  → 持久化分析任务
  → 合并消化 + 小儿外科知识图谱
  → 文本单元 / 实体 / 机制社区检索
  → 证据、机制、决策与审查结果
  → 按科室、医生状态、容量与当前负载自动分配
  → 患者最小安全投影 + 医生完整复核稿
  → 医生账号工作台、接诊、退回重分配、修订与 Agent 反馈
```

生产客户端中不再包含固定场景、静态医学结论、`MockTriageService` 或本地病例模拟服务。

## 两种真实分析模式

后端实现了两种明确、互不静默降级的运行模式：

- `kg_only`：默认本地模式。使用真实合并图谱、确定性知识索引与安全规则，不调用外部模型，适合本地调试、隐私优先部署和离线验收。
- `agents`：完整四阶段模型 Agent。依次完成证据整理、机制推理、诊断/行动决策与 critic 审查，同时保留图谱检索依据和运行 provenance。必须显式启用外部模型并配置 API Key；配置缺失时 readiness 会失败，不会偷偷回退成假结果。

当前随仓库交付的图谱快照：

- 348 个节点
- 1599 条边
- 2591 个知识文档

当前本地知识索引：

- 2591 个文本单元
- 348 个实体
- 37 个机制社区
- 1536 维 BLAKE2b 字符 n-gram 向量

## 一、本地启动后端

需要 Python 3.12–3.14。首次安装：

```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.lock
```

后端验证请使用模块方式启动 Pytest，确保当前仓库代码优先进入导入路径：

```bash
.venv/bin/python -m pytest -q
.venv/bin/python -m compileall -q gastromas_api
.venv/bin/pip check
```

首次运行或 KG 更新后构建知识索引：

```bash
.venv/bin/python scripts/build_knowledge_index.py \
  --kg-dir data/kg \
  --index-dir var/knowledge-index
```

以完全本地的真实 `kg_only` 模式启动：

```bash
export GASTROMAS_AGENT_MODE=kg_only
export GASTROMAS_EXTERNAL_LLM_ENABLED=false
export GASTROMAS_DOCTOR_ACCESS_CODE='请设置至少 12 位的本地医生访问码'
export GASTROMAS_DOCTOR_REGISTRATION_CODE='请设置医院发放的医生注册邀请码'
export GASTROMAS_SESSION_HMAC_SECRET='请设置至少 32 位的随机会话签名密钥'

.venv/bin/uvicorn gastromas_api.main:app \
  --host 127.0.0.1 \
  --port 8000
```

验证 readiness：

```bash
curl -s http://127.0.0.1:8000/api/v1/health/ready
```

返回内容必须同时包含 `status=ready`、非零 KG/索引计数和健康 worker。

### 本地测试账号与自动分配

账户、患者资料、医生资料、病例归属、会话和分配记录都保存在同一个 SQLite 数据库中。首次本地联调可在 `backend/` 下执行：

```bash
.venv/bin/python scripts/seed_local_accounts.py \
  --database var/gastromas.sqlite3
```

脚本会创建或重置两个只用于本机联调的确定性账号：

- 患者：`patient_demo` / `PatientDemo2026!`
- 医生：`doctor_demo` / `DoctorDemo2026!`

测试医生已审核通过、处于接诊状态、科室为消化内科。患者完成分析后，系统会按建议科室筛选已审核且接诊中的医生，再结合容量、当前未完成病例数和最近分配时间自动选择；医生退回病例时会排除原医生并重新分配。没有可用医生的病例会进入等待分配状态，在医生恢复接诊后自动重新平衡。

网页和小程序都支持患者与医生自主注册。患者注册后可管理自己的多条病例；医生注册必须提供 `GASTROMAS_DOCTOR_REGISTRATION_CODE`，新注册医生默认为待医院审核，审核通过前不能接收病例。旧的 `GASTROMAS_DOCTOR_ACCESS_CODE` 入口继续保留，便于兼容早期本地环境，但正式账户登录是当前主路径。

医院侧可使用仓库内的管理命令完成审核闭环，不需要直接修改数据库：

```bash
# 查看全部医生及审核/接诊状态
.venv/bin/python scripts/manage_doctor_accounts.py \
  --database var/gastromas.sqlite3 list

# 批准或拒绝某个医生用户名
.venv/bin/python scripts/manage_doctor_accounts.py \
  --database var/gastromas.sqlite3 approve doctor_username
.venv/bin/python scripts/manage_doctor_accounts.py \
  --database var/gastromas.sqlite3 reject doctor_username
```

批准后医生需要在工作台主动开启接诊；拒绝时系统会强制关闭该医生的接诊状态。审核动作写入审计日志。

启用完整模型 Agent 时，在上述配置基础上显式设置：

```bash
export GASTROMAS_AGENT_MODE=agents
export GASTROMAS_EXTERNAL_LLM_ENABLED=true
export GASTROMAS_LLM_API_KEY='从安全密钥服务注入，不要写入仓库'
export GASTROMAS_LLM_BASE_URL='https://api.deepseek.com'
export GASTROMAS_LLM_ALLOWED_HOSTS='api.deepseek.com'
export GASTROMAS_LLM_MODEL='deepseek-v4-flash'
```

医院病例不属于运行时 KG，也不随仓库交付。外部模型模式会处理患者主动提交的病例文本，正式部署前必须完成医院侧隐私、授权和数据处理协议评审。

## 二、启动网页版

后端保持运行，再开一个终端：

```bash
cd web
npm install
npm run dev
```

打开 [http://127.0.0.1:5173](http://127.0.0.1:5173)。Vite 会把 `/api/v1` 代理到 `127.0.0.1:8000`，Web 会话使用 HttpOnly Cookie、精确 Origin 和双提交 CSRF。

常用验证：

```bash
npm run test:run
npm run typecheck
npm run lint
npm run build
npm run test:e2e
```

## 三、启动微信小程序

后端保持运行，在官方微信开发者工具中导入 `wechat-mini-program`。模拟器默认连接：

```text
http://127.0.0.1:8000/api/v1
```

自动验证：

```bash
cd wechat-mini-program
npm test
npm run check
GASTROMAS_DOCTOR_ACCESS_CODE='与后端一致的访问码' npm run test:real-api
```

`test:real-api` 会真实走通患者建档、9 题服务端问卷、图谱分析任务、患者安全结果、医生队列、接诊完成、修订和 Agent 反馈。

真机调试必须使用正式 AppID、HTTPS API 和微信公众平台登记的 request 合法域名。小程序 bearer 只保存在进程内存；本地存储仅保留病例 ID、版本、ETag 和有界幂等键，不保存患者答案或临床分析。

仓库提交的 `project.config.json` 保持 `urlCheck=true`。仅本机调试时，可在被 Git 忽略的 `project.private.config.json` 中设置 `urlCheck=false`；发布或体验版本会从扩展配置 `gastromasApiBaseUrl` 读取 HTTPS 地址，缺失时 fail closed。

## 接口与并发语义

- 写操作使用 `expectedRevision`、强 ETag / `If-Match` 与幂等键。
- GET 允许有界重试；写操作不会因网络超时自动重放，避免未知结果下的重复副作用。
- 分析任务持久化到 SQLite WAL，由带 lease、heartbeat、reaper 和恢复上限的 worker 执行。
- 患者账户只能读取自己名下的病例；医生账户只能读取自动分配给自己的病例。
- 医生仅在审核通过、启用接诊且未超过容量时参与自动分配；退回会触发排除原医生的重分配。
- 医生自动保存串行化，完成接诊使用包含最终草稿的一次原子 mutation。
- 患者投影不包含候选诊断、机制链、知识片段、医生记录或模型原始输出。
- 医生详情包含证据、机制、决策、知识引用、信息缺口、复核建议、provenance 和完整接诊稿。
- 后端严格拒绝响应 DTO 中的隐藏额外字段，客户端也做同样的精确白名单校验。

## 安全与边界

- API Key、医生访问码、会话密钥、访问令牌和正式 AppID 不得提交到 Git。
- Web 与 Mini transport 不可混用：Web 使用 Cookie/CSRF，Mini 使用客户端 marker/bearer。
- 数据库及 WAL/SHM 权限按 `0600` 加固，并拒绝符号链接和非普通文件。
- 错误响应使用固定 Problem 白名单，不向客户端泄露异常文本、路径、密钥或临床内部字段。
- 系统用于导诊和医生复核辅助，不替代医生诊断或急救判断；危险信号始终优先展示急救/急诊提醒。

## 医院视觉规范

- 主色：`#1677C9`
- 成功：`#36B37E`
- 提醒：`#FF8C38`
- 危急：`#E53935`
- 页面底色：`#F7FAFD`
- 正文：`#333333`
- 次要文字：`#666666`
- 分割线与禁用控件：`#E2E8F0`

蓝色承担导航和核心操作，绿、橙、红只用于少量医疗状态提示，避免大面积警示色造成压迫。
