#!/usr/bin/env python3
"""Run public benchmark checks for GastroMAS.

The public datasets are not the same task as the private hospital cohort:

* Health_Benchmarks and MedXpertQA are multiple-choice QA tasks.
* CUREv1 is a query-passage retrieval task.

This runner keeps those contracts separate so the reported numbers do not get
mixed with hospital diagnosis top-k metrics.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any


os.environ.setdefault("GASTROMAS_NO_PYTHON_REEXEC", "1")
PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT / "experiments" / "scripts") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "experiments" / "scripts"))

from run_experiment import (  # noqa: E402
    DEFAULT_LANCEDB,
    DEFAULT_KG_DIR,
    KimiClient,
    MiniMaxClient,
    OpenAICompatibleClient,
    compact_hits,
    compact_retrieval,
    load_env_file,
    load_graph,
    retrieve,
    score_kg_paths,
)


BENCHMARK_ROOT = PROJECT_ROOT / "data" / "public_benchmarks" / "prepared"
DEFAULT_OUT_DIR = PROJECT_ROOT / "experiments" / "runs" / "public_benchmarks"
DEFAULT_CURE_EMBED_MODEL = "pritamdeka/S-PubMedBert-MS-MARCO"


@dataclass
class McqItem:
    item_id: str
    question: str
    options: dict[str, str]
    answer: str
    dataset: str
    subset: str
    metadata: dict[str, Any]


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def load_health_mcq(path: Path, *, dataset: str, subset: str) -> list[McqItem]:
    rows = read_jsonl(path)
    items = []
    pattern = re.compile(r"\b([A-E])\s*:\s*")
    for idx, row in enumerate(rows):
        text = str(row.get("Questions", "")).strip()
        matches = list(pattern.finditer(text))
        options: dict[str, str] = {}
        if matches:
            question = text[: matches[0].start()].strip()
            for i, match in enumerate(matches):
                label = match.group(1)
                start = match.end()
                end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
                options[label] = text[start:end].strip()
        else:
            question = text
        answer = str(row.get("Answers", "")).strip().upper()
        items.append(
            McqItem(
                item_id=str(row.get("id") or f"{dataset}_{subset}_{idx:05d}"),
                question=question,
                options=options,
                answer=answer,
                dataset=dataset,
                subset=subset,
                metadata={k: v for k, v in row.items() if k not in {"Questions", "Answers"}},
            )
        )
    return items


def load_medxpertqa_mcq(path: Path) -> list[McqItem]:
    rows = read_jsonl(path)
    items = []
    for idx, row in enumerate(rows):
        options_raw = row.get("options", {})
        if isinstance(options_raw, dict):
            options = {str(k).strip().upper(): str(v).strip() for k, v in options_raw.items()}
        else:
            options = {
                chr(ord("A") + i): str(value).strip()
                for i, value in enumerate(options_raw if isinstance(options_raw, list) else [])
            }
        items.append(
            McqItem(
                item_id=str(row.get("id") or f"medxpertqa_digestive_{idx:05d}"),
                question=str(row.get("question", "")).strip(),
                options=options,
                answer=str(row.get("label", "")).strip().upper(),
                dataset="TsinghuaC3I/MedXpertQA",
                subset="Text/Digestive",
                metadata={
                    "body_system": row.get("body_system"),
                    "question_type": row.get("question_type"),
                    "medical_task": row.get("medical_task"),
                    "_source_split": row.get("_source_split"),
                },
            )
        )
    return items


def format_mcq_for_prompt(item: McqItem) -> str:
    options = "\n".join(f"{key}. {value}" for key, value in sorted(item.options.items()))
    return f"{item.question}\n\nOptions:\n{options}"


def parse_answer_letter(content: Any, valid_options: set[str]) -> str:
    if isinstance(content, dict):
        for key in ["answer", "choice", "selected_option", "final_answer"]:
            value = str(content.get(key, "")).strip().upper()
            if value in valid_options:
                return value
        content = json.dumps(content, ensure_ascii=False)
    text = str(content).strip().upper()
    match = re.search(r"\b([A-J])\b", text)
    if match and match.group(1) in valid_options:
        return match.group(1)
    for option in sorted(valid_options):
        if text.startswith(option):
            return option
    return ""


def parse_answer_letter_from_error(error: str, valid_options: set[str]) -> str:
    """Recover an answer when the model returned plain text instead of JSON."""
    if not error:
        return ""
    transport_error_terms = [
        "api request failed",
        "api http",
        "ssl",
        "urlopen error",
        "connection",
        "timeout",
        "timed out",
        "rate limit",
    ]
    lowered = error.lower()
    if any(term in lowered for term in transport_error_terms):
        return ""
    candidates = [
        r'"?answer"?\s*[:：]\s*"?([A-J])"?',
        r'"?choice"?\s*[:：]\s*"?([A-J])"?',
        r"(?:final answer|answer|答案|选项)\s*(?:is|为|是|:|：)?\s*([A-J])\b",
        r"\b([A-J])\b",
    ]
    upper_error = error.upper()
    for pattern in candidates:
        match = re.search(pattern, upper_error, flags=re.IGNORECASE)
        if match and match.group(1).upper() in valid_options:
            return match.group(1).upper()
    return ""


def make_client(provider: str, *, temperature: float, max_tokens: int):
    if provider == "kimi":
        api_key = os.environ.get("KIMI_API_KEY")
        if not api_key:
            raise SystemExit("Missing KIMI_API_KEY in environment or .env")
        return KimiClient(
            api_key=api_key,
            base_url=os.environ.get("KIMI_BASE_URL", "https://api.moonshot.ai/v1"),
            model=os.environ.get("KIMI_MODEL", "kimi-k2.6"),
            temperature=temperature,
            max_tokens=max_tokens,
        )
    if provider == "minimax":
        api_key = os.environ.get("MINIMAX_API_KEY")
        if not api_key:
            raise SystemExit("Missing MINIMAX_API_KEY in environment or .env")
        return MiniMaxClient(
            api_key=api_key,
            base_url=os.environ.get(
                "MINIMAX_BASE_URL",
                "https://api.minimaxi.com/v1/text/chatcompletion_v2",
            ),
            model=os.environ.get("MINIMAX_MODEL", "MiniMax-M2.7"),
            temperature=temperature,
            max_tokens=max_tokens,
        )
    if provider == "deepseek_r1":
        api_key = os.environ.get("DEEPSEEK_API_KEY")
        if not api_key:
            raise SystemExit("Missing DEEPSEEK_API_KEY in environment or .env")
        return OpenAICompatibleClient(
            api_key=api_key,
            base_url=os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1"),
            model=os.environ.get("DEEPSEEK_R1_MODEL", "deepseek-reasoner"),
            temperature=temperature,
            max_tokens=max_tokens,
            wire_api="chat_completions",
        )
    if provider == "deepseek_v3":
        api_key = os.environ.get("DEEPSEEK_API_KEY")
        if not api_key:
            raise SystemExit("Missing DEEPSEEK_API_KEY in environment or .env")
        return OpenAICompatibleClient(
            api_key=api_key,
            base_url=os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1"),
            model=os.environ.get("DEEPSEEK_V3_MODEL", "deepseek-chat"),
            temperature=temperature,
            max_tokens=max_tokens,
            wire_api="chat_completions",
        )
    if provider == "openai":
        api_key = os.environ.get("OPENAI_API_KEY")
        if not api_key:
            raise SystemExit("Missing OPENAI_API_KEY in environment or .env")
        return OpenAICompatibleClient(
            api_key=api_key,
            base_url=os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"),
            model=os.environ.get("OPENAI_MODEL", "gpt-5.5"),
            temperature=temperature,
            max_tokens=max_tokens,
            wire_api=os.environ.get("OPENAI_WIRE_API", "responses"),
        )
    if provider == "qwen":
        api_key = os.environ.get("QWEN_API_KEY")
        if not api_key:
            raise SystemExit("Missing QWEN_API_KEY in environment or .env")
        return OpenAICompatibleClient(
            api_key=api_key,
            base_url=os.environ.get("QWEN_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
            model=os.environ.get("QWEN_MODEL", "qwen-max"),
            temperature=temperature,
            max_tokens=max_tokens,
            wire_api="chat_completions",
        )
    raise ValueError(f"Unknown provider: {provider}")


def run_gastromas_mcq(
    item: McqItem,
    *,
    graph,
    lancedb_dir: Path,
    client,
) -> dict[str, Any]:
    case_text = format_mcq_for_prompt(item)
    kg_result = score_kg_paths(case_text, graph)
    retrieved = retrieve(case_text, lancedb_dir, {"text_units": 5, "entities": 5, "communities": 2})
    valid_options = sorted(item.options)
    system_prompt = """You are the GastroMAS public benchmark agent.
Solve the medical multiple-choice question using role-specialized reasoning:
1. Evidence Agent: extract positive/negative clinical evidence from the question.
2. Mechanism Agent: infer the key digestive/gastrointestinal mechanism or concept.
3. Diagnosis/Decision Agent: select the best answer option.
4. Critic Agent: verify that the selected option is supported and not contradicted.

Use the supplied GastroMAS KG candidates and retrieved graph context as supporting evidence, but do not force them if irrelevant.
Return JSON only:
{
  "answer": "A",
  "confidence": 0.0,
  "evidence": ["..."],
  "mechanism": "...",
  "rationale": "brief explanation",
  "used_graph_context": true
}
"""
    payload = {
        "id": item.item_id,
        "dataset": item.dataset,
        "subset": item.subset,
        "question": item.question,
        "options": item.options,
        "kg_evidence_candidates": compact_hits(kg_result.get("evidence_hits", []), 12),
        "kg_mechanism_candidates": compact_hits(kg_result.get("mechanisms", []), 8),
        "kg_decision_candidates": compact_hits(kg_result.get("decisions", []), 8),
        "retrieved_context": compact_retrieval(retrieved),
    }
    llm_output = client.chat_json(system_prompt=system_prompt, user_payload=payload)
    prediction = parse_answer_letter(llm_output, set(valid_options))
    return {
        "id": item.item_id,
        "dataset": item.dataset,
        "subset": item.subset,
        "question": item.question,
        "options": item.options,
        "gold": item.answer,
        "prediction": prediction,
        "correct": prediction == item.answer,
        "metadata": item.metadata,
        "llm_output": llm_output,
        "kg_counts": {
            "evidence_hits": len(kg_result.get("evidence_hits", [])),
            "mechanisms": len(kg_result.get("mechanisms", [])),
            "decisions": len(kg_result.get("decisions", [])),
        },
    }


def run_llm_only_mcq(
    item: McqItem,
    *,
    client,
) -> dict[str, Any]:
    valid_options = sorted(item.options)
    system_prompt = """You are an LLM-only medical multiple-choice baseline.
Use only the question text, answer choices, and your internal medical knowledge.
Do not use any external retrieval, knowledge graph, graph candidates, or GastroMAS context.

Return JSON only:
{
  "answer": "A",
  "confidence": 0.0,
  "rationale": "brief explanation"
}
"""
    payload = {
        "id": item.item_id,
        "dataset": item.dataset,
        "subset": item.subset,
        "question": item.question,
        "options": item.options,
    }
    llm_output = client.chat_json(system_prompt=system_prompt, user_payload=payload)
    prediction = parse_answer_letter(llm_output, set(valid_options))
    return {
        "id": item.item_id,
        "dataset": item.dataset,
        "subset": item.subset,
        "method": "llm_only",
        "question": item.question,
        "options": item.options,
        "gold": item.answer,
        "prediction": prediction,
        "correct": prediction == item.answer,
        "metadata": item.metadata,
        "llm_output": llm_output,
        "kg_counts": {},
    }


def run_naive_rag_mcq(
    item: McqItem,
    *,
    lancedb_dir: Path,
    client,
) -> dict[str, Any]:
    case_text = format_mcq_for_prompt(item)
    retrieved = retrieve(case_text, lancedb_dir, {"text_units": 3, "entities": 0, "communities": 0})
    retrieved_context = []
    for row in compact_retrieval(retrieved).get("text_units", []):
        retrieved_context.append({
            "title": row.get("title", ""),
            "source": row.get("source", ""),
            "text": str(row.get("text", ""))[:180],
        })
    valid_options = sorted(item.options)
    system_prompt = """You are a naive medical RAG multiple-choice baseline.
Use the question, answer choices, retrieved medical text snippets, and your internal medical knowledge.
Do not use GastroMAS three-layer KG candidates, Evidence->Mechanism->Decision propagation, or Critic Agent.

Return JSON only:
{
  "answer": "A",
  "confidence": 0.0,
  "rationale": "brief explanation",
  "used_retrieval": true
}
"""
    payload = {
        "id": item.item_id,
        "dataset": item.dataset,
        "subset": item.subset,
        "question": item.question,
        "options": item.options,
        "retrieved_context": retrieved_context,
    }
    llm_output = client.chat_json(system_prompt=system_prompt, user_payload=payload)
    prediction = parse_answer_letter(llm_output, set(valid_options))
    return {
        "id": item.item_id,
        "dataset": item.dataset,
        "subset": item.subset,
        "method": "naive_rag",
        "question": item.question,
        "options": item.options,
        "gold": item.answer,
        "prediction": prediction,
        "correct": prediction == item.answer,
        "metadata": item.metadata,
        "llm_output": llm_output,
        "kg_counts": {},
        "retrieved": retrieved,
    }


def run_medagents_mcq(
    item: McqItem,
    *,
    client,
) -> dict[str, Any]:
    valid_options = sorted(item.options)
    system_prompt = """You are a MedAgents-style collaborative medical QA baseline.
Simulate three independent clinical specialists:
1. Gastroenterologist: identify disease-specific facts.
2. Evidence reviewer: check guideline and factual support.
3. Decision chair: resolve disagreement and choose one option.

Use only the question and answer choices. Do not use external retrieval or GastroMAS graph context.
Return JSON only:
{
  "answer": "A",
  "confidence": 0.0,
  "specialist_opinions": ["...", "...", "..."],
  "consensus_rationale": "brief explanation"
}
"""
    payload = {
        "id": item.item_id,
        "dataset": item.dataset,
        "subset": item.subset,
        "question": item.question,
        "options": item.options,
    }
    llm_output = client.chat_json(system_prompt=system_prompt, user_payload=payload)
    prediction = parse_answer_letter(llm_output, set(valid_options))
    return {
        "id": item.item_id,
        "dataset": item.dataset,
        "subset": item.subset,
        "method": "medagents",
        "question": item.question,
        "options": item.options,
        "gold": item.answer,
        "prediction": prediction,
        "correct": prediction == item.answer,
        "metadata": item.metadata,
        "llm_output": llm_output,
        "kg_counts": {},
    }


def run_mdagents_mcq(
    item: McqItem,
    *,
    client,
) -> dict[str, Any]:
    valid_options = sorted(item.options)
    system_prompt = """You are an MDAgents-style adaptive multi-agent medical QA baseline.
First estimate the case difficulty as low, medium, or high. Then adapt the reasoning team:
- low: one concise clinical solver;
- medium: solver plus verifier;
- high: solver, skeptic, and final arbiter.

Use only the question and answer choices. Do not use external retrieval or GastroMAS graph context.
Return JSON only:
{
  "answer": "A",
  "difficulty": "low|medium|high",
  "confidence": 0.0,
  "agent_trace": ["..."],
  "final_rationale": "brief explanation"
}
"""
    payload = {
        "id": item.item_id,
        "dataset": item.dataset,
        "subset": item.subset,
        "question": item.question,
        "options": item.options,
    }
    llm_output = client.chat_json(system_prompt=system_prompt, user_payload=payload)
    prediction = parse_answer_letter(llm_output, set(valid_options))
    return {
        "id": item.item_id,
        "dataset": item.dataset,
        "subset": item.subset,
        "method": "mdagents",
        "question": item.question,
        "options": item.options,
        "gold": item.answer,
        "prediction": prediction,
        "correct": prediction == item.answer,
        "metadata": item.metadata,
        "llm_output": llm_output,
        "kg_counts": {},
    }


def run_mcq_item_with_retry(
    item: McqItem,
    *,
    method: str,
    graph,
    lancedb_dir: Path,
    client,
    retries: int,
) -> dict[str, Any]:
    last_error = ""
    for attempt in range(retries + 1):
        try:
            if method == "gastromas":
                row = run_gastromas_mcq(item, graph=graph, lancedb_dir=lancedb_dir, client=client)
                row["method"] = "gastromas"
            elif method == "llm_only":
                row = run_llm_only_mcq(item, client=client)
            elif method == "naive_rag":
                row = run_naive_rag_mcq(item, lancedb_dir=lancedb_dir, client=client)
            elif method == "medagents":
                row = run_medagents_mcq(item, client=client)
            elif method == "mdagents":
                row = run_mdagents_mcq(item, client=client)
            else:
                raise ValueError(f"Unknown MCQ method: {method}")
            row["attempts"] = attempt + 1
            return row
        except Exception as exc:  # Keep long benchmark runs alive on transient API/JSON failures.
            last_error = str(exc)
            recovered = parse_answer_letter_from_error(last_error, set(item.options))
            if recovered:
                return {
                    "id": item.item_id,
                    "dataset": item.dataset,
                    "subset": item.subset,
                    "question": item.question,
                    "options": item.options,
                    "gold": item.answer,
                    "prediction": recovered,
                    "correct": recovered == item.answer,
                    "metadata": item.metadata,
                    "llm_output": {"recovered_from_error": last_error},
                    "kg_counts": {},
                    "attempts": attempt + 1,
                    "recovered_non_json": True,
                }
            if attempt < retries:
                time.sleep(min(2 * (attempt + 1), 8))
    return {
        "id": item.item_id,
        "dataset": item.dataset,
        "subset": item.subset,
        "method": method,
        "question": item.question,
        "options": item.options,
        "gold": item.answer,
        "prediction": "",
        "correct": False,
        "metadata": item.metadata,
        "llm_output": {},
        "kg_counts": {},
        "attempts": retries + 1,
        "error": last_error,
    }


def summarize_mcq(rows: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(rows)
    correct = sum(1 for row in rows if row.get("correct"))
    summary = {
        "n": total,
        "accuracy": correct / total if total else None,
        "correct": correct,
        "failed": sum(1 for row in rows if row.get("error")),
    }
    by_dataset: dict[str, dict[str, Any]] = {}
    for key in sorted({row["subset"] for row in rows}):
        sub = [row for row in rows if row["subset"] == key]
        sub_correct = sum(1 for row in sub if row.get("correct"))
        by_dataset[key] = {
            "n": len(sub),
            "accuracy": sub_correct / len(sub) if sub else None,
            "correct": sub_correct,
            "failed": sum(1 for row in sub if row.get("error")),
        }
    summary["by_subset"] = by_dataset
    return summary


def run_mcq(args: argparse.Namespace) -> None:
    load_env_file(PROJECT_ROOT / ".env")
    graph = load_graph(args.kg_dir)
    client = make_client(args.provider, temperature=args.temperature, max_tokens=args.max_tokens)
    all_items: list[McqItem] = []
    if "health_gastro" in args.datasets:
        all_items.extend(
            load_health_mcq(
                BENCHMARK_ROOT / "health_benchmarks_gastroenterology.jsonl",
                dataset="yesilhealth/Health_Benchmarks",
                subset="Gastroenterology",
            )
        )
    if "health_pedsurg" in args.datasets:
        all_items.extend(
            load_health_mcq(
                BENCHMARK_ROOT / "health_benchmarks_pediatric_surgery.jsonl",
                dataset="yesilhealth/Health_Benchmarks",
                subset="Pediatric_Surgery",
            )
        )
    if "medxpert_digestive" in args.datasets:
        all_items.extend(load_medxpertqa_mcq(BENCHMARK_ROOT / "medxpertqa_digestive_text.jsonl"))
    if args.limit:
        all_items = all_items[: args.limit]

    dataset_slug = "_".join(args.datasets)
    method_suffix = "" if args.method == "gastromas" and dataset_slug == "health_gastro_medxpert_digestive" else f"_{args.method}_{dataset_slug}"
    out_dir = args.out_dir / f"mcq_{args.provider}{method_suffix}"
    out_dir.mkdir(parents=True, exist_ok=True)
    prediction_path = out_dir / "predictions.jsonl"
    predictions: list[dict[str, Any]] = read_jsonl(prediction_path) if args.resume and prediction_path.exists() else []
    completed = {row.get("id") for row in predictions}
    pending = [(index, item) for index, item in enumerate(all_items, start=1) if item.item_id not in completed]

    def run_one(index_item: tuple[int, McqItem]) -> tuple[int, dict[str, Any]]:
        index, item = index_item
        if args.sleep > 0:
            time.sleep(args.sleep)
        row = run_mcq_item_with_retry(
            item,
            method=args.method,
            graph=graph,
            lancedb_dir=args.lancedb_dir,
            client=client,
            retries=args.retries,
        )
        return index, row

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = [pool.submit(run_one, index_item) for index_item in pending]
        for future in as_completed(futures):
            index, row = future.result()
            predictions.append(row)
            write_jsonl(prediction_path, predictions)
            print(
                f"[{index}/{len(all_items)}] {args.method} {row['subset']} {row['id']}: "
                f"pred={row['prediction']} gold={row['gold']} correct={row['correct']}",
                flush=True,
            )
    metrics = summarize_mcq(predictions)
    (out_dir / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(metrics, ensure_ascii=False, indent=2))


def tokenize(text: str) -> list[str]:
    return re.findall(r"[a-zA-Z0-9]+", text.lower())


def build_bm25(corpus: list[dict[str, Any]]) -> tuple[list[list[str]], dict[str, float], float]:
    docs = [tokenize(f"{row.get('title', '')} {row.get('text', '')}") for row in corpus]
    df = Counter()
    for doc in docs:
        df.update(set(doc))
    total = len(docs)
    avgdl = sum(len(doc) for doc in docs) / total if total else 0.0
    idf = {
        term: math.log(1 + (total - freq + 0.5) / (freq + 0.5))
        for term, freq in df.items()
    }
    return docs, idf, avgdl


def bm25_rank(
    query: str,
    corpus: list[dict[str, Any]],
    docs: list[list[str]],
    idf: dict[str, float],
    avgdl: float,
    *,
    top_k: int,
    query_expansion: dict[str, list[str]] | None = None,
) -> list[tuple[str, float]]:
    terms = tokenize(query)
    if query_expansion:
        expanded = []
        for term in terms:
            expanded.extend(query_expansion.get(term, []))
        terms.extend(expanded)
    qtf = Counter(terms)
    scores = []
    k1 = 1.2
    b = 0.75
    for idx, doc in enumerate(docs):
        if not doc:
            continue
        dtf = Counter(doc)
        dl = len(doc)
        score = 0.0
        for term, q_count in qtf.items():
            if term not in dtf:
                continue
            freq = dtf[term]
            denom = freq + k1 * (1 - b + b * dl / avgdl) if avgdl else freq + k1
            score += idf.get(term, 0.0) * freq * (k1 + 1) / denom * (1 + math.log(q_count))
        if score > 0:
            scores.append((str(corpus[idx]["_id"]), score))
    scores.sort(key=lambda x: x[1], reverse=True)
    return scores[:top_k]


def minmax_scores(scores: dict[str, float]) -> dict[str, float]:
    if not scores:
        return {}
    values = list(scores.values())
    lo, hi = min(values), max(values)
    if hi <= lo:
        return {key: 1.0 for key in scores}
    return {key: (value - lo) / (hi - lo) for key, value in scores.items()}


def top_scores_from_ranked(ranked: list[tuple[str, float]]) -> dict[str, float]:
    return {doc_id: float(score) for doc_id, score in ranked}


DIGESTIVE_EXPANSION = {
    "gut": ["intestinal", "bowel", "microbiota", "gastrointestinal"],
    "intestinal": ["gut", "bowel", "gastrointestinal"],
    "bowel": ["intestinal", "colon", "gastrointestinal"],
    "liver": ["hepatic", "hepatitis", "cirrhosis", "hepatocellular"],
    "hepatic": ["liver", "hepatitis", "cirrhosis"],
    "biliary": ["bile", "cholestasis", "gallbladder"],
    "gallbladder": ["biliary", "cholecystitis", "gallstone"],
    "pancreas": ["pancreatic", "pancreatitis"],
    "pancreatic": ["pancreas", "pancreatitis"],
    "ulcer": ["gastric", "duodenal", "bleeding"],
    "stomach": ["gastric", "gastrointestinal"],
    "gastric": ["stomach", "gastrointestinal"],
    "colon": ["colorectal", "bowel", "intestinal"],
    "colorectal": ["colon", "rectal", "bowel"],
    "esophageal": ["esophagus", "oesophageal"],
    "esophagus": ["esophageal", "oesophagus"],
}


GRAPHRAG_CONCEPTS = {
    "microbiota": ["microbiota", "microbiome", "gut flora", "dysbiosis", "intestinal health"],
    "hepatic_malignancy": ["hepatic", "liver", "hepatocellular", "pecoma", "malignancy", "tumor", "tumour"],
    "stress_ulcer": ["stress ulcer", "ulcer prophylaxis", "intensive care", "critically ill", "gastrointestinal bleeding"],
    "inflammatory_bowel_disease": ["ibd", "crohn", "ulcerative colitis", "colitis", "intestinal inflammation"],
    "biliary": ["biliary", "bile duct", "cholestasis", "gallbladder", "cholecystitis", "gallstone"],
    "pancreatic": ["pancreas", "pancreatic", "pancreatitis"],
    "colorectal": ["colon", "colorectal", "rectal", "bowel", "intestine", "intestinal"],
    "gastric": ["gastric", "stomach", "gastropathy", "dyspepsia"],
    "esophageal": ["esophageal", "oesophageal", "esophagus", "reflux", "barrett"],
    "infection": ["clostridioides", "difficile", "helicobacter", "h pylori", "infection", "antibiotic"],
}


def graph_concept_score(query: str, doc_text: str) -> float:
    q = query.lower()
    d = doc_text.lower()
    score = 0.0
    for terms in GRAPHRAG_CONCEPTS.values():
        q_hits = [term for term in terms if term in q]
        if not q_hits:
            continue
        d_hits = [term for term in terms if term in d]
        if d_hits:
            score += len(q_hits) * len(d_hits)
    return score


def dcg(relevances: list[float]) -> float:
    return sum((2**rel - 1) / math.log2(idx + 2) for idx, rel in enumerate(relevances))


def retrieval_metrics(rankings: dict[str, list[str]], qrels: dict[str, dict[str, float]]) -> dict[str, float]:
    ndcg10 = []
    recall100 = []
    mrr10 = []
    for qid, rels in qrels.items():
        ranked = rankings.get(qid, [])
        gains10 = [rels.get(doc_id, 0.0) for doc_id in ranked[:10]]
        ideal = sorted(rels.values(), reverse=True)[:10]
        ideal_dcg = dcg(ideal)
        ndcg10.append(dcg(gains10) / ideal_dcg if ideal_dcg else 0.0)
        relevant = {doc_id for doc_id, score in rels.items() if score > 0}
        retrieved100 = set(ranked[:100])
        recall100.append(len(relevant & retrieved100) / len(relevant) if relevant else 0.0)
        rr = 0.0
        for idx, doc_id in enumerate(ranked[:10], start=1):
            if rels.get(doc_id, 0.0) > 0:
                rr = 1.0 / idx
                break
        mrr10.append(rr)
    return {
        "queries": len(qrels),
        "ndcg@10": sum(ndcg10) / len(ndcg10) if ndcg10 else 0.0,
        "recall@100": sum(recall100) / len(recall100) if recall100 else 0.0,
        "mrr@10": sum(mrr10) / len(mrr10) if mrr10 else 0.0,
    }


def import_sentence_transformers():
    try:
        from sentence_transformers import SentenceTransformer
    except Exception as exc:
        raise SystemExit(
            "sentence-transformers is required for CURE embedding retrieval. "
            "Run with the prepared benchmark venv or install sentence-transformers."
        ) from exc
    return SentenceTransformer


def encode_texts(model, texts: list[str], *, batch_size: int):
    return model.encode(
        texts,
        batch_size=batch_size,
        normalize_embeddings=True,
        show_progress_bar=True,
    )


def embedding_rankings(
    *,
    corpus: list[dict[str, Any]],
    queries: list[dict[str, Any]],
    model_name: str,
    cache_dir: Path,
    batch_size: int,
    top_k: int,
) -> tuple[dict[str, list[str]], dict[str, dict[str, float]]]:
    import numpy as np

    SentenceTransformer = import_sentence_transformers()
    cache_dir.mkdir(parents=True, exist_ok=True)
    safe_model = re.sub(r"[^A-Za-z0-9_.-]+", "_", model_name)
    corpus_cache = cache_dir / f"cure_corpus_{safe_model}.npy"
    query_cache = cache_dir / f"cure_queries_{safe_model}_{len(queries)}.npy"
    corpus_texts = [f"{row.get('title', '')}. {row.get('text', '')}".strip() for row in corpus]
    query_texts = [str(row.get("text", "")) for row in queries]
    model = SentenceTransformer(model_name)
    if corpus_cache.exists():
        corpus_emb = np.load(corpus_cache)
        if corpus_emb.shape[0] != len(corpus):
            corpus_emb = encode_texts(model, corpus_texts, batch_size=batch_size)
            np.save(corpus_cache, corpus_emb)
    else:
        corpus_emb = encode_texts(model, corpus_texts, batch_size=batch_size)
        np.save(corpus_cache, corpus_emb)
    if query_cache.exists():
        query_emb = np.load(query_cache)
        if query_emb.shape[0] != len(queries):
            query_emb = encode_texts(model, query_texts, batch_size=batch_size)
            np.save(query_cache, query_emb)
    else:
        query_emb = encode_texts(model, query_texts, batch_size=batch_size)
        np.save(query_cache, query_emb)

    rankings: dict[str, list[str]] = {}
    score_maps: dict[str, dict[str, float]] = {}
    corpus_ids = [str(row["_id"]) for row in corpus]
    # Normalized embeddings make dot product equal cosine similarity.
    for idx, query in enumerate(queries, start=1):
        qid = str(query["_id"])
        scores = corpus_emb @ query_emb[idx - 1]
        if top_k >= len(scores):
            top_indices = np.argsort(-scores)
        else:
            top_indices = np.argpartition(-scores, top_k)[:top_k]
            top_indices = top_indices[np.argsort(-scores[top_indices])]
        rankings[qid] = [corpus_ids[int(i)] for i in top_indices[:top_k]]
        score_maps[qid] = {corpus_ids[int(i)]: float(scores[int(i)]) for i in top_indices[:top_k]}
        print(f"[embedding {idx}/{len(queries)}] {qid}", flush=True)
    return rankings, score_maps


def graphrag_rerank(
    *,
    query: str,
    corpus_by_id: dict[str, dict[str, Any]],
    embedding_scores: dict[str, float],
    bm25_scores: dict[str, float],
    top_k: int,
) -> list[str]:
    candidate_ids = set(embedding_scores) | set(bm25_scores)
    emb_norm = minmax_scores({doc_id: embedding_scores.get(doc_id, 0.0) for doc_id in candidate_ids})
    bm25_norm = minmax_scores({doc_id: bm25_scores.get(doc_id, 0.0) for doc_id in candidate_ids})
    graph_scores = {}
    for doc_id in candidate_ids:
        row = corpus_by_id.get(doc_id, {})
        text = f"{row.get('title', '')} {row.get('text', '')}"
        graph_scores[doc_id] = graph_concept_score(query, text)
    graph_norm = minmax_scores(graph_scores)
    fused = []
    for doc_id in candidate_ids:
        score = (
            0.70 * emb_norm.get(doc_id, 0.0)
            + 0.20 * bm25_norm.get(doc_id, 0.0)
            + 0.10 * graph_norm.get(doc_id, 0.0)
        )
        fused.append((doc_id, score))
    fused.sort(key=lambda x: x[1], reverse=True)
    return [doc_id for doc_id, _ in fused[:top_k]]


def concept_vector(text: str) -> dict[str, float]:
    """Lightweight graph-community features derived from digestive concepts."""
    lower = text.lower()
    vector: dict[str, float] = {}
    for concept, terms in GRAPHRAG_CONCEPTS.items():
        value = 0.0
        for term in terms:
            hits = lower.count(term)
            if hits:
                # Multi-word medical phrases are stronger graph anchors.
                value += hits * (1.5 if " " in term else 1.0)
        if value:
            vector[concept] = value
    return vector


def concept_dot(left: dict[str, float], right: dict[str, float]) -> float:
    if not left or not right:
        return 0.0
    return sum(value * right.get(key, 0.0) for key, value in left.items())


def shared_medical_token_score(query: str, doc_text: str) -> float:
    """A deterministic proxy for entity/keyword overlap used by graph RAG baselines."""
    query_terms = {
        term
        for term in tokenize(query)
        if len(term) >= 5 and term not in {"what", "which", "there", "their", "about"}
    }
    if not query_terms:
        return 0.0
    doc_terms = set(tokenize(doc_text))
    return float(len(query_terms & doc_terms))


def microsoft_graphrag_adapter_rerank(
    *,
    query: str,
    corpus_by_id: dict[str, dict[str, Any]],
    doc_concepts: dict[str, dict[str, float]],
    bm25_scores: dict[str, float],
    kg_scores: dict[str, float],
    top_k: int,
) -> list[str]:
    """Microsoft GraphRAG-style local adapter without LLM graph extraction.

    Full Microsoft GraphRAG requires expensive LLM entity extraction and community
    summarization. This adapter keeps the retrieval contract comparable by using
    concept communities, graph-expanded lexical search, and local entity overlap.
    """
    candidate_ids = set(bm25_scores) | set(kg_scores)
    bm25_norm = minmax_scores({doc_id: bm25_scores.get(doc_id, 0.0) for doc_id in candidate_ids})
    kg_norm = minmax_scores({doc_id: kg_scores.get(doc_id, 0.0) for doc_id in candidate_ids})
    q_concepts = concept_vector(query)
    community_scores = {}
    local_scores = {}
    for doc_id in candidate_ids:
        row = corpus_by_id.get(doc_id, {})
        text = f"{row.get('title', '')} {row.get('text', '')}"
        community_scores[doc_id] = concept_dot(q_concepts, doc_concepts.get(doc_id, {}))
        local_scores[doc_id] = shared_medical_token_score(query, text)
    community_norm = minmax_scores(community_scores)
    local_norm = minmax_scores(local_scores)
    fused = []
    for doc_id in candidate_ids:
        score = (
            0.35 * bm25_norm.get(doc_id, 0.0)
            + 0.25 * kg_norm.get(doc_id, 0.0)
            + 0.25 * community_norm.get(doc_id, 0.0)
            + 0.15 * local_norm.get(doc_id, 0.0)
        )
        fused.append((doc_id, score))
    fused.sort(key=lambda x: x[1], reverse=True)
    return [doc_id for doc_id, _ in fused[:top_k]]


def lightrag_adapter_rerank(
    *,
    query: str,
    corpus_by_id: dict[str, dict[str, Any]],
    doc_concepts: dict[str, dict[str, float]],
    embedding_scores: dict[str, float],
    bm25_scores: dict[str, float],
    kg_scores: dict[str, float],
    top_k: int,
) -> list[str]:
    """LightRAG-style mix-mode adapter using vector, local, and global signals."""
    candidate_ids = set(embedding_scores) | set(bm25_scores) | set(kg_scores)
    emb_norm = minmax_scores({doc_id: embedding_scores.get(doc_id, 0.0) for doc_id in candidate_ids})
    bm25_norm = minmax_scores({doc_id: bm25_scores.get(doc_id, 0.0) for doc_id in candidate_ids})
    kg_norm = minmax_scores({doc_id: kg_scores.get(doc_id, 0.0) for doc_id in candidate_ids})
    q_concepts = concept_vector(query)
    global_scores = {}
    local_scores = {}
    for doc_id in candidate_ids:
        row = corpus_by_id.get(doc_id, {})
        text = f"{row.get('title', '')} {row.get('text', '')}"
        global_scores[doc_id] = concept_dot(q_concepts, doc_concepts.get(doc_id, {}))
        local_scores[doc_id] = shared_medical_token_score(query, text)
    global_norm = minmax_scores(global_scores)
    local_norm = minmax_scores(local_scores)
    fused = []
    for doc_id in candidate_ids:
        score = (
            0.50 * emb_norm.get(doc_id, 0.0)
            + 0.20 * bm25_norm.get(doc_id, 0.0)
            + 0.15 * kg_norm.get(doc_id, 0.0)
            + 0.10 * global_norm.get(doc_id, 0.0)
            + 0.05 * local_norm.get(doc_id, 0.0)
        )
        fused.append((doc_id, score))
    fused.sort(key=lambda x: x[1], reverse=True)
    return [doc_id for doc_id, _ in fused[:top_k]]


def run_cure(args: argparse.Namespace) -> None:
    cdir = BENCHMARK_ROOT / "curev1_gastroenterology"
    corpus = read_jsonl(cdir / "corpus.jsonl")
    queries = read_jsonl(cdir / "queries-en.jsonl")
    qrels_rows = read_jsonl(cdir / "qrels.jsonl")
    if args.limit:
        query_ids = {row["_id"] for row in queries[: args.limit]}
        queries = [row for row in queries if row["_id"] in query_ids]
        qrels_rows = [row for row in qrels_rows if row["query-id"] in query_ids]

    qrels: dict[str, dict[str, float]] = defaultdict(dict)
    for row in qrels_rows:
        qrels[str(row["query-id"])][str(row["corpus-id"])] = float(row.get("score", 0))

    docs, idf, avgdl = build_bm25(corpus)
    out_dir = args.out_dir / "curev1_gastroenterology"
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    rankings_bm25: dict[str, list[str]] = {}
    bm25_score_maps: dict[str, dict[str, float]] = {}
    rankings_kg_expanded: dict[str, list[str]] = {}
    kg_expanded_score_maps: dict[str, dict[str, float]] = {}
    for idx, query in enumerate(queries, start=1):
        qid = str(query["_id"])
        text = str(query["text"])
        bm25 = bm25_rank(text, corpus, docs, idf, avgdl, top_k=args.retrieval_top_k)
        kg_expanded = bm25_rank(
            text,
            corpus,
            docs,
            idf,
            avgdl,
            top_k=args.retrieval_top_k,
            query_expansion=DIGESTIVE_EXPANSION,
        )
        rankings_bm25[qid] = [doc_id for doc_id, _ in bm25[:100]]
        bm25_score_maps[qid] = top_scores_from_ranked(bm25)
        rankings_kg_expanded[qid] = [doc_id for doc_id, _ in kg_expanded[:100]]
        kg_expanded_score_maps[qid] = top_scores_from_ranked(kg_expanded)
        rows.append(
            {
                "query_id": qid,
                "query": text,
                "bm25_top10": rankings_bm25[qid][:10],
                "kg_expanded_bm25_top10": rankings_kg_expanded[qid][:10],
            }
        )
        print(f"[bm25 {idx}/{len(queries)}] {qid}", flush=True)

    rankings_embedding: dict[str, list[str]] = {}
    embedding_score_maps: dict[str, dict[str, float]] = {}
    rankings_graphrag: dict[str, list[str]] = {}
    rankings_microsoft_graphrag: dict[str, list[str]] = {}
    rankings_lightrag: dict[str, list[str]] = {}
    if args.embedding:
        rankings_embedding, embedding_score_maps = embedding_rankings(
            corpus=corpus,
            queries=queries,
            model_name=args.embedding_model,
            cache_dir=args.cache_dir,
            batch_size=args.batch_size,
            top_k=args.retrieval_top_k,
        )
        corpus_by_id = {str(row["_id"]): row for row in corpus}
        doc_concepts = {
            doc_id: concept_vector(f"{row.get('title', '')} {row.get('text', '')}")
            for doc_id, row in corpus_by_id.items()
        }
        for row, query in zip(rows, queries):
            qid = str(query["_id"])
            rankings_graphrag[qid] = graphrag_rerank(
                query=str(query["text"]),
                corpus_by_id=corpus_by_id,
                embedding_scores=embedding_score_maps.get(qid, {}),
                bm25_scores=bm25_score_maps.get(qid, {}),
                top_k=100,
            )
            rankings_microsoft_graphrag[qid] = microsoft_graphrag_adapter_rerank(
                query=str(query["text"]),
                corpus_by_id=corpus_by_id,
                doc_concepts=doc_concepts,
                bm25_scores=bm25_score_maps.get(qid, {}),
                kg_scores=kg_expanded_score_maps.get(qid, {}),
                top_k=100,
            )
            rankings_lightrag[qid] = lightrag_adapter_rerank(
                query=str(query["text"]),
                corpus_by_id=corpus_by_id,
                doc_concepts=doc_concepts,
                embedding_scores=embedding_score_maps.get(qid, {}),
                bm25_scores=bm25_score_maps.get(qid, {}),
                kg_scores=kg_expanded_score_maps.get(qid, {}),
                top_k=100,
            )
            row["embedding_top10"] = rankings_embedding[qid][:10]
            row["microsoft_graphrag_adapter_top10"] = rankings_microsoft_graphrag[qid][:10]
            row["lightrag_adapter_top10"] = rankings_lightrag[qid][:10]
            row["graphrag_fusion_top10"] = rankings_graphrag[qid][:10]

    metrics = {
        "bm25_local": retrieval_metrics(rankings_bm25, qrels),
        "kg_expanded_bm25": retrieval_metrics(rankings_kg_expanded, qrels),
        "external_reference_full_cure_en_en": {
            "note": "Official CURE paper reports full CURE en-en, not gastroenterology-only split.",
            "bm25": {"ndcg@10": 0.355, "recall@100": 0.523},
            "nv_embed_v2": {"ndcg@10": 0.651, "recall@100": 0.786},
            "openai_text_embedding_3_large": {"ndcg@10": 0.598, "recall@100": 0.751},
        },
    }
    if args.embedding:
        metrics["embedding_retrieval"] = {
            **retrieval_metrics(rankings_embedding, qrels),
            "embedding_model": args.embedding_model,
        }
        metrics["graphrag_fusion_retrieval"] = {
            **retrieval_metrics(rankings_graphrag, qrels),
            "embedding_model": args.embedding_model,
            "fusion": "0.70*embedding + 0.20*BM25 + 0.10*digestive-concept-overlap",
        }
        metrics["microsoft_graphrag_adapter"] = {
            **retrieval_metrics(rankings_microsoft_graphrag, qrels),
            "adapter_note": "Local deterministic Microsoft GraphRAG-style adapter: BM25 + KG-expanded BM25 + concept-community/local entity overlap; no LLM community summarization.",
            "external_project": str(PROJECT_ROOT / "external" / "graphrag"),
        }
        metrics["lightrag_adapter"] = {
            **retrieval_metrics(rankings_lightrag, qrels),
            "adapter_note": "Local deterministic LightRAG mix-mode adapter: vector retrieval + BM25 + KG-expanded BM25 + local/global concept signals; no LLM generation.",
            "embedding_model": args.embedding_model,
            "external_project": str(PROJECT_ROOT / "external" / "LightRAG"),
        }
    write_jsonl(out_dir / "rankings.jsonl", rows)
    (out_dir / "metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(metrics, ensure_ascii=False, indent=2))


def write_comparison_table(out_dir: Path) -> None:
    rows = []
    mcq_runs = [
        ("mcq_minimax_llm_only_health_gastro", "LLM-only-MiniMax"),
        ("mcq_minimax_naive_rag_health_gastro", "Naive Medical RAG + MiniMax"),
        ("mcq_minimax", "GastroMAS + MiniMax-M2.7"),
    ]
    for dirname, method_name in mcq_runs:
        mcq_metrics = out_dir / dirname / "metrics.json"
        if not mcq_metrics.exists():
            continue
        data = json.loads(mcq_metrics.read_text(encoding="utf-8"))
        for subset, value in data.get("by_subset", {}).items():
            rows.append(
                {
                    "benchmark": subset,
                    "task": "multiple-choice QA",
                    "method": method_name,
                    "metric": "Accuracy",
                    "score": value.get("accuracy"),
                    "n": value.get("n"),
                    "reference_note": "Compare with official full-dataset leaderboards only as contextual reference.",
                }
            )
            failed = value.get("failed")
            if failed is not None:
                rows.append(
                    {
                        "benchmark": subset,
                        "task": "multiple-choice QA",
                        "method": method_name,
                        "metric": "Format failures",
                        "score": failed,
                        "n": value.get("n"),
                        "reference_note": "Invalid or unparsable model answers counted as incorrect.",
                    }
                )
    legacy_gastromas_predictions = out_dir / "mcq_minimax" / "predictions.jsonl"
    if legacy_gastromas_predictions.exists() and not any(
        row.get("method") == "GastroMAS + MiniMax-M2.7" and row.get("metric") == "Accuracy"
        for row in rows
    ):
        prediction_rows = read_jsonl(legacy_gastromas_predictions)
        health_rows = [
            row
            for row in prediction_rows
            if row.get("dataset") == "yesilhealth/Health_Benchmarks"
            and row.get("subset") == "Gastroenterology"
        ]
        if health_rows:
            n = len(health_rows)
            correct = sum(1 for row in health_rows if row.get("correct"))
            failed = sum(1 for row in health_rows if row.get("error") or not row.get("prediction"))
            rows.append(
                {
                    "benchmark": "Gastroenterology",
                    "task": "multiple-choice QA",
                    "method": "GastroMAS + MiniMax-M2.7",
                    "metric": "Accuracy",
                    "score": correct / n,
                    "n": n,
                    "reference_note": "Computed from legacy mixed public benchmark predictions.",
                }
            )
            rows.append(
                {
                    "benchmark": "Gastroenterology",
                    "task": "multiple-choice QA",
                    "method": "GastroMAS + MiniMax-M2.7",
                    "metric": "Format failures",
                    "score": failed,
                    "n": n,
                    "reference_note": "Invalid or unparsable model answers counted as incorrect.",
                }
            )
    cure_metrics = out_dir / "curev1_gastroenterology" / "metrics.json"
    if cure_metrics.exists():
        data = json.loads(cure_metrics.read_text(encoding="utf-8"))
        for method, value in data.items():
            if not isinstance(value, dict) or "ndcg@10" not in value:
                continue
            rows.append(
                {
                    "benchmark": "CUREv1/gastroenterology",
                    "task": "retrieval",
                    "method": method,
                    "metric": "NDCG@10",
                    "score": value.get("ndcg@10"),
                    "n": value.get("queries"),
                    "reference_note": "Official CURE paper reports full CURE en-en, not gastroenterology-only split.",
                }
            )
            rows.append(
                {
                    "benchmark": "CUREv1/gastroenterology",
                    "task": "retrieval",
                    "method": method,
                    "metric": "Recall@100",
                    "score": value.get("recall@100"),
                    "n": value.get("queries"),
                    "reference_note": "Official CURE paper reports full CURE en-en, not gastroenterology-only split.",
                }
            )
    if not rows:
        return
    path = out_dir / "comparison_summary.csv"
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)

    mcq = sub.add_parser("mcq")
    mcq.add_argument("--datasets", default="health_gastro,medxpert_digestive")
    mcq.add_argument("--method", choices=["gastromas", "llm_only", "naive_rag", "medagents", "mdagents"], default="gastromas")
    mcq.add_argument("--provider", choices=["kimi", "minimax", "deepseek_r1", "deepseek_v3", "openai", "qwen"], default="minimax")
    mcq.add_argument("--kg-dir", type=Path, default=PROJECT_ROOT / "kg" / "local_pediatric_merged")
    mcq.add_argument("--lancedb-dir", type=Path, default=DEFAULT_LANCEDB)
    mcq.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    mcq.add_argument("--temperature", type=float, default=0.0)
    mcq.add_argument("--max-tokens", type=int, default=900)
    mcq.add_argument("--limit", type=int)
    mcq.add_argument("--sleep", type=float, default=0.0)
    mcq.add_argument("--retries", type=int, default=2)
    mcq.add_argument("--resume", action="store_true", default=True)
    mcq.add_argument("--workers", type=int, default=4)

    cure = sub.add_parser("cure")
    cure.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    cure.add_argument("--limit", type=int)
    cure.add_argument("--embedding", action="store_true")
    cure.add_argument("--embedding-model", default=DEFAULT_CURE_EMBED_MODEL)
    cure.add_argument("--batch-size", type=int, default=64)
    cure.add_argument("--retrieval-top-k", type=int, default=300)
    cure.add_argument("--cache-dir", type=Path, default=PROJECT_ROOT / "experiments" / "runs" / "public_benchmarks" / "embedding_cache")

    compare = sub.add_parser("compare")
    compare.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)

    args = parser.parse_args()
    if hasattr(args, "datasets"):
        args.datasets = [item.strip() for item in args.datasets.split(",") if item.strip()]
    if args.command == "mcq":
        run_mcq(args)
        write_comparison_table(args.out_dir)
    elif args.command == "cure":
        run_cure(args)
        write_comparison_table(args.out_dir)
    elif args.command == "compare":
        write_comparison_table(args.out_dir)


if __name__ == "__main__":
    main()
