# GastroMAS Complete

当前应用默认知识库已切换到 **ChestMAS 胸部影像三层图谱**。新增的推理 API 入口为
`gastromas_api.inference.main:app`，提供 Nexent M1–M4 四组、10 个 Tool：输入处理、图谱映射/查询、
两次调用同一接口的跨层推理，以及审查/来源核验。完整接入、启动与 Apifox 验证见
[ChestMAS / Nexent 接入说明](docs/nexent/README.md)。既有患者/医生 Web 入口仍保留。

这是 GastroMAS 当前完整项目的代码型单仓库快照，用于私有协作。仓库保留研究、建图、实验、论文、后端、Web 和微信小程序代码，但不包含任何医院病例、OCR、教材清洗数据、公共评测数据、知识图谱成品、知识索引或运行时数据库。

## 目录结构

```text
GastroMAS-Complete/
├── research/        # 建图、GraphRAG、实验、医生盲评流水线与论文代码
├── app/
│   ├── backend/     # FastAPI、SQLite、分析 Worker、KG/Agent 运行时代码
│   ├── web/         # React + TypeScript 患者端和医生端
│   └── wechat-mini-program/  # 原生微信小程序
└── project-assets/  # 非数据型报告、图表与内部汇报材料
```

`app/` 是当前唯一的应用实现。研究工作区中较早的 Web/微信原型没有重复放入本仓库，避免出现两套前端来源。

当前患者 Web 主流程为：语音或文字录入主诉，生成包含主诉与现病史的电子病历，交由
**Critical Agent** 判断信息充分性；信息不足时进入患者补问循环，信息充分后回到病历
预览页，由患者手动提交并启动后端诊断任务。患者 Web 不再使用结构化问卷。诊断侧通过
`DiagnosisAgent` 接口继续复用既有 Evidence → Mechanism → Diagnosis → Critic 四阶段
运行时，前后端不依赖具体 Agent 实现。

## 数据边界

本仓库是 **code-only** 交付。完整排除规则见 [DATA_BOUNDARY.md](DATA_BOUNDARY.md)。尤其禁止提交：

- 医院病例、病例表、病例图片、OCR 文本和任何可回溯到患者的派生文件；
- `data 2/`、实验输入/输出、公共 benchmark 本地副本；
- `nodes.jsonl`、`edges.jsonl`、`gastro_docs.csv`、LanceDB 或本地知识索引；
- SQLite 数据库、API Key、访问令牌、正式 AppID、`.env` 和运行日志。

## 应用启动

后端数据准备方式见 [app/backend/DATA_SETUP.md](app/backend/DATA_SETUP.md)。后端只支持 Linux/WSL；安装 `uv` 且数据在本地就绪后：

```bash
cd app/backend
uv sync --extra speech-qwen --extra test --locked
.venv/bin/python scripts/build_knowledge_index.py \
  --kg-dir data/chestmas \
  --index-dir var/chestmas-index
export GASTROMAS_AGENT_MODE=agents
export GASTROMAS_EXTERNAL_LLM_ENABLED=true
export GASTROMAS_CRITICAL_AGENT_MODE=llm
# DEEPSEEK_API_KEY 与图谱/实验 runner 共用，由密钥服务或进程环境注入
.venv/bin/uvicorn gastromas_api.main:app --host 127.0.0.1 --port 8000
```

目标运行组合是“前置独立 DeepSeek LLM Critical + 后置 DeepSeek
Evidence/Mechanism/Diagnosis/Critic”，后置四阶段仍使用本地 KG 与知识索引作为约束和
检索上下文。仓库不包含 KG、知识索引、运行时数据库或 API Key。

启动 Web：

```bash
cd app/web
npm install
npm run dev
```

微信小程序使用微信开发者工具导入 `app/wechat-mini-program/`。

## 研究代码

`research/` 保留了当前工作区的建图脚本、实验 runner、公共 benchmark adapter、医生盲评工具、GraphRAG 配置及论文材料。所有命令必须显式传入本机数据路径，不能假定仓库内存在数据集或图谱成品。

## 使用限制

本项目用于医学研究、回顾性评估和医生辅助复核，不是自主诊断系统。任何真实患者数据接入、外部模型调用或部署，都必须先完成相应的伦理、隐私、授权和数据处理审查。
