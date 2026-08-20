# GastroMAS Backend

FastAPI 后端提供患者 EMR、Critical Agent 补问闸门，以及异步 Diagnosis Agent
（默认复用现有四阶段 `AgentRuntime`）通道。

## Critical Agent 模式

通过以下环境变量选择实现：

```dotenv
GASTROMAS_CRITICAL_AGENT_MODE=rules
GASTROMAS_CRITICAL_AGENT_MIN_COMPLAINT_CHARS=8
GASTROMAS_CRITICAL_AGENT_MAX_CLARIFICATION_ROUNDS=5
GASTROMAS_CRITICAL_AGENT_TIMEOUT_SECONDS=8
GASTROMAS_QUESTIONNAIRE_REQUIRED=false
```

- `rules`：确定性的工程启发式，无外部模型依赖；它没有经过临床验证，不能当作医学判断。
- `llm`：复用已配置的 OpenAI-compatible JSON provider，先对主诉和现病史脱敏，
  再走严格 Pydantic 输出校验；`case_id/agent_version/assessed_at` 由框架可信注入。
- `stub`：只用于通道联调，不是医学判断。
- `disabled`：显式跳过充分性核查并返回警示。其他模式发生不可用或无效响应时保持
  fail-closed，不会暗中伪造“信息充分”。

`llm` 模式需要 `GASTROMAS_AGENT_MODE=agents`、
`GASTROMAS_EXTERNAL_LLM_ENABLED=true`、允许的全局 HTTPS provider host 和 API key。
Critical 调用使用独立的短超时（默认 8 秒），四阶段诊断仍使用通用 LLM 超时。

通用 OpenAI-compatible 请求默认不发送供应商扩展字段 `thinking` 和
`reasoning_effort`。只有供应商文档明确支持时才设置
`GASTROMAS_LLM_SEND_THINKING=true` 或
`GASTROMAS_LLM_SEND_REASONING_EFFORT=true`；JSON mode 由
`GASTROMAS_LLM_SEND_RESPONSE_FORMAT` 独立控制。无论是否启用 JSON mode，返回值都必须
通过本地严格 schema 校验。OpenRouter 可显式设置
`GASTROMAS_LLM_STRICT_JSON_SCHEMA=true` 和
`GASTROMAS_LLM_REQUIRE_PARAMETERS=true`，使用严格 JSON Schema，并只路由到支持请求
参数的上游节点。

EMR-only submit 会在调用 Agent 前用确定性短语规则提取明确且未被否定的危险信号；
危险信号优先于模型输出。充分性裁决仅对评估时的 EMR 有效，主诉或现病史更新后必须
重新评估。

## 定向验证

仓库的 SQLite 文件安全策略依赖 Linux 的 `O_NOFOLLOW`。Windows 开发机请在 WSL 中运行：

```bash
cd app/backend
PYTHONDONTWRITEBYTECODE=1 .venv-linux/bin/python -m pytest -q -p no:cacheprovider \
  tests/test_critical_agents.py \
  tests/test_critical_clarification_service.py \
  tests/test_critical_clarification_repository.py \
  tests/test_critical_clarification_http.py \
  tests/test_diagnosis_agent_adapter.py
```

KG 与索引不随代码仓库交付；准备方式见 `DATA_SETUP.md`。
