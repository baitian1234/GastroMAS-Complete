# GastroMAS Backend

默认 KG 与索引已切换为 ChestMAS：`data/chestmas/`、`var/chestmas-index/`。
独立 Nexent 推理 API 使用 `gastromas_api.inference.main:app`（本地 8001 端口），
原 Web API 仍使用 `gastromas_api.main:app`。四组 API、MCP 格式和本地测试见
[接入说明](../../docs/nexent/README.md)。

本机已完成 DeepSeek Flash `low` 思考档位与 Qwen ASR 真实合成数据测试。
语音私有配置当前选择 `GASTROMAS_DASHSCOPE_MODEL=qwen-audio-3.0-asr-flash`，
适配器自动使用同一允许主机下的 DashScope 原生 ASR 接口；旧 `qwen3-asr-flash` 系列继续使用 OpenAI 兼容协议。
原生模型上下文按官方限制使用前 400 个字符。密钥仅在 Git 忽略的私有配置中。

FastAPI 后端提供患者 EMR、Critical Agent 补问闸门，以及异步 Diagnosis Agent
（默认复用现有四阶段 `AgentRuntime`）通道。

当前目标运行模式为 `GASTROMAS_AGENT_MODE=agents`：Evidence、Mechanism、
Diagnosis 和诊断后 Critic 均调用 `deepseek-v4-flash`，同时继续使用本地
KG 和 Index。`kg_only` 仍保留为离线回归/故障诊断模式，不会自动降级。

## Critical Agent 模式

通过以下环境变量选择实现：

```dotenv
GASTROMAS_CRITICAL_AGENT_MODE=llm
GASTROMAS_CRITICAL_AGENT_MIN_COMPLAINT_CHARS=8
GASTROMAS_CRITICAL_AGENT_MAX_CLARIFICATION_ROUNDS=3
GASTROMAS_CRITICAL_AGENT_TIMEOUT_SECONDS=60
GASTROMAS_QUESTIONNAIRE_REQUIRED=false
```

- `rules`：确定性的工程启发式，无外部模型依赖；它没有经过临床验证，不能当作医学判断。
- `llm`：独立构造已配置的 DeepSeek OpenAI-compatible JSON provider，先对主诉和现病史脱敏，
  再走严格 Pydantic 输出校验；`case_id/agent_version/assessed_at` 由框架可信注入。
- `stub`：只用于通道联调，不是医学判断。
- `disabled`：显式跳过充分性核查并返回警示。其他模式发生不可用或无效响应时保持
  fail-closed，不会暗中伪造“信息充分”。

`llm` 前置模式可与 `GASTROMAS_AGENT_MODE=kg_only` 组合；它只需显式设置
`GASTROMAS_EXTERNAL_LLM_ENABLED=true`、DeepSeek HTTPS host 和 `DEEPSEEK_API_KEY`。该 Key
与图谱/实验 runner 共用；如存在 `GASTROMAS_LLM_API_KEY`，则作为应用级显式覆盖。Critical 单轮总
deadline 为 60 秒，Web 对该接口最多等待 90 秒。患者最多回答 3 轮；
第 3 轮后仍不充分时无额外提示进入病历确认页。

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

## 百炼 Qwen-ASR 模式

短语音也可以通过阿里云百炼中国（北京）地域的托管 Qwen-ASR 服务转写：

```dotenv
GASTROMAS_SPEECH_PROVIDER=dashscope_qwen
GASTROMAS_DASHSCOPE_API_KEY=从本机私密配置或密钥服务注入
GASTROMAS_DASHSCOPE_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
GASTROMAS_DASHSCOPE_ALLOWED_HOSTS=dashscope.aliyuncs.com
GASTROMAS_DASHSCOPE_MODEL=qwen3-asr-flash-2026-02-10
```

API Key 只允许出现在后端进程环境中，不能进入源码、Git、浏览器或日志。此模式会把
患者音频发送至阿里云；没有明确的数据授权时只能使用合成或公开测试音频。云端
`qwen3-asr-flash` 与开源 `Qwen3-ASR-1.7B/0.6B` 不是同一组可验证权重，运行记录必须
保留准确的 Provider 和模型快照名。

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
