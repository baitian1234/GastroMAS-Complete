# Prediagnosis Critical Agent DeepSeek Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the prediagnosis rules-based Critical Agent with an independently owned DeepSeek `deepseek-v4-flash` client while leaving the downstream KG-only diagnosis and postdiagnosis Critic unchanged.

**Architecture:** `build_runtime()` continues to build only the graph, index, and `KgOnlyRuntime`. `build_critical_agent()` independently builds and owns a DeepSeek `JsonLlmClient`, injects it into `CaseService`, normalizes model follow-ups to a final 1–3-item contract, and closes it through the application lifecycle. The two paths exchange only the final EMR after the patient completes clarification and confirms the record.

**Tech Stack:** Python 3.12+, FastAPI, Pydantic v2, HTTPX, SQLite, React 19, TypeScript 6, Vitest, Pytest.

**Spec:** `app/docs/superpowers/specs/2026-08-22-prediagnosis-critical-deepseek-design.md`

## Global Constraints

- Canonical repository: `/Users/chenzubin/图谱agent/GastroMAS-Complete`, branch `feat/voice-agent-flow`.
- Preserve all pre-existing uncommitted DashScope ASR and documentation changes; never replace `config.py`, `main.py`, `.env.example`, READMEs, or `test_config.py` wholesale.
- Keep `GASTROMAS_AGENT_MODE=kg_only`; do not modify `AgentRuntime`, `KgOnlyRuntime`, `CRITIC_PROMPT`, `CriticStageOutput`, doctor projections, KG artifacts, or index artifacts.
- Prediagnosis Critical uses `deepseek-v4-flash`, OpenAI-compatible Chat Completions, JSON Object mode, and non-thinking mode.
- `DEEPSEEK_API_KEY` is shared with the graph/experiment runners and remains environment-only; `GASTROMAS_LLM_API_KEY` is an optional app-specific override. Neither may appear in source, logs, shell output, or Git.
- Model-facing clinical text must continue through `redact_clinical_text` and `SECURITY_PREAMBLE`.
- Do not send hospital cases, OCR text, or derived hospital data to DeepSeek; live smoke tests use synthetic complaints only.
- For `sufficient=false`, the final framework contract contains 1–3 follow-ups; for `sufficient=true`, it contains zero.
- More than three structurally valid raw model follow-ups are deterministically truncated to the first three, with matching missing dimensions retained.
- The patient may answer at most three clarification rounds; after the third valid insufficient verdict, return `sufficient=true`, empty missing dimensions, empty prompts, and `notice=None`.
- Technical failures never trigger round-limit release and never fall back to rules/stub.
- Critical provider deadline is 60 seconds; only the web Critical-assessment request receives a 90-second client timeout.
- Before each commit, inspect the index with `git diff --cached --name-only`; stage only task-owned hunks. If an already-dirty file cannot be staged without including unrelated ASR work, leave that task uncommitted for the final reviewed handoff rather than committing unrelated changes.

---

## File Responsibility Map

### Backend runtime and contracts

- `app/backend/gastromas_api/agent/prompts.py`: versioned system prompts; only `CRITICAL_PROMPT` changes.
- `app/backend/gastromas_api/agent/critical.py`: prediagnosis agent lifecycle protocol and stable errors.
- `app/backend/gastromas_api/agent/critical_contract.py`: final framework DTOs and 1–3 prompt contract.
- `app/backend/gastromas_api/agent/critical_stub.py`: stub/rules/LLM implementations, raw-output validation, deterministic normalization, provider ownership.
- `app/backend/gastromas_api/runtime_factory.py`: independent Critical provider construction; diagnosis runtime behavior remains unchanged.
- `app/backend/gastromas_api/config.py`: readiness, three-round bound, and 60-second Critical deadline.
- `app/backend/gastromas_api/main.py`: independent Critical lifecycle registration and shutdown.
- `app/backend/gastromas_api/service.py`: three-round silent-release semantics and per-round answer cap.
- `app/backend/gastromas_api/api_models.py`: HTTP list bounds.

### Web client

- `app/web/src/services/ApiTriageService.ts`: 90-second timeout for `assessCriticalCase()` only.
- `app/web/src/api/contracts.ts`: runtime validation of at most three prompts/dimensions/answers.

### Documentation and configuration

- `app/backend/.env.example`: target DeepSeek Critical settings while preserving DashScope ASR entries.
- `README.md`, `app/README.md`, `app/backend/README.md`: actual split architecture and timeout/round behavior.
- `app/docs/critic agent prompt1.md`: mark the reviewed prompt as integrated without rewriting its approved content.
- `app/docs/后续工作扩展建议.md`, `app/docs/Agent接入技术方案.md`, `app/docs/Summary.md`: remove stale 5-round/8-second/shared-provider claims where present.

### Tests

- `app/backend/tests/test_critical_agents.py`: DTO, normalization, prompt, provider ownership, timeout.
- `app/backend/tests/test_config.py`: independent Critical readiness and bounds, preserving DashScope tests.
- `app/backend/tests/test_critical_clarification_service.py`: three-round silent release and answer cap.
- `app/backend/tests/test_critical_clarification_http.py`: patient-visible round-limit result.
- `app/backend/tests/test_health.py`: independent Critical close behavior where lifecycle coverage belongs.
- `app/backend/tests/test_api_models.py`: HTTP contract list bounds for Critical assessments and clarification exchanges.
- `app/web/src/services/ApiTriageService.test.ts`: per-request timeout.
- `app/web/src/api/contracts.test.ts`: at-most-three validation.
- `app/web/src/features/patient/PatientClarificationChat.test.tsx`: silent navigation after the final round.

---

### Task 1: Tighten the final Critical contract and normalize excess model questions

**Files:**
- Modify: `app/backend/gastromas_api/agent/critical_contract.py:40-173`
- Modify: `app/backend/gastromas_api/agent/critical_stub.py:94-294`
- Test: `app/backend/tests/test_critical_agents.py`

**Interfaces:**
- Consumes: existing `MissingDimension`, `FollowUpPrompt`, `_CriticalLlmOutput`, and `SufficiencyVerdict`.
- Produces: `MAX_FOLLOW_UP_PROMPTS = 3`, structurally consistent `FollowUpPrompt`, and `LlmCriticalAgent.assess()` results containing at most three questions.

- [ ] **Step 1: Add failing option-consistency tests**

Add these tests to `test_critical_agents.py`:

```python
@pytest.mark.parametrize(
    "expects,options",
    [
        ("free_text", ["上腹"]),
        ("single", []),
        ("multi", []),
        ("single", ["上腹", "上腹"]),
    ],
)
def test_follow_up_prompt_rejects_inconsistent_options(
    expects: str,
    options: list[str],
) -> None:
    with pytest.raises(ValidationError):
        FollowUpPrompt(
            id="clarify_location",
            dimension="location",
            prompt_text="请问主要是哪里不舒服？",
            expects=expects,
            options=options,
        )
```

- [ ] **Step 2: Run the new tests and verify they fail**

Run:

```bash
cd app/backend
.venv/bin/python -m pytest -q tests/test_critical_agents.py -k inconsistent_options
```

Expected: FAIL because the current DTO accepts all four invalid combinations.

- [ ] **Step 3: Add the final three-question constants and validator**

In `critical_contract.py`, add:

```python
MAX_FOLLOW_UP_PROMPTS = 3
MAX_FOLLOW_UP_OPTIONS = 12
```

Change final framework lists to `max_length=MAX_FOLLOW_UP_PROMPTS`, including:

```python
missing_dimensions: list[MissingDimension] = Field(
    default_factory=list,
    max_length=MAX_FOLLOW_UP_PROMPTS,
)
follow_up_prompts: list[FollowUpPrompt] = Field(
    default_factory=list,
    max_length=MAX_FOLLOW_UP_PROMPTS,
)
```

Add a `FollowUpPrompt` post-validator:

```python
@model_validator(mode="after")
def validate_options_for_expectation(self) -> Self:
    normalized = [option.strip() for option in self.options]
    if any(not option for option in normalized):
        raise ValueError("follow-up options must be non-empty")
    if len(normalized) != len(set(normalized)):
        raise ValueError("follow-up options must be unique")
    if self.expects == "free_text" and normalized:
        raise ValueError("free_text follow-ups must not carry options")
    if self.expects in {"single", "multi"} and not normalized:
        raise ValueError("choice follow-ups must carry options")
    self.options = normalized
    return self
```

- [ ] **Step 4: Run the option tests and verify they pass**

Run the Step 2 command.

Expected: PASS.

- [ ] **Step 5: Add a failing four-question normalization test**

Add a helper that creates four distinct dimensions and a test:

```python
def test_llm_agent_keeps_first_three_followups_and_matching_dimensions() -> None:
    provider = CapturingTypedProvider(
        {
            "sufficient": False,
            "missing_dimensions": [
                {"dimension": "location", "reason": "缺部位"},
                {"dimension": "duration", "reason": "缺时长"},
                {"dimension": "quality", "reason": "缺性质"},
                {"dimension": "associated", "reason": "缺伴随症状"},
            ],
            "follow_up_prompts": [
                {
                    "id": "clarify_location",
                    "dimension": "location",
                    "prompt_text": "请问主要是哪里不舒服？",
                    "expects": "free_text",
                    "options": [],
                },
                {
                    "id": "clarify_duration",
                    "dimension": "duration",
                    "prompt_text": "这种不舒服持续多久了？",
                    "expects": "free_text",
                    "options": [],
                },
                {
                    "id": "clarify_quality",
                    "dimension": "quality",
                    "prompt_text": "这种不舒服是什么样的感觉？",
                    "expects": "free_text",
                    "options": [],
                },
                {
                    "id": "clarify_associated",
                    "dimension": "associated",
                    "prompt_text": "还有哪些同时出现的不舒服？",
                    "expects": "free_text",
                    "options": [],
                },
            ],
            "confidence": 0.72,
        }
    )

    verdict = LlmCriticalAgent(provider).assess(critical_case("孩子肚子疼"))

    assert [item.id for item in verdict.follow_up_prompts] == [
        "clarify_location",
        "clarify_duration",
        "clarify_quality",
    ]
    assert [item.dimension for item in verdict.missing_dimensions] == [
        "location",
        "duration",
        "quality",
    ]
```

- [ ] **Step 6: Run the normalization test and verify it fails**

Run:

```bash
cd app/backend
.venv/bin/python -m pytest -q tests/test_critical_agents.py::test_llm_agent_keeps_first_three_followups_and_matching_dimensions
```

Expected: FAIL because the current final contract returns four prompts or rejects the result instead of normalizing it.

- [ ] **Step 7: Implement raw-output consistency and deterministic normalization**

Keep the raw model DTO bounded above the final cap:

```python
RAW_MAX_FOLLOW_UP_PROMPTS = 12

class _CriticalLlmOutput(StrictAgentModel):
    sufficient: bool
    missing_dimensions: list[MissingDimension] = Field(max_length=20)
    follow_up_prompts: list[FollowUpPrompt] = Field(
        max_length=RAW_MAX_FOLLOW_UP_PROMPTS
    )
    confidence: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def validate_raw_consistency(self) -> Self:
        if self.sufficient and (
            self.missing_dimensions or self.follow_up_prompts
        ):
            raise ValueError("sufficient raw output must be empty")
        if not self.sufficient and (
            not self.missing_dimensions or not self.follow_up_prompts
        ):
            raise ValueError("insufficient raw output must carry follow-ups")
        if {item.dimension for item in self.missing_dimensions} != {
            item.dimension for item in self.follow_up_prompts
        }:
            raise ValueError("raw dimensions must match prompts")
        return self
```

Add a deterministic helper in `critical_stub.py`:

```python
def _normalized_followups(
    missing: list[MissingDimension],
    prompts: list[FollowUpPrompt],
) -> tuple[list[MissingDimension], list[FollowUpPrompt]]:
    selected_prompts = list(prompts[:MAX_FOLLOW_UP_PROMPTS])
    selected_dimensions = {item.dimension for item in selected_prompts}
    selected_missing = [
        item for item in missing if item.dimension in selected_dimensions
    ]
    return selected_missing, selected_prompts
```

Call it after `_CriticalLlmOutput` validation and before creating `SufficiencyVerdict`. Also use it in `RulesCriticalAgent` so the final contract is respected by all modes; `StubCriticalAgent` already emits at most three.

- [ ] **Step 8: Run all Critical Agent tests**

Run:

```bash
cd app/backend
.venv/bin/python -m pytest -q tests/test_critical_agents.py
```

Expected: PASS, including existing mismatch/metadata/error tests and the new normalization tests.

- [ ] **Step 9: Commit the contract unit if staging is clean**

Inspect and stage only Task 1 changes:

```bash
git diff -- app/backend/gastromas_api/agent/critical_contract.py app/backend/gastromas_api/agent/critical_stub.py app/backend/tests/test_critical_agents.py
git add app/backend/gastromas_api/agent/critical_contract.py app/backend/gastromas_api/agent/critical_stub.py app/backend/tests/test_critical_agents.py
git diff --cached --name-only
git commit -m "feat: bound Critical follow-up output"
```

Expected staged paths: exactly the three Task 1 files.

---

### Task 2: Install the reviewed pediatric gastroenterology Critical prompt

**Files:**
- Modify: `app/backend/gastromas_api/agent/prompts.py:78-92`
- Modify: `app/docs/critic agent prompt1.md:1-8`
- Test: `app/backend/tests/test_critical_agents.py`

**Interfaces:**
- Consumes: `SECURITY_PREAMBLE` and the reviewed text in `app/docs/critic agent prompt1.md`.
- Produces: the runtime `CRITICAL_PROMPT` used only by `LlmCriticalAgent`.

- [ ] **Step 1: Add a failing prompt-boundary test**

Add:

```python
from gastromas_api.agent.prompts import CRITICAL_PROMPT, CRITIC_PROMPT, SECURITY_PREAMBLE


def test_critical_prompt_is_the_reviewed_pediatric_sufficiency_prompt() -> None:
    assert CRITICAL_PROMPT.startswith(SECURITY_PREAMBLE)
    assert "小儿消化科 Critical Agent" in CRITICAL_PROMPT
    assert "每轮最多提出 2 个补问" in CRITICAL_PROMPT
    assert "你不负责识别或处理急诊危险信号" in CRITICAL_PROMPT
    assert "不输出诊断名称" in CRITICAL_PROMPT
    assert "审查病例推理链" in CRITIC_PROMPT
```

The last assertion guards the postdiagnosis prompt from accidental replacement.

- [ ] **Step 2: Run the prompt test and verify it fails**

Run:

```bash
cd app/backend
.venv/bin/python -m pytest -q tests/test_critical_agents.py::test_critical_prompt_is_the_reviewed_pediatric_sufficiency_prompt
```

Expected: FAIL because the runtime prompt is still the old generic location/quality/duration prompt.

- [ ] **Step 3: Replace only `CRITICAL_PROMPT`**

Create a private prompt-body constant from the exact contents between the
`text` fence at lines 10–333 of `app/docs/critic agent prompt1.md`. Copy every
line verbatim, beginning with `你是 GastroMAS 的小儿消化科 Critical Agent。` and
ending with `其他审计字段。`. Then compose the runtime prompt exactly as:

```python
CRITICAL_PROMPT: Final = (
    SECURITY_PREAMBLE
    + "\n\n"
    + PEDIATRIC_CRITICAL_PROMPT_BODY
)
```

Define `PEDIATRIC_CRITICAL_PROMPT_BODY: Final[str]` immediately before
`CRITICAL_PROMPT`. Do not normalize punctuation or whitespace inside the
approved body. Do not modify `CRITIC_PROMPT` or `STAGE_PROMPTS`.

- [ ] **Step 4: Mark the prompt artifact integrated without editing its approved body**

Change only the status lines at the top of `app/docs/critic agent prompt1.md`:

```markdown
> 状态：已接入诊断前 `CRITICAL_PROMPT`。
>
> 适用范围：小儿消化科诊断前病历信息充分性评估。
```

- [ ] **Step 5: Run prompt and Critical tests**

Run:

```bash
cd app/backend
.venv/bin/python -m pytest -q tests/test_critical_agents.py
```

Expected: PASS.

- [ ] **Step 6: Commit only the prompt unit**

```bash
git add app/backend/gastromas_api/agent/prompts.py "app/docs/critic agent prompt1.md" app/backend/tests/test_critical_agents.py
git diff --cached --name-only
git commit -m "feat: install pediatric Critical prompt"
```

Expected staged paths: exactly the three Task 2 files.

---

### Task 3: Decouple the Critical DeepSeek provider from the KG-only runtime

**Files:**
- Modify: `app/backend/gastromas_api/agent/critical.py:40-58`
- Modify: `app/backend/gastromas_api/agent/critical_stub.py:138-305`
- Modify: `app/backend/gastromas_api/runtime_factory.py:66-173`
- Modify: `app/backend/gastromas_api/config.py:176-223, 544-557`
- Modify: `app/backend/gastromas_api/main.py:245-258, 318-375, 834-864`
- Test: `app/backend/tests/test_critical_agents.py`
- Test: `app/backend/tests/test_config.py`
- Test: `app/backend/tests/test_health.py`

**Interfaces:**
- Consumes: existing `JsonLlmClient`, generic `llm_*` settings, and `CriticalAgent` injection into `CaseService`.
- Produces: `build_critical_agent(settings, provider=None, provider_factory=JsonLlmClient)`, independently owned Critical provider, and idempotent `CriticalAgent.close()`.

- [ ] **Step 1: Add failing readiness tests**

Append to `test_config.py` without altering the existing DashScope tests:

```python
def test_kg_only_with_llm_critical_requires_explicit_external_llm() -> None:
    settings = Settings(
        agent_mode="kg_only",
        critical_agent_mode="llm",
        external_llm_enabled=False,
        llm_api_key="test-key",
    )
    assert settings.readiness_errors() == ["EXTERNAL_LLM_DISABLED"]


def test_kg_only_with_llm_critical_requires_provider_key() -> None:
    settings = Settings(
        agent_mode="kg_only",
        critical_agent_mode="llm",
        external_llm_enabled=True,
    )
    assert settings.readiness_errors() == ["MODEL_PROVIDER_NOT_CONFIGURED"]
```

- [ ] **Step 2: Run the readiness tests and verify they fail**

Run:

```bash
cd app/backend
.venv/bin/python -m pytest -q tests/test_config.py -k "llm_critical_requires"
```

Expected: FAIL because readiness currently checks only `agent_mode=agents`.

- [ ] **Step 3: Implement independent readiness**

Use one prerequisite predicate in `Settings.readiness_errors()`:

```python
llm_required = (
    self.agent_mode == "agents"
    or self.critical_agent_mode == "llm"
)
if llm_required and not self.external_llm_enabled:
    errors.append("EXTERNAL_LLM_DISABLED")
if llm_required and self.llm_api_key is None:
    errors.append("MODEL_PROVIDER_NOT_CONFIGURED")
```

Keep the existing independent DashScope speech readiness block immediately afterward.

- [ ] **Step 4: Run all config tests**

Run:

```bash
cd app/backend
.venv/bin/python -m pytest -q tests/test_config.py
```

Expected: PASS, including all pre-existing DashScope tests.

- [ ] **Step 5: Add failing factory-isolation and close-once tests**

Add a callable provider factory whose instance records closes:

```python
class OwnedTypedProvider(CapturingTypedProvider):
    provider_name = "deepseek"
    model = "deepseek-v4-flash"
    api_version = "chat-completions-v1"

    def __init__(self, **_kwargs: object) -> None:
        super().__init__(
            {
                "sufficient": True,
                "missing_dimensions": [],
                "follow_up_prompts": [],
                "confidence": 0.9,
            }
        )
        self.close_count = 0

    def complete(self, *_args: object, **_kwargs: object) -> object:
        raise AssertionError("diagnosis-stage complete must not be called")

    def close(self) -> None:
        self.close_count += 1


def test_llm_critical_builds_without_runtime_provider() -> None:
    settings = Settings(
        agent_mode="kg_only",
        critical_agent_mode="llm",
        external_llm_enabled=True,
        llm_api_key=SecretStr("test-key"),
    )
    provider = OwnedTypedProvider()
    agent = build_critical_agent(settings, provider=provider)

    assert isinstance(agent, LlmCriticalAgent)
    assert agent.agent_version == LLM_AGENT_VERSION
    agent.close()
    agent.close()
    assert provider.close_count == 0  # injected provider is not owned
```

Add the factory-owned-provider test:

```python
def test_llm_critical_closes_factory_owned_provider_once() -> None:
    created: list[OwnedTypedProvider] = []

    def provider_factory(**kwargs: object) -> OwnedTypedProvider:
        assert kwargs["model"] == "deepseek-v4-flash"
        provider = OwnedTypedProvider()
        created.append(provider)
        return provider

    settings = Settings(
        agent_mode="kg_only",
        critical_agent_mode="llm",
        external_llm_enabled=True,
        llm_api_key=SecretStr("test-key"),
    )
    agent = build_critical_agent(
        settings,
        provider_factory=provider_factory,
    )
    assert isinstance(agent, LlmCriticalAgent)

    agent.close()
    agent.close()

    assert len(created) == 1
    assert created[0].close_count == 1
```

- [ ] **Step 6: Run the new factory tests and verify they fail**

Run:

```bash
cd app/backend
.venv/bin/python -m pytest -q tests/test_critical_agents.py -k "without_runtime_provider or closes_factory_owned_provider_once"
```

Expected: FAIL because `build_critical_agent()` cannot create an independent provider and `CriticalAgent` has no lifecycle.

- [ ] **Step 7: Extract one provider-construction helper without changing diagnosis behavior**

In `runtime_factory.py`, move the existing `JsonLlmClient` constructor arguments into:

```python
def _build_json_llm_provider(
    settings: Settings,
    provider_factory: Callable[..., object],
) -> object:
    if settings.llm_api_key is None:
        raise RuntimeFactoryError("MODEL_PROVIDER_NOT_CONFIGURED")
    try:
        provider = provider_factory(
            api_key=settings.llm_api_key,
            base_url=settings.llm_base_url,
            allowed_hosts=settings.llm_allowed_hosts,
            model=settings.llm_model,
            thinking=settings.llm_thinking,
            reasoning_effort=settings.llm_reasoning_effort,
            send_thinking=settings.llm_send_thinking,
            send_reasoning_effort=settings.llm_send_reasoning_effort,
            send_response_format=settings.llm_send_response_format,
            strict_json_schema=settings.llm_strict_json_schema,
            require_parameters=settings.llm_require_parameters,
            max_tokens=settings.llm_max_tokens,
            temperature=settings.llm_temperature,
            timeout_seconds=settings.llm_timeout_seconds,
            max_attempts=settings.llm_max_attempts,
            retry_base_seconds=settings.llm_retry_base_seconds,
            max_backoff_seconds=settings.llm_max_backoff_seconds,
            max_retry_after_seconds=settings.llm_max_retry_after_seconds,
            max_response_bytes=settings.llm_max_response_bytes,
        )
    except Exception:
        raise RuntimeFactoryError("MODEL_PROVIDER_NOT_CONFIGURED") from None
    if not _provider_is_ready(provider):
        _close_provider(provider)
        raise RuntimeFactoryError("MODEL_PROVIDER_NOT_CONFIGURED")
    return provider
```

`build_runtime()` uses this helper only in `agent_mode=agents`. Its `kg_only` branch remains an early return with `provider=None`.

- [ ] **Step 8: Make `build_critical_agent()` create its own provider**

Use this signature:

```python
def build_critical_agent(
    settings: Settings,
    *,
    provider: object | None = None,
    provider_factory: Callable[..., object] = JsonLlmClient,
) -> CriticalAgent | None:
```

For `llm` mode:

```python
owns_provider = provider is None
selected_provider = (
    _build_json_llm_provider(settings, provider_factory)
    if provider is None
    else provider
)
return LlmCriticalAgent(
    selected_provider,
    timeout_seconds=settings.critical_agent_timeout_seconds,
    close_provider=owns_provider,
)
```

No KG runtime object is passed into this branch.

- [ ] **Step 9: Add an idempotent Critical lifecycle**

Extend `CriticalAgent` with `close() -> None`. Add no-op `close()` methods to stub/rules. In `LlmCriticalAgent`, accept `close_provider: bool = False` and close only factory-owned providers, once, without leaking close errors:

```python
def close(self) -> None:
    if not self._close_provider:
        return
    with self._close_lock:
        if self._closed:
            return
        self._closed = True
    try:
        self._provider.close()
    except Exception:
        return
```

- [ ] **Step 10: Register and close Critical independently in `main.py`**

Add `critical_agent: CriticalAgent | None` to `ApplicationContext`. Build it without `runtime_bundle.provider`:

```python
context.critical_agent = build_critical_agent(settings)
context.case_service.critical_agent = context.critical_agent
```

During lifespan shutdown, call `context.critical_agent.close()` independently of `runtime_bundle.close()`, then clear the field. Preserve all current DashScope speech construction and shutdown behavior.

- [ ] **Step 11: Run factory, config, and lifecycle tests**

Run:

```bash
cd app/backend
.venv/bin/python -m pytest -q \
  tests/test_critical_agents.py \
  tests/test_config.py \
  tests/test_health.py \
  tests/test_diagnosis_agent_adapter.py \
  tests/test_kg_only_runtime.py
```

Expected: all Critical/config/lifecycle tests PASS. If the known unrelated patient-projection assertion in `test_kg_only_runtime.py` remains failing on the baseline branch, verify no new failure was introduced and record it separately; do not modify `projections.py` in this task.

- [ ] **Step 12: Verify downstream source files are untouched**

Run:

```bash
git diff -- \
  app/backend/gastromas_api/agent/runtime.py \
  app/backend/gastromas_api/agent/kg_only.py \
  app/backend/gastromas_api/projections.py
```

Expected: no diff.

- [ ] **Step 13: Commit only safely separable Critical lifecycle hunks**

Because `config.py`, `main.py`, and `test_config.py` already contain uncommitted DashScope work, inspect and stage only Critical-owned hunks. Do not use a whole-file `git add` on those files unless the user-owned changes have already been committed separately.

Suggested commit message after safe staging:

```bash
git commit -m "feat: decouple Critical DeepSeek provider"
```

---

### Task 4: Enforce three clarification rounds with silent final release

**Files:**
- Modify: `app/backend/gastromas_api/config.py:184-197`
- Modify: `app/backend/gastromas_api/service.py:665-851, 1964-1989`
- Test: `app/backend/tests/test_config.py`
- Test: `app/backend/tests/test_critical_clarification_service.py`
- Test: `app/backend/tests/test_critical_clarification_http.py`

**Interfaces:**
- Consumes: normalized `SufficiencyVerdict` and persisted clarification exchange count.
- Produces: configurable 1–3 round limit, default 3, and patient-visible silent release after the final valid insufficient verdict.

- [ ] **Step 1: Add failing configuration-bound tests**

Add:

```python
def test_critical_rounds_default_to_three_and_reject_unbounded_values() -> None:
    assert Settings().critical_agent_max_clarification_rounds == 3
    for invalid in (0, 4, 50):
        with pytest.raises(ValidationError):
            Settings(critical_agent_max_clarification_rounds=invalid)
```

- [ ] **Step 2: Run the configuration test and verify it fails**

Run:

```bash
cd app/backend
.venv/bin/python -m pytest -q tests/test_config.py::test_critical_rounds_default_to_three_and_reject_unbounded_values
```

Expected: FAIL because the current default is 5 and values 0–50 are accepted.

- [ ] **Step 3: Set the round configuration to 1–3**

Change:

```python
critical_agent_max_clarification_rounds: int = Field(
    default=3,
    strict=True,
    ge=1,
    le=3,
)
```

- [ ] **Step 4: Add a failing service test for silent third-round release**

Add this deterministic test agent and test:

```python
class AlwaysInsufficientCriticalAgent:
    agent_version = "always-insufficient-test-v1"

    def assess(self, case: CriticalAgentCase) -> SufficiencyVerdict:
        return SufficiencyVerdict(
            case_id=case.case_id,
            sufficient=False,
            missing_dimensions=[
                MissingDimension(
                    dimension="duration",
                    reason="持续时间仍不明确",
                )
            ],
            follow_up_prompts=[
                FollowUpPrompt(
                    id="clarify_duration",
                    dimension="duration",
                    prompt_text="这种不舒服持续多久了？",
                    expects="free_text",
                    options=[],
                )
            ],
            confidence=0.6,
            agent_version=self.agent_version,
            assessed_at=datetime.now(UTC),
        )

    def close(self) -> None:
        return None


def test_third_round_insufficient_verdict_releases_silently(
    repository: Repository,
) -> None:
    patient, case = _owned_case(repository, suffix="m3")
    service = CaseService(
        repository,
        critical_agent=AlwaysInsufficientCriticalAgent(),
        settings=_settings(mode="llm", max_rounds=3),
    )
    revision = _intake(service, patient.id, case.id, "孩子肚子疼")
    assessment = service.assess_critical(case.id, patient.id)

    for round_number in range(1, 4):
        result = service.save_clarification(
            case.id,
            patient.id,
            [
                ClarificationAnswer(
                    prompt_id="clarify_duration",
                    value=f"第{round_number}轮回答",
                )
            ],
            revision,
            idempotency_key=f"silent-round-{round_number}",
        )
        revision = result.case.revision
        assessment = service.assess_critical(case.id, patient.id)

    assert assessment.round == 3
    assert assessment.max_rounds == 3
    assert assessment.sufficient is True
    assert assessment.missing_dimensions == []
    assert assessment.follow_up_prompts == []
    assert assessment.notice is None

    submitted = service.submit(
        case.id,
        "submit-after-silent-release",
        expected_revision=revision,
    )
    assert submitted.case.status == "analyzing"
```

- [ ] **Step 5: Run the service test and verify it fails**

Run:

```bash
cd app/backend
.venv/bin/python -m pytest -q tests/test_critical_clarification_service.py -k "silent_third_round_release"
```

Expected: FAIL because the current override retains missing dimensions and emits a notice.

- [ ] **Step 6: Implement silent release in `CaseService.assess_critical()`**

Replace the current notice-producing branch with:

```python
if round_number >= max_rounds and not sufficient:
    sufficient = True
    missing_dimensions = []
    prompts = []
    notice = None
```

Initialize `missing_dimensions = verdict.missing_dimensions` before the branch and pass the normalized value into `CriticalAssessment`. Do not catch provider/validation errors in this branch; the branch runs only after a valid verdict exists.

- [ ] **Step 7: Tighten per-round clarification answer count**

Change `_normalize_clarification_answers()` from `len(raw) > 12` to:

```python
if not 1 <= len(raw) <= MAX_FOLLOW_UP_PROMPTS:
    _fail("VALIDATION_ERROR")
```

Import the shared constant rather than duplicating `3`.

- [ ] **Step 8: Update existing round-limit and disabled-mode assertions**

Change each default-round assertion from:

```python
assert assessment.max_rounds == 5
```

to:

```python
assert assessment.max_rounds == 3
```

For round exhaustion, replace the old notice assertion with:

```python
assert assessment.sufficient is True
assert assessment.missing_dimensions == []
assert assessment.follow_up_prompts == []
assert assessment.notice is None
```

Do not change the existing disabled-mode notice assertions.

- [ ] **Step 9: Add an HTTP regression for patient-visible silence**

Configure the test application with `max_rounds=3`, complete three exchanges, and assert the final response contains:

```python
assert body["sufficient"] is True
assert body["missingDimensions"] == []
assert body["followUpPrompts"] == []
assert body["notice"] is None
assert body["round"] == 3
assert body["maxRounds"] == 3
```

- [ ] **Step 10: Run all service and HTTP clarification tests**

Run:

```bash
cd app/backend
.venv/bin/python -m pytest -q \
  tests/test_critical_clarification_service.py \
  tests/test_critical_clarification_repository.py \
  tests/test_critical_clarification_http.py
```

Expected: PASS.

- [ ] **Step 11: Commit the round-state unit if staging is clean**

Suggested commit message after checking unrelated dirty hunks:

```bash
git commit -m "feat: cap Critical clarification at three rounds"
```

---

### Task 5: Align HTTP and web contracts and give Critical a 90-second client timeout

**Files:**
- Modify: `app/backend/gastromas_api/api_models.py:229-272`
- Test: `app/backend/tests/test_api_models.py`
- Modify: `app/web/src/api/contracts.ts:165-207, 458-508`
- Test: `app/web/src/api/contracts.test.ts`
- Modify: `app/web/src/services/ApiTriageService.ts:203-215`
- Test: `app/web/src/services/ApiTriageService.test.ts:258-310`
- Test: `app/web/src/features/patient/PatientClarificationChat.test.tsx`

**Interfaces:**
- Consumes: final backend maximum of three prompts and existing camelCase serialization.
- Produces: matching HTTP/web validation and a Critical-only `timeoutMs: 90_000`.

- [ ] **Step 1: Add failing backend HTTP-model bounds tests**

Add a four-prompt fixture and a direct model test:

```python
def _four_follow_up_views() -> list[FollowUpPromptView]:
    return [
        FollowUpPromptView(
            id=f"clarify_duration_{index}",
            dimension="duration",
            prompt_text=f"第 {index} 个持续时间问题？",
            expects="free_text",
            options=[],
        )
        for index in range(4)
    ]


def test_critical_http_models_reject_more_than_three_prompts() -> None:
    with pytest.raises(ValidationError):
        CriticalAssessmentView(
            case_id=str(uuid4()),
            mode="llm",
            sufficient=False,
            missing_dimensions=[
                MissingDimensionView(
                    dimension="duration",
                    reason="持续时间不明确",
                )
            ],
            follow_up_prompts=_four_follow_up_views(),
            confidence=0.7,
            agent_version="test-v1",
            assessed_at=datetime.now(UTC),
            round=0,
            max_rounds=3,
            notice=None,
        )
```

Add the same four prompts to `ClarificationExchangeView` with four matching
`ClarificationAnswerView` objects and assert `ValidationError`. Existing one-to-three
fixtures remain valid.

- [ ] **Step 2: Run the backend model tests and verify they fail**

Run:

```bash
cd app/backend
.venv/bin/python -m pytest -q tests/test_api_models.py -k "critical and prompt"
```

Expected: FAIL because the HTTP models currently permit up to 12 prompts.

- [ ] **Step 3: Reuse `MAX_FOLLOW_UP_PROMPTS` in API models**

Apply `max_length=MAX_FOLLOW_UP_PROMPTS` to:

- `CriticalAssessmentView.missing_dimensions`;
- `CriticalAssessmentView.follow_up_prompts`;
- `ClarificationExchangeView.prompts`;
- `ClarificationExchangeView.answers`;
- the clarification request answer list.

- [ ] **Step 4: Add failing web validator tests**

In `contracts.test.ts`, clone an existing valid insufficient assessment, repeat
its prompt four times with unique IDs, and assert:

```typescript
const fourPromptAssessment = criticalAssessment(false)
fourPromptAssessment.followUpPrompts = Array.from({ length: 4 }, (_, index) => ({
  ...fourPromptAssessment.followUpPrompts[0],
  id: `clarify_duration_${index}`,
}))
expect(isApiCriticalAssessment(fourPromptAssessment)).toBe(false)
```

Then set `missingDimensions` to four copied entries and assert false. For
`ApiClarificationExchange`, copy an existing valid exchange, set both `prompts`
and `answers` to four unique-ID entries, and assert
`isApiClarificationExchange(exchange) === false`.

- [ ] **Step 5: Implement web list bounds**

Add:

```typescript
const MAX_CRITICAL_FOLLOW_UP_PROMPTS = 3
```

Require array lengths to be at most three in `isApiCriticalAssessment()` and `isApiClarificationExchange()`. Keep all existing field validation and sufficient/empty behavior.

- [ ] **Step 6: Add a failing Critical timeout assertion**

Update the existing API-service assessment test to assert the POST options contain:

```typescript
expect.objectContaining({
  idempotencyKey: 'operation-id-critical-000000000001',
  timeoutMs: 90_000,
})
```

- [ ] **Step 7: Set the Critical-only client timeout**

Change `assessCriticalCase()` to:

```typescript
const assessment = await this.client.post<ApiCriticalAssessment>(
  `/patient/cases/${encodeURIComponent(caseId)}/critical-assessment`,
  {},
  {
    idempotencyKey: operationId,
    signal,
    timeoutMs: 90_000,
    validate: isApiCriticalAssessment,
  },
)
```

Do not change `runtimeConfig.requestTimeoutMs` or the general `HttpClient` default.

- [ ] **Step 8: Add/retain silent navigation coverage**

In `PatientClarificationChat.test.tsx`, provide a final assessment with `round: 3`, `maxRounds: 3`, `sufficient: true`, empty arrays, and `notice: null`; assert navigation to `/patient/cases/${CASE_ID}/record` and absence of any round-limit copy.

- [ ] **Step 9: Run focused backend and web tests**

Run:

```bash
cd app/backend
.venv/bin/python -m pytest -q tests/test_api_models.py
```

Run:

```bash
cd app/web
npm run test:run -- \
  src/api/contracts.test.ts \
  src/services/ApiTriageService.test.ts \
  src/features/patient/PatientClarificationChat.test.tsx \
  src/features/patient/PatientMedicalRecord.test.tsx
```

Expected: PASS.

- [ ] **Step 10: Commit the API/web unit**

```bash
git add \
  app/backend/gastromas_api/api_models.py \
  app/backend/tests/test_api_models.py \
  app/web/src/api/contracts.ts \
  app/web/src/api/contracts.test.ts \
  app/web/src/services/ApiTriageService.ts \
  app/web/src/services/ApiTriageService.test.ts \
  app/web/src/features/patient/PatientClarificationChat.test.tsx
git diff --cached --name-only
git commit -m "feat: align Critical web contract and timeout"
```

---

### Task 6: Raise the Critical deadline to 60 seconds and document the target deployment

**Files:**
- Modify: `app/backend/gastromas_api/config.py:188-197`
- Modify: `app/backend/gastromas_api/agent/critical.py:40-50`
- Modify: `app/backend/gastromas_api/agent/critical_stub.py:33-36, 231-244`
- Modify: `app/backend/.env.example:1-44`
- Modify: `README.md:19-51`
- Modify: `app/README.md:20-57, 100-113`
- Modify: `app/backend/README.md:1-40`
- Modify: `app/docs/后续工作扩展建议.md`
- Modify: `app/docs/Agent接入技术方案.md`
- Modify: `app/docs/Summary.md`
- Test: `app/backend/tests/test_config.py`
- Test: `app/backend/tests/test_critical_agents.py`

**Interfaces:**
- Consumes: independent DeepSeek Critical construction from Task 3.
- Produces: one 60-second backend deadline and documentation aligned with the actual 90-second web timeout and three-round behavior.

- [ ] **Step 1: Add failing timeout-bound tests**

Add:

```python
def test_critical_timeout_defaults_to_sixty_and_is_bounded() -> None:
    assert Settings().critical_agent_timeout_seconds == 60.0
    with pytest.raises(ValidationError):
        Settings(critical_agent_timeout_seconds=60.1)
```

Update the LLM factory test to configure `60.0` and assert the provider call receives exactly `60.0`.

- [ ] **Step 2: Run timeout tests and verify they fail**

Run:

```bash
cd app/backend
.venv/bin/python -m pytest -q tests/test_config.py tests/test_critical_agents.py -k "critical and timeout"
```

Expected: FAIL because current defaults and class-level bounds are 8/30 seconds.

- [ ] **Step 3: Set one backend deadline**

Change settings and implementation constants:

```python
DEFAULT_CRITICAL_TIMEOUT_SECONDS = 60.0

critical_agent_timeout_seconds: float = Field(
    default=60.0,
    strict=True,
    gt=0,
    le=60,
    allow_inf_nan=False,
)
```

Update `LlmCriticalAgent.__init__()` to permit at most 60 seconds and update `CriticalAgent` protocol documentation from the obsolete `<8s` target to a bounded `<=60s` cloud call.

- [ ] **Step 4: Update deployment examples surgically**

Set the target application example to:

```dotenv
GASTROMAS_AGENT_MODE=kg_only
GASTROMAS_EXTERNAL_LLM_ENABLED=true
GASTROMAS_CRITICAL_AGENT_MODE=llm
GASTROMAS_CRITICAL_AGENT_MAX_CLARIFICATION_ROUNDS=3
GASTROMAS_CRITICAL_AGENT_TIMEOUT_SECONDS=60
GASTROMAS_LLM_BASE_URL=https://api.deepseek.com
GASTROMAS_LLM_ALLOWED_HOSTS=api.deepseek.com
GASTROMAS_LLM_MODEL=deepseek-v4-flash
GASTROMAS_LLM_THINKING=disabled
GASTROMAS_LLM_SEND_THINKING=true
GASTROMAS_LLM_SEND_REASONING_EFFORT=false
GASTROMAS_LLM_SEND_RESPONSE_FORMAT=true
GASTROMAS_LLM_STRICT_JSON_SCHEMA=false
GASTROMAS_LLM_REQUIRE_PARAMETERS=false
DEEPSEEK_API_KEY=
```

Preserve every existing DashScope ASR line and its privacy warning.

- [ ] **Step 5: Replace stale documentation claims**

Remove or correct all claims that:

- the application target is `rules`;
- Critical defaults to 5 rounds or supports unlimited rounds;
- Critical targets less than 8 seconds;
- LLM Critical must reuse the diagnosis runtime provider;
- round exhaustion emits a patient warning.

Use these final statements consistently in current operational docs:

```text
当前目标运行组合为 kg_only 诊断 + 独立 DeepSeek LLM Critical。
Critical 单轮总超时为 60 秒，患者最多回答 3 轮。
第 3 轮后仍不充分时，患者无额外提示进入病历确认页。
rules、stub 和 disabled 仍保留为工程/回归/旁路模式，不是当前目标部署。
诊断后 Critic 与 KG-only 运行时本次不变。
```

- [ ] **Step 6: Run timeout/config/Critical tests**

Run:

```bash
cd app/backend
.venv/bin/python -m pytest -q tests/test_config.py tests/test_critical_agents.py
```

Expected: PASS.

- [ ] **Step 7: Scan docs and configuration for stale values and secrets**

Run:

```bash
rg -n "CRITICAL_AGENT_TIMEOUT_SECONDS=8|MAX_CLARIFICATION_ROUNDS=5|0=\u4e0d\u9650|target < 8s|critical.*shared provider" \
  README.md app/README.md app/backend/README.md app/docs app/backend/.env.example
```

Expected: no live-instruction hits; historical design docs may retain clearly labeled historical context only.

Run a secret-pattern scan without printing environment values:

```bash
rg -n "sk-[A-Za-z0-9._-]{16,}|Bearer [A-Za-z0-9._-]{16,}" \
  README.md app app/backend/.env.example
```

Expected: no matches.

- [ ] **Step 8: Commit documentation only if unrelated ASR hunks can remain unstaged**

Use hunk-level staging for already-dirty README/config files. Suggested message:

```bash
git commit -m "docs: document DeepSeek Critical deployment"
```

---

### Task 7: Run integrated regression, privacy checks, and a synthetic live smoke when authorized

**Files:**
- Verify only; no production file should require new behavior in this task.
- Optional temporary outputs: `/private/tmp/gastromas-critical-deepseek-smoke-*`

**Interfaces:**
- Consumes: all outputs from Tasks 1–6.
- Produces: evidence that the prediagnosis Critical path works independently and downstream KG-only/postdiagnosis Critic behavior is unchanged.

- [ ] **Step 1: Run the focused backend regression**

Run:

```bash
cd app/backend
.venv/bin/python -m pytest -q \
  tests/test_critical_agents.py \
  tests/test_critical_clarification_repository.py \
  tests/test_critical_clarification_service.py \
  tests/test_critical_clarification_http.py \
  tests/test_config.py \
  tests/test_health.py \
  tests/test_api_models.py \
  tests/test_diagnosis_agent_adapter.py \
  tests/test_agent_runtime.py \
  tests/test_kg_only_runtime.py
```

Expected: all task-related tests PASS. Report any known unrelated baseline failure separately and do not repair it in this scope.

- [ ] **Step 2: Run the complete backend checks**

Run:

```bash
cd app/backend
.venv/bin/python -m pytest -q
.venv/bin/python -m compileall -q gastromas_api
uv pip check
```

Expected: all checks PASS except any explicitly documented pre-existing baseline issue. Do not claim full success if a failure remains.

- [ ] **Step 3: Run web tests, lint, typecheck, and build**

Run:

```bash
cd app/web
npm run test:run
npm run lint
npm run typecheck
npm run build
```

Expected: PASS.

- [ ] **Step 4: Prove downstream Critic and KG-only source behavior were not edited**

Run:

```bash
git diff -- \
  app/backend/gastromas_api/agent/runtime.py \
  app/backend/gastromas_api/agent/kg_only.py \
  app/backend/gastromas_api/projections.py \
  app/web/src/features/doctor
```

Expected: no task-created diff.

- [ ] **Step 5: Run a local mock-provider end-to-end smoke**

Start the application with an injected/fake provider in tests and verify this sequence through HTTP:

```text
保存合成主诉
  → Critical insufficient with 1–3 questions
  → save clarification
  → reassess
  → sufficient or third-round silent release
  → patient record page
  → submit
  → KgOnlyRuntime job
```

Expected: no external network access and no diagnosis runtime provider.

- [ ] **Step 6: Check whether a DeepSeek key is available without printing it**

Use a boolean-only check in the intended launch environment. Never print, log, or copy the key into a command transcript.

Expected outcomes:

- available: continue to Step 7;
- unavailable: record live smoke as `NOT RUN: DEEPSEEK_API_KEY unavailable` and do not treat it as passed.

- [ ] **Step 7: Run the authorized synthetic DeepSeek smoke**

Use only these synthetic records:

```text
年龄：8岁，性别：男，主诉：孩子肚子疼
年龄：5岁，性别：女，主诉：孩子腹泻两天，每天五六次
年龄：3岁，性别：男，主诉：孩子吃东西就吐
```

For each response assert:

- valid JSON and final Pydantic validation;
- no more than three published questions;
- questions are relevant to the active complaint;
- no diagnosis, medication, treatment, or examination recommendation;
- no emergency-risk determination;
- framework metadata is injected locally, not model-generated.

- [ ] **Step 8: Run final diff and secret review**

Run:

```bash
git diff --check
git status --short
git diff --stat
```

Inspect every changed path. Confirm no database, log, model response, API key, hospital data, KG artifact, or index artifact is present.

- [ ] **Step 9: Commit the final safely isolated implementation or leave a reviewed handoff**

If all Critical-owned hunks can be staged without unrelated ASR changes:

```bash
git commit -m "feat: enable independent DeepSeek Critical intake"
```

Otherwise leave the verified worktree uncommitted, list the exact changed paths, and explicitly state that no unrelated user changes were staged or committed.

---

## Execution Order and Review Gates

Execute Tasks 1–7 in order. After each task:

1. run the focused failing-then-passing test cycle;
2. inspect the diff for scope leakage;
3. confirm no postdiagnosis Critic or KG-only source file changed;
4. commit only when unrelated pre-existing hunks can remain unstaged.

The implementation is complete only when the Task 7 evidence is collected and every completion condition in the linked spec is satisfied or explicitly reported as blocked by a missing DeepSeek credential.
