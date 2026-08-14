# GastroMAS Experiment Framework

This directory defines the reproducible experiment scaffold for the BIBM26
GastroMAS system.

The core experimental principle is:

```text
Open textbook/guideline knowledge -> offline KG and local index
Hospital cases -> held-out clinical evaluation only
```

Hospital cases must not be used to build the offline graph or vector index.

## Directory Layout

- `config/experiment_config.yaml`: paths, methods, metrics, and thresholds.
- `schema/case_schema.json`: JSONL schema for de-identified clinical cases.
- `schema/gold_schema.json`: optional expert label schema for evaluation.
- `data/sample_cases.jsonl`: runnable toy cases for smoke testing.
- `data/sample_gold.jsonl`: toy labels matching the sample cases.
- `scripts/run_experiment.py`: one-command experiment runner.
- `runs/`: generated predictions, metrics, and case-level reports.

## Methods

The framework compares deterministic graph/RAG baselines plus API-backed LLM
pipelines:

- `kg_only`: three-layer KG matching and path scoring only.
- `rag_only`: local LanceDB retrieval only.
- `kg_rag`: KG path scoring plus local retrieval evidence.
- `full`: KG + local retrieval + critic checks for missing evidence and risk.
- `kimi_agents`: Moonshot/Kimi-powered Evidence, Mechanism, Diagnosis, and
  Critic agents using `kimi-k2.6`.
- `deepseek_r1_agents`: DeepSeek-powered Evidence, Mechanism, Diagnosis, and
  Critic agents. The current default model is `deepseek-v4-flash`.
- `llm_only_*`: no-KG/no-RAG LLM baseline variants for provider comparisons.

The first four methods are deterministic baselines. API-backed methods preserve
the same input/output/evaluation format and retain parsed JSON plus audit fields
such as raw response text and, when provided by the model, `reasoning_content`.

## Run

From the repository root:

```bash
python3 experiments/scripts/run_experiment.py \
  --cases experiments/data/sample_cases.jsonl \
  --gold experiments/data/sample_gold.jsonl \
  --out-dir experiments/runs/smoke
```

Run Kimi agents:

```bash
export KIMI_API_KEY="your_key_here"
python3 experiments/scripts/run_experiment.py \
  --cases experiments/data/sample_cases.jsonl \
  --gold experiments/data/sample_gold.jsonl \
  --methods kimi_agents \
  --out-dir experiments/runs/kimi_smoke
```

For debugging only, if the Moonshot account is rate-limited or out of balance,
you can keep the run alive with deterministic fallback:

```bash
python3 experiments/scripts/run_experiment.py \
  --cases experiments/data/sample_cases.jsonl \
  --gold experiments/data/sample_gold.jsonl \
  --methods kimi_agents \
  --llm-fallback deterministic \
  --out-dir experiments/runs/kimi_fallback_smoke
```

Do not report fallback runs as Kimi results in the paper.

For the real clinical set, export de-identified cases as JSONL using the same
schema and replace the `--cases` and `--gold` paths.

For Experiment 6, keep Gold labels only in `review_gold.jsonl`. The model-facing
`review_cases.jsonl` must not contain `doctor_diagnosis` or explicit admission
diagnosis phrases such as `拟“...”收入院`; the sampling helper replaces those
phrases with `[入院诊断已隐藏]`.

Run Experiment 6 with DeepSeek v4 Flash for both LLM-only and full GastroMAS:

```bash
export DEEPSEEK_API_KEY="your_key_here"
python3 experiments/scripts/run_experiment.py \
  --cases experiments/runs/exp6_deepseek_v4_flash_20260615_merged_noanswer_retry/input/review_cases.jsonl \
  --gold experiments/runs/exp6_deepseek_v4_flash_20260615_merged_noanswer_retry/input/review_gold.jsonl \
  --methods llm_only_deepseek_r1,deepseek_r1_agents \
  --kg-dir kg/local_pediatric_merged \
  --out-dir experiments/runs/exp6_deepseek_v4_flash_20260615_merged_noanswer_retry/predictions \
  --deepseek-base-url https://api.deepseek.com \
  --deepseek-r1-model deepseek-v4-flash \
  --deepseek-thinking enabled \
  --deepseek-reasoning-effort high \
  --deepseek-max-tokens 32768 \
  --concurrency 16 \
  --flush-every 5 \
  --progress-log experiments/runs/exp6_deepseek_v4_flash_20260615_merged_noanswer_retry/predictions/progress.log
```

Then render blinded doctor-review cards:

```bash
python3 experiments/scripts/render_review_cards.py \
  --cases experiments/runs/exp6_deepseek_v4_flash_20260615_merged_noanswer_retry/input/review_cases.jsonl \
  --gold experiments/runs/exp6_deepseek_v4_flash_20260615_merged_noanswer_retry/input/review_gold.jsonl \
  --predictions experiments/runs/exp6_deepseek_v4_flash_20260615_merged_noanswer_retry/predictions/predictions.jsonl \
  --methods llm_only_deepseek_r1,deepseek_r1_agents \
  --out-dir experiments/runs/exp6_deepseek_v4_flash_20260615_merged_noanswer_retry/review_cards \
  --seed 20260615
```
