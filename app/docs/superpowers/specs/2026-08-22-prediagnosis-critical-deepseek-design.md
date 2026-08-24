# 诊断前 Critical Agent DeepSeek 改造设计

> 日期：2026-08-22
>
> 状态：已完成交互设计，待实施计划
>
> 范围：仅诊断前 `CriticalAgent`；诊断侧 `KgOnlyRuntime` 及其内部诊断后 `CriticStage` 保持不变

## 1. 背景与目标

当前患者链路已实现诊断前信息充分性闸门，但默认使用未经临床验证的
`RulesCriticalAgent`。本次改造将前置 Critical 切换为独立调用 DeepSeek 的
`LlmCriticalAgent`，并接入已审核的小儿消化科信息充分性 Prompt。

改造目标：

- 前置 Critical 仅依赖电子病历与自己的 DeepSeek 客户端；
- 后置诊断继续使用 `kg_only`，不改 Evidence、Mechanism、Diagnosis 和诊断后 Critic；
- 每轮对患者最终只发布 1–3 个补问；
- 最多允许患者回答 3 轮，第 3 轮后仍不充分时静默进入病历确认页；
- 为云端 LLM 调用设置有界但足够的后端与浏览器超时；
- 保持严格 JSON 契约、幂等、隐私与非泄漏错误边界。

## 2. 非目标

本次不做：

- 不修改 `KgOnlyRuntime`、本地 KG 或知识索引；
- 不修改诊断后 `CRITIC_PROMPT`、`CriticStageOutput` 或医生端优先补问；
- 不让前置 Critical 读取 KG、RAG 结果或诊断阶段输出；
- 不把 Critical 改成后台任务；
- 不把危险信号识别放回 LLM Prompt；
- 不在 DeepSeek 失败时静默回退到 rules 或 stub；
- 不向 DeepSeek 发送医院病例或其他未授权的敏感数据。

## 3. 架构边界

### 3.1 两条独立链路

```text
前置问诊链路
患者主诉 + 累计现病史
    ↓
DeepSeek LlmCriticalAgent
    ↓
不充分：补问 → 答案追加进 present_illness → 再评估
充分或三轮耗尽：进入病历确认页

后置诊断链路
患者确认后的最终病历
    ↓
KgOnlyRuntime
    ↓
本地 KG + Index 诊断辅助结果
```

两者唯一的数据交接是最终电子病历。前置 Critical 的 Provider、模型、
超时和错误不得影响后置 KG-only 的构建与运行。

### 3.2 组件装配

`build_runtime()` 保持现有职责：

```text
build_runtime(settings)
    → GraphSnapshot
    → KnowledgeIndex
    → KgOnlyRuntime
```

`build_critical_agent()` 独立构造前置 Agent：

```text
build_critical_agent(settings)
    → 校验 DeepSeek 显式启用和 API Key
    → 创建 JsonLlmClient
    → 创建 LlmCriticalAgent
    → 注入 CaseService
```

`LlmCriticalAgent` 拥有它的 DeepSeek 客户端，并在应用关闭时通过明确的
`close()` 生命周期释放。`ApplicationContext` 分别持有 `runtime_bundle` 与
`critical_agent`，不再从 `runtime_bundle.provider` 构造 Critical。

## 4. DeepSeek 运行配置

目标运行组合：

```text
GASTROMAS_AGENT_MODE=kg_only
GASTROMAS_CRITICAL_AGENT_MODE=llm
GASTROMAS_EXTERNAL_LLM_ENABLED=true
GASTROMAS_LLM_BASE_URL=https://api.deepseek.com
GASTROMAS_LLM_ALLOWED_HOSTS=api.deepseek.com
GASTROMAS_LLM_MODEL=deepseek-v4-flash
GASTROMAS_LLM_THINKING=disabled
GASTROMAS_LLM_SEND_THINKING=true
GASTROMAS_LLM_SEND_REASONING_EFFORT=false
GASTROMAS_LLM_SEND_RESPONSE_FORMAT=true
GASTROMAS_LLM_STRICT_JSON_SCHEMA=false
GASTROMAS_LLM_REQUIRE_PARAMETERS=false
```

DeepSeek 使用 OpenAI-compatible Chat Completions 与
`response_format={"type":"json_object"}`。非思考模式用于降低这一受约束分类/补问任务的
等待时间。

`DEEPSEEK_API_KEY` 与图谱/实验 runner 共用，只由运行环境注入；
`GASTROMAS_LLM_API_KEY` 仅作为应用级显式覆盖。两者都不得进入源码、示例配置值、日志或
Git 历史。`Settings.readiness_errors()` 在 `critical_agent_mode=llm` 时也必须校验
`external_llm_enabled` 与 `llm_api_key`；这是云端调用安全门，不是与 KG 的运行依赖。

## 5. Prompt 设计

运行时 `CRITICAL_PROMPT` 接入 `app/docs/critic agent prompt1.md` 中已审核的小儿消化科
Prompt，并继续使用 `SECURITY_PREAMBLE` 包裹不可信临床数据。

Prompt 边界保持：

- 输入是 `age`、`sex`、`chief_complaint`、`present_illness`；
- 只判断是否足以进入初步导诊；
- 不生成诊断、治疗或检查建议；
- 不识别或处理危险信号；
- 不重复询问已有答案；
- 不为收集完整病史而无限追问；
- 不为本次改造另外修改 Prompt 中已有的问题数量文字约束。

## 6. 模型输出与归一化

### 6.1 原始模型输出

DeepSeek 只输出：

```json
{
  "sufficient": false,
  "missing_dimensions": [
    {"dimension": "location", "reason": "腹痛的具体部位尚不明确"}
  ],
  "follow_up_prompts": [
    {
      "id": "clarify_abdominal_pain_location",
      "dimension": "location",
      "prompt_text": "请问疼痛主要在腹部哪个位置？",
      "expects": "free_text",
      "options": []
    }
  ],
  "confidence": 0.85
}
```

`case_id`、`agent_version`、`assessed_at` 由框架注入。`mode`、`round`、`max_rounds`、
`notice` 由 Service 生成。HTTP 层继续将内部 snake_case 序列化为前端 camelCase。

### 6.2 最终数量契约

- `sufficient=true`：`missing_dimensions=[]`、`follow_up_prompts=[]`；
- `sufficient=false`：最终必须存在 1–3 个补问；
- 模型返回 1–3 个问题时全部保留；
- 模型返回超过 3 个问题时，按原始顺序稳定保留前 3 个；
- 不随机抽样，不用本地医学规则重排，不改写模型问题；
- 截取后只保留被选问题对应的 `missing_dimensions`；
- 截取后维度集合仍不一致时，返回 `CRITICAL_AGENT_RESPONSE_INVALID`；
- `sufficient=false` 但问题为空时，返回 `CRITICAL_AGENT_RESPONSE_INVALID`。

原始模型 DTO 保留一个较大但有界的数量上限，以允许框架对超出 3 条的合法
结构做归一化；最终 `SufficiencyVerdict`、HTTP 契约、每轮回答与前端契约全部收紧到
最多 3 条。

### 6.3 `expects` 与 `options`

`FollowUpPrompt` 增加结构一致性校验：

- `free_text` 必须使用空 `options`；
- `single` 或 `multi` 必须包含 1–12 个非空、不重复的选项；
- 问题 ID 必须唯一且符合现有正则；
- 问题维度集合必须与缺失维度集合一致。

## 7. 三轮状态机

`critical_agent_max_clarification_rounds` 默认为 3，可配置范围收紧为 1–3，
不再提供超过 3 轮或 `0=不限轮`的运行模式。

```text
初始评估：round=0
  → 第 1 轮回答 → round=1
  → 第 2 轮回答 → round=2
  → 第 3 轮回答 → round=3
```

第 1 或第 2 轮后：

- 模型判断充分：进入病历确认页；
- 模型判断不充分：继续下一轮。

第 3 轮后：

- 模型判断充分：正常进入病历确认页；
- 模型判断不充分：框架静默转换为患者可提交状态。

静默放行的患者可见结果固定为：

```json
{
  "sufficient": true,
  "missing_dimensions": [],
  "follow_up_prompts": [],
  "notice": null
}
```

不生成第 4 轮，不显示“达到轮次上限”、“信息仍不足”或其他额外提示。

静默放行只适用于 DeepSeek 成功返回合法的 `sufficient=false` 结果且患者已完成
最后一轮。超时、鉴权失败、空响应、非法 JSON 或契约错误不得被伪装成静默放行。

## 8. 超时与重试

使用分层有界超时：

| 层级 | 设计值 | 说明 |
|---|---:|---|
| Critical 单轮总 deadline | 60 秒 | 覆盖请求、重试与退避 |
| 浏览器 critical-assessment 请求 | 90 秒 | 高于后端 deadline，避免现有 15 秒全局超时抢先中断 |
| `JsonLlmClient` 通用能力上限 | 120 秒或以上 | 底层能力边界，每次 Critical 仍以 60 秒为准 |

`critical_agent_timeout_seconds` 默认为 60 秒，配置上限也为 60 秒，保证固定
90 秒的浏览器超时总是晚于后端截止。Provider 的多次尝试共享这一总 deadline，
不为每次重试重置 60 秒。

仅 `POST /patient/cases/{caseId}/critical-assessment` 在前端使用 `timeoutMs=90000`，
不改普通 API 的全局 15 秒超时。后端继续通过 `run_in_threadpool()` 执行同步
Critical，不改为后台任务。

## 9. 错误处理

Provider 在 60 秒总 deadline 内对现有可重试类型做有界重试：

- HTTP 408、429 和 5xx；
- 网络超时或临时传输错误；
- 空响应、非法 JSON；
- Pydantic 原始输出契约校验失败。

最终失败时：

- 不回退到 rules/stub；
- 不写入不完整 assessment；
- 不改变病例 revision 或草稿状态；
- 患者留在当前页面并可重试；
- 仅暴露稳定错误码 `CRITICAL_AGENT_UNAVAILABLE`、
  `CRITICAL_AGENT_RESPONSE_INVALID` 或 `MODEL_PROVIDER_NOT_CONFIGURED`；
- 不暴露 API Key、临床文本、DeepSeek 原始响应、reasoning content 或底层运输错误。

### 9.1 幂等与超时后重试

Critical assessment 继续以病例 revision 生成稳定幂等语义。浏览器结果未知时的重试
不得为同一 revision 重复追加 assessment 或改变现病史。

## 10. 数据与隐私

- 临床文本进入 DeepSeek 前继续经过 `redact_clinical_text`；
- Prompt 与 Provider 继续使用 `SECURITY_PREAMBLE` 将病历标记为不可信数据；
- 实现和真实联调只使用合成小儿消化主诉；
- 未获得显式授权时，不得向 DeepSeek 发送医院病例、OCR 文本或其派生数据；
- 日志只记录安全错误码、尝试次数和模型/版本元数据，不记录病历或原始响应。

## 11. 修改范围

预计修改下列现有文件，不扩展到诊断后 Critic：

### 后端

- `app/backend/gastromas_api/agent/prompts.py`
- `app/backend/gastromas_api/agent/critical.py`
- `app/backend/gastromas_api/agent/critical_contract.py`
- `app/backend/gastromas_api/agent/critical_stub.py`
- `app/backend/gastromas_api/runtime_factory.py`
- `app/backend/gastromas_api/config.py`
- `app/backend/gastromas_api/main.py`
- `app/backend/gastromas_api/service.py`
- `app/backend/gastromas_api/api_models.py`

### Web

- `app/web/src/services/ApiTriageService.ts`
- `app/web/src/api/contracts.ts`

### 配置与文档

- `app/backend/.env.example`
- `README.md`
- `app/README.md`
- `app/backend/README.md`
- `app/docs/critic agent prompt1.md`
- 相关 Critical Agent 交接文档

### 测试

- Critical Agent 单元测试；
- Critical repository/service/HTTP 测试；
- config/readiness/lifecycle 测试；
- Web API 契约、超时和补问页测试。

## 12. 测试与验收标准

### 12.1 架构隔离

- `agent_mode=kg_only + critical_agent_mode=llm` 能成功启动；
- `KgOnlyRuntime` 没有 DeepSeek Provider；
- Critical 独立客户端能构造、注入并只关闭一次；
- 诊断后 Critic 的 Prompt、契约、输出和医生端投影无变化。

### 12.2 输出契约

- 1、2、3 个合法问题全部接受；
- 4 个或更多合法问题稳定保留前 3 个；
- 截取后 `missing_dimensions` 与问题维度集合一致；
- `sufficient=false` 且问题为空时失败；
- 重复 ID、非法 ID、非法维度、超长文本或不一致维度被拒绝；
- `free_text` 携带选项、`single/multi` 缺少选项、空选项或重复选项被拒绝。

### 12.3 轮次

- 第 1、2 轮不充分时继续补问；
- 任意轮判断充分时进入病历确认页；
- 第 3 轮仍不充分时返回空问题、空缺失维度、`notice=null`；
- 患者端直接进入病历确认页，不显示轮次耗尽提示；
- 不存在第 4 轮，配置不允许超过 3 轮或无限轮。

### 12.4 超时与错误

- Critical 使用 60 秒总 deadline；
- Web assessment 使用 90 秒超时，普通请求仍为 15 秒；
- 可重试错误在总 deadline 内有界重试；
- 最终失败不回退到 rules/stub，不写入 assessment；
- 幂等重试不重复追加记录或现病史；
- 错误与日志不泄露密钥、临床文本或原始响应。

### 12.5 真实 DeepSeek smoke

仅使用合成小儿消化主诉，验证：

- `孩子肚子疼`；
- `孩子腹泻两天，每天五六次`；
- `孩子吃东西就吐`。

验收 DeepSeek 能输出合法 JSON，仅询问当前主诉相关信息，不输出诊断/治疗/检查
建议，不处理危险信号，且能利用累计现病史避免重复追问。

真实 smoke 必须使用运行环境中的 DeepSeek API Key；如密钥不存在，自动化与 Mock
Provider 验证仍必须全部通过，并将真实 smoke 明确报告为“未执行”而非伪装成通过。

## 13. 完成条件

实施完成需同时满足：

1. 前置 Critical 可在后置 `kg_only` 不变的情况下独立使用 DeepSeek；
2. 已审核小儿消化 Prompt 成为实际运行 Prompt；
3. 患者每轮最终看到 1–3 个问题，超量输出按顺序稳定截取；
4. 患者最多回答 3 轮，第 3 轮后仍不充分时无提示进入病历确认页；
5. 超时、失败、幂等和 Provider 关闭行为有测试覆盖；
6. 诊断后 Critic 及 KG-only 相关源码行为无变更；
7. 没有密钥、真实病例或原始模型响应进入 Git。
