"""Generate synthetic HTTP workflow checks for Apifox / Postman import."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def collection():
    case_text = "咳嗽、呼吸困难，影像报告提示肺实变，无胸腔积液。"
    evidence = [
        dict(
            evidence_id=e, name=n, source_span=s, source_id="synthetic-text", polarity=p
        )
        for e, n, s, p in [
            ("obs-cough", "cough", "咳嗽", "positive"),
            ("obs-dyspnea", "dyspnea", "呼吸困难", "positive"),
            ("obs-consolidation", "consolidation", "肺实变", "positive"),
            ("obs-effusion", "pleural effusion", "无胸腔积液", "negative"),
        ]
    ]
    mapping = dict(
        request_id="map-{{caseId}}",
        case_id="{{caseId}}",
        kg_version="{{kgVersion}}",
        case_text=case_text,
        evidence=evidence,
    )
    q = dict(run_id="{{runId}}", kg_version="{{kgVersion}}")
    em = dict(
        **q,
        request_id="em-{{caseId}}",
        expected_revision=1,
        source_layer="Evidence",
        target_layer="Mechanism",
    )
    md = dict(
        **q,
        request_id="md-{{caseId}}",
        expected_revision=2,
        source_layer="Mechanism",
        target_layer="Decision",
    )
    items = []

    def add(name, path, body=None, status=200, checks=(), auth=True):
        request = {
            "method": "GET" if body is None else "POST",
            "header": [{"key": "Content-Type", "value": "application/json"}],
            "url": "{{baseUrl}}" + path,
        }
        if auth:
            request["header"].append({"key": "X-API-Key", "value": "{{apiKey}}"})
        if body is not None:
            request["body"] = {
                "mode": "raw",
                "raw": json.dumps(body, ensure_ascii=False),
                "options": {"raw": {"language": "json"}},
            }
        script = [
            f'pm.test("HTTP {status}", function () {{ pm.response.to.have.status({status}); }});',
            "const b = pm.response.json();",
            *checks,
        ]
        items.append(
            {
                "name": name,
                "request": request,
                "event": [
                    {
                        "listen": "test",
                        "script": {"type": "text/javascript", "exec": script},
                    }
                ],
            }
        )

    prefix = "/api/v1/"
    add(
        "01 readiness / ChestMAS snapshot",
        "/health/ready",
        checks=[
            'pm.test("ChestMAS real artifact counts",()=>{pm.expect(b.nodes).to.eql(195);pm.expect(b.edges).to.eql(388);pm.expect(b.documents).to.eql(2667);});',
            'pm.environment.set("kgVersion",b.kg_version);pm.environment.set("caseId","synthetic-"+Date.now());',
        ],
    )
    add(
        "02 M1 extract_text",
        prefix + "case-data/extract-text",
        dict(source_id="synthetic-text", text=case_text),
        checks=[
            'pm.test("source spans retained",()=>pm.expect(b.segments.length).to.be.above(0));'
        ],
    )
    add(
        "03 M2 map_evidence_nodes",
        prefix + "graph-engine/map-evidence-nodes",
        mapping,
        checks=[
            'pm.environment.set("runId",b.run_id);',
            'pm.test("negative effusion preserved",()=>pm.expect(b.mapped_evidence.some(x=>x.evidence_id==="obs-effusion"&&x.polarity==="negative")).to.eql(true));',
        ],
    )
    add(
        "04 M4 rejects out of order",
        prefix + "cross-layer-reasoning/infer-cross-layer",
        {**md, "request_id": "out-of-order-{{caseId}}", "expected_revision": 1},
        409,
        [
            'pm.test("stage order error",()=>pm.expect(b.code).to.eql("STAGE_ORDER_INVALID"));'
        ],
    )
    add(
        "05 M2 query E-M",
        prefix + "graph-engine/expand-reasoning-paths",
        dict(**q, source_layer="Evidence", target_layer="Mechanism"),
        checks=[
            'pm.test("context only",()=>{pm.expect(b.revision).to.eql(1);pm.expect(b.paths.length).to.be.above(0);});'
        ],
    )
    add(
        "06 M4 E-M",
        prefix + "cross-layer-reasoning/infer-cross-layer",
        em,
        checks=[
            'pm.test("mechanism hypotheses saved",()=>{pm.expect(b.revision).to.eql(2);pm.expect(b.mechanism_stage.results.length).to.be.above(0);pm.expect(b.decision_stage).to.eql(null);});'
        ],
    )
    add(
        "07 safe retry",
        prefix + "cross-layer-reasoning/infer-cross-layer",
        em,
        checks=[
            'pm.test("same revision on retry",()=>pm.expect(b.revision).to.eql(2));'
        ],
    )
    add(
        "08 stale update rejected",
        prefix + "cross-layer-reasoning/infer-cross-layer",
        {**em, "request_id": "stale-{{caseId}}"},
        409,
        [
            'pm.test("revision conflict",()=>pm.expect(b.code).to.eql("REVISION_CONFLICT"));'
        ],
    )
    add(
        "09 M2 query M-D",
        prefix + "graph-engine/expand-reasoning-paths",
        dict(**q, source_layer="Mechanism", target_layer="Decision"),
        checks=[
            'pm.test("full paths present",()=>pm.expect(b.paths.every(p=>p.node_ids.length===3)).to.eql(true));'
        ],
    )
    add(
        "10 M4 M-D",
        prefix + "cross-layer-reasoning/infer-cross-layer",
        md,
        checks=[
            'pm.test("decision candidates saved",()=>{pm.expect(b.revision).to.eql(3);pm.expect(b.decision_stage.results.length).to.be.above(0);});'
        ],
    )
    add(
        "11 M3 critic_review",
        prefix + "critic-verification/critic-review",
        dict(**q, expected_revision=3, request_id="review-{{caseId}}"),
        checks=[
            'pm.test("offline inference requires review",()=>{pm.expect(b.review.can_conclude).to.eql(false);pm.expect(b.review.needs_clinician_review).to.eql(true);});'
        ],
    )
    add(
        "12 M3 verify_support",
        prefix + "critic-verification/verify-support",
        q,
        checks=[
            'pm.test("source and structure verified",()=>{pm.expect(b.structural_support_valid).to.eql(true);pm.expect(b.sources_resolved).to.eql(true);pm.expect(b.clinical_correctness_verified).to.eql(false);pm.expect(b.paths_checked).to.be.above(0);});'
        ],
    )
    add(
        "13 M3 get_case_run",
        prefix + "critic-verification/get-case-run",
        q,
        checks=[
            'pm.test("complete run persisted",()=>{pm.expect(b.revision).to.eql(4);pm.expect(b.mechanism_stage).to.be.an("object");pm.expect(b.decision_stage).to.be.an("object");});'
        ],
    )
    for number, tool in [(14, "need-more-info"), (15, "get-missing-info")]:
        add(
            f"{number} M3 {tool}",
            prefix + "critic-verification/" + tool,
            q,
            checks=[
                'pm.test("typed review result",()=>pm.expect(b.items).to.be.an("array"));'
            ],
        )
    add(
        "16 follow-up creates a fresh round",
        prefix + "graph-engine/map-evidence-nodes",
        {**mapping, "request_id": "followup-{{caseId}}", "parent_run_id": "{{runId}}"},
        checks=[
            'pm.test("new round invalidates old inference",()=>{pm.expect(b.round_number).to.eql(2);pm.expect(b.mechanism_stage).to.eql(null);pm.expect(b.decision_stage).to.eql(null);});'
        ],
    )
    add(
        "17 wrong KG version",
        prefix + "critic-verification/get-case-run",
        {**q, "kg_version": "old-unavailable"},
        409,
        [
            'pm.test("version mismatch",()=>pm.expect(b.code).to.eql("KG_VERSION_MISMATCH"));'
        ],
    )
    add(
        "18 unauthorized",
        prefix + "critic-verification/get-case-run",
        q,
        401,
        auth=False,
    )
    add(
        "19 M1 image provider not configured",
        prefix + "case-data/infer-images",
        dict(
            source_id="synthetic-image",
            mime_type="image/png",
            image_base64="iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=",
        ),
        503,
        [
            'pm.test("explicit model absence",()=>pm.expect(b.code).to.eql("IMAGE_MODEL_NOT_CONFIGURED"));'
        ],
    )
    add(
        "20 cropped negation rejected",
        prefix + "graph-engine/map-evidence-nodes",
        dict(
            request_id="cropped-{{caseId}}",
            case_id="cropped-{{caseId}}",
            kg_version="{{kgVersion}}",
            case_text="无发热。",
            evidence=[
                dict(
                    evidence_id="fever",
                    name="fever",
                    polarity="positive",
                    source_span="发热",
                    source_id="synthetic-text",
                )
            ],
        ),
        422,
        [
            'pm.test("original context binds polarity",()=>pm.expect(b.code).to.eql("EVIDENCE_POLARITY_CONFLICT"));'
        ],
    )
    return {
        "info": {
            "name": "ChestMAS local inference workflow (synthetic)",
            "schema": "https://schema.getpostman.com/json/collection/v2.1.0/collection.json",
        },
        "item": items,
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--output", type=Path, required=True)
    a = p.parse_args()
    a.output.parent.mkdir(parents=True, exist_ok=True)
    a.output.write_text(json.dumps(collection(), ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"requests": 20, "output": str(a.output)}))


if __name__ == "__main__":
    main()
