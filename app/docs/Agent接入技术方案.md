# Critical Agent / Diagnosis Agent 接入技术方案（已实施）

> 状态：已实施。本文记录当前前后端契约、装配方式和运行边界，不再是待实施设计稿。
> 范围：系统已接通「主诉充分性判断 Agent（Critical Agent）」与「诊断 Agent（Diagnosis Agent）」；Critical 提供 `rules` 工程启发式、可选 `llm`、联调 `stub` 和旁路 `disabled` 四种模式，Diagnosis 默认继续复用既有四阶段 `AgentRuntime`。患者 Web 不使用结构化问卷，按「主诉→补问→病历预览→手动提交→诊断」运行。
> 关联文档：`app/docs/patient-web-voice-intake-technical-plan.md`（语音主诉→电子病历，已实施）、`app/docs/superpowers/specs/2026-07-12-real-agent-integration-design.md`（现有四阶段 Agent 接入设计）。

---

## 1. 目标与边界

### 1.1 当前架构

电子病历（EMR）直接交给 **Critical Agent**，它有两个分支：

1. **信息不充分**：根据目前症状缺失的维度，诱导用户继续补充（例如只说"肚子疼"→追问"腹部哪个区域疼痛？上腹/下腹？钝痛还是放射痛？"）。用户补充后重新交给 Critical Agent 判断，形成循环。
2. **信息充分**：视为正确，将这份病历转交给 **Diagnosis Agent**，由后者根据病历内容进行诊断。

### 1.2 已实现范围与边界

| 已实现 | 明确边界 |
|---|---|
| 前后端均使用严格的 Critical / Diagnosis Protocol、DTO、HTTP 与 Service 契约 | `rules` 是确定性工程启发式，未经临床验证，不应宣传为医学判断 |
| 语音/文字→EMR→Critical→补问循环→预览手动提交→Diagnosis 全链路 | `llm` 是可选模式，只有显式启用外部模型并配置 Provider 后才可使用，不静默降级 |
| `stub/rules/llm/disabled` 配置与统一工厂装配 | 不重写现有四阶段 `AgentRuntime`；Diagnosis 通过适配器复用它 |
| 患者 Web 不渲染结构化问卷；补问信息写入 EMR `presentIllness` | 仓库仍是 code-only，不包含 KG、知识索引、病例数据库或密钥 |

### 1.3 完成标准

1. 前端可完成：录音/文字 → EMR → Critical 评估 →（不充分）补问 → 补充后再评估 →（充分）病历预览 → 患者手动提交 → 诊断结果。
2. 后端提供严格契约的单数 HTTP 端点、Service 方法、Agent Protocol、四种 Critical 模式与单元/契约测试。
3. 替换 Critical 或 Diagnosis 实现时，**不需要改动 HTTP 层、Service 状态机、前端契约**，只调整 `runtime_factory`/agent 工厂装配。
4. 医生端、微信小程序兼容链路、`kg_only` 模式和既有安全边界保持不变；患者 Web 不再要求结构化问卷。

---

## 2. 现有架构梳理（已通读）

### 2.1 技术栈

- **前端** `app/web`：React 19 + Vite 8 + TypeScript 6 + react-router-dom 7；测试 vitest + playwright + @testing-library；lint oxlint。无全局状态库，使用 feature-local hook + 服务上下文注入（`serviceContext.ts` + `providers.tsx`）。
- **后端** `app/backend`：FastAPI + Python 3.12 + Pydantic v2 + SQLite（标准库 `sqlite3`，显式事务/WAL）+ httpx；测试 pytest。语音为可选依赖（`qwen3_asr` / `faster_whisper`）。
- **连接方式**：前端通过 `HttpClient`（fetch，`credentials: include`，同源 HttpOnly cookie + CSRF）调用后端 `/api/v1/*`；Vite 开发代理 `/api` → `http://127.0.0.1:8000`。所有契约严格 camelCase，响应带运行时类型守卫校验。

### 2.2 已实现的「语音→文字→电子病历」链路

这是新架构的上游，已经落地：

```
患者录音/文字
  └─ POST /api/v1/patient/cases/{caseId}/speech/transcriptions   (multipart STT)
        → SpeechTranscriptionView{ transcriptionId, text, language, durationMs }
患者确认/编辑文字
  └─ PUT  /api/v1/patient/cases/{caseId}/intake                   (chief_complaint + source + transcriptionId)
        → PatientMedicalRecordView{ caseId, patientName, age, sex, chiefComplaint, revision, updatedAt }
查看 EMR
  └─ GET  /api/v1/patient/cases/{caseId}/medical-record
```

- 后端：`main.py:1264`（STT 端点）、`main.py:1320`（intake 端点）、`main.py:1368`（medical-record 端点）；服务层 `service.py:172` `CaseService.save_patient_intake`；EMR 领域模型 `patient_intake.py:27` `PatientMedicalRecord`。
- 前端：`features/patient/PatientComplaintChat.tsx`（对话式采集 → `savePatientIntake` → 跳转 `/patient/cases/:caseId/record`）、`PatientMedicalRecord.tsx`（四字段病历预览页）、`useVoiceRecorder.ts`、`VoiceComposer.tsx`、`appendVoiceTranscript.ts`；服务层 `services/ApiTriageService.ts:150` `transcribePatientSpeech` / `:169` `savePatientIntake` / `:188` `getPatientMedicalRecord`。

**EMR 当前四字段**：`patientName / age / sex / chiefComplaint`（姓名、年龄、性别由服务端从 `patient_profiles` 权威生成，主诉来自患者确认文本）。本方案在此基础上**新增 `presentIllness`（现病史）字段**，作为补问信息的归集地——主诉与现病史同属一份病历，共同构成 Critical/Diagnosis Agent 的输入。

### 2.3 现有的诊断管线（已实现，位于 EMR 之后）

现有诊断发生在 `submit` 之后，跑在后台 worker 上，输入是**完整问卷答案**拼出的脱敏 `case_text`（不只是 EMR）：

```
POST /patient/cases/{caseId}/submit  (要求 CORE_QUESTIONS 全部作答)
  → CaseService.submit: 校验 → build_case_text → redact → 建 analysis_job → case.status: draft→analyzing
AnalysisWorker 后台执行 AgentRuntime.run(case_text):
  retrieving → evidence → mechanism → diagnosis → critic → finalizing
  → AnalysisResult{ diagnoses, differential_diagnoses, recommended_exams, management,
                    triage_departments, reasoning_paths, critic, needs_clinician_review, provenance, ... }
  → 持久化 → case.status: waiting | needs_clinician_review
医生端接诊 → in_consultation → completed
```

- 四阶段 Prompt：`agent/prompts.py`（`EVIDENCE/MECHANISM/DIAGNOSIS/CRITIC`，`PROMPT_VERSION=gastromas-four-stage-v2`）。
- 运行时：`agent/runtime.py:229` `AgentRuntime.run`；阶段输出模型 `runtime.py:43-141`。
- Provider：`agent/provider.py` `JsonLlmClient.complete(stage, system_prompt, payload)`（OpenAI 兼容、JSON response_format、安全前言、不泄露）。
- Worker：`worker.py:577` `_run_claim` → `service.agent_case()` → `runtime.run()`。
- 装配：`runtime_factory.py:59` `build_runtime` 按 `agent_mode`（`agents`/`kg_only`）构造 `RuntimeBundle`。
- 模式与配置：`config.py:177` `agent_mode`、`external_llm_enabled`、`llm_*`；`agents` 模式需 `external_llm_enabled=true` + `llm_api_key`，否则 readiness 503，**不静默降级**。
- 问卷：`questionnaire.py`，`CORE_QUESTIONS`（`chief_complaint/duration/red_flags/medication` 必答）。

### 2.4 关键结论：新架构与现有管线的关系

| 维度 | 现有管线 | 你要的新架构 |
|---|---|---|
| 触发时机 | `submit` 之后（问卷全答完） | EMR 生成之后、问卷/submit 之前 |
| 输入 | 完整问卷脱敏 `case_text` | **仅 EMR（主诉+人口学）**，后续叠加补问 |
| 是否与患者交互 | 否（后台一次性跑完） | **是**（不充分时与患者多轮补问循环） |
| 产物 | 诊断 `AnalysisResult` → 医生 | 充分性裁决 + 补问；充分后→诊断 |

→ **Critical Agent 是全新部件**（EMR 级别的前置充分性闸门 + 患者交互循环）。
→ **Diagnosis Agent 在概念上是"根据病历诊断"的那一步**，其第一个具体实现**复用现有四阶段 `AgentRuntime`**（已确认，决策点 A）。
→ **补问信息与病历一体化**：补问不单独成轨，而是追加进 EMR 的 `presentIllness`（现病史），主诉+现病史同属一份病历（已确认，决策点 B）。

---

## 3. 总体架构（当前）

```mermaid
flowchart LR
    A["患者语音/文字"] --> B["STT 接口<br/>(已实现)"]
    B --> C["save_patient_intake<br/>生成 EMR(已实现)"]
    C --> D["POST /critical-assessment<br/>(同步)"]
    D --> E{"CriticalAgent.assess<br/>(Protocol; rules/llm/stub/disabled)"}
    E -- "不充分" --> F["返回 follow_up_prompts<br/>missing_dimensions"]
    F --> G["患者补问对话 UI<br/>(新增, 语音/文字)"]
    G --> H["PUT /clarification<br/>追加进 EMR 现病史, revision+1"]
    H --> D
    E -- "充分" --> I["回病历预览页<br/>submit 解锁, 患者手动点击"]
    I --> J["POST /submit (既有)<br/>校验 sufficient, EMR-only case_text"]
    J --> K["AnalysisWorker<br/>DiagnosisAgent.diagnose<br/>(Protocol; 默认实现=现有 AgentRuntime)"]
    K --> L["AnalysisResult<br/>→ 医生端/患者安全投影"]
    J --> K["AnalysisResult<br/>→ 医生端/患者安全投影"]
```

设计要点：

- **Critical 评估用同步端点**：它是"主诉够不够"的快速判断 + 产出补问，不是重推理，走同步请求/响应，复用既有 intake 的 revision/幂等/ownership 保护。状态记在新增的 `critical_assessments` 表，支持刷新恢复。
- **Diagnosis 仍走既有异步 worker**：复用 `AnalysisWorker` + `analysis_jobs`，只是把 worker 内部对 `runtime.run()` 的直接调用换成对 `DiagnosisAgent.diagnose()` 的调用（薄 seam），默认实现是现有 `AgentRuntime` 的适配器。这样诊断阶段的重试/恢复/进度/租约全部复用，不重造。
- **Agent 内部逻辑是黑盒**：前后端只依赖 Protocol/DTO；当前 rules/llm 与 Diagnosis adapter 均通过工厂注入，后续实现仍可独立替换。

---

## 4. 后端接口实现

### 4.1 领域模型（`gastromas_api/agent/critical_contract.py`）

与 `patient_intake.py` 同风格：纯领域值，无 HTTP/持久化耦合，`extra=forbid`、`frozen`、`strict`。

```python
# EMR 扩展（在现有 PatientMedicalRecord 上新增「现病史」字段，与主诉一体）
#   chief_complaint: str   —— 主诉，患者原始一句话摘要（保持 1-500，不膨胀）
#   present_illness: str   —— 现病史，初始为主诉内容，随每轮补问追加结构化片段
#                             （如「【部位】上腹部；【性质】钝痛，餐后加重」）
#   两者同属一份病历；Critical 与 Diagnosis 都读 chief_complaint + present_illness 整体。

# 输入：交给 Critical Agent 的病例快照
class CriticalAgentCase(StrictAgentModel):
    case_id: str
    medical_record: PatientMedicalRecord           # 复用扩展后的 EMR（含 present_illness）

# 补问输入按稳定 prompt id 回答；exchange 用于聊天恢复与轮次计数。
# 它不是诊断的独立输入，诊断权威输入仍是整份 EMR。
class ClarificationAnswer(StrictAgentModel):
    prompt_id: str
    value: str

class ClarificationExchange(StrictAgentModel):
    id: str
    case_id: str
    round: int
    prompts: list[FollowUpPrompt]
    answers: list[ClarificationAnswer]
    appended_present_illness: str
    created_at: datetime

# 输出：充分性裁决
class MissingDimension(StrictAgentModel):
    dimension: Literal["location","quality","duration","severity",
                       "onset","aggravating","associated","context","other"]
    reason: str = Field(max_length=300)

class FollowUpPrompt(StrictAgentModel):
    id: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    dimension: str
    prompt_text: str = Field(min_length=1, max_length=500)   # "请问您是腹部的哪个区域疼痛？"
    expects: Literal["free_text","single","multi"] = "free_text"
    options: list[str] = Field(default_factory=list, max_length=12)  # choice 时用

class SufficiencyVerdict(StrictAgentModel):
    case_id: str
    sufficient: bool
    missing_dimensions: list[MissingDimension] = []
    follow_up_prompts: list[FollowUpPrompt] = []
    confidence: float = Field(ge=0, le=1)
    agent_version: str
    assessed_at: datetime
    # 不含原始 LLM 响应/reasoning/审计字段（与现有 FORBIDDEN_AUDIT_KEYS 一致）
```

### 4.2 Agent 协议（`gastromas_api/agent/critical.py`）

复用现有 `ProviderProtocol` / `AgentRuntime` 的 Protocol 风格。

```python
class CriticalAgent(Protocol):
    agent_version: str
    def assess(self, case: CriticalAgentCase) -> SufficiencyVerdict: ...

class CriticalAgentError(ProblemException):
    def __init__(self, code: str) -> None: ...
    # code ∈ {CRITICAL_AGENT_UNAVAILABLE, CRITICAL_AGENT_RESPONSE_INVALID, ...}
```

### 4.3 Critical Agent 四种模式

`runtime_factory` 按配置装配统一的 `CriticalAgent` Protocol：

- `rules`：确定性工程启发式，覆盖核心部位、性质、持续时间以及可配置的补问维度；不调用外部模型。该模式用于工程运行与回归，**未经临床验证**。
- `llm`：复用 `JsonLlmClient`、`CRITICAL_PROMPT` 与 `SECURITY_PREAMBLE`，只接受符合 schema 的 JSON。必须显式启用外部模型并配置 Provider；不可用或响应非法时分别返回稳定错误，不能回退到 rules/stub。
- `stub`：关键词桩，只用于测试和联调，不是医学判断。
- `disabled`：不调用 Agent，框架返回允许提交的裁决并附带“未启用充分性核查”提示。

本地 `rules`/联调 `stub` 的最低核心行为为：

- `chief_complaint` 同时包含「部位词」（上腹/下腹/右下腹/脐周/…）+「性质词」（钝痛/绞痛/放射/烧灼/…）+「时间词」（昨/今/天/周/年/…）→ `sufficient=True`。
- 否则 `sufficient=False`，按缺失维度产出 1–3 条 `FollowUpPrompt`（部位缺失→问位置；性质缺失→问疼痛性质；时间缺失→问起病时长）。

> `rules` 与 `stub` 都不能声称经过临床验证；`llm` 输出同样只用于导诊与医生复核辅助。

### 4.4 Diagnosis Agent 协议与适配器（`gastromas_api/agent/diagnosis.py`）

```python
class DiagnosisAgent(Protocol):
    agent_version: str
    def diagnose(self, case: AgentCase, progress: Callable[[str, int], None]) -> AnalysisResult: ...

# 默认实现：把现有四阶段 AgentRuntime 适配成 DiagnosisAgent（行为不变）
class AgentRuntimeDiagnosisAdapter:
    agent_version = AGENT_VERSION
    def __init__(self, runtime: AgentRuntime): self._runtime = runtime
    def diagnose(self, case, progress): return self._runtime.run(case, progress)
```

`worker.py:623` 由 `self.runtime.run(agent_case, persist_progress)` 改为 `self.diagnosis_agent.diagnose(agent_case, persist_progress)`；`runtime_factory` 构造 `DiagnosisAgent` 注入 worker。**这是把"诊断步骤"变成可替换 seam 的唯一改动点**，后续真实 Diagnosis Agent 只需新建一个实现并在工厂切换。

### 4.5 Service 层（`service.py` 新增方法）

```python
class CaseService:
    def assess_critical(self, case_id, patient_id, *, idempotency_key, request_id=None) -> SufficiencyVerdict:
        # 1. ownership + revision 校验（复用 _owned_patient_case_and_profile）
        # 2. 只允许 case.status=='draft' and analysis_status=='not_started'
        # 3. 组装 CriticalAgentCase（扩展后的 EMR，含 chief_complaint + present_illness）
        # 4. self.critical_agent.assess(case) → verdict
        # 5. 持久化 verdict 到 critical_assessments 表（最新一条 + 历史）
        # 6. 幂等记录 + 审计（action='critical_assessed'）
        # 7. 返回 verdict

    def save_clarification(self, case_id, patient_id, answers, *, expected_revision,
                           idempotency_key, request_id=None) -> ClarificationResult:
        # 1. ownership + revision CAS
        # 2. 仅 draft 可追加
        # 3. 把本轮补问回答规整为可读片段，追加进 EMR 的 present_illness（现病史），revision+1
        #    —— 主诉 chief_complaint 保持不动；现病史与主诉同属一份病历（一体化）
        # 4. 同步记录 ClarificationExchange（仅用于前端聊天渲染/恢复，非诊断输入）
        # 5. 返回 exchange + 最新 case；HTTP 投影为 ClarificationExchangeView
```

> **已确认（决策点 B）**：补问信息与病历一体化——追加进 EMR 的 `presentIllness`（现病史），不再单独存 transcript 再合并。`_build_case_text` 只需把 `present_illness` 纳入 `case_text`，Diagnosis Agent（=现有 AgentRuntime）即读到完整信息，无需额外合并步骤。

### 4.6 HTTP 端点（`main.py`，复用既有鉴权/中间件）

| 方法 | 路径 | 请求 | 响应 | 鉴权 |
|---|---|---|---|---|
| POST | `/api/v1/patient/cases/{caseId}/critical-assessment` | `Idempotency-Key` | `CriticalAssessmentView` | `_patient_mutation` |
| GET  | `/api/v1/patient/cases/{caseId}/critical-assessment` | — | 最新 `CriticalAssessmentView` | `_patient_read` |
| PUT  | `/api/v1/patient/cases/{caseId}/clarification` | `{answers:[{promptId,value}], expectedRevision}` + `If-Match`/`Idempotency-Key` | `ClarificationExchangeView` | `_patient_mutation` |

`CriticalAssessmentView` 使用 camelCase，包含 `{caseId, mode, sufficient, missingDimensions[], followUpPrompts[], confidence, agentVersion, assessedAt, round, maxRounds, notice}`。`PUT /clarification` 返回本轮 `ClarificationExchangeView`；前端随后重新读取 `/medical-record` 取得已递增 revision 和最新 `presentIllness`。

错误码沿用 `ProblemException` 风格：`CRITICAL_AGENT_UNAVAILABLE`、`CRITICAL_AGENT_RESPONSE_INVALID`、`INVALID_STATE_TRANSITION`、`VERSION_CONFLICT`、`VALIDATION_ERROR`。

#### 4.6.1 `submit` 闸门与诊断入口（决策点 D + G 落地）

`submit` 仍用既有 `POST /api/v1/patient/cases/{caseId}/submit`，但语义/校验调整：

- **充分性闸门**：`submit` 前服务端校验该 case 存在「最新一条 `critical_assessments.sufficient=true`」；否则返回 `CRITICAL_ASSESSMENT_REQUIRED`。`critical_agent_mode=disabled` 时跳过此闸门，直接放行（前端同步给提示，见 §5.5）。
- **患者主动提交**：提交始终由患者在前端点击触发，系统不自动 submit（便于患者继续补充）。
- **EMR-only 输入**：`questionnaire_required=False` 时，`submit` 不再校验 `CORE_QUESTIONS`；`_build_case_text` 改为基于 EMR 的 `chief_complaint + present_illness` 构造 `case_text`（脱敏后交 Diagnosis Agent）。既往依赖问卷答案的路径走 `questionnaire_required=True` 保留兼容。
- 提交后流程不变：建 `analysis_job` → `cases.status: draft→analyzing` → worker 跑 `DiagnosisAgent.diagnose`。

### 4.7 持久化与状态（`repository.py`，只增表、不改既有病例表）

为不破坏既有 `CaseStatus`/`PatientCaseView` 契约（web+小程序+医生端共用），不新增 case 状态枚举，也不对旧 `cases` 表执行加列迁移。现病史、裁决和补问轮次分别使用增量表：

```sql
CREATE TABLE case_present_illness (
  case_id TEXT PRIMARY KEY REFERENCES cases(id) ON DELETE CASCADE,
  present_illness TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL
);

CREATE TABLE critical_assessments (
  id TEXT PRIMARY KEY,
  case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
  mode TEXT NOT NULL,
  sufficient INTEGER NOT NULL,
  missing_dimensions_json TEXT NOT NULL,
  follow_up_prompts_json TEXT NOT NULL,
  confidence REAL NOT NULL,
  agent_version TEXT NOT NULL,
  round INTEGER NOT NULL,
  max_rounds INTEGER NOT NULL,
  notice TEXT,
  assessed_at TEXT NOT NULL
);

CREATE TABLE clarification_exchanges (
  id TEXT PRIMARY KEY,
  case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
  round INTEGER NOT NULL,
  prompts_json TEXT NOT NULL,
  answers_json TEXT NOT NULL,
  appended_present_illness TEXT NOT NULL,
  created_at TEXT NOT NULL
);
```

- Critical 循环期间 `cases.status` 始终保持 `draft`、`analysis_status='not_started'`，与现有 `save_patient_intake` 完全兼容。
- 进入诊断（`submit`）才转入 `analyzing`，复用既有状态机。`_build_case_text` 把 `present_illness`（现病史）纳入 `case_text`——主诉与现病史一体进入诊断，Diagnosis Agent 直接读到完整信息。
- readiness：`rules`/`stub`/`disabled` 不依赖外部 LLM；`llm` 只有 Provider 配置完整时才可装配。KG 与索引仍必须按 code-only 数据边界在本地准备。

### 4.8 配置（`config.py` / `.env.example`）

```python
critical_agent_mode: Literal["stub","rules","llm","disabled"] = "stub"
critical_agent_min_complaint_chars: int = 8
critical_agent_max_clarification_rounds: int = 5   # 0 = 不限；用户对该上限持保留意见，默认值可调
questionnaire_required: bool = False                # 本期新流程不要求结构化问卷（前端已屏蔽）
# llm 模式复用现有 llm_* / external_llm_enabled / JsonLlmClient
```

- `stub`：无需 LLM/密钥，只用于联调和测试。
- `rules`：无需 LLM/密钥的工程启发式模式，未经临床验证。
- `disabled`：不调用 Critical Agent，服务端合成 `sufficient=true` 且带风险提示的 assessment，submit 可用（决策点 C）。
- `llm`：复用 `JsonLlmClient` + `CRITICAL_PROMPT` + `SECURITY_PREAMBLE`；必须显式启用外部模型并配置 Provider，不静默降级。
- `critical_agent_max_clarification_rounds`：单位是"轮"（一轮 = 一次 assess + 一批 follow_up_prompts），**不是单题计数**——一轮可同时问"持续多久/具体哪里/既往病史"等多条。默认 5 轮，`0` 表示不限；用户对硬上限持保留意见，故默认值可调且可关（决策点 E）。
- `questionnaire_required=False`：新流程以 EMR（主诉+现病史）为诊断输入，`submit` 不再要求 `CORE_QUESTIONS`；`_build_case_text` 改为基于 EMR 构造（决策点 G）。保留开关以便需要时恢复问卷门禁。

---

## 5. 前端接口实现

### 5.1 契约（`api/contracts.ts`，camelCase + 运行时守卫）

```ts
export interface ApiMissingDimension { dimension: string; reason: string }
export interface ApiFollowUpPrompt {
  id: string; dimension: string; promptText: string;
  expects: 'free_text' | 'single' | 'multi'; options: string[]
}
export interface ApiCriticalAssessment {
  caseId: string; mode: 'stub' | 'rules' | 'llm' | 'disabled';
  sufficient: boolean;
  missingDimensions: ApiMissingDimension[]; followUpPrompts: ApiFollowUpPrompt[];
  confidence: number; agentVersion: string; assessedAt: string;
  round: number; maxRounds: number; notice: string | null
}
// + isApiCriticalAssessment / isApiFollowUpPrompt 运行时守卫

export interface ApiClarificationExchange {
  id: string; caseId: string; round: number;
  prompts: ApiFollowUpPrompt[];
  answers: Array<{promptId: string; value: string}>;
  appendedPresentIllness: string; createdAt: string
}

// 病历一体化：ApiPatientMedicalRecord 新增可选 presentIllness（现病史）
export interface ApiPatientMedicalRecord {
  caseId: string; patientName: string; age: number; sex: '男' | '女';
  chiefComplaint: string; presentIllness?: string;   // 现病史，随补问增长
  updatedAt: string; revision: number
}
// + isApiPatientMedicalRecord 守卫兼容 presentIllness（可选字段，老客户端忽略）
```

### 5.2 服务接口（`services/TriageService.ts`，`RemoteTriageService` 扩展可选方法）

```ts
export interface RemoteTriageService extends TriageService {
  // 既有: transcribePatientSpeech? / savePatientIntake? / getPatientMedicalRecord?
  assessCriticalCase?(caseId: string): Promise<ApiCriticalAssessment>
  getLatestCriticalAssessment?(caseId: string): Promise<ApiCriticalAssessment | null>
  saveClarification?(
    caseId: string,
    input: { answers: ClarificationAnswerInput[] },
  ): Promise<ApiClarificationExchange>
}
export interface ClarificationAnswerInput {
  promptId: string; value: string
}
```

`ApiTriageService` 实现这三方法（复用 `HttpClient` 的 idempotency/ifMatch/守卫/cookie，模式同 `savePatientIntake`）。保存补问后再读取 medical record，以取得最新 revision/ETag。

### 5.3 患者交互流程与路由（`app/router.tsx` + 新组件）

当前路由：

```
/patient/cases/:caseId/clarify   补问对话页（Critical 循环）
```

当前流程（`PatientComplaintChat.tsx` 的 `save` 之后）：

```
savePatientIntake → 不再直接跳 record
  → assessCriticalCase(caseId)
     ├ sufficient=true  → navigate('/patient/cases/:caseId/record')（病历预览页，submit 解锁，由患者手动提交）
     └ sufficient=false → navigate('/patient/cases/:caseId/clarify')
```

组件 `features/patient/PatientClarificationChat.tsx` 与 `PatientComplaintChat` 对齐，复用 `VoiceComposer`/`useVoiceRecorder`/`appendVoiceTranscript`：

```
进入 → getLatestCriticalAssessment（恢复上次未完成循环）
渲染 follow_up_prompts 为系统气泡（"病例助手"逐条追问）
患者语音/文字作答 → saveClarification → 再次 assessCriticalCase
  ├ sufficient → 跳转 record（不自动 submit，交患者确认）
  └ 仍不充分 → 渲染新一轮 follow_up_prompts（既往回答已并入现病史）
轮次上限 = config.critical_agent_max_clarification_rounds（默认 5，0=不限）；
  超限时提示"建议直接就诊/可继续但需人工复核"，但不强制阻断（用户对该上限持保留意见）
```

### 5.4 状态机（`domain/triage/stateMachine.ts`）

Critical 循环期间 `case.status` 仍为 `draft`，无需改既有 `CaseEvent`。补问进度保持在 `PatientClarificationChat` 的 feature-local hook（`idle→assessing→insufficient→clarifying→saving→sufficient|error`），与 `useVoiceRecorder` 状态机对齐，不污染全局 case 状态机。

### 5.5 病历预览页 = 确认与提交枢纽（`PatientMedicalRecord.tsx`，决策点 C + D 落地）

病历预览页从"只读展示"升级为**确认 + 提交枢纽**：

- 展示完整 EMR：姓名/年龄/性别/主诉 + **现病史**（`record.presentIllness`，随补问增长）。
- 拉取最新 `getLatestCriticalAssessment`，据此控制提交按钮：
  - `sufficient=true` → **"提交进入诊断"按钮启用**，由患者主动点击 → 复用 `submitTriage(caseId)` → 进入诊断。
  - `sufficient=false` → 提交按钮**禁用**，提示"信息尚未通过充分性核查"，提供"继续完善主诉"入口 → 跳转 `/patient/cases/:caseId/clarify`。
  - `critical_agent_mode=disabled` → 提交按钮启用，但顶部展示必要提示："未启用信息充分性核查，当前信息可能不足以支撑准确诊断，建议尽量描述详细。"
- 保留既有"修改主诉"入口（回 `PatientComplaintChat`），便于患者继续补充。
- 问卷（duration/red_flags/medication）相关 UI 已在前端屏蔽，本期不渲染、不收集。

> 服务层复用既有 `submitTriage(caseId)`（对应 `POST /patient/cases/{caseId}/submit`），并使用 `getLatestCriticalAssessment(caseId)` 恢复裁决。`clarification_exchanges` 在后端持久化供审计与轮次计算；当前 Web 刷新后恢复最新待答问题，并从 EMR 的 `presentIllness` 展示已确认的既往补充内容，不回放完整历史气泡。

---

## 6. 关键实现文件

### 后端 `app/backend/gastromas_api/`
| 文件 | 当前职责 |
|---|---|
| `agent/critical_contract.py` | Critical DTO、补问轮次与 assessment 包装 |
| `agent/critical.py` | `CriticalAgent` Protocol + 稳定 Error |
| `agent/critical_stub.py` 及 Critical 实现模块 | `stub/rules/llm` 实现；rules 非临床验证，llm 依赖外部 Provider |
| `agent/diagnosis.py` | `DiagnosisAgent` Protocol + `AgentRuntimeDiagnosisAdapter` |
| `agent/prompts.py` | `CRITICAL_PROMPT` 与四阶段 prompts |
| `service.py` | `assess_critical` / `save_clarification`、submit 充分性闸门、EMR-only case text |
| `worker.py` | 只依赖 `DiagnosisAgent.diagnose` |
| `runtime_factory.py` | 按模式构造 Critical Agent，并装配 Diagnosis adapter |
| `main.py` | 三个单数 Critical/clarification 端点（§4.6） |
| `patient_intake.py` / `api_models.py` | `present_illness` 领域字段与 camelCase 响应 |
| `repository.py` | `case_present_illness`、`critical_assessments`、`clarification_exchanges` 表与 CRUD |
| `config.py` | `critical_agent_mode`、轮次与问卷兼容配置 |
| `tests/` | Critical repository/service/HTTP、模式实现、Diagnosis adapter 与 worker 回归 |

### 前端 `app/web/src/`
| 文件 | 当前职责 |
|---|---|
| `api/contracts.ts` | `ApiCriticalAssessment` / `ApiClarificationExchange` + 守卫；病历含可选 `presentIllness` |
| `services/TriageService.ts` | `assessCriticalCase` / `getLatestCriticalAssessment` / `saveClarification`；提交复用 `submitTriage` |
| `services/ApiTriageService.ts` | 实现单数端点调用、幂等、If-Match、revision/ETag 刷新 |
| `features/patient/PatientClarificationChat.tsx` | 补问对话组件（循环 + 轮次上限提示） |
| `features/patient/PatientComplaintChat.tsx` | 保存后先评估再按 sufficient 分流 |
| `features/patient/PatientMedicalRecord.tsx` | 完整 EMR 预览、充分性状态与患者手动提交 |
| `app/router.tsx` | `/patient/cases/:caseId/clarify` 路由 |
| `features/patient/patient.css` | 复用既有聊天气泡样式 |
| `PatientClarificationChat.test.tsx`、`ApiTriageService.test.ts` | 新增/扩展 |

---

## 7. 数据流时序（充分分支 / 不充分分支）

```mermaid
sequenceDiagram
    participant P as 患者(前端)
    participant API as FastAPI
    participant CS as CaseService
    participant CA as CriticalAgent
    participant W as AnalysisWorker
    participant DA as DiagnosisAgent(=AgentRuntime)

    Note over P,API: 已有: 录音→STT→save_patient_intake→EMR
    P->>API: POST /critical-assessment
    API->>CS: assess_critical
    CS->>CA: assess(CriticalAgentCase)
    alt 不充分
        CA-->>CS: SufficiencyVerdict{sufficient:false, followUpPrompts}
        CS-->>API: 存 critical_assessments
        API-->>P: CriticalAssessmentView(补问)
        P->>P: 渲染补问对话(语音/文字)
        P->>API: PUT /clarification
        API->>CS: save_clarification(追加, revision+1)
        API-->>P: 最新 EMR
        P->>API: POST /critical-assessment  (再次评估, 循环)
    else 充分
        CA-->>CS: SufficiencyVerdict{sufficient:true}
        API-->>P: CriticalAssessmentView(充分)
        P->>P: 回病历预览页, submit 解锁
        P->>API: POST /submit (患者主动点击)
        API->>CS: submit → 校验 sufficient → EMR-only case_text → 建 analysis_job → status=analyzing
        W->>DA: diagnose(AgentCase)
        DA-->>W: AnalysisResult
        W->>API: finish_job → status=waiting
        API-->>P: 患者安全投影 / 医生端可见
    end
```

---

## 8. 已落地决策

| # | 决策 | 推荐 | 备选 |
|---|---|---|---|
| **A** | Diagnosis Agent 与现有四阶段 `AgentRuntime` 的关系 | ✅ **已确认：复用**——`AgentRuntime` 经 `AgentRuntimeDiagnosisAdapter` 成为 `DiagnosisAgent` 的默认实现；真实诊断 Agent 以后在工厂替换 | （已否决）新建独立 Diagnosis Agent |
| **B** | 补问回答的存储 | ✅ **已确认：与病历一体化**——补问信息直接并入 EMR 的 `presentIllness`（现病史），与 `chiefComplaint`（主诉）同属一份病历；Critical 与 Diagnosis 都读整份 EMR，无单独合并步骤 | （已否决）单独存 transcript 再合并 / 直接塞进 `chief_complaint` |
| **C** | Critical Agent `disabled` 时前端行为 | ✅ **已确认：直接进入诊断，但给出必要提示**（如"未启用信息充分性核查，当前信息可能不足以支撑准确诊断，建议尽量描述详细"），submit 可用 | （已否决）强制阻断 |
| **D** | "充分"之后的去向 | ✅ **已确认：回病历预览页，由患者手动提交**。充分时才解锁 submit；不充分时 submit 禁用并引导去补问。提交始终由患者主动触发（便于继续补充） | （已否决）充分即自动 submit |
| **E** | 补问循环上限 | ✅ **已确认：设默认值但可关闭**。默认 5 轮（一轮可含多条 follow_up_prompts，非单题计数），`critical_agent_max_clarification_rounds=0` 不限；用户对硬上限持保留意见，默认值可调 | （已否决）固定 3 轮 |
| **F** | `ApiPatientMedicalRecord` 扩展字段 | ✅ **已确认：新增可选 `presentIllness`（现病史）**，与 `chiefComplaint` 同属一份病历，向后兼容 | （已否决）单独接口查 / 不扩展 |
| **G** | 现有结构化问卷（duration/red_flags/medication） | ✅ **已确认：本期不用，前端已屏蔽**。新流程 submit 以 EMR（主诉+现病史）为输入，不要求 `CORE_QUESTIONS`；`_build_case_text` 改为基于 EMR 构造。Critical 补问承担补充信息职责 | （已否决）保留问卷为诊断前步骤 |

以上决策已经进入当前领域模型、Service 状态机和前端流程；后续替换 Agent 内部实现时不得改变这些外部契约。

---

## 9. 实施结果

1. 后端已经具备 Critical/Diagnosis Protocol、严格 DTO、持久化、Service 状态机、单数 HTTP 端点和工厂装配。
2. Critical 提供 `rules/llm/stub/disabled` 四种明确模式；rules 是工程启发式，llm 可选且依赖显式配置的外部 Provider。
3. worker 通过 `DiagnosisAgent.diagnose` 运行，默认适配既有四阶段 runtime，任务恢复、进度和持久化机制不重造。
4. Web 已使用 Critical contracts/service、补问路由、病历预览与手动提交，不再呈现结构化问卷。
5. 单元、契约、组件和端到端测试覆盖模式装配、补问循环、刷新恢复、并发保护、手动提交和 Diagnosis 回归；具体测试结果以当次验证输出为准，不固化在文档中。

---

## 10. 测试策略

- **后端**
  - `stub/rules/llm` 的 sufficient/insufficient、补问生成、严格 JSON 和显式失败行为。
  - `assess_critical`：ownership、draft 限定、幂等、审计、`disabled` 合成提示裁决。
  - `save_clarification`：promptId 白名单、现病史追加、revision+1、幂等与并发冲突。
  - `DiagnosisAgent` 适配器：输出与 `AgentRuntime.run` 严格等价（回归保护）。
  - HTTP 契约：三个端点的 camelCase、守卫、错误信封 `{error:{code,message,retryable,requestId}}`。
  - 不泄露：verdict/补问文本不入日志、不返回 LLM 原始响应（沿用 `FORBIDDEN_AUDIT_KEYS`）。
- **前端**
  - `isApiCriticalAssessment` 等守卫。
  - `ApiTriageService` 三方法的 401/409/503/恢复。
  - `PatientClarificationChat`：渲染补问、作答、循环、上限、语音失败回退文字。
  - 患者投影不含医生字段（沿用既有隔离）。
- **E2E（playwright）**：跑本地后端与确定性 Critical 模式，覆盖完整链路；外部 LLM 使用协议 fake 或独立受控环境，不把网络服务作为普通回归前提。

---

## 11. 安全、隐私与兼容

- 沿用现有安全边界：cookie+CSRF+幂等+revision、`UNTRUSTED_CLINICAL_DATA` 前言、脱敏、日志不含临床文本/密钥/token、患者/医生投影隔离。
- 补问文本与主诉同等待遇：脱敏后才能进 `case_text` 交给 Diagnosis Agent/外部 LLM。
- **不动现有 `CaseStatus` 枚举与 `PatientCaseView`/`DoctorCaseView` 核心契约**；患者 Web 增加 Critical 流程，医生端和小程序兼容字段保持可空。
- 新增表与端点为纯增量；`rules/stub/disabled` 均不依赖外部 LLM，`llm` 缺少 Provider 时明确失败。
- 问卷门禁由 `questionnaire_required` 开关控制（本期 `False`）；需要时设 `True` 恢复 `CORE_QUESTIONS` 校验与问卷式 `case_text` 构造。
- 运维旁路：`critical_agent_mode=disabled` 会保留风险提示并允许手动提交；`questionnaire_required=True` 仅用于兼容旧问卷入口，不是患者 Web 当前流程。

---

## 12. 风险与开放问题

- **工程启发式不是临床验证**：`rules` 提供确定性、可回归的充分性判断，但不同症状、年龄和风险人群仍需临床人员持续校准补问维度、文案与循环上限；`stub` 只保留给测试。
- **问卷移除的连带影响（决策点 G）**：本期 `questionnaire_required=False`，`submit` 不再校验 `CORE_QUESTIONS`、`_build_case_text` 改为 EMR-only。需确认医生端 `DoctorCaseView`/小程序不依赖问卷答案字段（字段仍可空）；若某些下游强依赖 `duration/red_flags/medication`，需在真实 Critical Agent 的补问维度中覆盖这些维度，或保留 `questionnaire_required` 开关回退。
- **Diagnosis Agent 输入变化**：复用 `AgentRuntime`，其 `case_text` 改由 EMR（主诉+现病史）构造（合并点 `service._build_case_text`），需保证不破坏现有四阶段 prompt 的输入契约与 8000 字上限；现病史可能较长，需截断/摘要策略。
- **同步 Critical 评估的延迟**：`llm` 模式下 `assess` 走外部 Provider，必须有短超时与稳定 `CRITICAL_AGENT_UNAVAILABLE`；不得在失败时静默切换为 rules/stub 或伪造充分裁决。需要运维旁路时应显式配置 `disabled`。
- **提交闸门的并发**：患者停留在预览页期间，`critical_assessments` 最新条可能被另一端会话更新；`submit` 以"最新一条 sufficient"为准并配合 `revision` CAS，避免基于过期裁决提交。
- **code-only 数据边界**：仓库不包含 KG、医学语料、知识索引或 SQLite 数据库；完整 `kg_only/agents` 联调前必须按 `backend/DATA_SETUP.md` 在本地准备获授权资产，不能把数据文件提交进 Git。

---

## 附：与现有文档的一致性

- 命名/错误码/契约风格与 `patient-web-voice-intake-technical-plan.md`、`real-agent-integration-design.md` 一致（camelCase、`ProblemException`、`Idempotency-Key`/`If-Match`、不泄露、投影隔离）。
- 不读取 `data 2`、医院病例、影像、实验数据；只处理患者在新客户端主动填写/口述的内容，与既有边界一致。
