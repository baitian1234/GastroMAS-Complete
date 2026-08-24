from datetime import UTC, datetime

import pytest
from pydantic import BaseModel, ValidationError

from gastromas_api.contracts import (
    AnalysisJobView,
    Answer,
    DoctorCaseView,
    DoctorQueueItem,
    PatientCaseView,
    Question,
)
from gastromas_api.problems import Problem


def doctor_case_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "id": "case_1",
        "status": "waiting",
        "analysis_status": "succeeded",
        "urgency": "priority",
        "display_name": "测试患者",
        "age": 42,
        "sex": "未知",
        "chief_complaint": "腹痛",
        "department": "消化内科",
        "action": "建议线下就医。",
        "preparation": [],
        "safety_notice": "本结果不能替代医生诊断。",
        "updated_at": datetime.now(UTC),
        "revision": 1,
    }
    payload.update(overrides)
    return payload


def test_patient_projection_forbids_doctor_fields() -> None:
    fields = set(PatientCaseView.model_fields)

    assert fields == {
        "id",
        "status",
        "analysis_status",
        "urgency",
        "department",
        "department_code",
        "action",
        "possible_directions",
        "recommended_exams",
        "management",
        "preparation",
        "safety_notice",
        "job",
        "updated_at",
        "revision",
    }


def test_doctor_detail_contract_includes_exact_routing_and_safety_fields() -> None:
    assert set(DoctorCaseView.model_fields) == {
        "id",
        "status",
        "analysis_status",
        "urgency",
        "display_name",
        "age",
        "sex",
        "chief_complaint",
        "department",
        "action",
        "preparation",
        "safety_notice",
        "updated_at",
        "revision",
        "answers",
        "patient_story",
        "evidence",
        "mechanisms",
        "decisions",
        "candidate_directions",
        "critic_gaps",
        "priority_questions",
        "review_recommendations",
        "provenance",
        "knowledge_citations",
        "generated_at",
        "consultation",
        "job",
    }


def test_answer_rejects_unknown_request_fields() -> None:
    with pytest.raises(ValidationError, match="extra_forbidden"):
        Answer(question_id="chief_complaint", value="腹痛", doctor_note="hidden")


def test_question_rejects_unknown_contract_fields() -> None:
    with pytest.raises(ValidationError, match="extra_forbidden"):
        Question(
            id="chief_complaint",
            title="请描述主要不适",
            label="主要不适",
            type="text",
            required=True,
            private_hint="doctor-only",
        )


def test_question_contract_supports_integer_age_from_authoritative_schema() -> None:
    question = Question(
        id="age",
        title="请填写您的年龄",
        label="年龄",
        type="integer",
        required=False,
    )

    assert question.type == "integer"


def test_all_public_contracts_are_strict_pydantic_models() -> None:
    contract_types = (
        Problem,
        Question,
        Answer,
        PatientCaseView,
        DoctorQueueItem,
        DoctorCaseView,
        AnalysisJobView,
    )

    assert all(issubclass(contract, BaseModel) for contract in contract_types)
    assert all(contract.model_config.get("extra") == "forbid" for contract in contract_types)


def test_patient_projection_rejects_doctor_only_payload() -> None:
    with pytest.raises(ValidationError, match="extra_forbidden"):
        PatientCaseView(
            id="case_1",
            status="waiting",
            analysis_status="queued",
            urgency="routine",
            department=None,
            department_code=None,
            action=None,
            possible_directions=[],
            recommended_exams=[],
            management=[],
            preparation=[],
            safety_notice="本结果不能替代医生诊断。",
            job=None,
            updated_at=datetime.now(UTC),
            revision=1,
            clinical_analysis={"candidate_directions": ["doctor-only"]},
        )


@pytest.mark.parametrize(
    ("field", "value", "forbidden_location"),
    [
        (
            "evidence",
            [
                {
                    "id": "evidence_1",
                    "label": "腹痛",
                    "kind": "positive",
                    "source": "triage",
                    "citations": [],
                    "raw_response": "provider payload",
                }
            ],
            ("evidence", 0, "raw_response"),
        ),
        (
            "mechanisms",
            [
                {
                    "id": "mechanism_1",
                    "label": "炎症",
                    "explanation": "证据支持炎症过程。",
                    "evidence_ids": ["evidence_1"],
                    "reasoning_content": "hidden chain of thought",
                }
            ],
            ("mechanisms", 0, "reasoning_content"),
        ),
        (
            "decisions",
            [
                {
                    "id": "decision_1",
                    "label": "消化内科复诊",
                    "detail": "由医生进一步评估。",
                    "mechanism_ids": ["mechanism_1"],
                    "system_prompt": "hidden system prompt",
                }
            ],
            ("decisions", 0, "system_prompt"),
        ),
        (
            "consultation",
            {
                "transcript": [],
                "doctor_notes": "",
                "assessment": "",
                "plan": "",
                "raw_response": "provider payload",
            },
            ("consultation", "raw_response"),
        ),
    ],
)
def test_doctor_projection_rejects_nested_agent_audit_fields(
    field: str,
    value: object,
    forbidden_location: tuple[object, ...],
) -> None:
    with pytest.raises(ValidationError) as exc_info:
        DoctorCaseView.model_validate(doctor_case_payload(**{field: value}))

    locations = {error["loc"] for error in exc_info.value.errors()}
    assert forbidden_location in locations


def test_doctor_projection_rejects_full_retrieved_text_inside_citation() -> None:
    evidence = [
        {
            "id": "evidence_1",
            "label": "腹痛",
            "kind": "positive",
            "source": "knowledge",
            "citations": [
                {
                    "id": "citation_1",
                    "title": "临床指南",
                    "source": "guideline",
                    "snippet": "仅保留最小引用片段。",
                    "retrieved_text": "完整检索文档不得进入公共 DTO。",
                }
            ],
        }
    ]

    with pytest.raises(ValidationError) as exc_info:
        DoctorCaseView.model_validate(doctor_case_payload(evidence=evidence))

    locations = {error["loc"] for error in exc_info.value.errors()}
    assert ("evidence", 0, "citations", 0, "retrieved_text") in locations


def test_problem_uses_exact_error_envelope_and_request_id_alias() -> None:
    payload = {
        "error": {
            "code": "VERSION_CONFLICT",
            "message": "病例版本已更新。",
            "retryable": False,
            "requestId": "request_1",
            "details": {
                "field": "revision",
                "reason": "stale",
                "expected": 2,
                "actual": 1,
            },
        }
    }

    problem = Problem.model_validate(payload)

    assert set(Problem.model_fields) == {"error"}
    assert set(type(problem.error).model_fields) == {
        "code",
        "message",
        "retryable",
        "request_id",
        "details",
    }
    assert set(type(problem.error.details).model_fields) == {
        "field",
        "reason",
        "expected",
        "actual",
    }
    assert problem.model_dump(mode="json", by_alias=True, exclude_none=True) == payload


def test_problem_details_reject_agent_audit_fields_at_nested_location() -> None:
    payload = {
        "error": {
            "code": "ANALYSIS_FAILED",
            "message": "分析失败。",
            "retryable": True,
            "requestId": "request_2",
            "details": {
                "field": "analysis",
                "reason": "provider_failure",
                "raw_response": "provider payload",
            },
        }
    }

    with pytest.raises(ValidationError) as exc_info:
        Problem.model_validate(payload)

    locations = {error["loc"] for error in exc_info.value.errors()}
    assert ("error", "details", "raw_response") in locations
