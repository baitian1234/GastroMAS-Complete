from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

import pytest

from gastromas_api.agent.retrieval import (
    HashingEmbedder,
    KnowledgeIndex,
    RetrievalError,
)
from gastromas_api.agent import retrieval as retrieval_module

import numpy as np


INDEX_ARTIFACTS = {
    "text_units.records.jsonl",
    "text_units.vectors.npy",
    "entities.records.jsonl",
    "entities.vectors.npy",
    "communities.records.jsonl",
    "communities.vectors.npy",
}


@pytest.fixture(scope="session")
def kg_dir() -> Path:
    return Path(__file__).resolve().parents[1] / "data" / "kg"


@pytest.fixture(scope="session")
def built_index_dir(tmp_path_factory: pytest.TempPathFactory, kg_dir: Path) -> Path:
    index_dir = tmp_path_factory.mktemp("real-knowledge-index") / "index"
    KnowledgeIndex.build(kg_dir, index_dir)
    return index_dir


@pytest.fixture(scope="session")
def built_index(built_index_dir: Path, kg_dir: Path) -> KnowledgeIndex:
    return KnowledgeIndex.load(built_index_dir, kg_dir)


def copy_index(source: Path, destination: Path) -> Path:
    shutil.copytree(source, destination)
    return destination


def read_manifest(directory: Path) -> dict[str, object]:
    return json.loads((directory / "manifest.json").read_text(encoding="utf-8"))


def write_manifest(directory: Path, manifest: dict[str, object]) -> None:
    (directory / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def refresh_artifact_hash(directory: Path, filename: str) -> None:
    manifest = read_manifest(directory)
    artifacts = manifest["artifacts"]
    assert isinstance(artifacts, dict)
    entry = artifacts[filename]
    assert isinstance(entry, dict)
    entry["sha256"] = hashlib.sha256((directory / filename).read_bytes()).hexdigest()
    write_manifest(directory, manifest)


def test_hashing_embedder_is_deterministic_normalized_and_has_stable_identity() -> None:
    embedder = HashingEmbedder()

    first = embedder.embed("黑便伴头晕，血红蛋白 Hb-70")
    second = embedder.embed("黑便伴头晕，血红蛋白 Hb-70")

    assert embedder.dimension == 1536
    assert embedder.fingerprint == "blake2b-char-ngram-v1"
    assert first.shape == (1536,)
    assert str(first.dtype) == "float32"
    assert first.tobytes() == second.tobytes()
    assert float(first @ first) == pytest.approx(1.0, abs=1e-6)


def test_hashing_embedder_and_search_handle_empty_text(built_index: KnowledgeIndex) -> None:
    vector = HashingEmbedder().embed(" \n\t ")
    result = built_index.search(
        " \n\t ", {"text_units": 5, "entities": 5, "communities": 2}
    )

    assert not vector.any()
    assert result == {"text_units": [], "entities": [], "communities": []}


def test_index_uses_one_embedder_space_and_returns_stable_citations(
    built_index: KnowledgeIndex,
) -> None:
    top_k = {"text_units": 5, "entities": 5, "communities": 2}

    first = built_index.search("黑便伴头晕，血红蛋白下降", top_k)
    second = built_index.search("黑便伴头晕，血红蛋白下降", top_k)

    assert first == second
    assert {key: len(rows) for key, rows in first.items()} == {
        "text_units": 5,
        "entities": 5,
        "communities": 2,
    }
    for rows in first.values():
        assert all(
            {"id", "citation", "title", "kind", "source", "text", "metadata", "score"}
            == set(row)
            for row in rows
        )
        assert all(row["citation"] and row["title"] and row["text"] for row in rows)
        assert all(isinstance(row["score"], float) for row in rows)
        assert [row["score"] for row in rows] == sorted(
            (row["score"] for row in rows), reverse=True
        )
    assert "/Users/" not in json.dumps(first, ensure_ascii=False)


def test_real_build_manifest_has_exact_counts_and_all_artifact_hashes(
    built_index: KnowledgeIndex, built_index_dir: Path
) -> None:
    manifest = built_index.manifest

    assert manifest.embedder == "blake2b-char-ngram-v1"
    assert manifest.vector_dimension == 1536
    assert manifest.kg_version == "local-pediatric-merged-v1"
    assert manifest.counts == {
        "text_units": 2591,
        "entities": 348,
        "communities": 37,
    }
    assert set(manifest.artifact_hashes) == INDEX_ARTIFACTS
    assert all(
        hashlib.sha256((built_index_dir / filename).read_bytes()).hexdigest() == digest
        for filename, digest in manifest.artifact_hashes.items()
    )
    assert "/Users/" not in (built_index_dir / "manifest.json").read_text(
        encoding="utf-8"
    )


@pytest.mark.parametrize("create_directory", [False, True])
def test_missing_or_empty_index_is_not_ready(
    tmp_path: Path, kg_dir: Path, create_directory: bool
) -> None:
    index_dir = tmp_path / "missing-or-empty"
    if create_directory:
        index_dir.mkdir()

    with pytest.raises(RetrievalError, match="RAG_UNAVAILABLE"):
        KnowledgeIndex.load(index_dir, kg_dir)


def test_missing_index_artifact_is_not_ready(
    tmp_path: Path, kg_dir: Path, built_index_dir: Path
) -> None:
    index_dir = copy_index(built_index_dir, tmp_path / "index")
    (index_dir / "entities.records.jsonl").unlink()

    with pytest.raises(RetrievalError, match="RAG_UNAVAILABLE"):
        KnowledgeIndex.load(index_dir, kg_dir)


def test_index_built_for_an_old_kg_is_not_ready(
    tmp_path: Path, kg_dir: Path, built_index_dir: Path
) -> None:
    stale_kg = tmp_path / "stale-kg"
    shutil.copytree(kg_dir, stale_kg)
    kg_manifest = json.loads((stale_kg / "manifest.json").read_text(encoding="utf-8"))
    kg_manifest["version"] = "different-kg-version"
    (stale_kg / "manifest.json").write_text(
        json.dumps(kg_manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(RetrievalError, match="RAG_UNAVAILABLE"):
        KnowledgeIndex.load(built_index_dir, stale_kg)


@pytest.mark.parametrize(
    ("field", "value"),
    [("embedder", "unknown-embedder"), ("vector_dimension", 1535)],
)
def test_embedder_fingerprint_or_dimension_mismatch_is_not_ready(
    tmp_path: Path,
    kg_dir: Path,
    built_index_dir: Path,
    field: str,
    value: object,
) -> None:
    index_dir = copy_index(built_index_dir, tmp_path / "index")
    manifest = read_manifest(index_dir)
    manifest[field] = value
    write_manifest(index_dir, manifest)

    with pytest.raises(RetrievalError, match="RAG_UNAVAILABLE"):
        KnowledgeIndex.load(index_dir, kg_dir)


def test_manifest_count_mismatch_is_not_ready(
    tmp_path: Path, kg_dir: Path, built_index_dir: Path
) -> None:
    index_dir = copy_index(built_index_dir, tmp_path / "index")
    manifest = read_manifest(index_dir)
    counts = manifest["counts"]
    assert isinstance(counts, dict)
    counts["entities"] = 347
    write_manifest(index_dir, manifest)

    with pytest.raises(RetrievalError, match="RAG_UNAVAILABLE"):
        KnowledgeIndex.load(index_dir, kg_dir)


def test_artifact_hash_mismatch_is_not_ready(
    tmp_path: Path, kg_dir: Path, built_index_dir: Path
) -> None:
    index_dir = copy_index(built_index_dir, tmp_path / "index")
    with (index_dir / "communities.records.jsonl").open("a", encoding="utf-8") as output:
        output.write("{}\n")

    with pytest.raises(RetrievalError, match="RAG_UNAVAILABLE"):
        KnowledgeIndex.load(index_dir, kg_dir)


def test_object_or_corrupt_array_is_rejected_without_pickle(
    tmp_path: Path, kg_dir: Path, built_index_dir: Path
) -> None:
    index_dir = copy_index(built_index_dir, tmp_path / "index")
    vectors_path = index_dir / "entities.vectors.npy"
    with vectors_path.open("wb") as output:
        np.save(output, np.asarray([{"unsafe": True}], dtype=object), allow_pickle=True)
    refresh_artifact_hash(index_dir, "entities.vectors.npy")

    with pytest.raises(RetrievalError, match="RAG_UNAVAILABLE"):
        KnowledgeIndex.load(index_dir, kg_dir)


def test_corrupt_records_are_not_ready_even_with_refreshed_hash(
    tmp_path: Path, kg_dir: Path, built_index_dir: Path
) -> None:
    index_dir = copy_index(built_index_dir, tmp_path / "index")
    records_path = index_dir / "text_units.records.jsonl"
    records_path.write_text("not-json\n", encoding="utf-8")
    refresh_artifact_hash(index_dir, "text_units.records.jsonl")

    with pytest.raises(RetrievalError, match="RAG_UNAVAILABLE"):
        KnowledgeIndex.load(index_dir, kg_dir)


def test_top_k_zero_caps_and_negative_boundaries(built_index: KnowledgeIndex) -> None:
    result = built_index.search(
        "腹痛伴发热", {"text_units": 1, "entities": 0, "communities": 999}
    )

    assert len(result["text_units"]) == 1
    assert result["entities"] == []
    assert len(result["communities"]) == built_index.manifest.counts["communities"]
    with pytest.raises(ValueError, match="top_k"):
        built_index.search(
            "腹痛", {"text_units": -1, "entities": 1, "communities": 1}
        )


def test_symlinked_index_directory_is_not_ready(
    tmp_path: Path, kg_dir: Path, built_index_dir: Path
) -> None:
    index_link = tmp_path / "index-link"
    index_link.symlink_to(built_index_dir, target_is_directory=True)

    with pytest.raises(RetrievalError, match="RAG_UNAVAILABLE"):
        KnowledgeIndex.load(index_link, kg_dir)


@pytest.mark.parametrize(
    "filename", ["manifest.json", "entities.records.jsonl"]
)
def test_symlinked_manifest_or_artifact_is_not_ready(
    tmp_path: Path, kg_dir: Path, built_index_dir: Path, filename: str
) -> None:
    index_dir = copy_index(built_index_dir, tmp_path / "index")
    destination = index_dir / filename
    destination.unlink()
    destination.symlink_to(built_index_dir / filename)

    with pytest.raises(RetrievalError, match="RAG_UNAVAILABLE"):
        KnowledgeIndex.load(index_dir, kg_dir)


def test_pathname_swap_after_hash_never_parses_unverified_record_bytes(
    tmp_path: Path,
    kg_dir: Path,
    built_index_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    index_dir = copy_index(built_index_dir, tmp_path / "index")
    records_path = index_dir / "entities.records.jsonl"
    records = [
        json.loads(line)
        for line in records_path.read_text(encoding="utf-8").splitlines()
    ]
    original_title = records[0]["title"]
    records[0]["title"] = "UNVERIFIED_PATHNAME_SWAP"
    replacement = tmp_path / "replacement.records.jsonl"
    replacement.write_text(
        "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in records),
        encoding="utf-8",
    )

    original_read_records = retrieval_module._read_records
    swapped = False

    def swap_before_parse(source: object, collection: str) -> list[dict[str, object]]:
        nonlocal swapped
        if collection == "entities" and not swapped:
            os.replace(replacement, records_path)
            swapped = True
        return original_read_records(source, collection)  # type: ignore[arg-type]

    monkeypatch.setattr(retrieval_module, "_read_records", swap_before_parse)

    loaded = KnowledgeIndex.load(index_dir, kg_dir)

    assert swapped is True
    assert loaded.records["entities"][0]["title"] == original_title
    assert loaded.records["entities"][0]["title"] != "UNVERIFIED_PATHNAME_SWAP"


def test_each_manifest_and_artifact_is_safely_read_once(
    kg_dir: Path,
    built_index_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    safe_read = getattr(retrieval_module, "_read_regular_file", None)
    assert safe_read is not None
    opened: dict[str, int] = {}

    def counted_read(directory_fd: int, filename: str) -> bytes:
        opened[filename] = opened.get(filename, 0) + 1
        return safe_read(directory_fd, filename)

    monkeypatch.setattr(retrieval_module, "_read_regular_file", counted_read)

    KnowledgeIndex.load(built_index_dir, kg_dir)

    assert opened == {
        filename: 1 for filename in INDEX_ARTIFACTS | {"manifest.json"}
    }
