# Local Data Setup

这个代码型仓库不包含 KG、医学语料、知识索引或病例数据库。

## KG 快照

后端默认在本地 `data/chestmas/` 读取 ChestMAS 快照，知识索引在 `var/chestmas-index/`。
首次导入运行：

```bash
.venv/bin/python scripts/import_chestmas.py --delivery-dir /absolute/path/ChestMAS-Delivery
```

该命令核对并复制知识文件、生成版本/hash manifest，同时构建检索索引。
保留 195 节点、388 边、2667 教材片段及其来源；中文别名只在运行时/派生索引中增强。
完整快照包含：

```text
data/chestmas/
├── manifest.json
├── nodes.jsonl
├── edges.jsonl
├── node_index.json
├── gastro_docs.csv
└── graph_summary.json
```

这些文件均被 Git 忽略，不应提交到本仓库。兼容文件名 `gastro_docs.csv` 内容来自交付包的 `chest_docs.csv`。
原始 ChestMAS-Delivery 不会被改写。原有 `data/kg/` 保留给显式使用消化科快照的历史回归测试，生产默认值不再选择它。

## 知识索引

KG 就绪后，在 `app/backend/` 下运行：

```bash
.venv/bin/python scripts/build_knowledge_index.py \
  --kg-dir data/chestmas \
  --index-dir var/chestmas-index
```

知识索引和 SQLite 运行时状态都写入 `var/`，同样不会进入 Git。

依赖真实 KG 快照的图谱完整性测试和运行时测试，只有在上述本地数据准备完成后才会通过；这不应通过提交测试数据到仓库来规避。
