# GastroAgent

> 本目录来自 GastroMAS Complete 的 code-only 交付。KG、知识语料、向量索引、病例和 SQLite 运行状态均未包含；启动前请先阅读根目录 `DATA_BOUNDARY.md` 和 `backend/DATA_SETUP.md`。

GastroAgent 是一个兼容本地知识图谱、知识检索与可插拔 Agent 的中文消化健康导诊与
医生接诊系统。代码仓库提供 FastAPI、React、微信小程序、SQLite、KG/索引加载器和
Agent 运行框架；KG、知识语料、生成索引及运行时数据库需按 `backend/DATA_SETUP.md`
从获授权来源在本地准备，不随代码仓库交付。

## 系统组成

```text
GastroAgent/
├── backend/              # FastAPI、SQLite、KG/索引加载器、分析 worker 与 Agent
├── web/                  # React + TypeScript 患者端 / 医生端
├── wechat-mini-program/  # 原生微信小程序患者端 / 医生端
└── docs/                 # 接口与实现说明
```

真实数据流如下：

```text
患者注册 / 登录与个人资料
  → 每位患者独立的多病例历史
  → 患者语音 / 文字主诉
  → 电子病历（主诉 + 现病史）
  → Critical Agent 充分性判断
  → 信息不足时多轮补问并追加现病史
  → 病历预览与患者手动提交
  → 持久化分析任务
  → 本地准备的合并消化 + 小儿外科知识图谱
  → 文本单元 / 实体 / 机制社区检索
  → Evidence / Mechanism / Diagnosis / Critic 四阶段结果
  → 按科室、医生状态、容量与当前负载自动分配
  → 患者最小安全投影 + 医生完整复核稿
  → 医生账号工作台、接诊、退回重分配、修订与 Agent 反馈
```

生产客户端中不再包含固定场景、静态医学结论、`MockTriageService` 或本地病例模拟服务。

## Agent 与分析模式

后端实现了两种明确、互不静默降级的运行模式：

- `kg_only`：后置诊断使用本机已准备的合并图谱、确定性知识索引与安全规则，本身不调用外部模型。诊断前 Critical 可独立使用云端 LLM。
- `agents`：完整四阶段模型 Agent。依次完成证据整理、机制推理、诊断/行动决策与 critic 审查，同时保留图谱检索依据和运行 provenance。必须显式启用外部模型并配置 API Key；配置缺失时 readiness 会失败，不会偷偷回退成假结果。

诊断前的 Critical Agent 有四种装配模式：

- `rules`：确定性的工程启发式实现，不调用外部模型，适合本地端到端运行；它不是经过临床验证的医学判断。
- `llm`：当前目标模式。前置 Agent 独立拥有 DeepSeek `JsonLlmClient`，不从诊断 runtime 取 Provider；失败时返回稳定错误，不回退到 rules/stub。
- `stub`：只用于联调和测试的关键词桩，不代表医学判断。
- `disabled`：跳过充分性核查并显示风险提示，允许患者手动提交。

Diagnosis Agent 默认通过适配器复用既有 Evidence → Mechanism → Diagnosis → Critic
四阶段 runtime；若以后替换诊断实现，只需更换工厂装配，不改 HTTP、Service 状态机或
前端契约。

经授权的标准本地图谱快照预期为：

- 348 个节点
- 1599 条边
- 2591 个知识文档

由该快照构建的本地知识索引预期为：

- 2591 个文本单元
- 348 个实体
- 37 个机制社区
- 1536 维 BLAKE2b 字符 n-gram 向量

这些数字是运行时完整性检查的预期值，不表示代码仓库包含对应 KG、索引或数据库文件。

## 一、本地启动后端

后端只支持 Linux/WSL，推荐 Python 3.12 和 `uv`。默认 Qwen/CUDA 语音环境按
`uv.lock` 可复现安装；不要复用旧的 Faster Whisper 虚拟环境：

```bash
cd backend
uv sync --extra speech-qwen --extra test --locked
```

后端验证请使用模块方式启动 Pytest，确保当前仓库代码优先进入导入路径：

```bash
.venv/bin/python -m pytest -q
.venv/bin/python -m compileall -q gastromas_api
uv pip check
```

首次运行或 KG 更新后构建知识索引：

```bash
.venv/bin/python scripts/build_knowledge_index.py \
  --kg-dir data/kg \
  --index-dir var/knowledge-index
```

以完全本地的真实 `kg_only` 模式启动：

```bash
export GASTROMAS_AGENT_MODE=agents
export GASTROMAS_EXTERNAL_LLM_ENABLED=true
export GASTROMAS_CRITICAL_AGENT_MODE=llm
# DEEPSEEK_API_KEY 与图谱/实验 runner 共用，由密钥服务或进程环境注入
export GASTROMAS_DOCTOR_ACCESS_CODE='请设置至少 12 位的本地医生访问码'
export GASTROMAS_DOCTOR_REGISTRATION_CODE='请设置医院发放的医生注册邀请码'
export GASTROMAS_SESSION_HMAC_SECRET='请设置至少 32 位的随机会话签名密钥'

.venv/bin/uvicorn gastromas_api.main:app \
  --host 127.0.0.1 \
  --port 8000
```

患者 Web 的语音主诉默认使用本机 `Qwen3-ASR-1.7B`。本期重点是提高带地域
口音普通话的鲁棒性，而不是要求覆盖所有方言；系统还会注入一段可配置的消化科症状上下文，以提高
“头晕、肚子疼、恶心”等词的识别率。音频不会发送给云服务。第一次转写会下载
约 4.7 GB 模型权重，此后复用本机缓存；也可以先执行
`hf download Qwen/Qwen3-ASR-1.7B --revision 7278e1e70fe206f11671096ffdd38061171dd6e5`
预下载。建议使用 CUDA GPU。8 GB 显存不足或
更看重响应速度时可改用同系列 0.6B：

```bash
export GASTROMAS_SPEECH_PROVIDER=qwen3_asr
export GASTROMAS_SPEECH_MODEL=Qwen/Qwen3-ASR-0.6B
# 更换模型仓库时须同时填写该仓库已验证的 40 位提交哈希，或显式留空后先做验证。
export GASTROMAS_SPEECH_MODEL_REVISION=''
export GASTROMAS_SPEECH_DEVICE=cuda
export GASTROMAS_SPEECH_COMPUTE_TYPE=bfloat16
```

`faster_whisper` Provider 仍作为旧环境兼容回退，但不再是患者功能的默认配置。
可通过 `GASTROMAS_SPEECH_CONTEXT` 补充本院科室词汇；上下文只能帮助忠实转写，
不得要求模型推断诊断或补写患者没有说出的症状。

在无 CUDA 的开发机上，可显式配置 `GASTROMAS_SPEECH_PROVIDER=dashscope_qwen`
调用阿里云百炼托管的 Qwen-ASR。中国（北京）地域使用
`https://dashscope.aliyuncs.com/compatible-mode/v1`；API Key 仅注入后端，真实患者
音频接入前必须完成医院授权和云端数据处理评审。建议固定模型快照
`qwen3-asr-flash-2026-02-10`，不要把云端模型记作开源 `Qwen3-ASR-1.7B`。

若暂不启用语音，可设置 `GASTROMAS_SPEECH_PROVIDER=disabled`，患者页仍保留
文字输入。单段录音限制为 60 秒、5 MiB；服务端只在内存中完成解码与转写，
不保存原始音频，只有患者确认后的主诉文字会写入病例。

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
export DEEPSEEK_API_KEY='与图谱/实验 runner 共用，从安全密钥服务注入'
export GASTROMAS_LLM_BASE_URL='https://api.deepseek.com'
export GASTROMAS_LLM_ALLOWED_HOSTS='api.deepseek.com'
export GASTROMAS_LLM_MODEL='deepseek-v4-flash'
export GASTROMAS_LLM_SEND_THINKING=true
export GASTROMAS_LLM_SEND_REASONING_EFFORT=true
export GASTROMAS_LLM_SEND_RESPONSE_FORMAT=true
```

`thinking` 和 `reasoning_effort` 不是所有 OpenAI-compatible 服务都支持的通用字段，
系统默认不发送它们；上面的 DeepSeek 配置根据其接口能力显式启用。若其他供应商不支持
JSON mode，也应显式设置 `GASTROMAS_LLM_SEND_RESPONSE_FORMAT=false`，系统仍会在本地用
严格 Pydantic schema 校验四阶段返回值，不会接受任意文本。

医院病例不属于运行时 KG，也不随仓库交付。外部模型模式会处理患者主动提交的病例文本，正式部署前必须完成医院侧隐私、授权和数据处理协议评审。

## 二、启动网页版

后端保持运行，再开一个终端：

```bash
cd web
npm install
npm run dev
```

打开 [http://127.0.0.1:5173](http://127.0.0.1:5173)。Vite 会把 `/api/v1` 代理到 `127.0.0.1:8000`，Web 会话使用 HttpOnly Cookie、精确 Origin 和双提交 CSRF。

患者登录并补全姓名、出生日期和性别后，点击“新建电子病例”进入对话式主诉
页面。浏览器只会在患者点击录音按钮后请求麦克风权限；转写文字可以修改。
确认发送后，系统调用 Critical Agent：信息不足时进入语音/文字补问页，回答会追加到
现病史并重新评估；信息充分时进入电子病历预览页。患者确认后手动提交，才启动
Diagnosis Agent 后台诊断。患者 Web 不展示结构化问卷或“继续完整导诊”。麦克风需要
`localhost` 或 HTTPS 安全上下文。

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
- 患者投影仅在分析成功、非急症且 Critic 无任何风险标记或信息缺口时，公开有界的“可能方向”和“建议与医生讨论的检查”；始终不包含机制链、知识片段、置信度、模型处置原文、医生记录或模型原始输出。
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
