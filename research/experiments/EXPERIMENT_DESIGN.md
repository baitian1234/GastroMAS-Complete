# GastroMAS Experimental Design

## 1. Goal

Evaluate whether a three-layer digestive clinical KG with local GraphRAG-style
retrieval improves clinical reasoning on held-out hospital cases.

The evaluation focuses on:

- Diagnosis ranking.
- Mechanism-level reasoning.
- Recommended next examinations.
- Management and triage pathway.
- Critic ability to identify missing information and safety risk.

## 2. Data Separation

Offline knowledge construction:

- Open textbooks, guidelines, and structured knowledge sources.
- Outputs: three-layer KG and local LanceDB vector index.

Clinical evaluation:

- De-identified hospital cases.
- Cases are never used to build the offline KG or vector index.
- Cases only enter the experiment as test inputs and expert labels.

## 3. Compared Methods

- `kg_only`: case evidence matching + KG path scoring.
- `rag_only`: local LanceDB retrieval + entity matching.
- `kg_rag`: KG path scoring + local retrieval context.
- `full`: KG + retrieval + critic module.
- `kimi_agents`: real LLM-agent workflow using Moonshot/Kimi `kimi-k2.6`.
  Evidence Agent, Mechanism Agent, Diagnosis Agent, and Critic Agent are called
  as separate model requests and return structured JSON.

Recommended paper framing:

```text
kg_only/rag_only/kg_rag/full establish deterministic internal ablations.
kimi_agents is the main LLM-agent implementation.
Direct LLM and generic RAG can still be added later as external baselines.
```

## 4. Required Case Format

Each case is one JSON object per line:

```json
{
  "case_id": "case_001",
  "patient_profile": {
    "age": 55,
    "sex": "男",
    "visit_type": "急诊",
    "department": "消化内科"
  },
  "sections": {
    "chief_complaint": "黑便2天",
    "history_present_illness": "...",
    "exam_or_labs": "...",
    "doctor_diagnosis": "...",
    "doctor_plan": "..."
  },
  "case_text": "合并后的脱敏病例文本"
}
```

Gold labels are also JSONL:

```json
{
  "case_id": "case_001",
  "diagnoses": ["上消化道出血"],
  "mechanisms": ["消化道出血状态"],
  "triage_departments": ["消化内科"],
  "recommended_exams": ["胃镜检查", "血常规检查"],
  "management": ["住院观察"],
  "missing_info": ["生命体征是否稳定"]
}
```

## 5. Metrics

Main metrics:

- `diagnosis_top1_accuracy`
- `diagnosis_top3_recall`
- `diagnosis_top5_recall`
- `mechanism_top3_recall`
- `triage_top1_accuracy`
- `triage_any_match`
- `exam_recall`
- `management_recall`

Critic metrics:

- `missing_info_recall`
- `safety_flag_rate`

## 6. Outputs

Each run writes:

- `predictions.jsonl`: all method predictions and evidence traces.
- `metrics.json`: aggregate and case-level metrics.
- `metrics_summary.csv`: paper-friendly result table.
- `per_case_metrics.csv`: error analysis table.
- `run_info.json`: paths and method configuration.

## 7. Real Case Run Command

```bash
cd research
python3 experiments/scripts/run_experiment.py \
  --cases experiments/data/real_cases.jsonl \
  --gold experiments/data/real_gold.jsonl \
  --out-dir experiments/runs/real_v1
```

Kimi agent run:

```bash
cd research
export KIMI_API_KEY="your_key_here"
python3 experiments/scripts/run_experiment.py \
  --cases experiments/data/real_cases.jsonl \
  --gold experiments/data/real_gold.jsonl \
  --methods kimi_agents \
  --out-dir experiments/runs/real_kimi_v1
```

The script automatically re-executes with the GraphRAG Python environment so
the local LanceDB index can be loaded reliably.
