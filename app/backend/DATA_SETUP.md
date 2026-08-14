# Local Data Setup

这个代码型仓库不包含 KG、医学语料、知识索引或病例数据库。

## KG 快照

后端默认在本地 `data/kg/` 读取经授权准备的图谱快照。完整快照通常包含：

```text
data/kg/
├── manifest.json
├── nodes.jsonl
├── edges.jsonl
├── node_index.json
├── gastro_docs.csv
└── graph_summary.json
```

这些文件均被 Git 忽略，不应提交到本仓库。请从获授权的内部交付位置复制，或使用 `research/scripts/` 中的建图工具在本地重新生成。

## 知识索引

KG 就绪后，在 `app/backend/` 下运行：

```bash
.venv/bin/python scripts/build_knowledge_index.py \
  --kg-dir data/kg \
  --index-dir var/knowledge-index
```

知识索引和 SQLite 运行时状态都写入 `var/`，同样不会进入 Git。

依赖真实 KG 快照的图谱完整性测试和运行时测试，只有在上述本地数据准备完成后才会通过；这不应通过提交测试数据到仓库来规避。
