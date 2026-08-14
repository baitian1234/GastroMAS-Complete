# GastroMAS Complete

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

## 数据边界

本仓库是 **code-only** 交付。完整排除规则见 [DATA_BOUNDARY.md](DATA_BOUNDARY.md)。尤其禁止提交：

- 医院病例、病例表、病例图片、OCR 文本和任何可回溯到患者的派生文件；
- `data 2/`、实验输入/输出、公共 benchmark 本地副本；
- `nodes.jsonl`、`edges.jsonl`、`gastro_docs.csv`、LanceDB 或本地知识索引；
- SQLite 数据库、API Key、访问令牌、正式 AppID、`.env` 和运行日志。

## 应用启动

后端数据准备方式见 [app/backend/DATA_SETUP.md](app/backend/DATA_SETUP.md)。数据在本地就绪后：

```bash
cd app/backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.lock
.venv/bin/python scripts/build_knowledge_index.py \
  --kg-dir data/kg \
  --index-dir var/knowledge-index
.venv/bin/uvicorn gastromas_api.main:app --host 127.0.0.1 --port 8000
```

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
