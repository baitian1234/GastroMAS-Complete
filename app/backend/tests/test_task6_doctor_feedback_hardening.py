from __future__ import annotations

from pathlib import Path

import pytest

from gastromas_api.problems import ProblemException
from gastromas_api.repository import ConsultationDraft, DoctorQueueRecord, Repository
from gastromas_api.service import CaseService
from test_case_service import analysis_fixture


VALID_ANSWERS = {
    "chief_complaint": "合成腹痛，手机号13800138000",
    "duration": "d1_3",
    "red_flags": ["none"],
    "medication": "none",
    "age": 42,
    "sex": "unknown",
}


def waiting_case(service: CaseService, suffix: str):
    case = service.create_case("web", f"create-doctor-{suffix}")
    saved = service.save_answers(case.id, VALID_ANSWERS, case.revision)
    submitted = service.submit(
        case.id,
        f"submit-doctor-{suffix}",
        expected_revision=saved.revision,
    )
    claimed = service.repository.claim_next_job(
        f"worker-{suffix}", lease_seconds=60
    )
    assert claimed is not None and claimed.claim_token is not None
    service.repository.update_job_progress(
        claimed.id,
        "finalizing",
        95,
        worker_id=f"worker-{suffix}",
        claim_token=claimed.claim_token,
    )
    return service.repository.finish_job(
        claimed.id,
        analysis_fixture(case.id),
        worker_id=f"worker-{suffix}",
        claim_token=claimed.claim_token,
    )


def completed_case(service: CaseService, suffix: str, doctor_id: str = "doctor-1"):
    case = waiting_case(service, suffix)
    started = service.start_consultation(
        case.id,
        doctor_id,
        f"start-doctor-{suffix}",
        expected_revision=case.revision,
    )
    return service.complete(
        case.id,
        ConsultationDraft(
            doctor_id=doctor_id,
            doctor_notes="合成记录",
            assessment="旧评估",
            plan="旧方案",
        ),
        started.revision,
        f"complete-doc-{suffix}",
    )


def test_doctor_queue_returns_minimal_strict_records_and_redacted_complaint(
    tmp_path: Path,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    case = waiting_case(service, "001")

    queue = service.list_doctor_cases("doctor-1")

    assert len(queue) == 1
    assert isinstance(queue[0], DoctorQueueRecord)
    assert queue[0].id == case.id
    assert "13800138000" not in queue[0].chief_complaint
    assert {
        "raw_case_text",
        "redacted_case_text",
        "current_job_id",
        "answers",
        "analysis",
    }.isdisjoint(type(queue[0]).model_fields)


def test_doctor_queue_and_get_hide_other_doctors_claimed_and_completed_cases(
    tmp_path: Path,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    own_waiting = waiting_case(service, "own")
    other_waiting = waiting_case(service, "other")
    own = service.start_consultation(
        own_waiting.id,
        "doctor-1",
        "start-own-0001",
        expected_revision=own_waiting.revision,
    )
    other = service.start_consultation(
        other_waiting.id,
        "doctor-2",
        "start-other-01",
        expected_revision=other_waiting.revision,
    )
    completed = service.complete(
        other.id,
        ConsultationDraft(
            doctor_id="doctor-2",
            assessment="合成评估",
            plan="合成计划",
        ),
        other.revision,
        "complete-other1",
    )

    doctor_one_ids = {item.id for item in service.list_doctor_cases("doctor-1")}
    assert own.id in doctor_one_ids
    assert other.id not in doctor_one_ids
    assert completed.id not in doctor_one_ids
    assert service.get_case_for_doctor(own.id, "doctor-1").id == own.id
    with pytest.raises(ProblemException, match="RESOURCE_NOT_FOUND"):
        service.get_case_for_doctor(other.id, "doctor-1")
    with pytest.raises(ProblemException, match="RESOURCE_NOT_FOUND"):
        service.get_case_for_doctor(completed.id, "doctor-1")


def test_doctor_id_must_be_safe_authenticated_token(tmp_path: Path) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))

    with pytest.raises(ProblemException, match="VALIDATION_ERROR"):
        service.list_doctor_cases("医生 张三")


@pytest.mark.parametrize(
    ("category", "target", "comment"),
    [
        ("not-a-category", "analysis", "有帮助"),
        ("helpful", "not-a-target", "有帮助"),
        ("helpful", "analysis", "   "),
        ("helpful", "analysis", "x" * 1001),
    ],
)
def test_feedback_uses_fixed_category_target_and_nonempty_comment(
    tmp_path: Path,
    category: str,
    target: str,
    comment: str,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    case = waiting_case(service, "feedback-invalid")

    with pytest.raises(ProblemException, match="VALIDATION_ERROR"):
        service.feedback(
            case.id,
            category=category,
            target=target,
            comment=comment,
            doctor_id="doctor-1",
            expected_revision=case.revision,
            idempotency_key="feedback-invalid1",
        )


def test_feedback_requires_visible_unclaimed_case_or_current_owner(
    tmp_path: Path,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    case = waiting_case(service, "feedback-owner")
    started = service.start_consultation(
        case.id,
        "doctor-1",
        "start-feedback1",
        expected_revision=case.revision,
    )

    with pytest.raises(ProblemException, match="RESOURCE_NOT_FOUND"):
        service.feedback(
            started.id,
            category="helpful",
            target="analysis",
            comment="有帮助",
            doctor_id="doctor-2",
            expected_revision=started.revision,
            idempotency_key="feedback-owner2",
        )


def test_duplicate_feedback_content_with_different_keys_has_one_side_effect(
    tmp_path: Path,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    case = waiting_case(service, "feedback-dedup")

    first = service.feedback(
        case.id,
        category="helpful",
        target="analysis",
        comment="  有帮助  ",
        doctor_id="doctor-1",
        expected_revision=case.revision,
        idempotency_key="feedback-dedup1",
    )
    current = service.get_case(case.id)
    second = service.feedback(
        case.id,
        category="helpful",
        target="analysis",
        comment="有帮助",
        doctor_id="doctor-1",
        expected_revision=current.revision,
        idempotency_key="feedback-dedup2",
    )

    assert first == second
    assert first.comment == "有帮助"
    assert len(first.content_hash) == 64
    assert service.repository.list_feedback(case.id) == [first]
    assert service.get_case(case.id).revision == case.revision + 1


def test_duplicate_feedback_with_new_key_still_requires_current_revision(
    tmp_path: Path,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    case = waiting_case(service, "feedback-stale")
    first = service.feedback(
        case.id,
        category="helpful",
        target="analysis",
        comment="有帮助",
        doctor_id="doctor-1",
        expected_revision=case.revision,
        idempotency_key="feedback-stale1",
    )
    with service.repository.connect() as connection:
        before = connection.execute(
            "SELECT COUNT(*) FROM idempotency_records WHERE operation = 'feedback'"
        ).fetchone()[0]

    replay = service.feedback(
        case.id,
        category="helpful",
        target="analysis",
        comment="有帮助",
        doctor_id="doctor-1",
        expected_revision=case.revision,
        idempotency_key="feedback-stale1",
    )
    assert replay == first
    with pytest.raises(ProblemException, match="VERSION_CONFLICT"):
        service.feedback(
            case.id,
            category="helpful",
            target="analysis",
            comment="有帮助",
            doctor_id="doctor-1",
            expected_revision=case.revision,
            idempotency_key="feedback-stale2",
        )
    with service.repository.connect() as connection:
        after = connection.execute(
            "SELECT COUNT(*) FROM idempotency_records WHERE operation = 'feedback'"
        ).fetchone()[0]
    assert after == before


def test_noop_revision_has_no_revision_version_or_audit_side_effect(
    tmp_path: Path,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    case = completed_case(service, "noop")
    consultation = service.repository.get_consultation(case.id)
    assert consultation is not None
    audit_count = len(service.repository.list_audit_events(case.id))

    with pytest.raises(ProblemException, match="VALIDATION_ERROR"):
        service.revise(
            case.id,
            field="assessment",
            next_value=consultation.assessment,
            reason="不应产生空修订",
            actor="doctor-1",
            expected_revision=case.revision,
            idempotency_key="revision-noop01",
        )

    after_case = service.get_case(case.id)
    after_consultation = service.repository.get_consultation(case.id)
    assert after_case.revision == case.revision
    assert after_consultation.version == consultation.version
    assert len(service.repository.list_audit_events(case.id)) == audit_count
