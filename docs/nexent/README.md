# ChestMAS 推理 API 与 Nexent 接入

本次交付把应用默认知识库切换为 ChestMAS，提供 4 组、10 个推理 Tool。Nexent 负责 S1–S5 编排、用户追问和最终报告；后端负责输入处理、图谱查询、跨层推理、审查与持久化状态。没有知识更新、ChangeSet、图谱发布或回滚接口。

## 已核对的平台

2026-11-04 对用户服务器只读核查：运行的 Nexent 镜像为 **v2.6.1**，容器实际安装 **FastMCP 2.14.7**。部署入口 `backend/mcp_service.py::register_openapi_service` 使用：

- `FastMCP.from_openapi(openapi_spec=..., client=..., name=...)`；
- `server_url` 覆盖 OpenAPI `servers`，并用作 HTTP client 的 `base_url`；
- `headers_template` 直接作为默认请求头，该函数不替换变量；
- HTTP client 超时为 120 秒，没有自定义 route map；
- 工具挂载后名称为 `<service_name>_<operationId>`。

本项目导出 OpenAPI **3.1.0 JSON**。使用同版本转换器验证了 schemas 引用、嵌套对象/数组、nullable、枚举和全部 10 个工具。POST 工具参数直接是 JSON body 的字段，**没有额外的 `body` 包装**。证明记录见 [compatibility-result.json](compatibility-result.json)。

官方接入参考：[Nexent MCP 集成文档](https://modelengine-group.github.io/nexent/zh/integration/integration-in/mcp.html)。核查实际部署时未读取 `.env`，未重启或修改服务器服务。

## 导入四组服务

在 Nexent 的 MCP 配置中选择 API 转 MCP，分别填写以下服务名和 OpenAPI 文件。

| 建议服务名 | OpenAPI 文件 | 工具 |
|---|---|---|
| `M1case_data` | [case-data.openapi.json](openapi/case-data.openapi.json) | `extract_text`、`infer_images` |
| `M2graph_engine` | [graph-engine.openapi.json](openapi/graph-engine.openapi.json) | `map_evidence_nodes`、`expand_reasoning_paths` |
| `M4cross_layer_reasoning` | [cross-layer-reasoning.openapi.json](openapi/cross-layer-reasoning.openapi.json) | `infer_cross_layer` |
| `M3critic_verification` | [critic-verification.openapi.json](openapi/critic-verification.openapi.json) | `get_case_run`、`critic_review`、`verify_support`、`need_more_info`、`get_missing_info` |

四组使用同一个 API 基础地址。配置默认请求头 `X-API-Key`，其值来自部署的 `INFERENCE_API_KEY`。不要把密钥填进 Tool 的参数、提示词或上传的 OpenAPI 文件。

部署者先读取 `/health/ready` 的 `kg_version`，将其配置为总控 Agent 的固定上下文变量，供 S1/S2 发起首轮调用；当前快照为 `chestmas-v1-c0e1e330a3ca8457`。这 10 个业务 Tool 不包含版本发现接口，Agent 不应猜版本。返回 `KG_VERSION_MISMATCH` 时由部署配置刷新版本并开启新轮次，不能在同一轮悄悄换库。

本机地址为 `http://127.0.0.1:8001`。远端 Nexent 必须填写从其容器内部可访问的 API 地址；服务器中的 `127.0.0.1` 不指向开发者的 Mac。部署或代理到服务器后，修改基础地址即可；本次只验证本地 API 和同版本转换链路，没有向线上 Nexent 注册服务。

## 本地启动

在 `app/backend/` 中安装基础依赖后导入知识库：

```bash
.venv/bin/python scripts/import_chestmas.py \
  --delivery-dir /absolute/path/ChestMAS-Delivery
```

导入器生成 `data/chestmas/` 的带 hash manifest 快照和 `var/chestmas-index/`。原始教材/图谱不被改写，不会进入 Git。兼容文件 `gastro_docs.csv` 保留 ChestMAS `chest_docs.csv` 原始字节。

以明确的离线候选模式启动：

```bash
export INFERENCE_API_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(40))')"
export INFERENCE_MODE=kg_only
.venv/bin/uvicorn gastromas_api.inference.main:app --host 127.0.0.1 --port 8001
```

也可使用当前机器已经准备的私有 JSON 环境文件：

```bash
.venv/bin/python scripts/run_inference_local.py \
  --env-file var/inference-local.env.json --port 8001
```

- Swagger：`http://127.0.0.1:8001/docs`
- 总规范：`http://127.0.0.1:8001/openapi.json`
- 单组规范：`http://127.0.0.1:8001/openapi/case-data.json` 等
- 健康检查：`/health/live`、`/health/ready`，后者返回真实 KG/index 版本与计数。

真实大模型模式使用既有 provider 配置：

```bash
export INFERENCE_MODE=agents
export GASTROMAS_EXTERNAL_LLM_ENABLED=true
export DEEPSEEK_API_KEY='由部署环境注入'
export GASTROMAS_LLM_MODEL=deepseek-flash
export GASTROMAS_LLM_THINKING=enabled
export GASTROMAS_LLM_REASONING_EFFORT=low
export GASTROMAS_LLM_SEND_THINKING=true
export GASTROMAS_LLM_SEND_REASONING_EFFORT=true
```

模型不自动降级；配置缺失会明确失败。新 API 的模型调用期限最多 90 秒，为 Nexent 的 120 秒 HTTP 超时留余量。`kg_only` 只给图谱关联候选，审查始终保留 `needs_clinician_review=true`，不会宣称已形成医学诊断。

2026-11-04 已追加真实连接验证：[DeepSeek Flash / low 测试记录](deepseek-flash-low-test-result.json)。当前本机私有配置运行 `agents`，三阶段真实模型调用通过 Apifox 的 20 请求、42 断言；原始离线验收记录仍保留。跨层提示词 v2 明确列出有正向支持的可选节点及每个节点允许引用的证据，输出校验保持不变。

原 Web 后端的语音接口也已使用原项目 DashScope 凭据验证：[Qwen ASR 测试记录](qwen-asr-test-result.json)。当前本机配置选择 `qwen-audio-3.0-asr-flash` 原生 ASR 协议，旧 Qwen3 兼容协议仍可按模型选择。原 Web 启动检查根据加载的图谱与索引进行核对，不再写死消化科数量和检索词。此语音接口属于原应用，不新增到上述 10 个 Nexent Tool。

## API 与状态约定

全部 Tool 使用 `POST`、`application/json`，返回有 schema 的 JSON 对象。错误形如 `{"code":"REVISION_CONFLICT"}`，不回显病例正文或内部异常。

| 组 | 路径末段 | 主要输入 |
|---|---|---|
| `/api/v1/case-data` | `extract-text` | `source_id`、`text` 或 `content_base64`/`mime_type` |
| 同上 | `infer-images` | `source_id`、`image_base64`、`mime_type` |
| `/api/v1/graph-engine` | `map-evidence-nodes` | `request_id`、`case_id`、`kg_version`、`case_text`、`evidence`、可选 `parent_run_id` |
| 同上 | `expand-reasoning-paths` | `run_id`、`kg_version`、`source_layer`、`target_layer`、可选 `limit` |
| `/api/v1/cross-layer-reasoning` | `infer-cross-layer` | `run_id`、`kg_version`、`expected_revision`、`request_id`、两个层名、可选 `feedback` |
| `/api/v1/critic-verification` | `critic-review` | `run_id`、`kg_version`、`expected_revision`、`request_id` |
| 同上 | 其他四个 Tool | `run_id`、`kg_version` |

一次轮次：映射得到 revision 1；E→M 得到 2；M→D 得到 3；Critic 得到 4。数字仅为无重做时的示例，客户端应读取每次响应的实际 revision。M2 查询不改变状态。

- 重试同一写操作时复用完全相同的 `request_id` 和请求体。改变请求体必须使用新 ID。
- `run_id` 由服务端生成。所有查询、推理固定同一 `kg_version`；未知或变化版本拒绝执行。
- 补问后传入完整更新的病例文字和证据、原 `parent_run_id`，创建新轮次。新轮次不继承旧机制或决策。
- 在同一轮重做 E→M 会清除旧决策和审查；重做 M→D 会清除旧审查。反馈放在 `feedback`，按最新 revision 重新执行。
- 原始 `source_span` 必须存在于 `case_text`。同一片段重复出现时，用 Unicode 字符偏移 `source_start`/`source_end` 指定位置；原文空白保留。
- M2 最多接收 32,000 字符、80 项 evidence、每项 2,000 字符原文。超过容量时由 Nexent 收窄本轮输入并记录未纳入资料，不能静默截断后声称已完整审查。
- 词法映射保留中英文否定和不确定性，不能替代完整医学语义判断；未映射证据和信息不足必须交给后续审查。
- 机制明确标记 `inferred_hypothesis`；决策是 `candidate_decision`。其支持/反对证据引用原始 `evidence_id`，服务端保留反对证据。
- M2/M4 返回图谱来源及最多 5 条本地检索教材片段；每阶段记录 KG、index、provider、model、prompt 版本。SCHEMA 映射与教材来源分别标记。
- `verify_support` 检查结构/出处，不证明医学语义正确；`clinical_correctness_verified` 保持 false。

SQLite 默认在 `var/inference.sqlite3`，病例和影像推理回执只存本机，文件模式 0600。`INFERENCE_CLIENT_ID` 标识一个可信调用服务（默认 nexent）；此接口是后端对后端接口，不替代患者账号权限系统。

## M1 文档与影像边界

文本工具支持 inline text、UTF-8 文本和有文本层的 PDF，输出页码与原文区间。限制：8 MiB 文件、100 页 PDF、20 万输出字符。扫描件返回 `OCR_REQUIRED`；混合 PDF 的空白/需 OCR 页列在 `ocr_required_pages`，不能当作已完整读取。

影像工具接独立模型 REST API，目前接收 PNG/JPEG/WebP，不解析 DICOM。配置如下：

```dotenv
INFERENCE_IMAGE_ENABLED=true
INFERENCE_IMAGE_API_URL=https://your-image-service.example/infer
INFERENCE_IMAGE_ALLOWED_HOSTS=your-image-service.example
INFERENCE_IMAGE_API_KEY=由部署环境注入
INFERENCE_IMAGE_MODEL=部署模型名
INFERENCE_IMAGE_TIMEOUT_SECONDS=30
```

服务发送 `{model, source_id, image_base64, mime_type}`，模型返回 `{model, model_version, findings:[{finding_id,text,polarity,confidence?}]}`。客户端绑定原始文件 hash、来源和模型版本，严格校验返回结构。公网要求 HTTPS；显式允许的数字回环地址可使用 HTTP。没有模型服务时返回 `IMAGE_MODEL_NOT_CONFIGURED`。

M1 成功返回后，将影像 hash、所见和模型版本登记到本地回执表。M2 的 `source_type=image` 必须引用该 actor 已登记的 `source_id`，原文、极性及 `model_version` 必须与回执一致；服务端补上 `source_sha256`。同一来源 ID 不可覆盖为另一个结果。来源 ID 建议使用 UUID。

## 五份 Nexent Skill

按服务名称表配置后，可逐个上传 [skills/](skills/) 中的 `SKILL.md`：S1 证据整理、S2 图谱推理、S3 审查、S4 追问、S5 报告。服务名如有调整，应同步替换 Skill 中的工具前缀。它们是 Nexent 的业务流程指令，不安装到开发机的 Codex 个人技能目录。

Nexent 还需在其任务上下文保存 `input_gaps`（来源 ID、读取失败原因、待 OCR 页码等）。这些是输入处理缺口，不是病例 Evidence，也不是 M2 请求体字段；S3/S5 将它们与后端返回的推理缺口合并。如果全部资料不可读、没有任何有效 evidence，不能填造证据来满足 API 的 `minItems=1`；由 Nexent 请求可读资料，或在用户停止时直接给出“资料不足，尚未执行推理”的状态说明，不能生成假装经过审查的诊断报告。

## 验证与 Apifox

[Apifox 场景集合](examples/chestmas.apifox-cli.json) 含合成病例的正常流程与异常流程；[Postman 导入集合](examples/chestmas.postman_collection.json) 可用于桌面导入。私有环境文件包含 `baseUrl` 和 `apiKey`，留在 `app/backend/var/apifox/`，不上传云端或提交 Git。

Apifox 官方 CLI 的本地场景结构与 Postman 导入格式不同；本项目场景文件按已安装官方运行器结构生成，未经 GUI 导出。桌面版安装完成，但本机 CUA 原生连接不可用，所以实际请求使用官方 Apifox CLI 执行。结果见 [apifox-test-result.json](apifox-test-result.json)。

在仓库根目录复跑已配置的本机场景：

```bash
npx --yes apifox-cli@2.2.12 run \
  docs/nexent/examples/chestmas.apifox-cli.json \
  --variables app/backend/var/apifox/environment.apifox.json \
  --timeout-request 120000 \
  --out-dir app/backend/var/apifox \
  --out-file 'chestmas-{GENERATE_TIME}' -r cli,json,html
```

完整验收摘要见 [verification.json](verification.json)，包括合并后后端测试、跳过原因、知识库完整性和真实模型验证边界。

复现 Nexent 转换检查需要隔离环境安装 `fastmcp==2.14.7`，避免改变主运行环境：

```bash
python app/backend/scripts/check_nexent_compatibility.py \
  --live-base-url http://127.0.0.1:8001 \
  --key-file app/backend/var/inference-local.env.json \
  --output docs/nexent/compatibility-result.json
```

这执行实际 MCP client → 转换器 → 本地 REST API 调用，不是仅对 JSON 做语法校验。离线图谱模式的接口验证不代表真实大模型或医学影像模型的临床效果已验证。
