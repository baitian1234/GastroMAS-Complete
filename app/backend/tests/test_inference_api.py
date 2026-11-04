from __future__ import annotations

from fastapi.testclient import TestClient
import pytest

from gastromas_api.inference.api import create_app
from test_inference_engine import engine, mapping

KEY = "local-test-key-with-more-than-32-characters"


@pytest.fixture
def client(engine):
    with TestClient(create_app(engine=engine, api_key=KEY)) as client:
        yield client


def post(client, path, data, **kwargs):
    return client.post(
        "/api/v1/" + path, json=data, headers={"X-API-Key": KEY}, **kwargs
    )


def test_api_auth_and_errors_do_not_echo_clinical_body_or_key(client):
    r = client.post(
        "/api/v1/graph-engine/map-evidence-nodes", json=mapping().model_dump()
    )
    assert r.status_code == 401
    invalid = mapping().model_dump()
    invalid["extra_secret"] = KEY
    r = post(client, "graph-engine/map-evidence-nodes", invalid)
    assert r.status_code == 422 and KEY not in r.text and "咳嗽" not in r.text


def test_all_ten_tools_have_unique_operation_ids_and_four_export_groups(client):
    schema = client.get("/openapi.json").json()
    operations = {
        op["operationId"]
        for path in schema["paths"].values()
        for method, op in path.items()
        if method == "post"
    }
    assert operations == {
        "extract_text",
        "infer_images",
        "map_evidence_nodes",
        "expand_reasoning_paths",
        "infer_cross_layer",
        "get_case_run",
        "critic_review",
        "verify_support",
        "need_more_info",
        "get_missing_info",
    }
    for group, count in [
        ("case-data", 2),
        ("graph-engine", 2),
        ("cross-layer-reasoning", 1),
        ("critic-verification", 5),
    ]:
        spec = client.get(f"/openapi/{group}.json").json()
        assert spec["openapi"].startswith("3.")
        assert len(spec["paths"]) == count
        assert all(
            op["security"] for route in spec["paths"].values() for op in route.values()
        )


def test_http_full_round_and_followup_with_structured_outputs(client):
    extracted = post(
        client,
        "case-data/extract-text",
        dict(source_id="synthetic-text", text=mapping().case_text),
    )
    assert extracted.status_code == 200 and extracted.json()["segments"]
    mapped = post(client, "graph-engine/map-evidence-nodes", mapping().model_dump())
    assert mapped.status_code == 200
    run = mapped.json()
    for src, dst in [("Evidence", "Mechanism"), ("Mechanism", "Decision")]:
        context = post(
            client,
            "graph-engine/expand-reasoning-paths",
            dict(
                run_id=run["run_id"],
                kg_version=run["kg_version"],
                source_layer=src,
                target_layer=dst,
            ),
        )
        assert context.status_code == 200 and context.json()["paths"]
        r = post(
            client,
            "cross-layer-reasoning/infer-cross-layer",
            dict(
                run_id=run["run_id"],
                kg_version=run["kg_version"],
                source_layer=src,
                target_layer=dst,
                expected_revision=run["revision"],
                request_id=f"api-{src}",
            ),
        )
        assert r.status_code == 200, r.text
        run = r.json()
    r = post(
        client,
        "critic-verification/critic-review",
        dict(
            run_id=run["run_id"],
            kg_version=run["kg_version"],
            expected_revision=run["revision"],
            request_id="api-review",
        ),
    )
    assert r.status_code == 200 and not r.json()["review"]["can_conclude"]
    for tool in [
        "get-case-run",
        "verify-support",
        "need-more-info",
        "get-missing-info",
    ]:
        r = post(
            client,
            "critic-verification/" + tool,
            dict(run_id=run["run_id"], kg_version=run["kg_version"]),
        )
        assert r.status_code == 200, r.text
    followup = mapping(request_id="api-followup", parent_run_id=run["run_id"])
    r = post(client, "graph-engine/map-evidence-nodes", followup.model_dump())
    assert r.status_code == 200 and r.json()["round_number"] == 2
    assert r.json()["mechanism_stage"] is None


def test_unconfigured_image_model_is_explicit_not_fabricated(client, monkeypatch):
    monkeypatch.delenv("INFERENCE_IMAGE_ENABLED", raising=False)
    import base64

    # Valid minimum PNG signature; real adapter reports configuration before model invocation.
    r = post(
        client,
        "case-data/infer-images",
        dict(
            source_id="synthetic-image",
            image_base64=base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"x" * 20).decode(),
        ),
    )
    assert r.status_code in {422, 503}
    assert "findings" not in r.json()


def test_health_reports_knowledge_mode_and_no_clinical_results(client):
    r = client.get("/health/ready")
    assert r.status_code == 200
    assert r.json()["kg_version"] == "chest-test-v1"
    assert r.json()["mode"] == "kg_only"


def test_cross_layer_jump_and_stale_version_rejected(client):
    r = post(
        client,
        "cross-layer-reasoning/infer-cross-layer",
        dict(
            run_id="unknown",
            kg_version="chest-test-v1",
            request_id="jump",
            expected_revision=1,
            source_layer="Evidence",
            target_layer="Decision",
        ),
    )
    assert r.status_code == 422
    req = mapping().model_dump()
    req["kg_version"] = "old"
    assert post(client, "graph-engine/map-evidence-nodes", req).status_code == 409


def test_m1_image_receipt_binds_m2_finding_and_model_version(engine):
    from gastromas_api.inference.input_models import ImageInferenceResult

    class ImageModel:
        def infer(self, request):
            return ImageInferenceResult(
                source_id=request.source_id,
                source_name=request.source_name,
                mime_type=request.mime_type,
                sha256="a" * 64,
                model="synthetic-model",
                model_version="synthetic-v1",
                findings=[
                    dict(
                        finding_id="finding-1",
                        text="空气支气管征",
                        polarity="positive",
                        source_id=request.source_id,
                        model_version="synthetic-v1",
                        confidence=0.8,
                    )
                ],
            )

    with TestClient(
        create_app(engine=engine, api_key=KEY, image_client=ImageModel())
    ) as c:
        r = post(
            c,
            "case-data/infer-images",
            dict(
                source_id="registered-image",
                mime_type="image/png",
                image_base64="iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=",
            ),
        )
        assert r.status_code == 200, r.text
        req = mapping(
            case_text="空气支气管征",
            evidence=[
                dict(
                    evidence_id="image-1",
                    name="air bronchogram",
                    source_span="空气支气管征",
                    source_id="registered-image",
                    source_type="image",
                    model_version="synthetic-v1",
                    polarity="positive",
                )
            ],
        ).model_dump()
        r = post(c, "graph-engine/map-evidence-nodes", req)
        assert r.status_code == 200, r.text
        assert r.json()["observations"][0]["source_sha256"] == "a" * 64
        req["request_id"] = "forged-model"
        req["evidence"][0]["model_version"] = "invented-v2"
        assert post(c, "graph-engine/map-evidence-nodes", req).status_code == 422
