"""Verified loading and deterministic path scoring for the bundled GastroMAS KG."""

from __future__ import annotations

import csv
import hashlib
import hmac
import json
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable


SNAPSHOT_FILES = frozenset(
    {
        "nodes.jsonl",
        "edges.jsonl",
        "node_index.json",
        "gastro_docs.csv",
        "graph_summary.json",
    }
)
MANIFEST_VERSION = 1
_SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")


class GraphSnapshotError(RuntimeError):
    """Stable, fail-closed error raised for an unusable graph snapshot."""

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}")


@dataclass(frozen=True)
class GraphManifest:
    """Integrity and cardinality contract for one immutable graph snapshot."""

    version: str
    node_count: int
    edge_count: int
    document_count: int
    file_hashes: dict[str, str]
    manifest_version: int = MANIFEST_VERSION
    domain: str = "gastro"

    @classmethod
    def load(cls, path: Path) -> "GraphManifest":
        """Load a strictly validated manifest from a file or snapshot directory."""

        manifest_path = path / "manifest.json" if path.is_dir() else path
        if not manifest_path.is_file():
            raise GraphSnapshotError(
                "KG_SNAPSHOT_MISSING",
                f"required file is missing: {manifest_path.name}",
            )
        try:
            payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise GraphSnapshotError(
                "KG_MANIFEST_INVALID", "manifest.json is not valid UTF-8 JSON"
            ) from exc
        if not isinstance(payload, dict):
            raise GraphSnapshotError(
                "KG_MANIFEST_INVALID", "manifest root must be a JSON object"
            )

        manifest_version = payload.get("manifest_version")
        version = payload.get("version")
        counts = payload.get("counts")
        file_hashes = payload.get("sha256")
        domain = payload.get("domain", "gastro")
        if domain not in {"gastro", "chest", "general"}:
            raise GraphSnapshotError("KG_MANIFEST_INVALID", "unsupported graph domain")
        if manifest_version != MANIFEST_VERSION:
            raise GraphSnapshotError(
                "KG_MANIFEST_INVALID",
                f"unsupported manifest version: {manifest_version!r}",
            )
        if not isinstance(version, str) or not version.strip():
            raise GraphSnapshotError(
                "KG_MANIFEST_INVALID", "graph version must be a non-empty string"
            )
        if not isinstance(counts, dict) or set(counts) != {
            "nodes",
            "edges",
            "documents",
        }:
            raise GraphSnapshotError(
                "KG_MANIFEST_INVALID", "counts must define nodes, edges, and documents"
            )
        if any(type(counts[key]) is not int or counts[key] < 0 for key in counts):
            raise GraphSnapshotError(
                "KG_MANIFEST_INVALID", "all graph counts must be non-negative integers"
            )
        if not isinstance(file_hashes, dict) or set(file_hashes) != SNAPSHOT_FILES:
            raise GraphSnapshotError(
                "KG_MANIFEST_INVALID",
                "sha256 must cover exactly the five approved snapshot files",
            )
        for filename, digest in file_hashes.items():
            if not isinstance(filename, str) or not isinstance(digest, str):
                raise GraphSnapshotError(
                    "KG_MANIFEST_INVALID", "sha256 entries must be string pairs"
                )
            if _SHA256_PATTERN.fullmatch(digest) is None:
                raise GraphSnapshotError(
                    "KG_MANIFEST_INVALID", f"invalid SHA-256 for {filename}"
                )

        return cls(
            manifest_version=manifest_version,
            version=version,
            node_count=counts["nodes"],
            edge_count=counts["edges"],
            document_count=counts["documents"],
            file_hashes=dict(file_hashes),
            domain=domain,
        )


@dataclass(frozen=True)
class GraphSnapshot:
    """An in-memory, integrity-checked view of the merged three-layer graph."""

    nodes: dict[str, dict[str, Any]]
    edges: tuple[dict[str, Any], ...]
    alias_index: dict[str, tuple[str, ...]]
    outgoing: dict[str, tuple[dict[str, Any], ...]]
    document_count: int
    version: str
    domain: str = "gastro"

    @classmethod
    def load(cls, directory: Path) -> "GraphSnapshot":
        """Verify every source byte and structural invariant before loading."""

        directory = Path(directory)
        manifest = _verify_manifest(directory)
        node_rows = _read_jsonl(directory / "nodes.jsonl")
        nodes = _load_nodes(node_rows)
        edge_rows = _read_jsonl(directory / "edges.jsonl")
        edges = _load_edges(edge_rows, nodes)
        alias_index = _load_alias_index(directory / "node_index.json", nodes)
        if manifest.domain == "chest":
            from .chestmas import augment_aliases

            alias_index = augment_aliases(nodes, alias_index)
        document_count = _count_documents(directory / "gastro_docs.csv")
        summary_counts = _load_summary_counts(directory / "graph_summary.json")

        actual_counts = {
            "nodes": len(nodes),
            "edges": len(edges),
            "documents": document_count,
        }
        manifest_counts = {
            "nodes": manifest.node_count,
            "edges": manifest.edge_count,
            "documents": manifest.document_count,
        }
        if actual_counts != manifest_counts:
            raise GraphSnapshotError(
                "KG_COUNT_MISMATCH",
                f"actual counts {actual_counts} do not match manifest {manifest_counts}",
            )
        if summary_counts != manifest_counts:
            raise GraphSnapshotError(
                "KG_COUNT_MISMATCH",
                f"graph_summary counts {summary_counts} do not match manifest {manifest_counts}",
            )

        outgoing_lists: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for edge in edges:
            outgoing_lists[edge["source"]].append(edge)
        outgoing = {
            node_id: tuple(node_edges)
            for node_id, node_edges in outgoing_lists.items()
        }
        return cls(
            nodes=nodes,
            edges=edges,
            alias_index=alias_index,
            outgoing=outgoing,
            document_count=document_count,
            version=manifest.version,
            domain=manifest.domain,
        )

    def score_paths(self, case_text: str) -> dict[str, Any]:
        """Match aliases and score auditable Evidence -> Mechanism -> Decision paths."""

        return _score_kg_paths(case_text, self)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise GraphSnapshotError(
            "KG_SNAPSHOT_MISSING", f"cannot read required file: {path.name}"
        ) from exc
    return digest.hexdigest()


def _verify_manifest(directory: Path) -> GraphManifest:
    if not directory.is_dir():
        raise GraphSnapshotError(
            "KG_SNAPSHOT_MISSING", "snapshot directory does not exist"
        )
    manifest = GraphManifest.load(directory / "manifest.json")
    for filename in sorted(SNAPSHOT_FILES):
        path = directory / filename
        if not path.is_file():
            raise GraphSnapshotError(
                "KG_SNAPSHOT_MISSING", f"required file is missing: {filename}"
            )
        actual = _sha256(path)
        expected = manifest.file_hashes[filename]
        if not hmac.compare_digest(actual, expected):
            raise GraphSnapshotError(
                "KG_MANIFEST_MISMATCH", f"SHA-256 mismatch for {filename}"
            )
    return manifest


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8") as source:
            for line_number, line in enumerate(source, start=1):
                if not line.strip():
                    raise GraphSnapshotError(
                        "KG_JSONL_INVALID",
                        f"blank JSONL row in {path.name} at line {line_number}",
                    )
                try:
                    row = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise GraphSnapshotError(
                        "KG_JSONL_INVALID",
                        f"invalid JSON in {path.name} at line {line_number}",
                    ) from exc
                if not isinstance(row, dict):
                    raise GraphSnapshotError(
                        "KG_JSONL_INVALID",
                        f"non-object JSON in {path.name} at line {line_number}",
                    )
                rows.append(row)
    except GraphSnapshotError:
        raise
    except (OSError, UnicodeError) as exc:
        raise GraphSnapshotError(
            "KG_JSONL_INVALID", f"cannot decode {path.name} as UTF-8 JSONL"
        ) from exc
    return rows


def _load_nodes(rows: Iterable[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    nodes: dict[str, dict[str, Any]] = {}
    for row_number, node in enumerate(rows, start=1):
        node_id = node.get("node_id")
        if not isinstance(node_id, str) or not node_id:
            raise GraphSnapshotError(
                "KG_NODE_INVALID", f"node at row {row_number} has no valid node_id"
            )
        if node_id in nodes:
            raise GraphSnapshotError(
                "KG_DUPLICATE_NODE_ID", f"duplicate node_id at row {row_number}"
            )
        for field in ("name", "layer", "type"):
            if not isinstance(node.get(field), str) or not node[field]:
                raise GraphSnapshotError(
                    "KG_NODE_INVALID",
                    f"node at row {row_number} has no valid {field}",
                )
        nodes[node_id] = node
    return nodes


def _load_edges(
    rows: Iterable[dict[str, Any]], nodes: dict[str, dict[str, Any]]
) -> tuple[dict[str, Any], ...]:
    edges: list[dict[str, Any]] = []
    for row_number, edge in enumerate(rows, start=1):
        source = edge.get("source")
        target = edge.get("target")
        relation = edge.get("relation")
        if not isinstance(source, str) or not isinstance(target, str):
            raise GraphSnapshotError(
                "KG_EDGE_INVALID",
                f"edge at row {row_number} has invalid endpoints",
            )
        if source not in nodes or target not in nodes:
            raise GraphSnapshotError(
                "KG_DANGLING_EDGE",
                f"edge at row {row_number} references a missing endpoint",
            )
        if not isinstance(relation, str) or not relation:
            raise GraphSnapshotError(
                "KG_EDGE_INVALID", f"edge at row {row_number} has no relation"
            )
        try:
            weight = float(edge.get("weight", 0.5))
        except (TypeError, ValueError) as exc:
            raise GraphSnapshotError(
                "KG_EDGE_INVALID", f"edge at row {row_number} has invalid weight"
            ) from exc
        if not math.isfinite(weight):
            raise GraphSnapshotError(
                "KG_EDGE_INVALID", f"edge at row {row_number} has invalid weight"
            )
        edges.append(edge)
    return tuple(edges)


def _load_alias_index(
    path: Path, nodes: dict[str, dict[str, Any]]
) -> dict[str, tuple[str, ...]]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise GraphSnapshotError(
            "KG_ALIAS_INDEX_INVALID", "node_index.json is not valid UTF-8 JSON"
        ) from exc
    if not isinstance(payload, dict):
        raise GraphSnapshotError(
            "KG_ALIAS_INDEX_INVALID", "alias index root must be an object"
        )

    alias_index: dict[str, tuple[str, ...]] = {}
    for alias, raw_node_ids in payload.items():
        if not isinstance(alias, str) or not alias.strip():
            raise GraphSnapshotError(
                "KG_ALIAS_INDEX_INVALID", "alias terms must be non-empty strings"
            )
        if not isinstance(raw_node_ids, list) or not raw_node_ids:
            raise GraphSnapshotError(
                "KG_ALIAS_INDEX_INVALID", f"alias {alias!r} has no node list"
            )
        node_ids: list[str] = []
        seen: set[str] = set()
        for node_id in raw_node_ids:
            if not isinstance(node_id, str) or node_id not in nodes:
                raise GraphSnapshotError(
                    "KG_ALIAS_INDEX_INVALID",
                    f"alias {alias!r} references an unknown node",
                )
            if node_id not in seen:
                seen.add(node_id)
                node_ids.append(node_id)
        alias_index[alias] = tuple(node_ids)

    for node_id, node in nodes.items():
        name = node["name"]
        if name not in alias_index or node_id not in alias_index[name]:
            raise GraphSnapshotError(
                "KG_ALIAS_INDEX_INVALID",
                "a canonical node name is absent from the alias index",
            )
    return alias_index


def _count_documents(path: Path) -> int:
    required_fields = ["id", "title", "text", "metadata"]
    try:
        with path.open("r", encoding="utf-8", newline="") as source:
            reader = csv.DictReader(source)
            if reader.fieldnames != required_fields:
                raise GraphSnapshotError(
                    "KG_DOCUMENTS_INVALID",
                    "gastro_docs.csv has an unexpected header",
                )
            count = 0
            for row_number, row in enumerate(reader, start=2):
                if None in row or any(row[field] is None for field in required_fields):
                    raise GraphSnapshotError(
                        "KG_DOCUMENTS_INVALID",
                        f"malformed CSV record beginning at row {row_number}",
                    )
                count += 1
            return count
    except GraphSnapshotError:
        raise
    except (OSError, UnicodeError, csv.Error) as exc:
        raise GraphSnapshotError(
            "KG_DOCUMENTS_INVALID", "gastro_docs.csv is not valid UTF-8 CSV"
        ) from exc


def _load_summary_counts(path: Path) -> dict[str, int]:
    try:
        summary = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise GraphSnapshotError(
            "KG_SUMMARY_INVALID", "graph_summary.json is not valid UTF-8 JSON"
        ) from exc
    if not isinstance(summary, dict):
        raise GraphSnapshotError(
            "KG_SUMMARY_INVALID", "graph summary root must be an object"
        )
    counts = {
        "nodes": summary.get("node_count"),
        "edges": summary.get("edge_count"),
        "documents": summary.get("document_count"),
    }
    if any(type(value) is not int or value < 0 for value in counts.values()):
        raise GraphSnapshotError(
            "KG_SUMMARY_INVALID", "graph summary has invalid counts"
        )
    return counts


@lru_cache(maxsize=4096)
def _alias_pattern(alias: str) -> re.Pattern[str]:
    # Keep original-text offsets. ASCII terms require word boundaries; Chinese
    # terms can appear next to Chinese prose and tolerate OCR whitespace.
    matches = list(re.finditer(r"[A-Za-z0-9_]+|[^\s]", alias.strip()))
    tokens = [match.group() for match in matches]
    parts: list[str] = []
    for index, token in enumerate(tokens):
        if index:
            previous = matches[index - 1]
            separated_words = (
                previous.end() < matches[index].start()
                and tokens[index - 1][-1].isascii() and tokens[index - 1][-1].isalnum()
                and token[0].isascii() and token[0].isalnum()
            )
            parts.append(r"\s+" if separated_words else r"\s*")
        parts.append(re.escape(token))
    body = "".join(parts)
    if tokens and tokens[0][0].isascii() and tokens[0][0].isalnum():
        body = r"(?<![A-Za-z0-9_])" + body
    if tokens and tokens[-1][-1].isascii() and tokens[-1][-1].isalnum():
        body += r"(?![A-Za-z0-9_])"
    return re.compile(body, re.IGNORECASE)


def alias_spans(text: str, alias: str) -> tuple[tuple[int, int], ...]:
    """Return literal bilingual alias matches as offsets into the original text."""
    if not alias.strip():
        return ()
    return tuple(match.span() for match in _alias_pattern(alias).finditer(text))


_CLAUSE_BREAK = re.compile(r"[。.!?！？；;\n]|\b(?:but|however|yet)\b|但是|但|随后|后出现", re.I)
_UNCERTAIN_PREFIX = re.compile(r"\b(?:possible|possibly|suspected|suspect|may|might|cannot\s+(?:exclude|rule\s+out)|rule\s+out)\b|可能|疑似|可疑|不排除|不能排除|待排|是否|有无", re.I)
_UNCERTAIN_SUFFIX = re.compile(r"^\s*(?:[?？]|待排|可疑|可能|疑似|(?:尚)?不能排除|不排除|(?:cannot|can\s+not)\s+(?:be\s+)?(?:excluded|ruled\s+out))", re.I)
_NEGATIVE_PREFIX = re.compile(r"\b(?:no|not|denies|denied|without|absence\s+of|negative\s+for|free\s+of)\b|无明显|未见|否认|不伴|没有|无|未", re.I)
_NEGATIVE_SUFFIX = re.compile(r"^\s*(?:(?:is|was|were|are)\s+)?(?:absent\b|negative\b|not\s+(?:seen|present|identified|detected)\b|阴性|未见|不存在|已排除)", re.I)


def mention_polarity(text: str, start: int, end: int) -> str:
    """Conservatively classify common local cues; uncertainty is never positive.

    This deterministic mapper does not resolve clinical temporal contradictions.
    Each occurrence is considered separately so a later explicit positive
    mention survives an earlier negative one.
    """
    prefix = _CLAUSE_BREAK.split(text[:start])[-1][-100:]
    # Here the negation modifies the trigger, not the subsequently reported symptom.
    prefix = re.sub(r"无(?:明显|特殊|明确)?诱因|without\s+(?:an?\s+)?(?:obvious|apparent|known)\s+(?:trigger|cause)", "", prefix, flags=re.I)
    tail=re.split(r"[，,]",prefix)[-1]
    # Commas can join a negated list. Reset only at an explicit new affirmative clause.
    if tail!=prefix and not (_NEGATIVE_PREFIX.search(tail) or _UNCERTAIN_PREFIX.search(tail)):
        if re.search(r"有|可见|见|显示|提示|存在|出现|伴|发现|\b(?:has|shows|reports|with|demonstrates)\b",tail,re.I):
            prefix=tail
    suffix = text[end:end + 35]
    if _UNCERTAIN_PREFIX.search(prefix) or _UNCERTAIN_SUFFIX.search(suffix):
        return "uncertain"
    if _NEGATIVE_PREFIX.search(prefix) or _NEGATIVE_SUFFIX.search(suffix):
        return "negative"
    return "positive"


def _detect_case_nodes(case_text: str, graph: GraphSnapshot) -> list[dict[str, Any]]:
    text = case_text
    hits: dict[str, dict[str, Any]] = {}
    occurrences = {
        term: alias_spans(text, term)
        for term in graph.alias_index
        if len(term.strip()) >= 2
    }

    negative_spans: list[tuple[int, int]] = []
    for term, node_ids in graph.alias_index.items():
        spans = occurrences.get(term, ())
        if not spans:
            continue
        if any(graph.nodes[node_id]["type"] == "NegativeSymptom" for node_id in node_ids):
            negative_spans.extend(spans)

    aliases = sorted(
        graph.alias_index.items(),
        key=lambda item: len(item[0]),
        reverse=True,
    )
    for term, node_ids in aliases:
        spans = occurrences.get(term, ())
        if not spans:
            continue
        is_negative = any(
            graph.nodes[node_id]["type"] == "NegativeSymptom" for node_id in node_ids
        )
        if not is_negative and not any(
            mention_polarity(text, start, end) == "positive"
            and not any(
                span_start <= start and end <= span_end
                for span_start, span_end in negative_spans
            )
            for start, end in spans
        ):
            continue
        for node_id in node_ids:
            node = graph.nodes[node_id]
            previous = hits.get(node_id)
            if previous is None or len(term) > len(previous["matched_term"]):
                hits[node_id] = {
                    "node_id": node_id,
                    "name": node["name"],
                    "layer": node["layer"],
                    "type": node["type"],
                    "scope": node.get("scope", ""),
                    "matched_term": term,
                }
    return sorted(
        hits.values(), key=lambda item: (item["layer"], item["type"], item["name"])
    )


def _edge_weight(edge: dict[str, Any]) -> float:
    weight = float(edge.get("weight", 0.5))
    if "SCHEMA" in edge.get("source_records", []):
        return weight
    return min(weight * 0.18, 0.12)


def _score_kg_paths(case_text: str, graph: GraphSnapshot) -> dict[str, Any]:
    hits = _detect_case_nodes(case_text, graph)
    mechanism_scores: Counter[str] = Counter()
    mechanism_support: dict[str, list[dict[str, Any]]] = defaultdict(list)
    decision_scores: Counter[str] = Counter()
    decision_support: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for hit in hits:
        if hit["layer"] != "Evidence":
            continue
        for edge in graph.outgoing.get(hit["node_id"], ()):
            target = graph.nodes[edge["target"]]
            if target["layer"] != "Mechanism":
                continue
            weight = _edge_weight(edge)
            if edge["relation"] == "NEGATES":
                weight *= -0.75
            mechanism_scores[edge["target"]] += weight
            mechanism_support[edge["target"]].append(
                {
                    "evidence": hit["name"],
                    "relation": edge["relation"],
                    "weight": round(weight, 4),
                    "matched_term": hit["matched_term"],
                }
            )

    for hit in hits:
        if hit["layer"] == "Mechanism":
            mechanism_scores[hit["node_id"]] += 0.8
            mechanism_support[hit["node_id"]].append(
                {
                    "evidence": hit["name"],
                    "relation": "MENTIONED",
                    "weight": 0.8,
                    "matched_term": hit["matched_term"],
                }
            )

    for mechanism_id, score in mechanism_scores.items():
        if score <= 0:
            continue
        for edge in graph.outgoing.get(mechanism_id, ()):
            target = graph.nodes[edge["target"]]
            if target["layer"] != "Decision":
                continue
            added = score * _edge_weight(edge)
            decision_scores[edge["target"]] += added
            decision_support[edge["target"]].append(
                {
                    "mechanism": graph.nodes[mechanism_id]["name"],
                    "relation": edge["relation"],
                    "added_score": round(added, 4),
                }
            )

    for hit in hits:
        if hit["layer"] == "Decision":
            bonus = 8.0 if hit["type"] == "Diagnosis" else 3.5
            decision_scores[hit["node_id"]] += bonus
            decision_support[hit["node_id"]].append(
                {
                    "mechanism": "direct_case_mention",
                    "relation": "MENTIONED",
                    "added_score": bonus,
                }
            )

    mechanisms = [
        {
            "node_id": node_id,
            "name": graph.nodes[node_id]["name"],
            "type": graph.nodes[node_id]["type"],
            "scope": graph.nodes[node_id].get("scope", ""),
            "score": round(score, 4),
            "support": mechanism_support[node_id],
        }
        for node_id, score in mechanism_scores.most_common()
        if abs(score) > 0.01
    ]
    decisions = [
        {
            "node_id": node_id,
            "name": graph.nodes[node_id]["name"],
            "type": graph.nodes[node_id]["type"],
            "scope": graph.nodes[node_id].get("scope", ""),
            "score": round(score, 4),
            "support": decision_support[node_id],
        }
        for node_id, score in decision_scores.most_common()
        if score > 0.01
    ]
    return {
        "evidence_hits": [hit for hit in hits if hit["layer"] == "Evidence"],
        "direct_mechanism_hits": [
            hit for hit in hits if hit["layer"] == "Mechanism"
        ],
        "direct_decision_hits": [hit for hit in hits if hit["layer"] == "Decision"],
        "mechanisms": mechanisms[:20],
        "decisions": decisions[:40],
    }
