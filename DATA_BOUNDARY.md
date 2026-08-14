# Data Boundary

本仓库只交付代码和非病例型项目材料，不交付数据。

## 不得提交的内容

- 医院病例 JSONL/CSV/XLSX、原始或处理后的 DOCX、病例图片和 OCR 文本；
- 姓名、医院号、住院号、精确日期、签名或其他直接/间接患者标识；
- 教材抽取文本、清洗语料、儿外科知识卡和公共 benchmark 本地副本；
- KG 与检索成品，包括节点、边、文档表、Neo4j 导入文件、LanceDB 和向量索引；
- 实验 predictions、原始模型回复、医生盲评卡、答案表和运行日志；
- SQLite/WAL/SHM、`.env`、API Key、令牌、访问码、会话密钥和正式 AppID。

单元测试可以保留验证脱敏逻辑所必需的示例，但必须使用一眼可辨的合成姓名、号码和医院名；禁止把真实病例片段改名后当作测试夹具提交。

## 本地约定路径

以下路径已被根 `.gitignore` 排除，可在获得授权后用于本地数据准备：

- `app/backend/data/`
- `app/backend/var/`
- `research/data/`
- `research/experiments/data/`
- `research/experiments/runs/`
- `research/graphrag/input/`
- `research/graphrag/output/`
- `research/kg/local/`
- `research/kg/local_pediatric_merged/`
- `research/kg/pediatric_surgery_extension/`
- `research/kg/neo4j/`

即使文件已脱敏，也不要在没有明确数据授权的情况下上传。医院病例只能用于约定的本地评估，不得用于离线 KG 或向量索引构建，也不得发送给外部 LLM/API，除非研究设计、脱敏和授权均已明确批准。

## 提交前检查

每次提交前至少执行：

```bash
git status --short --ignored
git diff --cached --name-only
```

发现病例、OCR、表格、JSONL、数据库或密钥文件时，应先从暂存区移除并核实来源，不能仅依赖文件名判断是否安全。
