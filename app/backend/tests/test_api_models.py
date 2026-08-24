from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError

from gastromas_api.api_models import (
    CompleteConsultationRequest,
    ConsultationDraftRequest,
    CriticalAssessmentView,
    CreateFeedbackRequest,
    CreatePatientCaseRequest,
    CreateRevisionRequest,
    MiniDoctorIdentityView,
    MiniPatientCaseCreatedView,
    DoctorLoginRequest,
    MetaView,
    MissingDimensionView,
    QuestionnaireView,
    ReadyHealthView,
    FollowUpPromptView,
    SaveClarificationRequest,
    SaveAnswersRequest,
    SaveConsultationRequest,
    StartConsultationRequest,
    SubmitCaseRequest,
    WebDoctorIdentityView,
    WebPatientCaseCreatedView,
)
from gastromas_api.contracts import Answer, PatientCaseView
from gastromas_api.questionnaire import ANSWER_SCHEMA_VERSION, QUESTIONNAIRE


def patient_case_payload() -> dict[str, object]:
    return {
        "id": "case_1",
        "status": "draft",
        "analysis_status": "not_started",
        "urgency": "routine",
        "department": None,
        "departmentCode": None,
        "action": None,
        "possible_directions": [],
        "recommended_exams": [],
        "management": [],
        "preparation": [],
        "safety_notice": "本结果不能替代医生诊断。",
        "job": None,
        "updated_at": datetime.now(UTC),
        "revision": 0,
    }


def test_all_http_models_accept_and_serialize_camel_case_only_on_the_wire() -> None:
    request = SaveAnswersRequest.model_validate(
        {
            "answers": [{"questionId": "chief_complaint", "value": "腹痛"}],
            "expectedRevision": 3,
        }
    )

    assert request.expected_revision == 3
    assert [
        Answer.model_validate(answer.model_dump()) for answer in request.answers
    ] == [Answer(question_id="chief_complaint", value="腹痛")]
    assert request.model_dump(mode="json", by_alias=True) == {
        "answers": [{"questionId": "chief_complaint", "value": "腹痛"}],
        "expectedRevision": 3,
    }

    with pytest.raises(ValidationError, match="extra_forbidden"):
        SaveAnswersRequest.model_validate(
            {
                "answers": [{"questionId": "chief_complaint", "value": "腹痛"}],
                "expected_revision": 3,
            }
        )

    with pytest.raises(ValidationError):
        SaveAnswersRequest.model_validate(
            {
                "answers": [{"questionId": "age", "value": True}],
                "expectedRevision": 3,
            }
        )


def _four_follow_up_views() -> list[FollowUpPromptView]:
    return [
        FollowUpPromptView(
            id=f"clarify_duration_{index}",
            dimension="duration",
            prompt_text=f"第 {index} 个持续时间问题？",
            expects="free_text",
            options=[],
        )
        for index in range(4)
    ]


def test_critical_http_models_reject_more_than_three_prompts() -> None:
    with pytest.raises(ValidationError):
        CriticalAssessmentView(
            case_id=str(uuid4()),
            mode="llm",
            sufficient=False,
            missing_dimensions=[
                MissingDimensionView(
                    dimension="duration",
                    reason="持续时间不明确",
                )
            ],
            follow_up_prompts=_four_follow_up_views(),
            confidence=0.7,
            agent_version="test-v1",
            assessed_at=datetime.now(UTC),
            round=0,
            max_rounds=3,
            notice=None,
        )


def test_save_clarification_request_rejects_more_than_three_answers() -> None:
    with pytest.raises(ValidationError):
        SaveClarificationRequest.model_validate(
            {
                "expectedRevision": 2,
                "answers": [
                    {
                        "promptId": f"clarify_duration_{index}",
                        "value": f"第 {index} 个回答",
                    }
                    for index in range(4)
                ],
            }
        )


@pytest.mark.parametrize(
    ("model", "payload"),
    [
        (DoctorLoginRequest, {"access_code": "doctor-secret"}),
        (StartConsultationRequest, {"expected_revision": 1}),
        (
            SaveConsultationRequest,
            {
                "expectedRevision": 1,
                "draft": {
                    "transcript": [],
                    "doctor_notes": "",
                    "assessment": "",
                    "plan": "",
                },
            },
        ),
        (
            CompleteConsultationRequest,
            {
                "expected_revision": 1,
                "finalDraft": {
                    "transcript": [],
                    "doctorNotes": "",
                    "assessment": "",
                    "plan": "",
                },
            },
        ),
        (
            CreateRevisionRequest,
            {
                "field": "assessment",
                "next_value": "修订判断",
                "reason": "补充检查结果",
                "expectedRevision": 3,
            },
        ),
        (
            CreateFeedbackRequest,
            {
                "category": "helpful",
                "target": "analysis",
                "comment": "有帮助",
                "expected_revision": 3,
            },
        ),
    ],
)
def test_every_mutation_request_rejects_snake_case_wire_fields(
    model: type,
    payload: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        model.model_validate(payload)
    with pytest.raises(ValidationError):
        SaveAnswersRequest.model_validate(
            {
                "answers": [{"question_id": "chief_complaint", "value": "腹痛"}],
                "expectedRevision": 3,
            }
        )


def test_patient_case_wire_resource_has_exact_patient_safe_camel_case_fields() -> None:
    case = PatientCaseView.model_validate(patient_case_payload())

    assert set(case.model_dump(mode="json", by_alias=True)) == {
        "id",
        "status",
        "analysisStatus",
        "urgency",
        "department",
        "departmentCode",
        "action",
        "possibleDirections",
        "recommendedExams",
        "management",
        "preparation",
        "safetyNotice",
        "job",
        "updatedAt",
        "revision",
    }


def test_questionnaire_view_is_built_from_server_authority() -> None:
    view = QuestionnaireView.from_authority()
    payload = view.model_dump(mode="json", by_alias=True)

    assert payload["schemaVersion"] == ANSWER_SCHEMA_VERSION
    assert [question["id"] for question in payload["questions"]] == [
        item.id for item in QUESTIONNAIRE
    ]
    none = next(
        option
        for question in payload["questions"]
        if question["id"] == "red_flags"
        for option in question["options"]
        if option["code"] == "none"
    )
    assert none == {
        "code": "none",
        "label": "以上均无",
        "exclusive": True,
        "emergency": False,
    }


def test_meta_and_ready_views_have_no_path_secret_or_provider_payload_fields() -> None:
    meta = MetaView(
        api_version="v1",
        agent_mode="kg_only",
        questionnaire=QuestionnaireView.from_authority(),
    )
    ready = ReadyHealthView(
        status="ready",
        mode="kg_only",
        kg={
            "version": "merged-v1",
            "nodes": 348,
            "edges": 1599,
            "documents": 2591,
        },
        index={
            "version": "knowledge-index-v1",
            "embedder": "blake2b-char-ngram-v1",
            "textUnits": 2591,
            "entities": 348,
            "communities": 37,
        },
        worker={"status": "healthy", "workers": 1},
    )

    serialized = str(
        {
            "meta": meta.model_dump(mode="json", by_alias=True),
            "ready": ready.model_dump(mode="json", by_alias=True),
        }
    ).lower()
    assert "path" not in serialized
    assert "secret" not in serialized
    assert "raw_response" not in serialized
    assert "reasoning_content" not in serialized


def test_ready_view_requires_exact_real_resource_counts_and_selected_mode() -> None:
    ready = ReadyHealthView.model_validate(
        {
            "status": "ready",
            "mode": "kg_only",
            "kg": {
                "version": "merged-v1",
                "nodes": 348,
                "edges": 1599,
                "documents": 2591,
            },
            "index": {
                "version": "knowledge-index-v1",
                "embedder": "blake2b-char-ngram-v1",
                "textUnits": 2591,
                "entities": 348,
                "communities": 37,
            },
            "worker": {"status": "healthy", "workers": 2},
        }
    )

    assert ready.model_dump(mode="json", by_alias=True)["kg"] == {
        "version": "merged-v1",
        "nodes": 348,
        "edges": 1599,
        "documents": 2591,
    }


@pytest.mark.parametrize(
    ("model", "payload", "forbidden"),
    [
        (CreatePatientCaseRequest, {"source": "web", "doctorId": "d1"}, "source"),
        (DoctorLoginRequest, {"accessCode": "secret", "channel": "mini"}, "channel"),
        (StartConsultationRequest, {"expectedRevision": 1, "doctorId": "d1"}, "doctorId"),
        (
            SaveConsultationRequest,
            {
                "expectedRevision": 1,
                "draft": {"transcript": [], "doctorNotes": "", "assessment": "", "plan": ""},
                "doctorId": "d1",
            },
            "doctorId",
        ),
        (
            CompleteConsultationRequest,
            {
                "expectedRevision": 1,
                "finalDraft": {"transcript": [], "doctorNotes": "", "assessment": "", "plan": ""},
                "actor": "d1",
            },
            "actor",
        ),
        (
            CreateRevisionRequest,
            {
                "field": "assessment",
                "nextValue": "修订判断",
                "reason": "补充检查结果",
                "expectedRevision": 3,
                "actor": "d1",
            },
            "actor",
        ),
        (
            CreateFeedbackRequest,
            {
                "category": "helpful",
                "target": "analysis",
                "comment": "有帮助",
                "expectedRevision": 3,
                "doctorId": "d1",
            },
            "doctorId",
        ),
    ],
)
def test_mutation_bodies_forbid_server_derived_doctor_identity(
    model: type,
    payload: dict[str, object],
    forbidden: str,
) -> None:
    with pytest.raises(ValidationError) as exc_info:
        model.model_validate(payload)

    assert any(error["loc"] == (forbidden,) for error in exc_info.value.errors())


def test_consultation_requests_have_bounded_nested_text_and_forbid_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        ConsultationDraftRequest(
            transcript=["x" * 2_001],
            doctor_notes="",
            assessment="",
            plan="",
        )

    with pytest.raises(ValidationError, match="extra_forbidden"):
        ConsultationDraftRequest.model_validate(
            {
                "transcript": [],
                "doctorNotes": "",
                "assessment": "",
                "plan": "",
                "rawResponse": "provider payload",
            }
        )

    with pytest.raises(ValidationError):
        ConsultationDraftRequest.model_validate(
            {
                "transcript": ["腹" * 1_000 for _ in range(15)],
                "doctorNotes": "",
                "assessment": "",
                "plan": "",
            }
        )


def test_web_and_mini_session_responses_cannot_confuse_bearer_delivery() -> None:
    expires = datetime.now(UTC) + timedelta(minutes=30)
    questionnaire = QuestionnaireView.from_authority()
    mini_doctor = MiniDoctorIdentityView(
        doctor_id="doctor-primary",
        display_name="接诊医生",
        expires_at=expires,
        access_token="opaque-mini-token-0123456789-0123456789",
    )
    web_doctor = WebDoctorIdentityView(
        doctor_id="doctor-primary",
        display_name="接诊医生",
        expires_at=expires,
    )
    mini_patient = MiniPatientCaseCreatedView(
        case=PatientCaseView.model_validate(patient_case_payload()),
        expires_at=expires,
        questionnaire=questionnaire,
        access_token="opaque-mini-token-0123456789-0123456789",
    )
    web_patient = WebPatientCaseCreatedView(
        case=PatientCaseView.model_validate(patient_case_payload()),
        expires_at=expires,
        questionnaire=questionnaire,
    )

    assert mini_doctor.model_dump(mode="json", by_alias=True)["accessToken"] == (
        "opaque-mini-token-0123456789-0123456789"
    )
    assert "accessToken" not in web_doctor.model_dump(mode="json", by_alias=True)
    assert "accessToken" not in web_patient.model_dump(mode="json", by_alias=True)
    assert mini_patient.questionnaire.schema_version == ANSWER_SCHEMA_VERSION

    with pytest.raises(ValidationError):
        MiniPatientCaseCreatedView.model_validate(
            {
                "case": PatientCaseView.model_validate(patient_case_payload()),
                "expiresAt": expires,
                "questionnaire": questionnaire,
            }
        )

    with pytest.raises(ValidationError, match="extra_forbidden"):
        WebPatientCaseCreatedView.model_validate(
            {
                "case": PatientCaseView.model_validate(patient_case_payload()),
                "expiresAt": expires,
                "questionnaire": questionnaire,
                "accessToken": "opaque-mini-token-0123456789-0123456789",
            }
        )


def test_revision_fields_and_expected_revision_are_strict_and_bounded() -> None:
    with pytest.raises(ValidationError):
        SubmitCaseRequest.model_validate({"expectedRevision": True})
    with pytest.raises(ValidationError):
        CreateRevisionRequest.model_validate(
            {
                "field": "assessment",
                "nextValue": "x" * 8_001,
                "reason": "修订",
                "expectedRevision": 1,
            }
        )
    with pytest.raises(ValidationError):
        CreateFeedbackRequest.model_validate(
            {
                "category": "helpful",
                "target": "analysis",
                "comment": " ",
                "expectedRevision": 1,
            }
        )
