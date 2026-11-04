"""Deterministic, same-space local retrieval over the verified KG snapshot."""

from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import math
import os
import re
import stat
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .graph import GraphManifest, GraphSnapshot, GraphSnapshotError


INDEX_MANIFEST_VERSION = 1
INDEX_VERSION = "knowledge-index-v1"
EMBEDDER_FINGERPRINT = "blake2b-char-ngram-v1"
VECTOR_DIMENSION = 1536
COLLECTIONS = ("text_units", "entities", "communities")
ARTIFACT_FILES = frozenset(
    {
        f"{collection}.{suffix}"
        for collection in COLLECTIONS
        for suffix in ("records.jsonl", "vectors.npy")
    }
)
RECORD_FIELDS = frozenset(
    {"id", "citation", "title", "kind", "source", "text", "metadata"}
)
_SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")
_ASCII_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_+\-/.%]*")


class RetrievalError(RuntimeError):
    """Stable readiness failure for an absent, stale, or corrupt local index."""

    def __init__(self, detail: str) -> None:
        self.code = "RAG_UNAVAILABLE"
        self.detail = detail
        super().__init__(f"RAG_UNAVAILABLE: {detail}")


class HashingEmbedder:
    """The exact deterministic char n-gram query space used by GastroMAS."""

    dimension = VECTOR_DIMENSION
    fingerprint = EMBEDDER_FINGERPRINT

    def embed(self, text: str) -> np.ndarray:
        if not isinstance(text, str):
            raise TypeError("text must be a string")
        vector = np.zeros(self.dimension, dtype=np.float32)
        for token, count in Counter(_char_ngrams(text)).items():
            digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
            bucket = int.from_bytes(digest[:4], "little") % self.dimension
            sign = 1.0 if digest[4] & 1 else -1.0
            vector[bucket] += sign * (1.0 + math.log1p(count))
        norm = float(np.linalg.norm(vector))
        if norm > 0:
            vector /= norm
        return vector


@dataclass(frozen=True)
class IndexManifest:
    """Reproducible identity and integrity contract for all index artifacts."""

    version: str
    embedder: str
    vector_dimension: int
    kg_version: str
    kg_manifest_sha256: str
    kg_file_hashes: dict[str, str]
    counts: dict[str, int]
    artifact_hashes: dict[str, str]
    manifest_version: int = INDEX_MANIFEST_VERSION

    @classmethod
    def load(cls, path: Path) -> "IndexManifest":
        path = Path(path)
        directory_fd = _open_index_directory(path.parent)
        try:
            raw_bytes = _read_regular_file(directory_fd, path.name)
        finally:
            os.close(directory_fd)
        return cls.from_bytes(raw_bytes)

    @classmethod
    def from_bytes(cls, raw_bytes: bytes) -> "IndexManifest":
        try:
            raw = raw_bytes.decode("utf-8")
            payload = json.loads(raw)
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise RetrievalError("index manifest is not valid UTF-8 JSON") from exc
        if "/Users/" in raw or not isinstance(payload, dict):
            raise RetrievalError("index manifest contains invalid path or structure")
        expected_fields = {
            "manifest_version",
            "version",
            "embedder",
            "vector_dimension",
            "kg_snapshot",
            "counts",
            "artifacts",
        }
        if set(payload) != expected_fields:
            raise RetrievalError("index manifest has an unexpected schema")
        if payload.get("manifest_version") != INDEX_MANIFEST_VERSION:
            raise RetrievalError("index manifest version is unsupported")

        version = payload.get("version")
        embedder = payload.get("embedder")
        vector_dimension = payload.get("vector_dimension")
        if not isinstance(version, str) or not version:
            raise RetrievalError("index version is invalid")
        if not isinstance(embedder, str) or not embedder:
            raise RetrievalError("embedder fingerprint is invalid")
        if type(vector_dimension) is not int or vector_dimension <= 0:
            raise RetrievalError("vector dimension is invalid")

        kg_snapshot = payload.get("kg_snapshot")
        if not isinstance(kg_snapshot, dict) or set(kg_snapshot) != {
            "version",
            "manifest_sha256",
            "files",
        }:
            raise RetrievalError("KG snapshot identity is invalid")
        kg_version = kg_snapshot.get("version")
        kg_manifest_sha256 = kg_snapshot.get("manifest_sha256")
        kg_file_hashes = kg_snapshot.get("files")
        if not isinstance(kg_version, str) or not kg_version:
            raise RetrievalError("KG snapshot version is invalid")
        if not _valid_sha256(kg_manifest_sha256):
            raise RetrievalError("KG manifest hash is invalid")
        if not isinstance(kg_file_hashes, dict) or not kg_file_hashes:
            raise RetrievalError("KG file hashes are invalid")
        if any(
            not isinstance(name, str) or not _valid_sha256(digest)
            for name, digest in kg_file_hashes.items()
        ):
            raise RetrievalError("KG file hashes are invalid")

        counts = payload.get("counts")
        if not isinstance(counts, dict) or set(counts) != set(COLLECTIONS):
            raise RetrievalError("index counts are invalid")
        if any(type(counts[name]) is not int or counts[name] <= 0 for name in COLLECTIONS):
            raise RetrievalError("all index collections must be non-empty")

        artifacts = payload.get("artifacts")
        if not isinstance(artifacts, dict) or set(artifacts) != ARTIFACT_FILES:
            raise RetrievalError("artifact manifest is incomplete")
        artifact_hashes: dict[str, str] = {}
        for filename, entry in artifacts.items():
            if not isinstance(entry, dict) or set(entry) != {"sha256"}:
                raise RetrievalError("artifact manifest entry is invalid")
            digest = entry.get("sha256")
            if not _valid_sha256(digest):
                raise RetrievalError("artifact hash is invalid")
            artifact_hashes[filename] = digest

        return cls(
            manifest_version=payload["manifest_version"],
            version=version,
            embedder=embedder,
            vector_dimension=vector_dimension,
            kg_version=kg_version,
            kg_manifest_sha256=kg_manifest_sha256,
            kg_file_hashes=dict(kg_file_hashes),
            counts={name: counts[name] for name in COLLECTIONS},
            artifact_hashes=artifact_hashes,
        )

    def to_payload(self) -> dict[str, Any]:
        return {
            "manifest_version": self.manifest_version,
            "version": self.version,
            "embedder": self.embedder,
            "vector_dimension": self.vector_dimension,
            "kg_snapshot": {
                "version": self.kg_version,
                "manifest_sha256": self.kg_manifest_sha256,
                "files": self.kg_file_hashes,
            },
            "counts": self.counts,
            "artifacts": {
                filename: {"sha256": digest}
                for filename, digest in self.artifact_hashes.items()
            },
        }


@dataclass(frozen=True)
class KnowledgeIndex:
    """Loaded normalized matrices and citation records for three collections."""

    manifest: IndexManifest
    records: dict[str, tuple[dict[str, Any], ...]]
    vectors: dict[str, np.ndarray]
    embedder: HashingEmbedder
    domain: str = "gastro"

    @classmethod
    def build(cls, kg_dir: Path, index_dir: Path) -> "KnowledgeIndex":
        kg_dir = Path(kg_dir)
        index_dir = Path(index_dir)
        graph, kg_manifest, kg_manifest_hash = _load_kg_identity(kg_dir)
        records = {
            "text_units": _build_text_unit_records(kg_dir / "gastro_docs.csv"),
            "entities": _build_entity_records(graph),
            "communities": _build_community_records(graph),
        }
        if any(not records[name] for name in COLLECTIONS):
            raise RetrievalError("cannot build an empty index collection")

        embedder = HashingEmbedder()
        vectors = {
            name: _embed_records(collection_records, embedder)
            for name, collection_records in records.items()
        }
        try:
            index_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise RetrievalError("cannot create index directory") from exc
        if not index_dir.is_dir():
            raise RetrievalError("index destination is not a directory")

        for name in COLLECTIONS:
            _write_records(index_dir / f"{name}.records.jsonl", records[name])
            _write_vectors(index_dir / f"{name}.vectors.npy", vectors[name])
        artifact_hashes = {
            filename: _sha256(index_dir / filename) for filename in sorted(ARTIFACT_FILES)
        }
        manifest = IndexManifest(
            version=_expected_index_version(graph),
            embedder=embedder.fingerprint,
            vector_dimension=embedder.dimension,
            kg_version=kg_manifest.version,
            kg_manifest_sha256=kg_manifest_hash,
            kg_file_hashes=dict(kg_manifest.file_hashes),
            counts={name: len(records[name]) for name in COLLECTIONS},
            artifact_hashes=artifact_hashes,
        )
        _write_json(index_dir / "manifest.json", manifest.to_payload())
        return cls.load(index_dir, kg_dir)

    @classmethod
    def load(cls, index_dir: Path, kg_dir: Path) -> "KnowledgeIndex":
        index_dir = Path(index_dir)
        kg_dir = Path(kg_dir)
        directory_fd = _open_index_directory(index_dir)
        try:
            manifest = IndexManifest.from_bytes(
                _read_regular_file(directory_fd, "manifest.json")
            )
            if manifest.embedder != EMBEDDER_FINGERPRINT:
                raise RetrievalError("embedder fingerprint does not match runtime")
            if manifest.vector_dimension != VECTOR_DIMENSION:
                raise RetrievalError("vector dimension does not match runtime")

            graph, kg_manifest, kg_manifest_hash = _load_kg_identity(kg_dir)
            if manifest.version != _expected_index_version(graph):
                raise RetrievalError("index build version is stale")
            if (
                manifest.kg_version != kg_manifest.version
                or not hmac.compare_digest(
                    manifest.kg_manifest_sha256, kg_manifest_hash
                )
                or manifest.kg_file_hashes != kg_manifest.file_hashes
            ):
                raise RetrievalError("index was built for a different KG snapshot")
            expected_counts = {
                "text_units": graph.document_count,
                "entities": len(graph.nodes),
                "communities": sum(
                    node["layer"] == "Mechanism" for node in graph.nodes.values()
                ),
            }
            if manifest.counts != expected_counts:
                raise RetrievalError("index counts do not match the KG snapshot")

            artifact_bytes: dict[str, bytes] = {}
            for filename, expected_hash in manifest.artifact_hashes.items():
                content = _read_regular_file(directory_fd, filename)
                if not hmac.compare_digest(_sha256_bytes(content), expected_hash):
                    raise RetrievalError(f"index artifact hash mismatch: {filename}")
                artifact_bytes[filename] = content

            records: dict[str, tuple[dict[str, Any], ...]] = {}
            vectors: dict[str, np.ndarray] = {}
            for name in COLLECTIONS:
                collection_records = _read_records(
                    artifact_bytes[f"{name}.records.jsonl"], name
                )
                matrix = _read_vectors(
                    artifact_bytes[f"{name}.vectors.npy"], name
                )
                expected_count = manifest.counts[name]
                if len(collection_records) != expected_count:
                    raise RetrievalError(f"record count mismatch for {name}")
                if matrix.shape != (expected_count, manifest.vector_dimension):
                    raise RetrievalError(f"vector shape mismatch for {name}")
                records[name] = tuple(collection_records)
                matrix.setflags(write=False)
                vectors[name] = matrix
        finally:
            os.close(directory_fd)
        return cls(
            manifest=manifest,
            records=records,
            vectors=vectors,
            embedder=HashingEmbedder(),
            domain=graph.domain,
        )

    def search(
        self, text: str, top_k: Mapping[str, int]
    ) -> dict[str, list[dict[str, Any]]]:
        limits = _validate_top_k(top_k)
        if self.domain == "chest":
            from .chestmas import expand_query

            text = expand_query(text)
        query = self.embedder.embed(text)
        if not query.any():
            return {name: [] for name in COLLECTIONS}

        results: dict[str, list[dict[str, Any]]] = {}
        for name in COLLECTIONS:
            limit = min(limits[name], len(self.records[name]))
            if limit == 0:
                results[name] = []
                continue
            scores = self.vectors[name] @ query
            ranked = np.argsort(-scores, kind="stable")[:limit]
            rows: list[dict[str, Any]] = []
            for row_index in ranked:
                record = self.records[name][int(row_index)]
                rows.append(
                    {
                        "id": record["id"],
                        "citation": record["citation"],
                        "title": record["title"],
                        "kind": record["kind"],
                        "source": record["source"],
                        "text": _compact_ws(record["text"])[:400],
                        "metadata": record["metadata"],
                        "score": round(float(scores[int(row_index)]), 6),
                    }
                )
            results[name] = rows
        return results


def _expected_index_version(graph: GraphSnapshot) -> str:
    if graph.domain == "chest":
        from .chestmas import ALIAS_VERSION

        return f"{INDEX_VERSION}-{ALIAS_VERSION}"
    return INDEX_VERSION


def _compact_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _char_ngrams(text: str) -> list[str]:
    compact = _compact_ws(text)
    chars = [char for char in compact if not char.isspace()]
    grams = list(chars)
    grams.extend("".join(chars[index : index + 2]) for index in range(max(0, len(chars) - 1)))
    grams.extend("".join(chars[index : index + 3]) for index in range(max(0, len(chars) - 2)))
    grams.extend(_ASCII_TOKEN_PATTERN.findall(compact.lower()))
    return grams


def _valid_sha256(value: object) -> bool:
    return isinstance(value, str) and _SHA256_PATTERN.fullmatch(value) is not None


def _open_index_directory(directory: Path) -> int:
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    directory_flag = getattr(os, "O_DIRECTORY", 0)
    flags = os.O_RDONLY | directory_flag | getattr(os, "O_CLOEXEC", 0) | nofollow
    before: os.stat_result | None = None
    if not nofollow:
        try:
            before = os.lstat(directory)
        except OSError as exc:
            raise RetrievalError("index directory is missing") from exc
        if stat.S_ISLNK(before.st_mode):
            raise RetrievalError("index directory must not be a symlink")
    try:
        directory_fd = os.open(directory, flags)
    except OSError as exc:
        raise RetrievalError("cannot securely open index directory") from exc
    try:
        opened = os.fstat(directory_fd)
        if not stat.S_ISDIR(opened.st_mode):
            raise RetrievalError("index path is not a directory")
        if before is not None and (
            before.st_dev != opened.st_dev or before.st_ino != opened.st_ino
        ):
            raise RetrievalError("index directory changed while opening")
        if os.open not in os.supports_dir_fd:
            raise RetrievalError("secure directory-relative open is unsupported")
        return directory_fd
    except BaseException:
        os.close(directory_fd)
        raise


def _read_regular_file(directory_fd: int, filename: str) -> bytes:
    if filename not in ARTIFACT_FILES | {"manifest.json"}:
        raise RetrievalError("unexpected index filename")
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    flags = (
        os.O_RDONLY
        | getattr(os, "O_CLOEXEC", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | nofollow
    )
    before: os.stat_result | None = None
    if not nofollow:
        if (
            os.stat not in os.supports_dir_fd
            or os.stat not in os.supports_follow_symlinks
        ):
            raise RetrievalError("safe no-follow file open is unsupported")
        try:
            before = os.stat(
                filename, dir_fd=directory_fd, follow_symlinks=False
            )
        except OSError as exc:
            raise RetrievalError(f"index artifact is missing: {filename}") from exc
        if stat.S_ISLNK(before.st_mode):
            raise RetrievalError(f"index artifact must not be a symlink: {filename}")
    try:
        file_fd = os.open(filename, flags, dir_fd=directory_fd)
    except (OSError, TypeError, NotImplementedError) as exc:
        raise RetrievalError(f"cannot securely open index artifact: {filename}") from exc
    try:
        opened = os.fstat(file_fd)
        if not stat.S_ISREG(opened.st_mode):
            raise RetrievalError(f"index artifact is not a regular file: {filename}")
        if before is not None and (
            before.st_dev != opened.st_dev or before.st_ino != opened.st_ino
        ):
            raise RetrievalError(f"index artifact changed while opening: {filename}")
        chunks: list[bytes] = []
        while chunk := os.read(file_fd, 1024 * 1024):
            chunks.append(chunk)
        after = os.fstat(file_fd)
        if (
            opened.st_dev != after.st_dev
            or opened.st_ino != after.st_ino
            or opened.st_size != after.st_size
            or opened.st_mtime_ns != after.st_mtime_ns
        ):
            raise RetrievalError(f"index artifact changed while reading: {filename}")
        content = b"".join(chunks)
        if len(content) != opened.st_size:
            raise RetrievalError(f"index artifact read was incomplete: {filename}")
        return content
    except RetrievalError:
        raise
    except OSError as exc:
        raise RetrievalError(f"cannot read index artifact: {filename}") from exc
    finally:
        os.close(file_fd)


def _sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise RetrievalError(f"cannot read artifact: {path.name}") from exc
    return digest.hexdigest()


def _load_kg_identity(
    kg_dir: Path,
) -> tuple[GraphSnapshot, GraphManifest, str]:
    try:
        graph = GraphSnapshot.load(kg_dir)
        manifest = GraphManifest.load(kg_dir / "manifest.json")
    except GraphSnapshotError as exc:
        raise RetrievalError("KG snapshot is unavailable or corrupt") from exc
    return graph, manifest, _sha256(kg_dir / "manifest.json")


def _build_text_unit_records(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8", newline="") as source:
            reader = csv.DictReader(source)
            if reader.fieldnames != ["id", "title", "text", "metadata"]:
                raise RetrievalError("gastro_docs.csv has an unexpected header")
            for ordinal, row in enumerate(reader, start=1):
                try:
                    metadata = json.loads(row["metadata"])
                except (TypeError, json.JSONDecodeError) as exc:
                    raise RetrievalError("document metadata is invalid JSON") from exc
                if not isinstance(metadata, dict):
                    raise RetrievalError("document metadata must be an object")
                source_name = _compact_ws(
                    str(metadata.get("book_title") or metadata.get("source_file") or "GastroMAS KG")
                )
                record_id = _compact_ws(row["id"])
                title = _compact_ws(row["title"])
                text = _compact_ws(row["text"])
                if not record_id or not title or not text:
                    raise RetrievalError("document id, title, and text must be non-empty")
                records.append(
                    {
                        "id": f"text_unit_{ordinal:06d}",
                        "citation": f"kg:text-unit:{ordinal:06d}:{record_id}",
                        "title": title,
                        "kind": "text_unit",
                        "source": source_name,
                        "text": text,
                        "metadata": metadata,
                    }
                )
    except RetrievalError:
        raise
    except (OSError, UnicodeError, csv.Error, KeyError) as exc:
        raise RetrievalError("cannot parse gastro_docs.csv") from exc
    return records


def _build_entity_records(graph: GraphSnapshot) -> list[dict[str, Any]]:
    aliases_by_node: dict[str, list[str]] = defaultdict(list)
    for alias, node_ids in graph.alias_index.items():
        for node_id in node_ids:
            aliases_by_node[node_id].append(alias)

    records: list[dict[str, Any]] = []
    for node_id, node in graph.nodes.items():
        name = _compact_ws(node["name"])
        aliases = sorted(
            {alias for alias in aliases_by_node[node_id] if alias and alias != name}
        )
        layer = _compact_ws(node["layer"])
        type_name = _compact_ws(node["type"])
        scope = _compact_ws(str(node.get("scope", "")))
        description = _compact_ws(str(node.get("description", "")))
        parts = [f"实体：{name}", f"层：{layer}", f"类型：{type_name}"]
        if aliases:
            parts.append(f"别名：{'、'.join(aliases)}")
        if scope:
            parts.append(f"范围：{scope}")
        if description:
            parts.append(f"描述：{description}")
        records.append(
            {
                "id": node_id,
                "citation": f"kg:entity:{node_id}",
                "title": name,
                "kind": "entity",
                "source": "ChestMAS KG" if graph.domain == "chest" else "GastroMAS merged KG",
                "text": "。".join(parts) + "。",
                "metadata": {
                    "node_id": node_id,
                    "layer": layer,
                    "type": type_name,
                    "scope": scope,
                    "aliases": aliases,
                },
            }
        )
    return records


def _build_community_records(graph: GraphSnapshot) -> list[dict[str, Any]]:
    evidence_by_mechanism: dict[str, set[str]] = defaultdict(set)
    decisions_by_mechanism: dict[str, set[str]] = defaultdict(set)
    for edge in graph.edges:
        source = graph.nodes[edge["source"]]
        target = graph.nodes[edge["target"]]
        if source["layer"] == "Evidence" and target["layer"] == "Mechanism":
            evidence_by_mechanism[target["node_id"]].add(source["node_id"])
        if source["layer"] == "Mechanism" and target["layer"] == "Decision":
            decisions_by_mechanism[source["node_id"]].add(target["node_id"])

    records: list[dict[str, Any]] = []
    for mechanism_id, mechanism in graph.nodes.items():
        if mechanism["layer"] != "Mechanism":
            continue
        evidence_ids = sorted(
            evidence_by_mechanism[mechanism_id],
            key=lambda node_id: (graph.nodes[node_id]["name"], node_id),
        )
        decision_ids = sorted(
            decisions_by_mechanism[mechanism_id],
            key=lambda node_id: (graph.nodes[node_id]["name"], node_id),
        )
        evidence_names = [graph.nodes[node_id]["name"] for node_id in evidence_ids]
        decision_names = [graph.nodes[node_id]["name"] for node_id in decision_ids]
        name = _compact_ws(mechanism["name"])
        parts = [f"机制：{name}"]
        if evidence_names:
            parts.append(f"相关证据：{'、'.join(evidence_names)}")
        if decision_names:
            parts.append(f"相关决策：{'、'.join(decision_names)}")
        records.append(
            {
                "id": mechanism_id,
                "citation": f"kg:community:{mechanism_id}",
                "title": name,
                "kind": "mechanism_community",
                "source": "ChestMAS KG" if graph.domain == "chest" else "GastroMAS merged KG",
                "text": "。".join(parts) + "。",
                "metadata": {
                    "mechanism_node_id": mechanism_id,
                    "evidence_node_ids": evidence_ids,
                    "decision_node_ids": decision_ids,
                },
            }
        )
    return records


def _embed_records(
    records: Sequence[dict[str, Any]], embedder: HashingEmbedder
) -> np.ndarray:
    matrix = np.empty((len(records), embedder.dimension), dtype=np.float32)
    for index, record in enumerate(records):
        matrix[index] = embedder.embed(record["text"])
    return matrix


def _temporary_path(path: Path) -> Path:
    return path.with_name(f".{path.name}.{os.getpid()}.tmp")


def _write_records(path: Path, records: Sequence[dict[str, Any]]) -> None:
    temporary = _temporary_path(path)
    try:
        with temporary.open("w", encoding="utf-8") as output:
            for record in records:
                output.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
        os.replace(temporary, path)
    except (OSError, TypeError, ValueError) as exc:
        raise RetrievalError(f"cannot write records artifact: {path.name}") from exc
    finally:
        temporary.unlink(missing_ok=True)


def _write_vectors(path: Path, vectors: np.ndarray) -> None:
    temporary = _temporary_path(path)
    try:
        with temporary.open("wb") as output:
            np.save(output, vectors, allow_pickle=False)
        os.replace(temporary, path)
    except (OSError, ValueError) as exc:
        raise RetrievalError(f"cannot write vector artifact: {path.name}") from exc
    finally:
        temporary.unlink(missing_ok=True)


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    temporary = _temporary_path(path)
    try:
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, path)
    except (OSError, TypeError, ValueError) as exc:
        raise RetrievalError(f"cannot write JSON artifact: {path.name}") from exc
    finally:
        temporary.unlink(missing_ok=True)


def _read_records(content: bytes, collection: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    citations: set[str] = set()
    try:
        text = content.decode("utf-8")
    except UnicodeError as exc:
        raise RetrievalError(f"cannot decode records for {collection}") from exc
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            raise RetrievalError(f"blank record in {collection}")
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise RetrievalError(f"invalid record JSON in {collection}") from exc
        if not isinstance(record, dict) or set(record) != RECORD_FIELDS:
            raise RetrievalError(f"invalid record schema in {collection}")
        if any(
            not isinstance(record[field], str) or not record[field]
            for field in ("id", "citation", "title", "kind", "source", "text")
        ):
            raise RetrievalError(f"empty record field in {collection}")
        if not isinstance(record["metadata"], dict):
            raise RetrievalError(f"invalid record metadata in {collection}")
        if record["citation"] in citations:
            raise RetrievalError(f"duplicate citation in {collection}")
        if "/Users/" in json.dumps(record, ensure_ascii=False):
            raise RetrievalError(f"machine path leaked into {collection}")
        citations.add(record["citation"])
        records.append(record)
    return records


def _read_vectors(content: bytes, collection: str) -> np.ndarray:
    try:
        matrix = np.load(io.BytesIO(content), allow_pickle=False)
    except (OSError, ValueError, TypeError) as exc:
        raise RetrievalError(f"cannot load vectors for {collection}") from exc
    if not isinstance(matrix, np.ndarray) or matrix.dtype != np.float32 or matrix.ndim != 2:
        raise RetrievalError(f"invalid vector array for {collection}")
    if not np.isfinite(matrix).all():
        raise RetrievalError(f"non-finite vectors in {collection}")
    if matrix.shape[0] and not np.allclose(
        np.linalg.norm(matrix, axis=1), 1.0, rtol=1e-5, atol=1e-5
    ):
        raise RetrievalError(f"vectors are not normalized in {collection}")
    return matrix


def _validate_top_k(top_k: Mapping[str, int]) -> dict[str, int]:
    if not isinstance(top_k, Mapping):
        raise ValueError("top_k must be a mapping")
    unknown = set(top_k) - set(COLLECTIONS)
    if unknown:
        raise ValueError("top_k contains an unknown collection")
    defaults = {"text_units": 5, "entities": 5, "communities": 2}
    limits: dict[str, int] = {}
    for name in COLLECTIONS:
        value = top_k.get(name, defaults[name])
        if type(value) is not int or value < 0:
            raise ValueError("top_k values must be non-negative integers")
        limits[name] = value
    return limits
