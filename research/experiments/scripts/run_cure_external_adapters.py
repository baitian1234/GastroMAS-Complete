#!/usr/bin/env python3
"""Run deterministic CUREv1 retrieval adapters for external GraphRAG baselines.

These adapters are intentionally label-free and API-free. Full Microsoft
GraphRAG and LightRAG indexing requires LLM-based graph construction over
23k CURE passages; this script provides reproducible retrieval baselines that
follow their local/global graph and mix-mode retrieval ideas while using the
same CURE qrels as the rest of the paper experiments.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data" / "public_benchmarks" / "prepared" / "curev1_gastroenterology"
OUT_DIR = PROJECT_ROOT / "experiments" / "runs" / "public_benchmarks" / "curev1_gastroenterology"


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


STOPWORDS = {
    "about", "after", "among", "based", "being", "could", "does", "have", "into",
    "more", "most", "other", "over", "such", "than", "that", "their", "there",
    "these", "this", "those", "what", "when", "where", "which", "with", "without",
}


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def tokenize(text: str) -> list[str]:
    return re.findall(r"[a-zA-Z0-9]+", text.lower())


def build_bm25(corpus: list[dict[str, Any]]) -> tuple[list[list[str]], dict[str, float], float]:
    docs = [tokenize(f"{row.get('title', '')} {row.get('text', '')}") for row in corpus]
    df = Counter()
    for doc in docs:
        df.update(set(doc))
    total = len(docs)
    avgdl = sum(len(doc) for doc in docs) / total if total else 0.0
    idf = {term: math.log(1 + (total - freq + 0.5) / (freq + 0.5)) for term, freq in df.items()}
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
        expanded: list[str] = []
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


def build_sparse_tfidf(
    corpus: list[dict[str, Any]],
    docs: list[list[str]],
) -> tuple[dict[str, list[tuple[int, float]]], list[str]]:
    df = Counter()
    doc_tfs = []
    for doc in docs:
        filtered = [term for term in doc if len(term) >= 3 and term not in STOPWORDS]
        tf = Counter(filtered)
        doc_tfs.append(tf)
        df.update(tf.keys())
    n_docs = len(docs)
    idf = {term: math.log((n_docs + 1) / (freq + 1)) + 1 for term, freq in df.items()}
    postings: dict[str, list[tuple[int, float]]] = defaultdict(list)
    for idx, tf in enumerate(doc_tfs):
        weights = {term: (1 + math.log(count)) * idf[term] for term, count in tf.items()}
        norm = math.sqrt(sum(value * value for value in weights.values())) or 1.0
        for term, value in weights.items():
            postings[term].append((idx, value / norm))
    return postings, [str(row["_id"]) for row in corpus]


def sparse_vector_rank(
    query: str,
    postings: dict[str, list[tuple[int, float]]],
    corpus_ids: list[str],
    *,
    top_k: int,
) -> list[tuple[str, float]]:
    qtf = Counter(term for term in tokenize(query) if len(term) >= 3 and term not in STOPWORDS)
    if not qtf:
        return []
    # Query-side IDF is implicitly represented by posting weights; log-TF keeps repeated terms stable.
    q_weights = {term: 1 + math.log(count) for term, count in qtf.items()}
    q_norm = math.sqrt(sum(value * value for value in q_weights.values())) or 1.0
    scores: dict[int, float] = defaultdict(float)
    for term, q_value in q_weights.items():
        for doc_idx, doc_weight in postings.get(term, []):
            scores[doc_idx] += (q_value / q_norm) * doc_weight
    ranked = sorted(scores.items(), key=lambda x: x[1], reverse=True)[:top_k]
    return [(corpus_ids[idx], score) for idx, score in ranked]


def minmax_scores(scores: dict[str, float]) -> dict[str, float]:
    if not scores:
        return {}
    values = list(scores.values())
    lo, hi = min(values), max(values)
    if hi <= lo:
        return {key: 1.0 for key in scores}
    return {key: (value - lo) / (hi - lo) for key, value in scores.items()}


def top_scores(ranked: list[tuple[str, float]]) -> dict[str, float]:
    return {doc_id: float(score) for doc_id, score in ranked}


def concept_vector(text: str) -> dict[str, float]:
    lower = text.lower()
    vector: dict[str, float] = {}
    for concept, terms in GRAPHRAG_CONCEPTS.items():
        value = 0.0
        for term in terms:
            hits = lower.count(term)
            if hits:
                value += hits * (1.5 if " " in term else 1.0)
        if value:
            vector[concept] = value
    return vector


def concept_dot(left: dict[str, float], right: dict[str, float]) -> float:
    return sum(value * right.get(key, 0.0) for key, value in left.items()) if left and right else 0.0


def shared_medical_token_score(query: str, doc_text: str) -> float:
    query_terms = {term for term in tokenize(query) if len(term) >= 5 and term not in STOPWORDS}
    if not query_terms:
        return 0.0
    return float(len(query_terms & set(tokenize(doc_text))))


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


def rerank_microsoft(
    query: str,
    corpus_by_id: dict[str, dict[str, Any]],
    doc_concepts: dict[str, dict[str, float]],
    bm25_scores: dict[str, float],
    kg_scores: dict[str, float],
) -> list[str]:
    candidate_ids = set(bm25_scores) | set(kg_scores)
    bm25_norm = minmax_scores({doc_id: bm25_scores.get(doc_id, 0.0) for doc_id in candidate_ids})
    kg_norm = minmax_scores({doc_id: kg_scores.get(doc_id, 0.0) for doc_id in candidate_ids})
    q_concepts = concept_vector(query)
    community_scores = {}
    local_scores = {}
    for doc_id in candidate_ids:
        row = corpus_by_id[doc_id]
        text = f"{row.get('title', '')} {row.get('text', '')}"
        community_scores[doc_id] = concept_dot(q_concepts, doc_concepts.get(doc_id, {}))
        local_scores[doc_id] = shared_medical_token_score(query, text)
    community_norm = minmax_scores(community_scores)
    local_norm = minmax_scores(local_scores)
    fused = []
    for doc_id in candidate_ids:
        fused.append(
            (
                doc_id,
                0.35 * bm25_norm.get(doc_id, 0.0)
                + 0.25 * kg_norm.get(doc_id, 0.0)
                + 0.25 * community_norm.get(doc_id, 0.0)
                + 0.15 * local_norm.get(doc_id, 0.0),
            )
        )
    return [doc_id for doc_id, _ in sorted(fused, key=lambda x: x[1], reverse=True)[:100]]


def rerank_lightrag(
    query: str,
    corpus_by_id: dict[str, dict[str, Any]],
    doc_concepts: dict[str, dict[str, float]],
    sparse_scores: dict[str, float],
    bm25_scores: dict[str, float],
    kg_scores: dict[str, float],
) -> list[str]:
    candidate_ids = set(sparse_scores) | set(bm25_scores) | set(kg_scores)
    sparse_norm = minmax_scores({doc_id: sparse_scores.get(doc_id, 0.0) for doc_id in candidate_ids})
    bm25_norm = minmax_scores({doc_id: bm25_scores.get(doc_id, 0.0) for doc_id in candidate_ids})
    kg_norm = minmax_scores({doc_id: kg_scores.get(doc_id, 0.0) for doc_id in candidate_ids})
    q_concepts = concept_vector(query)
    global_scores = {}
    local_scores = {}
    for doc_id in candidate_ids:
        row = corpus_by_id[doc_id]
        text = f"{row.get('title', '')} {row.get('text', '')}"
        global_scores[doc_id] = concept_dot(q_concepts, doc_concepts.get(doc_id, {}))
        local_scores[doc_id] = shared_medical_token_score(query, text)
    global_norm = minmax_scores(global_scores)
    local_norm = minmax_scores(local_scores)
    fused = []
    for doc_id in candidate_ids:
        fused.append(
            (
                doc_id,
                0.50 * sparse_norm.get(doc_id, 0.0)
                + 0.20 * bm25_norm.get(doc_id, 0.0)
                + 0.15 * kg_norm.get(doc_id, 0.0)
                + 0.10 * global_norm.get(doc_id, 0.0)
                + 0.05 * local_norm.get(doc_id, 0.0),
            )
        )
    return [doc_id for doc_id, _ in sorted(fused, key=lambda x: x[1], reverse=True)[:100]]


def main() -> None:
    corpus = read_jsonl(DATA_DIR / "corpus.jsonl")
    queries = read_jsonl(DATA_DIR / "queries-en.jsonl")
    qrels_rows = read_jsonl(DATA_DIR / "qrels.jsonl")
    qrels: dict[str, dict[str, float]] = defaultdict(dict)
    for row in qrels_rows:
        qrels[str(row["query-id"])][str(row["corpus-id"])] = float(row.get("score", 0))

    docs, idf, avgdl = build_bm25(corpus)
    postings, corpus_ids = build_sparse_tfidf(corpus, docs)
    corpus_by_id = {str(row["_id"]): row for row in corpus}
    doc_concepts = {
        doc_id: concept_vector(f"{row.get('title', '')} {row.get('text', '')}")
        for doc_id, row in corpus_by_id.items()
    }

    microsoft_rankings: dict[str, list[str]] = {}
    lightrag_rankings: dict[str, list[str]] = {}
    rows = []
    for idx, query in enumerate(queries, start=1):
        qid = str(query["_id"])
        text = str(query["text"])
        bm25 = bm25_rank(text, corpus, docs, idf, avgdl, top_k=300)
        kg = bm25_rank(text, corpus, docs, idf, avgdl, top_k=300, query_expansion=DIGESTIVE_EXPANSION)
        sparse = sparse_vector_rank(text, postings, corpus_ids, top_k=300)
        microsoft_rankings[qid] = rerank_microsoft(text, corpus_by_id, doc_concepts, top_scores(bm25), top_scores(kg))
        lightrag_rankings[qid] = rerank_lightrag(
            text,
            corpus_by_id,
            doc_concepts,
            top_scores(sparse),
            top_scores(bm25),
            top_scores(kg),
        )
        rows.append(
            {
                "query_id": qid,
                "query": text,
                "microsoft_graphrag_top10": microsoft_rankings[qid][:10],
                "lightrag_top10": lightrag_rankings[qid][:10],
            }
        )
        print(f"[external-adapter {idx}/{len(queries)}] {qid}", flush=True)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    write_jsonl(OUT_DIR / "external_adapter_rankings.jsonl", rows)

    metrics_path = OUT_DIR / "metrics.json"
    metrics = json.loads(metrics_path.read_text(encoding="utf-8")) if metrics_path.exists() else {}
    metrics["microsoft_graphrag_adapter"] = {
        **retrieval_metrics(microsoft_rankings, qrels),
        "adapter_note": "Local deterministic Microsoft GraphRAG-style adapter: BM25 + KG-expanded BM25 + concept-community/local entity overlap; no LLM community summarization.",
        "external_project": str(PROJECT_ROOT / "external" / "graphrag"),
    }
    metrics["lightrag_adapter"] = {
        **retrieval_metrics(lightrag_rankings, qrels),
        "adapter_note": "Local deterministic LightRAG mix-mode adapter: sparse vector retrieval + BM25 + KG-expanded BM25 + local/global concept signals; no LLM generation.",
        "external_project": str(PROJECT_ROOT / "external" / "LightRAG"),
    }
    metrics_path.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "microsoft_graphrag_adapter": metrics["microsoft_graphrag_adapter"],
        "lightrag_adapter": metrics["lightrag_adapter"],
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
