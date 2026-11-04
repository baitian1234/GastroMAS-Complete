from __future__ import annotations

import csv
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from gastromas_api.agent.graph import GraphSnapshot
from gastromas_api.agent.retrieval import KnowledgeIndex
from gastromas_api.inference.engine import InferenceEngine
from gastromas_api.inference.models import (
    CrossLayerRequest,
    ExpandRequest,
    InferenceError,
    MapEvidenceRequest,
    MutationRequest,
    RunQuery,
)
from gastromas_api.inference.store import RunStore


@pytest.fixture
def engine(tmp_path: Path) -> InferenceEngine:
    kg = tmp_path / "kg"
    kg.mkdir()
    specs = [
        ("e_cough", "cough", "Evidence", "Symptom", ["咳嗽"]),
        ("e_fever", "fever", "Evidence", "Symptom", ["发热"]),
        (
            "e_air",
            "air bronchogram",
            "Evidence",
            "RadiographicFinding",
            ["空气支气管征"],
        ),
        ("m_air", "air-space filling state", "Mechanism", "AirspaceFillingState", []),
        ("d_pneumonia", "pneumonia", "Decision", "Diagnosis", ["肺炎"]),
        ("d_ct", "CT chest", "Decision", "RecommendedExam", []),
    ]
    nodes = [
        dict(
            node_id=i,
            name=n,
            layer=l,
            type=t,
            aliases=a,
            description=n,
            scope="pulmonary",
            confidence="medium",
            source_record_count=1,
            source_records=["book_1"],
        )
        for i, n, l, t, a in specs
    ]
    edges = [
        dict(
            source=s,
            target=t,
            relation=r,
            weight=0.7,
            confidence="medium",
            count=1,
            evidence_text="Synthetic textbook support.",
            evidence_texts=["Synthetic textbook support."],
            source_records=["book_1"],
        )
        for s, t, r in [
            ("e_cough", "m_air", "SUPPORTS"),
            ("e_fever", "m_air", "SUPPORTS"),
            ("e_air", "m_air", "SUPPORTS"),
            ("m_air", "d_pneumonia", "POINTS_TO"),
            ("m_air", "d_ct", "REQUIRES_EXAM"),
        ]
    ]
    for name, rows in [("nodes", nodes), ("edges", edges)]:
        (kg / f"{name}.jsonl").write_text("".join(json.dumps(x) + "\n" for x in rows))
    (kg / "node_index.json").write_text(
        json.dumps(
            {
                alias: [n["node_id"]]
                for n in nodes
                for alias in [n["name"], *n["aliases"]]
            }
        )
    )
    (kg / "graph_summary.json").write_text(
        json.dumps(dict(node_count=6, edge_count=5, document_count=1))
    )
    with (kg / "gastro_docs.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["id", "title", "text", "metadata"])
        w.writeheader()
        w.writerow(
            dict(
                id="book_1",
                title="Synthetic chest textbook",
                text="Synthetic textbook support.",
                metadata=json.dumps(
                    dict(
                        record_id="book_1",
                        book_title="Synthetic textbook",
                        chapter="Air space",
                        page_start=1,
                        page_end=1,
                        source_file="synthetic.pdf",
                    )
                ),
            )
        )
    names = [
        "nodes.jsonl",
        "edges.jsonl",
        "node_index.json",
        "graph_summary.json",
        "gastro_docs.csv",
    ]
    (kg / "manifest.json").write_text(
        json.dumps(
            dict(
                manifest_version=1,
                version="chest-test-v1",
                domain="chest",
                counts=dict(nodes=6, edges=5, documents=1),
                sha256={
                    n: hashlib.sha256((kg / n).read_bytes()).hexdigest() for n in names
                },
            )
        )
    )
    return InferenceEngine(
        graph=GraphSnapshot.load(kg),
        index=KnowledgeIndex.build(kg, tmp_path / "index"),
        store=RunStore(tmp_path / "runs.sqlite3"),
        mode="kg_only",
    )


def mapping(**changes):
    data = dict(
        request_id="map-1",
        case_id="synthetic-1",
        kg_version="chest-test-v1",
        case_text="咳嗽，胸片示空气支气管征，无发热。",
        evidence=[
            dict(
                evidence_id="obs-cough",
                name="咳嗽",
                source_span="咳嗽",
                source_id="text-1",
                polarity="positive",
            ),
            dict(
                evidence_id="obs-air",
                name="空气支气管征",
                source_span="空气支气管征",
                source_id="text-1",
                polarity="positive",
            ),
            dict(
                evidence_id="obs-fever",
                name="发热",
                source_span="无发热",
                source_id="text-1",
                polarity="negative",
            ),
        ],
    )
    data.update(changes)
    return MapEvidenceRequest(**data)


def query(run):
    return RunQuery(run_id=run.run_id, kg_version=run.kg_version)


def step(engine, run, source, target, **changes):
    data = dict(
        run_id=run.run_id,
        kg_version=run.kg_version,
        expected_revision=run.revision,
        request_id=f"{source}-{run.revision}",
        source_layer=source,
        target_layer=target,
    )
    data.update(changes)
    return engine.infer(CrossLayerRequest(**data))


def test_two_stage_run_retains_observed_evidence_and_full_paths(engine):
    run = engine.map_evidence(mapping())
    assert run.revision == 1 and run.round_number == 1
    assert {x.node_id for x in run.mapped_evidence} == {"e_cough", "e_air", "e_fever"}
    assert (
        next(x for x in run.mapped_evidence if x.node_id == "e_fever").polarity
        == "negative"
    )
    context = engine.expand(
        ExpandRequest(
            **query(run).model_dump(), source_layer="Evidence", target_layer="Mechanism"
        )
    )
    assert context.target_layer == "Mechanism" and all(
        n.layer == "Mechanism" for n in context.nodes
    )
    assert context.retrieved_knowledge
    assert context.retrieved_knowledge[0].record_id == "book_1"
    assert context.retrieved_knowledge[0].snippet == "Synthetic textbook support."
    assert (
        engine.get_run(query(run)).revision == 1
    )  # graph query does not execute inference
    mechanism = step(engine, run, "Evidence", "Mechanism")
    assert mechanism.mechanism_stage.results[0].status == "inferred_hypothesis"
    assert "obs-fever" in mechanism.mechanism_stage.results[0].conflicting_evidence_ids
    decision = step(engine, mechanism, "Mechanism", "Decision")
    assert {x.node_id for x in decision.decision_stage.results} == {
        "d_pneumonia",
        "d_ct",
    }
    assert all(len(p.node_ids) == 3 for p in decision.decision_stage.paths)
    assert all(
        p.evidence_ids and p.source_references for p in decision.decision_stage.paths
    )
    reviewed = engine.review(
        MutationRequest(
            **query(decision).model_dump(),
            expected_revision=decision.revision,
            request_id="review-1",
        )
    )
    assert (
        not reviewed.review.can_conclude
    )  # graph-only candidates never claim diagnosis
    verification = engine.verify(query(reviewed))
    assert verification.structural_support_valid and verification.sources_resolved
    assert not verification.clinical_correctness_verified
    assert engine.need_more_info(query(reviewed)).needs_clinician_review


def test_no_decision_before_mechanism_and_no_cross_version_state(engine):
    run = engine.map_evidence(mapping())
    with pytest.raises(InferenceError, match="STAGE_ORDER_INVALID"):
        step(engine, run, "Mechanism", "Decision")
    with pytest.raises(InferenceError, match="KG_VERSION_MISMATCH"):
        engine.get_run(RunQuery(run_id=run.run_id, kg_version="different"))


def test_same_request_replays_result_but_changed_body_conflicts(engine):
    run = engine.map_evidence(mapping())
    assert engine.map_evidence(mapping()) == run
    with pytest.raises(InferenceError, match="IDEMPOTENCY_CONFLICT"):
        engine.map_evidence(
            mapping(case_text="咳嗽，胸片示空气支气管征，无发热。额外信息")
        )
    first = step(engine, run, "Evidence", "Mechanism", request_id="same-step")
    assert step(engine, run, "Evidence", "Mechanism", request_id="same-step") == first


def test_stale_revision_rejected_and_rerun_invalidates_downstream(engine):
    run = engine.map_evidence(mapping())
    mechanism = step(engine, run, "Evidence", "Mechanism")
    decision = step(engine, mechanism, "Mechanism", "Decision")
    with pytest.raises(InferenceError, match="REVISION_CONFLICT"):
        step(engine, run, "Evidence", "Mechanism", request_id="stale")
    revised = step(engine, decision, "Evidence", "Mechanism", feedback=["复核阴性证据"])
    assert revised.decision_stage is None and revised.review is None
    assert revised.mechanism_stage.input_revision == decision.revision


def test_followup_creates_new_round_and_cannot_mix_cases(engine):
    first = engine.map_evidence(mapping())
    step(engine, first, "Evidence", "Mechanism")
    next_run = engine.map_evidence(
        mapping(request_id="map-2", parent_run_id=first.run_id)
    )
    assert next_run.round_number == 2 and next_run.run_id != first.run_id
    assert next_run.mechanism_stage is None
    assert engine.get_run(query(first)).mechanism_stage is not None
    with pytest.raises(InferenceError, match="CASE_ID_MISMATCH"):
        engine.map_evidence(
            mapping(
                request_id="bad-parent", case_id="other", parent_run_id=first.run_id
            )
        )


def test_unmapped_evidence_is_retained_and_fabricated_source_span_is_rejected(engine):
    req = mapping(
        case_text="xyzzy",
        evidence=[
            dict(
                evidence_id="other",
                name="xyzzy",
                source_span="xyzzy",
                source_id="s",
                polarity="positive",
            )
        ],
    )
    run = engine.map_evidence(req)
    assert not run.mapped_evidence and run.unmapped_evidence_ids == ["other"]
    with pytest.raises(InferenceError, match="EVIDENCE_SOURCE_MISMATCH"):
        engine.map_evidence(mapping(request_id="invalid-span", case_text="xyzzy"))


def test_explicit_positive_cannot_override_negated_original(engine):
    req = mapping(
        case_text="无发热",
        evidence=[
            dict(
                evidence_id="fever",
                name="fever",
                source_span="无发热",
                source_id="s",
                polarity="positive",
            )
        ],
    )
    with pytest.raises(InferenceError, match="EVIDENCE_POLARITY_CONFLICT"):
        engine.map_evidence(req)


def test_actor_scope_and_restart_persistence(engine):
    run = engine.map_evidence(mapping(), actor="tenant-a")
    with pytest.raises(InferenceError, match="RUN_NOT_FOUND"):
        engine.get_run(query(run), actor="tenant-b")
    reopened = InferenceEngine(
        graph=engine.graph,
        index=engine.index,
        store=RunStore(engine.store.path),
        mode="kg_only",
    )
    assert reopened.get_run(query(run), actor="tenant-a") == run


def test_concurrent_mutations_do_not_overwrite_newer_stage(engine):
    run = engine.map_evidence(mapping())

    def invoke(n):
        try:
            return step(
                engine, run, "Evidence", "Mechanism", request_id=f"parallel-{n}"
            ).revision
        except InferenceError as e:
            return e.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(invoke, [1, 2]))
    assert sorted(map(str, outcomes)) == ["2", "REVISION_CONFLICT"]
    assert engine.get_run(query(run)).revision == 2


def test_agents_mode_requires_provider_without_silent_fallback(engine):
    engine.mode = "agents"
    run = engine.map_evidence(mapping())
    with pytest.raises(InferenceError, match="MODEL_PROVIDER_NOT_CONFIGURED"):
        step(engine, run, "Evidence", "Mechanism")
    assert engine.get_run(query(run)).mechanism_stage is None


def test_model_cannot_invent_graph_or_observed_evidence_references(engine):
    class BadProvider:
        provider_name = "fixture-provider"
        model = "fixture-model"

        def complete_typed(self, **kwargs):
            return {
                "results": [
                    dict(
                        node_id="m_air",
                        score=0.8,
                        supporting_evidence_ids=["fabricated"],
                        conflicting_evidence_ids=[],
                        reason="unsupported",
                    )
                ],
                "uncertainties": [],
            }

    engine.mode = "agents"
    engine.provider = BadProvider()
    run = engine.map_evidence(mapping())
    with pytest.raises(InferenceError, match="MODEL_SUPPORT_INVALID"):
        step(engine, run, "Evidence", "Mechanism")
    assert engine.get_run(query(run)).revision == 1


def test_cropped_source_span_cannot_hide_negation_or_uncertainty(engine):
    for i, text in enumerate(["无发热。", "不能排除发热。", "发热不能排除。"]):
        req = mapping(
            request_id=f"cropped-{i}",
            case_id=f"cropped-{i}",
            case_text=text,
            evidence=[
                dict(
                    evidence_id="fever",
                    name="fever",
                    source_span="发热",
                    source_id="s",
                    polarity="positive",
                )
            ],
        )
        with pytest.raises(InferenceError, match="EVIDENCE_POLARITY_CONFLICT"):
            engine.map_evidence(req)


def test_non_symptom_negation_does_not_negate_observed_finding(engine):
    req = mapping(
        case_text="患者无明显诱因出现咳嗽。",
        evidence=[
            dict(
                evidence_id="cough",
                name="cough",
                source_span="咳嗽",
                source_id="s",
                polarity="positive",
            )
        ],
    )
    run = engine.map_evidence(req)
    assert run.mapped_evidence[0].polarity == "positive"


def test_caller_cannot_invent_negative_polarity_from_positive_original(engine):
    req = mapping(
        case_text="患者有咳嗽。",
        evidence=[
            dict(
                evidence_id="cough",
                name="cough",
                source_span="咳嗽",
                source_id="s",
                polarity="negative",
            )
        ],
    )
    with pytest.raises(InferenceError, match="EVIDENCE_POLARITY_CONFLICT"):
        engine.map_evidence(req)


def test_comma_does_not_end_a_negative_finding_list(engine):
    req = mapping(
        case_text="未见咳嗽，发热。",
        evidence=[
            dict(
                evidence_id="fever",
                name="fever",
                source_span="发热",
                source_id="s",
                polarity="positive",
            )
        ],
    )
    with pytest.raises(InferenceError, match="EVIDENCE_POLARITY_CONFLICT"):
        engine.map_evidence(req)
    req = mapping(
        case_text="无发热，有咳嗽。",
        evidence=[
            dict(
                evidence_id="cough",
                name="cough",
                source_span="咳嗽",
                source_id="s",
                polarity="positive",
            )
        ],
    )
    assert engine.map_evidence(req).mapped_evidence[0].polarity == "positive"


def test_original_whitespace_and_explicit_source_offsets_are_preserved(engine):
    req = mapping(
        case_text="  咳嗽。",
        evidence=[
            dict(
                evidence_id="cough",
                name="cough",
                source_span="咳嗽",
                source_start=2,
                source_end=4,
                source_id="s",
                polarity="positive",
            )
        ],
    )
    run = engine.map_evidence(req)
    assert run.case_text == "  咳嗽。" and run.observations[0].source_start == 2


def test_unregistered_image_provenance_is_rejected(engine):
    req = mapping(
        case_text="空气支气管征",
        evidence=[
            dict(
                evidence_id="image-1",
                name="air bronchogram",
                source_span="空气支气管征",
                source_id="never-uploaded",
                source_type="image",
                model_version="invented-version",
                polarity="positive",
            )
        ],
    )
    with pytest.raises(InferenceError, match="IMAGE_SOURCE_UNVERIFIED"):
        engine.map_evidence(req)


def test_model_omission_does_not_drop_independent_negative_evidence(engine):
    class Provider:
        provider_name = "fixture-provider"
        model = "fixture-model"

        def complete_typed(self, **kwargs):
            return {
                "results": [
                    dict(
                        node_id="m_air",
                        score=0.7,
                        supporting_evidence_ids=["obs-cough"],
                        conflicting_evidence_ids=[],
                        reason="candidate",
                    )
                ],
                "uncertainties": [],
            }

    engine.provider = Provider()
    engine.mode = "agents"
    run = engine.map_evidence(mapping())
    result = step(engine, run, "Evidence", "Mechanism")
    assert "obs-fever" in result.mechanism_stage.results[0].conflicting_evidence_ids
    engine.mode = "kg_only"
    decision = step(engine, result, "Mechanism", "Decision")
    assert all(
        "obs-fever" in r.conflicting_evidence_ids
        for r in decision.decision_stage.results
    )


def test_claim_uses_the_actual_claimed_snapshot_not_an_earlier_read(
    engine, monkeypatch
):
    run = step(engine, engine.map_evidence(mapping()), "Evidence", "Mechanism")
    original_claim = engine.store.claim

    def concurrent_change(*args, **kwargs):
        changed = engine.store.get(run.run_id, "nexent")
        changed.mechanism_stage.results = []
        changed.mechanism_stage.paths = []
        changed.revision = 3
        with engine.store._db(write=True) as db:
            db.execute(
                "UPDATE inference_runs SET state=?, revision=3 WHERE run_id=?",
                (changed.model_dump_json(), run.run_id),
            )
        return original_claim(*args, **kwargs)

    monkeypatch.setattr(engine.store, "claim", concurrent_change)
    result = step(engine, run, "Mechanism", "Decision", expected_revision=3)
    assert result.revision == 4
    assert result.mechanism_stage.results == []
    assert result.decision_stage.results == []


def test_model_candidate_view_excludes_targets_without_positive_support(engine):
    class EnumeratingProvider:
        provider_name = "candidate-enumerator"
        model = "synthetic-model"

        def complete_typed(self, **kwargs):
            payload = kwargs["payload"]
            choices = payload.get("candidate_constraints", payload["context"]["nodes"])
            results = []
            for node in choices:
                paths = [
                    p
                    for p in payload["context"]["paths"]
                    if p["node_ids"][-1] == node["node_id"]
                ]
                results.append(
                    {
                        "node_id": node["node_id"],
                        "score": 0.1,
                        "supporting_evidence_ids": sorted(
                            {
                                eid
                                for p in paths
                                if p["effect"] == "supports"
                                for eid in p["evidence_ids"]
                            }
                        ),
                        "conflicting_evidence_ids": sorted(
                            {
                                eid
                                for p in paths
                                if p["effect"] == "opposes"
                                for eid in p["evidence_ids"]
                            }
                        ),
                        "reason": "Enumerated a supplied candidate.",
                    }
                )
            return {"results": results, "uncertainties": []}

    engine.mode = "agents"
    engine.provider = EnumeratingProvider()
    run = engine.map_evidence(
        mapping(
            case_text="无发热。",
            evidence=[
                {
                    "evidence_id": "obs-fever",
                    "name": "fever",
                    "source_span": "无发热",
                    "source_id": "text-1",
                    "polarity": "negative",
                }
            ],
        )
    )
    context = engine.expand(
        ExpandRequest(
            **query(run).model_dump(), source_layer="Evidence", target_layer="Mechanism"
        )
    )
    assert [n.node_id for n in context.nodes] == ["m_air"]
    assert all(p.effect == "opposes" for p in context.paths)
    result = step(engine, run, "Evidence", "Mechanism")
    assert result.mechanism_stage.results == []
    assert result.mechanism_stage.uncertainties
