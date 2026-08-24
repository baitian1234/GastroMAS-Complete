# GastroMAS 患者语音到诊断 Agent 全链路交接总结

> 文档日期：2026-08-20  
> 适用范围：患者 Web、FastAPI 后端、语音识别、电子病历、Critical Agent、Diagnosis Agent。  
> 不包含：微信小程序改造、真实临床知识库交付、临床有效性认证。

## 1. 交接结论

当前项目已经把患者端从“语音描述不适”到“异步生成 AI 辅助结果”的工程链路接通：

```text
患者录音或文字输入
  → 本地 Qwen3-ASR 转写
  → 患者编辑并确认主诉
  → 电子病历持久化
  → Critical Agent 判断信息是否充分
  → 必要时多轮补问并累计现病史
  → 患者手动提交
  → 后台 Worker 执行 Diagnosis Agent
  → 本地 KG/RAG 检索
  → OpenRouter DeepSeek 四阶段分析
  → 结果持久化
  → 患者安全投影 / 医生详细投影
```

这里需要特别区分“工程跑通”和“医学能力完成”：

| 模块 | 当前状态 | 是否可视为正式医学能力 |
|---|---|---|
| 患者聊天式语音/文字输入 | 已实现 | 是工程功能，不代表医学判断 |
| Qwen3-ASR 本地语音转写 | 已实现并实机运行 | 仍需真实口音语料评测 |
| 电子病历格式化与存储 | 已实现 | 字段较简化 |
| Critical Agent 框架、接口、补问状态机 | 已实现 | 工程框架完成 |
| Critical Agent 当前判断逻辑 | 独立 DeepSeek + 小儿消化 Prompt | 仍需临床质量与合规验证 |
| Diagnosis Agent KG-only 编排 | 已实现 | 工程链路完成 |
| DeepSeek 前置 Critical 调用 | 已接入 | 真实运行需密钥与数据外发授权 |
| KG、索引加载与检索程序 | 已实现 | 工程能力完成 |
| KG、索引中的医学内容 | `synthetic-ui-demo-v1` | 否，仅为合成联调数据 |
| 诊断后 Critic 审查阶段 | KG-only 保守输出 | 本次不改 |
| 患者/医生差异化结果展示 | 已实现 | 患者端故意隐藏内部推理 |

因此，下一位开发者不需要重做整条通道。最主要的后续任务是替换或完善 Critical Agent 的业务实现，并逐步替换合成 KG、索引与演示级安全规则。

## 2. 总体架构

```mermaid
flowchart TD
    A[患者 Web<br/>React + Vite] -->|MediaRecorder 音频| B[FastAPI 语音接口]
    B --> C[PyAV 解码<br/>16 kHz 单声道 PCM]
    C --> D[本地 Qwen3-ASR-1.7B]
    D --> E[可编辑转写文字]
    A -->|直接文字输入| E
    E -->|患者确认发送| F[电子病历 Intake]
    F --> G[(SQLite)]
    F --> H[Critical Agent]
    H -->|信息不足| I[补问页面]
    I -->|回答追加为现病史| G
    I --> H
    H -->|信息充分| J[电子病历预览]
    J -->|手动提交| K[analysis_job]
    K --> L[后台 Worker]
    L --> M[本地 KG 路径评分 + 知识索引检索]
    M --> N[OpenRouter / DeepSeek]
    N --> N1[Evidence]
    N1 --> N2[Mechanism]
    N2 --> N3[Diagnosis]
    N3 --> N4[Critic]
    N4 --> O[(AnalysisResult)]
    O --> P[患者安全投影]
    O --> Q[医生详细投影]
```

主要技术栈：

- 前端：React 19、React Router、TypeScript 6、Vite 8。
- 后端：Python 3.12、FastAPI、Pydantic、SQLite、后台 Worker。
- 语音：浏览器 `MediaRecorder`、PyAV、Qwen3-ASR。
- Diagnosis：本地 KG/RAG + OpenAI-compatible LLM Provider。
- 当前外部模型：OpenRouter `deepseek/deepseek-v4-flash-0731`。

当前患者 Web 的主路径为：

```text
/patient
  → /patient/complaint/:caseId
  → /patient/cases/:caseId/clarify      （仅信息不足时）
  → /patient/cases/:caseId/record
  → /patient/result/:caseId
```

旧的患者问卷不再是这条路径的必填步骤，当前配置应保持：

```bash
export GASTROMAS_QUESTIONNAIRE_REQUIRED=false
```

## 3. 语音输入与语音模型

### 3.1 前端录音

患者点击录音按钮后，前端通过 `getUserMedia()` 获取麦克风权限，通过 `MediaRecorder` 录音。浏览器优先选择 WebM/Opus，并通过 `MediaRecorder.isTypeSupported()` 做格式回退。

关键实现：

- `app/web/src/features/patient/useVoiceRecorder.ts`
- `app/web/src/features/patient/VoiceComposer.tsx`
- `app/web/src/features/patient/PatientComplaintChat.tsx`

录音状态由页面内 Hook 管理，不依赖全局状态库。主要状态包括：请求权限、录音中、上传转写中、可编辑、失败和重试。

安全与可用性边界：

- 默认最长录音 60 秒。
- 默认最大音频 5 MiB。
- 麦克风拒绝、格式不支持、静音或服务失败时，始终可以改用文字输入。
- 停止录音或页面卸载后立即停止所有媒体 Track。
- 音频 Blob 只在浏览器内存中短暂存在。

### 3.2 后端语音接口

前端使用 `multipart/form-data` 调用：

```http
POST /api/v1/patient/cases/{caseId}/speech/transcriptions
```

主要字段：

- `audio`：录音文件。
- `language=zh-CN`：当前患者端固定为中文。
- `durationMs`：前端记录的录音时长。
- `Idempotency-Key`：请求幂等键。

后端先检查患者会话与病例归属，再验证真实容器签名、大小和时长。音频不会被写入 SQLite、临时目录或应用日志。

接口只返回转写结果，不直接修改病例：

```json
{
  "transcriptionId": "...",
  "text": "我从昨晚开始上腹疼痛，还有一点恶心。",
  "language": "zh",
  "durationMs": 4953,
  "status": "completed"
}
```

### 3.3 当前模型：Qwen3-ASR-1.7B

当前使用的是：

```text
Qwen/Qwen3-ASR-1.7B
```

它是 ASR（Automatic Speech Recognition，语音转文字）模型，不是 `Qwen3-TTS-1.7B`。TTS 是文字转语音，不适用于当前功能。

当前技术路线是后端本地计算，不是调用云端语音 API：

```text
浏览器录音
  → FastAPI 上传
  → PyAV 在内存中解码和重采样
  → 本地 NVIDIA GPU 运行 Qwen3-ASR
  → 返回文字
```

固定模型版本为：

```text
7278e1e70fe206f11671096ffdd38061171dd6e5
```

模型选择理由：

- 相比早期 `faster-whisper tiny`，更适合继续评估带地域口音的普通话。
- 支持上下文提示，可加入常见消化科症状词，但要求忠实转写，不能猜测或补全患者没有说出的内容。
- 本地推理时原始医疗语音不需要发送给第三方云服务。
- 当前实现保留 `faster-whisper` Provider，可由部署者显式切换，作为设备不兼容时的备选或 A/B 对照；系统不会在 Qwen 失败时自动降级，以免静默改变转写质量。

Qwen 运行环境的依赖由独立 extra 管理：

```bash
cd app/backend
uv sync --extra speech-qwen --extra test --locked
```

后端使用 PyAV 将 WebM、MP4、Ogg 或 WAV 解码为 16 kHz、单声道、`float32` PCM，再以 `(waveform, 16000)` 传给 Qwen。这样避免官方包内部 `soundfile` 无法直接解析浏览器 WebM/MP4 容器的问题。

Qwen 模型采用懒加载，并用单槽推理锁控制本地 GPU 并发。首次转写需要加载权重，耗时会明显高于热启动请求；并发占满时返回稳定的“服务忙”错误，而不是无限排队耗尽显存。

模型选型文档见：`app/docs/语音识别模型选型.md`。

### 3.4 多段语音不会再覆盖

患者可以先录一段、手工修改，再继续录第二段。每次新的转写结果通过函数式状态更新追加到当前文字后面，不会覆盖已有内容：

```text
第一段：我头晕
第二段：肚子疼
第三段：有点恶心

最终：我头晕，肚子疼，有点恶心
```

拼接逻辑会检查前一段结尾和后一段开头的中英文标点；需要时插入中文逗号，不做自动去重，也不静默截断。实现位于：

- `app/web/src/features/patient/appendVoiceTranscript.ts`
- `app/web/src/features/patient/PatientComplaintChat.tsx`

前端主诉上限为 500 字。超过上限时保留全部内容并禁用发送，要求患者自行删减，而不是静默丢失临床信息。

当前 MVP 只把完整合并文字和“最后一段”的 `transcriptionId` 发送给 intake。服务端没有独立 transcription 表，也没有持久化每一段录音与 UUID 的关联；如果后续要求逐段可追溯审计，需要新增只保存非音频元数据的转写记录，而不能依赖现有 UUID。

### 3.5 必须保留患者确认

ASR 结果会先回填到可编辑文本框。只有患者确认并点击“发送主诉”后，文字才进入病例。

系统不得把模糊语音自动“纠正”为推测内容。例如不能仅根据上下文把“我同意”静默改成“我头晕”。可以使用医学词汇上下文改善识别，但不能制造患者没有说出的症状。

## 4. 文本格式化与电子病历

### 4.1 保存接口

患者确认主诉后调用：

```http
PUT /api/v1/patient/cases/{caseId}/intake
```

请求只提交患者确认后的主诉及并发控制字段：

```json
{
  "chiefComplaint": "我从昨晚开始上腹疼痛，还有一点恶心。",
  "expectedRevision": 0,
  "source": "voice",
  "transcriptionId": "..."
}
```

姓名、年龄和性别不由前端随请求上传，后端从已认证患者档案读取：

- 姓名来自 `patient_profiles.display_name`。
- 年龄由出生日期和病例日期计算周岁。
- 性别来自 `patient_profiles.sex`。
- 缺少必要档案时返回 `PROFILE_INCOMPLETE`，不会从语音中猜测。

电子病历当前的核心结构为：

```text
患者姓名
年龄
性别
主诉 chief_complaint
现病史 present_illness
```

其中主诉来自患者最终确认的输入；现病史最初为空，后续由 Critical 补问回答累计形成。

### 4.2 数据落库

后端在同一事务中：

- 校验患者对病例的 ownership。
- 校验病例仍处于可编辑草稿状态。
- 校验 `If-Match`、`expectedRevision` 和幂等键。
- 将年龄、性别、主诉写入病例投影和答案数据。
- 增加病例 revision。
- 记录不含原始音频的审计事件。

刷新页面后，电子病历从后端重新读取，不依赖路由内存或 `localStorage`。

相关表包括：

| 表 | 作用 |
|---|---|
| `patient_profiles` | 患者姓名、出生日期、性别 |
| `cases` | 病例状态、人口学投影、主诉、revision |
| `case_ownership` | 患者与病例的归属关系 |
| `answers` | 与现有领域模型兼容的年龄、性别、主诉答案 |
| `case_present_illness` | 累计现病史 |
| `critical_assessments` | 每次 Critical 充分性裁决 |
| `clarification_exchanges` | 每轮补问、回答和追加文本 |
| `analysis_jobs` | 异步诊断任务与进度 |
| `analyses` | 最终结构化 Diagnosis 结果 |
| `audit_events` | 关键状态变更审计 |

### 4.3 Diagnosis 使用的病例文本

患者提交诊断时，服务端生成：

```text
年龄：36岁
性别：男
主诉：我从昨晚开始上腹疼痛，还有一点恶心。
现病史：……补问后的累计内容……
```

数据库会同时保存服务端生成的 `raw_case_text` 和脱敏后的 `redacted_case_text`；Worker 只读取后者并交给 Diagnosis Agent。患者姓名不会进入这两份 Diagnosis 文本；年龄和性别会保留，因为它们属于必要临床上下文。数据库仍包含敏感病历内容，必须按医疗数据要求保护，不能把“Agent 只读脱敏文本”误解成“数据库不保存原始病例文本”。

## 5. Critical Agent：当前临时实现

### 5.1 Critical 与 Critic 不是一个模块

- **Critical Agent**：诊断前的信息充分性闸门，负责判断是否需要向患者补问。
- **Critic**：Diagnosis Agent 四阶段中的最后一阶段，负责审查已经生成的证据、机制和诊断结果。

本文统一使用正确名称 `Critical Agent`。项目早期文档中的 `Criticle` 指的是同一个诊断前充分性模块。

### 5.2 已完成的框架

Critical 的统一接口位于 `app/backend/gastromas_api/agent/critical.py`：

```python
class CriticalAgent(Protocol):
    agent_version: str

    def assess(
        self,
        case: CriticalAgentCase,
    ) -> SufficiencyVerdict: ...
```

Agent 自身不直接操作数据库。输入包含病例 ID 和电子病历；输出是严格的 `SufficiencyVerdict`：

- `sufficient`
- `missing_dimensions[]`
- `follow_up_prompts[]`
- `confidence`
- `agent_version`
- `assessed_at`

补问维度包括：

```text
location / quality / duration / severity / onset
aggravating / associated / context / other
```

工厂 `build_critical_agent()` 支持四种模式：

| 模式 | 作用 | 当前是否使用 |
|---|---|---|
| `rules` | 确定性关键词与模板规则 | 保留供工程回归 |
| `llm` | 独立 DeepSeek Provider，严格 JSON 输出 | 当前目标模式 |
| `stub` | 最小固定逻辑，仅用于接线验证 | 否 |
| `disabled` | 跳过充分性判断并给出提示 | 否 |

当前配置是：

```bash
export GASTROMAS_CRITICAL_AGENT_MODE=llm
export GASTROMAS_CRITICAL_AGENT_MIN_COMPLAINT_CHARS=8
export GASTROMAS_CRITICAL_AGENT_MAX_CLARIFICATION_ROUNDS=3
export GASTROMAS_CRITICAL_AGENT_TIMEOUT_SECONDS=60
```

模式不会静默降级。`llm` 模式失败时会返回稳定错误，不会偷偷改用规则得出不同结论。

### 5.3 “肚子疼”为何会提示部位、性质和时长

这不是大模型临场生成，而是当前 `RulesCriticalAgent` 的固定规则。

对输入 `肚子疼`，规则执行如下：

1. 文本包含 `疼`，命中疼痛类关键词。
2. `肚子` 不属于当前词表中的具体部位；具体词包括上腹、下腹、脐周、左右腹、剑突下、季肋、胃部、肚脐、盆腔等，因此缺少 `location`。
3. 没有钝痛、绞痛、胀痛、烧灼、隐痛、刺痛、阵发或持续性等描述，因此缺少 `quality`。
4. 没有小时、天、周、月、昨天、昨晚、今天、刚刚或持续等表达，因此缺少 `duration`。
5. 去除空白后的文本长度为 3，小于默认阈值 8，因此还缺少 `other`。

结果为：

```text
sufficient = false
confidence = 0.65
missing_dimensions = [location, quality, duration, other]
```

系统从固定模板中返回四个问题：

1. 请问您是腹部的哪个区域不舒服？例如上腹、下腹、脐周，或指一个具体位置。
2. 请描述不适的性质，例如钝痛、绞痛、胀痛、烧灼感或隐痛。
3. 这种不舒服大概持续多久了？例如几小时、几天、几周或几个月。
4. 请再具体描述这种不舒服，例如发生频率、对进食饮水的影响，以及还有没有其他伴随症状。

这套规则只能用于把补问页面和后续链路跑通，不应被描述为完整临床 Critical Agent。

### 5.4 多轮补问状态机

患者保存主诉后，前端立即调用：

```http
POST /api/v1/patient/cases/{caseId}/critical-assessment
```

如果 `sufficient=false`：

1. 前端跳到 `/patient/cases/:caseId/clarify`。
2. 页面展示当前轮全部 `followUpPrompts`。
3. 患者填写本轮回答。
4. 前端调用：

```http
PUT /api/v1/patient/cases/{caseId}/clarification
```

5. 后端校验回答对应最新问题 ID，将问答追加到现病史，病例 revision +1。
6. 前端再次调用 Critical assessment。
7. 充分时进入电子病历预览；仍不足时显示下一轮问题。

患者点击“提交进入诊断”时，Service 要求最新 Critical 裁决：

- `sufficient=true`；
- 裁决时间不早于病例最后修改时间；
- 裁决对应当前病例内容。

修改主诉或追加现病史后，旧裁决会失效，不能绕过闸门。

### 5.5 当前没有使用 Fake 跑通生产链

当前运行链路使用 `RulesCriticalAgent`，它是通过正式 `CriticalAgent` Protocol 注入的临时实现，不是前端伪造结果。测试中的 Fake 只用于自动化测试。

同样，Diagnosis 侧的 `AgentRuntimeDiagnosisAdapter` 只是把现有 `AgentRuntime.run()` 适配成 `DiagnosisAgent.diagnose()`，不会返回写死结果。当前 OpenRouter 四阶段请求是真实调用。

### 5.6 Critical 当前最重要的已知问题

当前现病史保存格式为：

```text
问：{prompt_text}
答：{answer}
```

下一轮 Rules 又扫描完整的“主诉 + 现病史”。由于问题模板本身包含“上腹、下腹、绞痛、几天”等关键词，即使患者回答“我不知道”，模板文字也可能被错误当成患者已经提供的信息。

这是接手者必须优先修复的 P0 问题：

- 完整问答仍可保留给 UI 和审计。
- Agent 判断应读取 answer-only 或结构化事实视图。
- Prompt 文本不得参与充分性关键词匹配。
- “不知道”“不清楚”“无法描述”应被识别为未知，而不是有效信息。

其他限制：

- 当前 confidence 只是固定的 `0.65` 或 `0.9`，没有校准。
- 规则不理解复杂否定、同义表达、错别字和回答矛盾。
- 疼痛维度覆盖不完整，严重度、起病方式、诱因等没有系统规则。
- 一轮会机械地展示全部缺失问题，没有智能排序和合并。
- 第 3 轮后仍不充分时会静默进入病历确认页；这是交互上限，不代表模型判断已充分。
- Critical 当前不使用 KG 或 RAG。KG/RAG 只进入提交后的 Diagnosis Runtime。

### 5.7 交给后续开发者的替换方式

后续开发不需要修改患者页面、HTTP 契约、数据库状态机或 Diagnosis Worker。推荐步骤：

1. 实现同一个 `CriticalAgent.assess()` Protocol。
2. 输入使用结构化患者事实，而不是包含问题模板的拼接文本。
3. 返回现有严格 `SufficiencyVerdict`，保持稳定问题 ID 和维度。
4. 在 `build_critical_agent()` 中装配新实现，或正式切换现有 `llm` 模式。
5. 保留错误 fail-closed、病例版本校验、幂等和最大轮次保护。
6. 使用经过授权和脱敏的真实病例短句集验证充分性、问题相关性和轮数。

## 6. Diagnosis Agent：真实四阶段链路

### 6.1 提交与异步任务

电子病历预览页不会自动执行 Diagnosis。患者必须点击“提交进入诊断”，调用：

```http
POST /api/v1/patient/cases/{caseId}/submit
```

Service 先执行：

- 主诉、年龄和性别完整性校验。
- 最新 Critical 充分性闸门校验。
- 电子病历文本拼装与脱敏。
- 确定性红旗识别和安全分级。
- 创建 `analysis_jobs` 队列任务。

随后后台 Worker 领取任务，而不是让 HTTP 请求一直等待模型完成。

### 6.2 DiagnosisAgent 适配器不是 Mock

FastAPI 启动时：

1. `build_runtime(settings)` 加载 KG、索引和 LLM Provider。
2. `build_diagnosis_agent(runtime)` 将 Runtime 暴露为 `DiagnosisAgent`。
3. Worker 持有该接口并在任务线程中调用 `diagnose()`。

`AgentRuntimeDiagnosisAdapter` 的核心行为只是：

```python
def diagnose(self, case, progress):
    return self._runtime.run(case, progress)
```

它没有预设诊断结果，也没有跳过 OpenRouter 请求。Fake Provider、Fake Graph 和 Fake Index 只在测试中使用。

### 6.3 本地 KG/RAG 预处理

Worker 调用 Runtime 后，先执行：

1. `GraphSnapshot.score_paths(case_text)`：匹配图谱别名，计算 `Evidence → Mechanism → Decision` 候选路径。
2. `KnowledgeIndex.search(case_text, limits)`：检索 `text_units`、`entities` 和 `communities`。

任何 KG 或索引完整性错误都会 fail closed，不会绕过知识层静默调用模型。

### 6.4 OpenRouter 四阶段

当前 OpenAI-compatible 配置为：

```text
Base URL: https://openrouter.ai/api/v1
Model:    deepseek/deepseek-v4-flash-0731
Endpoint: https://openrouter.ai/api/v1/chat/completions
```

Runtime 依次执行四个逻辑阶段：

| 进度 | 阶段 | 主要输入 | 主要输出 |
|---|---|---|---|
| 25% | Evidence | 病例、KG evidence candidates | 阳性/阴性证据 |
| 50% | Mechanism | Evidence、KG mechanism candidates、RAG | 临床机制 |
| 72% | Diagnosis | Evidence、Mechanism、KG decisions、RAG | 候选方向、鉴别、检查、处置 |
| 90% | Critic | 病例及前三阶段结构化结果 | 缺口、风险、是否可下结论 |

正常且无重试时是四次独立 LLM 请求，不是一次请求后在本地拆分。若配置了 Provider 重试，实际远端请求数可能超过四次；成本控制由 `GASTROMAS_LLM_MAX_ATTEMPTS` 等参数决定。

每个阶段都要求严格 JSON 输出，并再次通过 Pydantic Schema 校验。模型原始响应和思维链不会直接持久化或发送到前端。

### 6.5 Critic 当前完成了什么

Critic 会输出：

- 风险和逻辑缺口。
- 缺失信息。
- 建议关闭的节点和切断的边。
- 是否建议 rollback 或 rewrite。
- 是否需要后续追问。
- 是否允许得出结论。

Runtime 据此设置 `needs_clinician_review` 并形成医生复核建议。

当前尚未实现的闭环：

- Critic 不会真的修改 KG 节点或边。
- 不会自动回滚到 Evidence、Mechanism 或 Diagnosis 重跑。
- 不会自动重写上一阶段输出。
- 不会在 Diagnosis 后重新向患者发问并再次分析。

因此当前 Critic 是“真实模型审查 + 结构化复核建议”，还不是自治纠错循环。

### 6.6 结果持久化与展示

四阶段成功后生成严格 `AnalysisResult`，主要包含：

- `evidence`
- `mechanisms`
- `decisions`
- `critic`
- `review_recommendations`
- `needs_clinician_review`
- `provenance`
- `knowledge_citations`
- `generated_at`

Worker 在同一完成事务中：

- 将 Job 置为 `succeeded / 100%`。
- 将病例置为等待医生或需要医生复核。
- 将完整结果写入 `analyses.result_json`。
- 写入任务和病例审计记录。

患者端故意只展示经过 allowlist 的安全字段：

- AI 初步可能方向。
- 建议检查。
- 导诊科室。
- 固定安全提示和下一步行动。

患者端不会收到原始 Evidence、Mechanism、Critic flags、完整推理路径或 Provider 原文。

医生端可以查看：

- Evidence 与 Mechanism。
- Diagnosis 决策和可审计路径。
- Critic 缺口与复核建议。
- KG/RAG provenance 和知识引用。

患者页面将内部的 `retrieving / evidence / mechanism / diagnosis / critic` 阶段统一折叠为“分析中”。因此只看患者前端无法判断后台正在执行哪一阶段，这是投影隔离设计，不是链路没有运行。

## 7. 当前 KG 与索引的真实含义

当前磁盘上确实存在可以被 Runtime 加载和校验的 KG 快照及物化索引，但内容是合成演示数据：

```text
KG version:     synthetic-ui-demo-v1
nodes:          348
edges:          1599
documents:      2591

index version:  knowledge-index-v1
text units:     2591
entities:       348
communities:    37
embedder:       blake2b-char-ngram-v1
```

这意味着：

- KG/索引加载、哈希校验、路径评分、检索和 Prompt 注入链路可以真实运行。
- 数据内容只用于 UI 和工程联调，不能声称来自真实医学指南或文献。
- 当前 1536 维向量是确定性的字符 n-gram Hashing，不是医学语义 Embedding。
- DeepSeek 仍可能依靠自身预训练知识生成看似合理的内容，不能把这种结果归因于当前 KG。
- 接入真实医学 KG 后必须重新构建索引，并做来源、授权、版本、引用和临床质量验证。

因此，当前成功任务证明的是工程通道可用，而不是医学知识已达到生产水平。

## 8. 主要 HTTP 接口

| 方法 | 路径 | 作用 |
|---|---|---|
| `POST` | `/api/v1/patient/me/cases` | 创建患者自有草稿病例 |
| `POST` | `/api/v1/patient/cases/{caseId}/speech/transcriptions` | 上传音频并转写，不修改病例 |
| `PUT` | `/api/v1/patient/cases/{caseId}/intake` | 保存患者确认的主诉和权威人口学投影 |
| `GET` | `/api/v1/patient/cases/{caseId}/medical-record` | 读取电子病历 |
| `POST` | `/api/v1/patient/cases/{caseId}/critical-assessment` | 执行一轮 Critical 充分性评估 |
| `GET` | `/api/v1/patient/cases/{caseId}/critical-assessment` | 读取最新 Critical 评估 |
| `PUT` | `/api/v1/patient/cases/{caseId}/clarification` | 保存一轮补问回答并追加现病史 |
| `POST` | `/api/v1/patient/cases/{caseId}/submit` | 通过闸门后创建异步 Diagnosis Job |
| `GET` | `/api/v1/patient/analysis-jobs/{jobId}` | 查询安全化的分析状态与进度 |
| `POST` | `/api/v1/patient/analysis-jobs/{jobId}/retry` | 失败后创建新 Job 并重跑完整链路 |
| `GET` | `/api/v1/patient/cases/{caseId}` | 读取患者安全结果投影 |

患者写接口统一使用：

- Cookie 会话认证。
- CSRF 防护。
- 病例 ownership 校验。
- `Idempotency-Key`。
- 需要版本更新时使用 `If-Match` 和 `expectedRevision`。

## 9. 当前运行配置与启动注意事项

### 9.1 关键环境变量

以下是当前链路所需的核心配置示例。API Key 必须由启动进程的环境注入，不能写入仓库、文档、日志或命令历史：

```bash
export GASTROMAS_AGENT_MODE=agents
export GASTROMAS_EXTERNAL_LLM_ENABLED=true
export GASTROMAS_QUESTIONNAIRE_REQUIRED=false

# WSL 默认用户目录位于 ext4；启动前仍应确认解析结果不在 /mnt/*。
GASTROMAS_LOCAL_DATA_DIR="$HOME/.local/share/gastromas"
mkdir -p -- "$GASTROMAS_LOCAL_DATA_DIR"
export GASTROMAS_DATABASE_PATH="$GASTROMAS_LOCAL_DATA_DIR/gastromas.sqlite3"

export GASTROMAS_CRITICAL_AGENT_MODE=llm
export GASTROMAS_CRITICAL_AGENT_MIN_COMPLAINT_CHARS=8
export GASTROMAS_CRITICAL_AGENT_MAX_CLARIFICATION_ROUNDS=3
export GASTROMAS_CRITICAL_AGENT_TIMEOUT_SECONDS=60

export GASTROMAS_LLM_BASE_URL=https://api.deepseek.com
export GASTROMAS_LLM_ALLOWED_HOSTS=api.deepseek.com
export GASTROMAS_LLM_MODEL=deepseek-v4-flash
export GASTROMAS_LLM_THINKING=disabled
export GASTROMAS_LLM_SEND_THINKING=true
export GASTROMAS_LLM_SEND_REASONING_EFFORT=false
export GASTROMAS_LLM_SEND_RESPONSE_FORMAT=true
export GASTROMAS_LLM_STRICT_JSON_SCHEMA=false
export GASTROMAS_LLM_REQUIRE_PARAMETERS=false

export GASTROMAS_SPEECH_PROVIDER=qwen3_asr
export GASTROMAS_SPEECH_MODEL=Qwen/Qwen3-ASR-1.7B
export GASTROMAS_SPEECH_MODEL_REVISION=7278e1e70fe206f11671096ffdd38061171dd6e5
export GASTROMAS_SPEECH_DEVICE=cuda
export GASTROMAS_SPEECH_COMPUTE_TYPE=bfloat16

read -rsp 'DeepSeek API Key: ' DEEPSEEK_API_KEY
echo
export DEEPSEEK_API_KEY
```

Settings 直接读取启动进程环境；仅创建 `.env` 文件不会自动生效。必须在启动 uvicorn 的同一个 Shell 或服务管理器中导出变量。

### 9.2 启动方式

后端入口：

```bash
cd app/backend
# 先激活通过 `uv sync --extra speech-qwen --extra test --locked`
# 创建的 Linux 虚拟环境，并确认上节的 DATABASE_PATH 已指向 WSL ext4。
python -m uvicorn gastromas_api.main:app --host 127.0.0.1 --port 8000
```

前端入口：

```bash
cd app/web
npm run dev -- --host 127.0.0.1 --port 5173
```

Vite 通过 `/api` 代理到 FastAPI。浏览器访问：

```text
http://127.0.0.1:5173/patient
```

### 9.3 WSL 与 SQLite

当前后端、Qwen CUDA 环境和 SQLite 安全文件操作按 Linux/WSL 运行。不要把正在使用 WAL 的 SQLite 数据库放在 `/mnt/c` 等 WSL DrvFS 目录。此前已经观察到 SQLite `-shm` mmap 在 DrvFS 上触发 `SIGBUS`，导致 Worker 先失去健康状态，随后后端进程退出。

建议：

- 源码、只读 KG 和索引可以位于 Windows 挂载目录。
- SQLite 数据库放在 WSL ext4，例如用户目录下的应用数据目录。
- Qwen 使用独立且依赖完整的 Linux 虚拟环境。
- 不要用原生 Windows Python 启动当前后端安全文件逻辑。

### 9.4 启动后检查

先检查：

```http
GET /api/v1/health/live
GET /api/v1/health/ready
```

`ready` 至少应满足：

```text
status = ready
mode = agents
worker = healthy
KG/index 计数与 manifest 一致
```

注意：`ready` 只能证明本地配置、KG、索引和 Worker 已准备好，不会提前向 OpenRouter 发起付费请求，也不能证明 API Key 和模型响应契约一定正确。必须使用一条无真实个人信息的测试病例完成 `submit → job succeeded → result` 才能验证远端四阶段链路。

## 10. 测试与验收建议

### 10.1 语音与病例

至少验证：

- 麦克风权限拒绝后可改用文字。
- WebM/Opus 和目标 Safari 容器可被后端解码。
- 多段录音按顺序追加，不覆盖手工修改。
- 转写失败不改变已有文字。
- 超过 500 字不截断，发送按钮禁用。
- 音频不写磁盘、不进入日志。
- 姓名、年龄、性别来自后端档案而非前端伪造。

### 10.2 Critical

至少验证：

- `肚子疼` 返回部位、性质、时长等补问。
- 只回答一部分时仍只追问真实缺失维度。
- “不知道”不会被当成有效事实。
- Prompt 模板文字不会污染下一轮判断。
- 修改主诉后旧 assessment 失效。
- 最大轮次策略有显式产品提示和审计。

### 10.3 Diagnosis

至少验证：

- `ready.mode=agents`，而不是 `kg_only`。
- 一个提交只创建一个 Job，幂等重放不重复收费。
- 正常无重试时完成 Evidence、Mechanism、Diagnosis、Critic 四个逻辑阶段。
- Provider provenance 为 `openai-compatible`，模型为当前 OpenRouter 模型。
- 失败时不泄露病例、API Key 或模型原始响应。
- 患者投影不包含内部推理，医生投影包含结构化证据和复核信息。
- emergency 安全提示由服务端确定性规则优先控制。

后端定向测试入口主要位于：

```text
app/backend/tests/test_speech.py
app/backend/tests/test_api_voice_intake.py
app/backend/tests/test_critical_agents.py
app/backend/tests/test_critical_clarification_service.py
app/backend/tests/test_critical_clarification_http.py
app/backend/tests/test_agent_runtime.py
app/backend/tests/test_provider.py
app/backend/tests/test_worker.py
app/backend/tests/test_projections.py
```

前端定向测试主要位于：

```text
app/web/src/features/patient/PatientComplaintChat.test.tsx
app/web/src/features/patient/PatientClarificationChat.test.tsx
app/web/src/features/patient/PatientMedicalRecord.test.tsx
app/web/src/features/patient/PatientResult.test.tsx
app/web/src/services/ApiTriageService.test.ts
```

## 11. 已知风险与后续优先级

### P0：交付 Critical 开发者

1. 使用合成小儿消化病历验证 DeepSeek 问题相关性和重复控制。
2. 由医生继续审核信息充分性 rubric 与 Prompt 表达。
3. 评估“不知道”、否定、同义表达、错别字和矛盾回答。
4. 保持 rules/stub 仅用于工程回归，不宣称为正式医学能力。
5. 对“第 3 轮后静默进入病历确认页”做可用性与安全评估。

### P0：医学数据与安全

1. 用有来源、有授权、可追溯的真实医学 KG 替换 synthetic 数据。
2. 重建知识索引，评估医学语义 Embedding，而不是仅使用字符 Hashing。
3. 为指南、文献和图谱边保存版本、许可、出处和引用。
4. 使用临床人员审核的脱敏测试集做质量与安全评测。

### P1：Diagnosis 稳定性

1. Critic 的 rollback、rewrite 和再次分析目前只产生建议，尚未闭环执行。
2. 严格 JSON/Schema 不匹配会导致 `MODEL_RESPONSE_INVALID`；当前患者端只看到安全化通用错误。
3. Retry 会新建 Job 并从头重跑全部阶段，不会从失败阶段续跑，可能产生额外模型费用。
4. 应增加不含病例正文的安全阶段失败分类、冷却和重试次数限制。
5. 红旗否定范围仍需覆盖中文并列否定等复杂表达，防止错误 emergency 或漏报。

### P1：语音质量

1. 用经过同意、脱敏且覆盖地域口音的普通话录音集评估 CER。
2. 单独统计关键症状召回率和“凭空生成症状”率。
3. 对比 Qwen3-ASR-1.7B、0.6B、faster-whisper 和候选云服务。
4. 明确 GPU 显存、冷启动、热推理和并发 SLA。

## 12. 关键代码索引

| 范围 | 关键文件 |
|---|---|
| 患者路由 | `app/web/src/app/router.tsx` |
| 主诉聊天页 | `app/web/src/features/patient/PatientComplaintChat.tsx` |
| 多段转写追加 | `app/web/src/features/patient/appendVoiceTranscript.ts` |
| 录音 Hook | `app/web/src/features/patient/useVoiceRecorder.ts` |
| 补问页面 | `app/web/src/features/patient/PatientClarificationChat.tsx` |
| 电子病历页 | `app/web/src/features/patient/PatientMedicalRecord.tsx` |
| 患者结果页 | `app/web/src/features/patient/PatientResult.tsx` |
| FastAPI 路由与装配 | `app/backend/gastromas_api/main.py` |
| 病例、Critical、Submit 服务 | `app/backend/gastromas_api/service.py` |
| ASR Provider | `app/backend/gastromas_api/speech.py` |
| Critical Protocol | `app/backend/gastromas_api/agent/critical.py` |
| Critical DTO | `app/backend/gastromas_api/agent/critical_contract.py` |
| Critical rules/LLM 实现 | `app/backend/gastromas_api/agent/critical_stub.py` |
| Runtime 工厂 | `app/backend/gastromas_api/runtime_factory.py` |
| Diagnosis Protocol/Adapter | `app/backend/gastromas_api/agent/diagnosis.py` |
| Diagnosis 四阶段编排 | `app/backend/gastromas_api/agent/runtime.py` |
| LLM Provider | `app/backend/gastromas_api/agent/provider.py` |
| Prompt | `app/backend/gastromas_api/agent/prompts.py` |
| KG 路径评分 | `app/backend/gastromas_api/agent/graph.py` |
| 知识索引 | `app/backend/gastromas_api/agent/retrieval.py` |
| 后台 Worker | `app/backend/gastromas_api/worker.py` |
| SQLite Repository | `app/backend/gastromas_api/repository.py` |
| 患者/医生投影 | `app/backend/gastromas_api/projections.py` |
| 确定性安全规则 | `app/backend/gastromas_api/security.py` |

## 13. 相关文档

- `app/docs/Agent接入技术方案.md`
- `app/docs/Web语音输入与格式病历系统改造方案.md`
- `app/docs/语音识别模型选型.md`
- `app/docs/后续工作扩展建议.md`
- `app/README.md`
- `app/backend/README.md`

## 14. 最终交接语

当前系统已经完成从患者语音到真实 OpenRouter Diagnosis 请求的工程闭环。生产链路没有使用 Fake Diagnosis 结果；临时性主要集中在三处：

1. Critical 仍使用工程规则判断充分性。
2. KG 与知识索引内容仍为 synthetic demo。
3. Diagnosis 内部 Critic 只给出复核建议，尚未形成自动回滚和重写闭环。

后续开发者应优先替换 Critical 的判断实现，同时保留现有 Protocol、HTTP 契约、病例 revision、幂等、补问状态机、异步 Job 和患者/医生投影边界。这样可以继续迭代医学能力，而无需重搭整条前后端通道。
