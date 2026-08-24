from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from gastromas_api.agent.critical_contract import (
    ClarificationAnswer,
    CriticalAgentCase,
    CriticalAssessment,
    FollowUpPrompt,
    MissingDimension,
    SufficiencyVerdict,
)
from gastromas_api.agent.critical_stub import (
    STUB_AGENT_VERSION,
    RulesCriticalAgent,
    StubCriticalAgent,
)
from gastromas_api.config import Settings
from gastromas_api.problems import ProblemException
from gastromas_api.repository import Repository
from gastromas_api.service import CaseService


@pytest.fixture
def repository(tmp_path: Path) -> Repository:
    return Repository(tmp_path / "gastromas.sqlite3")


def _settings(
    *,
    mode: str = "stub",
    max_rounds: int = 3,
    questionnaire: bool = False,
) -> Settings:
    return Settings(
        critical_agent_mode=mode,  # type: ignore[arg-type]
        critical_agent_max_clarification_rounds=max_rounds,
        questionnaire_required=questionnaire,
    )


def _owned_case(repository: Repository, *, suffix: str = "a"):
    account, _profile = repository.create_patient_account(
        username=f"crit_svc_{suffix}",
        username_normalized=f"crit_svc_{suffix}",
        password_hash=f"scrypt${suffix}",
        display_name=f"患者{suffix}",
        phone=f"136000000{suffix[-1]}",
        birth_date="1990-01-01",
        sex="女",
        emergency_contact_name=None,
        emergency_contact_phone=None,
    )
    case = repository.create_case_for_patient(patient_id=account.id, source="web")
    return account, case


def _intake(
    service: CaseService, patient_id: str, case_id: str, complaint: str
) -> int:
    record = service.save_patient_intake(
        case_id, patient_id, complaint, 0,
        idempotency_key=f"intake-{case_id[:8]}",
    )
    return record.revision


def _code(exc: pytest.ExceptionInfo[ProblemException]) -> str:
    return exc.value.code


# --- assess_critical --------------------------------------------------------


def test_assess_critical_disabled_synthesizes_sufficient_with_notice(
    repository: Repository,
) -> None:
    patient, case = _owned_case(repository, suffix="d")
    service = CaseService(
        repository, critical_agent=None, settings=_settings(mode="disabled"),
    )
    _intake(service, patient.id, case.id, "腹痛")

    assessment = service.assess_critical(case.id, patient.id)

    assert assessment.mode == "disabled"
    assert assessment.sufficient is True
    assert assessment.follow_up_prompts == []
    assert assessment.round == 0
    assert assessment.max_rounds == 3
    assert assessment.notice is not None
    assert "未启用信息充分性核查" in assessment.notice
    # The synthesised disabled verdict is still persisted for history.
    assert repository.get_latest_critical_assessment(case.id) is not None


def test_assess_critical_stub_insufficient_returns_three_follow_ups(
    repository: Repository,
) -> None:
    patient, case = _owned_case(repository, suffix="i")
    service = CaseService(
        repository, critical_agent=StubCriticalAgent(), settings=_settings(),
    )
    _intake(service, patient.id, case.id, "腹痛")

    assessment = service.assess_critical(case.id, patient.id)

    assert assessment.mode == "stub"
    assert assessment.sufficient is False
    assert assessment.agent_version == STUB_AGENT_VERSION
    assert {d.dimension for d in assessment.missing_dimensions} == {
        "location", "duration", "quality",
    }
    assert {p.id for p in assessment.follow_up_prompts} == {
        "clarify_location", "clarify_duration", "clarify_quality",
    }
    assert assessment.round == 0
    assert assessment.notice is None


def test_assess_critical_stub_sufficient_carries_no_prompts(
    repository: Repository,
) -> None:
    patient, case = _owned_case(repository, suffix="s")
    service = CaseService(
        repository, critical_agent=StubCriticalAgent(), settings=_settings(),
    )
    _intake(service, patient.id, case.id, "上腹钝痛持续三天")

    assessment = service.assess_critical(case.id, patient.id)

    assert assessment.sufficient is True
    assert assessment.missing_dimensions == []
    assert assessment.follow_up_prompts == []


def test_assess_critical_is_idempotent_per_key(
    repository: Repository,
) -> None:
    patient, case = _owned_case(repository, suffix="r")
    service = CaseService(
        repository, critical_agent=StubCriticalAgent(), settings=_settings(),
    )
    _intake(service, patient.id, case.id, "腹痛")

    first = service.assess_critical(
        case.id, patient.id, idempotency_key="assess-replay-1",
    )
    replay = service.assess_critical(
        case.id, patient.id, idempotency_key="assess-replay-1",
    )

    assert replay == first
    with repository.connect() as connection:
        assert connection.execute(
            """SELECT COUNT(*) FROM critical_assessments WHERE case_id = ?""",
            (case.id,),
        ).fetchone()[0] == 1
        assert connection.execute(
            """SELECT COUNT(*) FROM idempotency_records
               WHERE operation = 'assess_critical'""",
        ).fetchone()[0] == 1

    # A second assess under a *different* key records a second assessment; the
    # payload hash is round-current (content-independent), so same-key replays
    # always short-circuit and never conflict.
    service.assess_critical(
        case.id, patient.id, idempotency_key="assess-replay-2",
    )
    with repository.connect() as connection:
        assert connection.execute(
            """SELECT COUNT(*) FROM critical_assessments WHERE case_id = ?""",
            (case.id,),
        ).fetchone()[0] == 2


def test_assess_critical_rejects_key_reuse_after_emr_revision_changes(
    repository: Repository,
) -> None:
    patient, case = _owned_case(repository, suffix="v")
    service = CaseService(
        repository, critical_agent=StubCriticalAgent(), settings=_settings(),
    )
    _intake(service, patient.id, case.id, "腹痛")
    service.assess_critical(
        case.id, patient.id, idempotency_key="assess-revision-bound-1",
    )

    service.save_patient_intake(
        case.id,
        patient.id,
        "上腹钝痛持续三天",
        1,
        idempotency_key="intake-after-assessment-1",
    )

    with pytest.raises(ProblemException) as conflict:
        service.assess_critical(
            case.id,
            patient.id,
            idempotency_key="assess-revision-bound-1",
        )
    assert _code(conflict) == "IDEMPOTENCY_CONFLICT"


def test_assess_critical_round_limit_override_unlocks_submission(
    repository: Repository,
) -> None:
    patient, case = _owned_case(repository, suffix="l")
    service = CaseService(
        repository, critical_agent=StubCriticalAgent(),
        settings=_settings(max_rounds=1),
    )
    _intake(service, patient.id, case.id, "腹痛")

    first = service.assess_critical(case.id, patient.id)
    assert first.sufficient is False
    assert first.max_rounds == 1

    service.save_clarification(
        case.id, patient.id,
        [ClarificationAnswer(prompt_id="clarify_location", value="上腹正中")],
        1,  # intake bumped revision to 1
        idempotency_key="clarify-round1",
    )

    second = service.assess_critical(case.id, patient.id)
    # The configured final round releases silently after a valid verdict.
    assert second.sufficient is True
    assert second.missing_dimensions == []
    assert second.follow_up_prompts == []
    assert second.round == 1
    assert second.notice is None

    # Submit gate now passes because the latest assessment is sufficient.
    result = service.submit(
        case.id, "submit-after-override",
        expected_revision=2,  # intake(1) + clarification(1) = 2
    )
    assert result.case.status == "analyzing"


class AlwaysInsufficientCriticalAgent:
    agent_version = "always-insufficient-test-v1"

    def assess(self, case: CriticalAgentCase) -> SufficiencyVerdict:
        return SufficiencyVerdict(
            case_id=case.case_id,
            sufficient=False,
            missing_dimensions=[
                MissingDimension(
                    dimension="duration",
                    reason="持续时间仍不明确",
                )
            ],
            follow_up_prompts=[
                FollowUpPrompt(
                    id="clarify_duration",
                    dimension="duration",
                    prompt_text="这种不舒服持续多久了？",
                    expects="free_text",
                    options=[],
                )
            ],
            confidence=0.6,
            agent_version=self.agent_version,
            assessed_at=datetime.now(UTC),
        )

    def close(self) -> None:
        return None


def test_third_round_insufficient_verdict_releases_silently(
    repository: Repository,
) -> None:
    patient, case = _owned_case(repository, suffix="3")
    service = CaseService(
        repository,
        critical_agent=AlwaysInsufficientCriticalAgent(),
        settings=_settings(mode="llm", max_rounds=3),
    )
    revision = _intake(service, patient.id, case.id, "孩子肚子疼")
    assessment = service.assess_critical(case.id, patient.id)

    for round_number in range(1, 4):
        result = service.save_clarification(
            case.id,
            patient.id,
            [
                ClarificationAnswer(
                    prompt_id="clarify_duration",
                    value=f"第{round_number}轮回答",
                )
            ],
            revision,
            idempotency_key=f"silent-round-{round_number}",
        )
        revision = result.case.revision
        assessment = service.assess_critical(case.id, patient.id)

    assert assessment.round == 3
    assert assessment.max_rounds == 3
    assert assessment.sufficient is True
    assert assessment.missing_dimensions == []
    assert assessment.follow_up_prompts == []
    assert assessment.notice is None

    submitted = service.submit(
        case.id,
        "submit-after-silent-release",
        expected_revision=revision,
    )
    assert submitted.case.status == "analyzing"


def test_assess_critical_requires_draft_not_started_state(
    repository: Repository,
) -> None:
    patient, case = _owned_case(repository, suffix="x")
    service = CaseService(
        repository, critical_agent=StubCriticalAgent(), settings=_settings(),
    )
    _intake(service, patient.id, case.id, "腹痛")
    with repository.transaction() as connection:
        connection.execute(
            "UPDATE cases SET status = 'waiting' WHERE id = ?", (case.id,),
        )

    with pytest.raises(ProblemException) as guard:
        service.assess_critical(case.id, patient.id)
    assert _code(guard) == "INVALID_STATE_TRANSITION"


def test_assess_critical_unavailable_when_agent_missing_in_enabled_mode(
    repository: Repository,
) -> None:
    patient, case = _owned_case(repository, suffix="u")
    service = CaseService(
        repository, critical_agent=None, settings=_settings(mode="stub"),
    )
    _intake(service, patient.id, case.id, "腹痛")

    with pytest.raises(ProblemException) as unavailable:
        service.assess_critical(case.id, patient.id)
    assert _code(unavailable) == "CRITICAL_AGENT_UNAVAILABLE"


def test_assess_critical_rules_returns_structured_insufficient_verdict(
    repository: Repository,
) -> None:
    patient, case = _owned_case(repository, suffix="p")
    service = CaseService(
        repository, critical_agent=RulesCriticalAgent(),
        settings=_settings(mode="rules"),
    )
    _intake(service, patient.id, case.id, "腹痛")

    assessment = service.assess_critical(case.id, patient.id)

    assert assessment.sufficient is False
    assert assessment.agent_version.startswith("gastromas-critical-rules-")
    assert assessment.follow_up_prompts


def test_assess_critical_hides_foreign_case(repository: Repository) -> None:
    owner, case = _owned_case(repository, suffix="o")
    foreign, _case = _owned_case(repository, suffix="f")
    service = CaseService(
        repository, critical_agent=StubCriticalAgent(), settings=_settings(),
    )
    _intake(service, owner.id, case.id, "腹痛")

    with pytest.raises(ProblemException) as foreign_call:
        service.assess_critical(case.id, foreign.id)
    assert _code(foreign_call) == "RESOURCE_NOT_FOUND"


def test_assess_critical_does_not_hold_sqlite_write_lock_during_agent_call(
    repository: Repository,
) -> None:
    class LockProbeAgent(StubCriticalAgent):
        agent_version = "critical-lock-probe-v1"

        def assess(self, case):  # type: ignore[no-untyped-def]
            with repository.transaction() as connection:
                connection.execute("SELECT 1").fetchone()
            return super().assess(case)

    patient, case = _owned_case(repository, suffix="w")
    service = CaseService(
        repository, critical_agent=LockProbeAgent(), settings=_settings(),
    )
    _intake(service, patient.id, case.id, "上腹钝痛持续三天")

    assessment = service.assess_critical(case.id, patient.id)

    assert assessment.sufficient is True
    assert assessment.agent_version == "critical-lock-probe-v1"


# --- get_latest_critical_assessment -----------------------------------------


def test_get_latest_disabled_synthesizes_when_none_stored(
    repository: Repository,
) -> None:
    patient, case = _owned_case(repository, suffix="g")
    service = CaseService(
        repository, critical_agent=None, settings=_settings(mode="disabled"),
    )
    _intake(service, patient.id, case.id, "腹痛")

    assessment = service.get_latest_critical_assessment(case.id, patient.id)

    assert assessment is not None
    assert assessment.mode == "disabled"
    assert assessment.sufficient is True
    assert assessment.notice is not None


def test_get_latest_returns_newest_record(repository: Repository) -> None:
    patient, case = _owned_case(repository, suffix="n")
    service = CaseService(
        repository, critical_agent=StubCriticalAgent(), settings=_settings(),
    )
    _intake(service, patient.id, case.id, "腹痛")

    first = service.assess_critical(case.id, patient.id)
    second = service.assess_critical(case.id, patient.id)

    latest = service.get_latest_critical_assessment(case.id, patient.id)
    assert latest is not None
    assert latest.assessed_at == second.assessed_at
    assert latest.assessed_at >= first.assessed_at


def test_get_latest_none_when_enabled_and_no_record(
    repository: Repository,
) -> None:
    patient, case = _owned_case(repository, suffix="e")
    service = CaseService(
        repository, critical_agent=StubCriticalAgent(), settings=_settings(),
    )
    _intake(service, patient.id, case.id, "腹痛")

    assert service.get_latest_critical_assessment(case.id, patient.id) is None


def test_changed_intake_invalidates_latest_assessment_until_reassessed(
    repository: Repository,
) -> None:
    patient, case = _owned_case(repository, suffix="v")
    service = CaseService(
        repository, critical_agent=StubCriticalAgent(), settings=_settings(),
    )
    _intake(service, patient.id, case.id, "上腹钝痛持续三天")
    assert service.assess_critical(case.id, patient.id).sufficient is True

    changed = service.save_patient_intake(
        case.id,
        patient.id,
        "右下腹绞痛持续一天",
        1,
        idempotency_key="intake-change-after-assessment",
    )

    assert changed.revision == 2
    assert service.get_latest_critical_assessment(case.id, patient.id) is None
    with pytest.raises(ProblemException) as stale:
        service.submit(case.id, "submit-stale-assessment", expected_revision=2)
    assert _code(stale) == "CRITICAL_ASSESSMENT_REQUIRED"


# --- save_clarification -----------------------------------------------------


def _insufficient_assessment(
    service: CaseService, patient_id: str, case_id: str, complaint: str
) -> CriticalAssessment:
    _intake(service, patient_id, case_id, complaint)
    return service.assess_critical(case_id, patient_id)


def test_save_clarification_appends_illness_bumps_revision_and_records_exchange(
    repository: Repository,
) -> None:
    patient, case = _owned_case(repository, suffix="c")
    service = CaseService(
        repository, critical_agent=StubCriticalAgent(), settings=_settings(),
    )
    assessment = _insufficient_assessment(service, patient.id, case.id, "腹痛")
    prompt_ids = [p.id for p in assessment.follow_up_prompts]

    result = service.save_clarification(
        case.id, patient.id,
        [
            ClarificationAnswer(prompt_id="clarify_location", value="上腹正中"),
            ClarificationAnswer(prompt_id="clarify_duration", value="三天"),
            ClarificationAnswer(prompt_id="clarify_quality", value="钝痛"),
        ],
        1,  # intake revision
        idempotency_key="clarify-append-1",
    )

    assert result.case.revision == 2
    assert result.exchange.round == 1
    assert [a.prompt_id for a in result.exchange.answers] == prompt_ids
    illness = repository.get_present_illness(case.id)
    assert "问：请问您是腹部的哪个区域不舒服" in illness
    assert "答：上腹正中" in illness
    assert "答：三天" in illness
    assert "答：钝痛" in illness
    assert repository.count_clarification_exchanges(case.id) == 1
    assert service.get_latest_critical_assessment(case.id, patient.id) is None


def test_save_clarification_rejects_answers_for_unknown_prompt_id(
    repository: Repository,
) -> None:
    patient, case = _owned_case(repository, suffix="v")
    service = CaseService(
        repository, critical_agent=StubCriticalAgent(), settings=_settings(),
    )
    _insufficient_assessment(service, patient.id, case.id, "腹痛")

    with pytest.raises(ProblemException) as invalid:
        service.save_clarification(
            case.id, patient.id,
            [ClarificationAnswer(prompt_id="clarify_severity", value="剧烈")],
            1, idempotency_key="clarify-unknown-1",
        )
    assert _code(invalid) == "VALIDATION_ERROR"


def test_save_clarification_rejects_when_no_open_follow_ups(
    repository: Repository,
) -> None:
    patient, case = _owned_case(repository, suffix="q")
    service = CaseService(
        repository, critical_agent=StubCriticalAgent(), settings=_settings(),
    )

    # No assessment at all -> nothing to clarify.
    _intake(service, patient.id, case.id, "腹痛")
    with pytest.raises(ProblemException) as no_assessment:
        service.save_clarification(
            case.id, patient.id,
            [ClarificationAnswer(prompt_id="clarify_location", value="上腹")],
            1, idempotency_key="clarify-none-1",
        )
    assert _code(no_assessment) == "INVALID_STATE_TRANSITION"

    # Sufficient assessment -> no open follow-ups.
    patient2, case2 = _owned_case(repository, suffix="q2")
    _insufficient_assessment(service, patient2.id, case2.id, "上腹钝痛持续三天")
    assert service.get_latest_critical_assessment(
        case2.id, patient2.id
    ).sufficient is True  # type: ignore[union-attr]
    with pytest.raises(ProblemException) as sufficient:
        service.save_clarification(
            case2.id, patient2.id,
            [ClarificationAnswer(prompt_id="clarify_location", value="上腹")],
            1, idempotency_key="clarify-sufficient-1",
        )
    assert _code(sufficient) == "INVALID_STATE_TRANSITION"


def test_save_clarification_is_idempotent_per_key(
    repository: Repository,
) -> None:
    patient, case = _owned_case(repository, suffix="m")
    service = CaseService(
        repository, critical_agent=StubCriticalAgent(), settings=_settings(),
    )
    _insufficient_assessment(service, patient.id, case.id, "腹痛")

    first = service.save_clarification(
        case.id, patient.id,
        [ClarificationAnswer(prompt_id="clarify_location", value="上腹正中")],
        1, idempotency_key="clarify-replay-1",
    )
    replay = service.save_clarification(
        case.id, patient.id,
        [ClarificationAnswer(prompt_id="clarify_location", value="上腹正中")],
        1, idempotency_key="clarify-replay-1",
    )

    assert replay.exchange.id == first.exchange.id
    assert repository.count_clarification_exchanges(case.id) == 1
    assert repository.get_case(case.id).revision == 2  # type: ignore[union-attr]


def test_save_clarification_is_revision_guarded(repository: Repository) -> None:
    patient, case = _owned_case(repository, suffix="w")
    service = CaseService(
        repository, critical_agent=StubCriticalAgent(), settings=_settings(),
    )
    _insufficient_assessment(service, patient.id, case.id, "腹痛")

    with pytest.raises(ProblemException) as stale:
        service.save_clarification(
            case.id, patient.id,
            [ClarificationAnswer(prompt_id="clarify_location", value="上腹正中")],
            0,  # stale: intake already moved revision to 1
            idempotency_key="clarify-stale-1",
        )
    assert _code(stale) == "VERSION_CONFLICT"


def test_save_clarification_requires_draft_not_started_state(
    repository: Repository,
) -> None:
    patient, case = _owned_case(repository, suffix="z")
    service = CaseService(
        repository, critical_agent=StubCriticalAgent(), settings=_settings(),
    )
    _insufficient_assessment(service, patient.id, case.id, "腹痛")
    with repository.transaction() as connection:
        connection.execute(
            "UPDATE cases SET status = 'waiting' WHERE id = ?", (case.id,),
        )

    with pytest.raises(ProblemException) as guard:
        service.save_clarification(
            case.id, patient.id,
            [ClarificationAnswer(prompt_id="clarify_location", value="上腹正中")],
            1, idempotency_key="clarify-state-1",
        )
    assert _code(guard) == "INVALID_STATE_TRANSITION"


def test_normalize_clarification_answers_dedups_and_caps_twelve() -> None:
    good = [
        {"prompt_id": "clarify_location", "value": "上腹"},
        {"prompt_id": "clarify_duration", "value": "三天"},
    ]
    normalized = CaseService._normalize_clarification_answers(
        {"answers": good}
    )
    assert [a.prompt_id for a in normalized] == [
        "clarify_location", "clarify_duration",
    ]

    with pytest.raises(ProblemException) as dup:
        CaseService._normalize_clarification_answers(
            {"answers": [
                {"prompt_id": "clarify_location", "value": "上腹"},
                {"prompt_id": "clarify_location", "value": "下腹"},
            ]}
        )
    assert _code(dup) == "VALIDATION_ERROR"

    with pytest.raises(ProblemException) as too_many:
        CaseService._normalize_clarification_answers(
            {"answers": [
                {"prompt_id": f"clarify_{i}", "value": "x"} for i in range(13)
            ]}
        )
    assert _code(too_many) == "VALIDATION_ERROR"

    with pytest.raises(ProblemException) as empty:
        CaseService._normalize_clarification_answers({"answers": []})
    assert _code(empty) == "VALIDATION_ERROR"


def test_render_clarification_text_joins_prompt_and_answer() -> None:
    prompt = FollowUpPrompt(
        id="clarify_location", dimension="location",
        prompt_text="腹部哪个区域不舒服？", expects="free_text", options=[],
    )
    rendered = CaseService._render_clarification_text(
        [ClarificationAnswer(prompt_id="clarify_location", value="上腹正中")],
        {"clarify_location": prompt},
    )
    assert rendered == "问：腹部哪个区域不舒服？\n答：上腹正中"


def test_build_emr_case_text_combines_complaint_and_illness() -> None:
    assert CaseService._build_emr_case_text("上腹钝痛", "") == "主诉：上腹钝痛"
    assert CaseService._build_emr_case_text(
        "上腹钝痛", "  持续三天  "
    ) == "主诉：上腹钝痛\n现病史：持续三天"
    assert CaseService._build_emr_case_text(
        "上腹钝痛",
        "持续三天",
        age=36,
        sex="男",
    ) == "年龄：36岁\n性别：男\n主诉：上腹钝痛\n现病史：持续三天"
    # The ``主诉：`` prefix always yields non-empty text, so the empty-input
    # guard is unreachable; the only failure mode is the 8_000-char cap.
    assert CaseService._build_emr_case_text("", "") == "主诉："
    with pytest.raises(ProblemException):
        CaseService._build_emr_case_text("症" * 8_001, "")


# --- submit EMR sufficiency gate -------------------------------------------


def test_submit_emr_blocked_without_sufficient_assessment(
    repository: Repository,
) -> None:
    patient, case = _owned_case(repository, suffix="b1")
    service = CaseService(
        repository, critical_agent=StubCriticalAgent(), settings=_settings(),
    )
    _intake(service, patient.id, case.id, "腹痛")

    # No assessment yet -> gate blocks.
    with pytest.raises(ProblemException) as no_assessment:
        service.submit(case.id, "submit-block-1", expected_revision=1)
    assert _code(no_assessment) == "CRITICAL_ASSESSMENT_REQUIRED"

    # Insufficient assessment -> still blocked.
    service.assess_critical(case.id, patient.id)
    with pytest.raises(ProblemException) as insufficient:
        service.submit(case.id, "submit-block-2", expected_revision=1)
    assert _code(insufficient) == "CRITICAL_ASSESSMENT_REQUIRED"
    assert repository.get_case(case.id).status == "draft"  # type: ignore[union-attr]


def test_submit_emr_allowed_after_sufficient_assessment(
    repository: Repository,
) -> None:
    patient, case = _owned_case(repository, suffix="b2")
    service = CaseService(
        repository, critical_agent=StubCriticalAgent(), settings=_settings(),
    )
    _intake(service, patient.id, case.id, "上腹钝痛持续三天")
    service.assess_critical(case.id, patient.id)

    result = service.submit(case.id, "submit-ok-1", expected_revision=1)

    assert result.case.status == "analyzing"
    assert result.case.analysis_status == "queued"
    assert result.job.case_id == case.id
    assert f"年龄：{result.case.age}岁" in result.case.raw_case_text
    assert f"性别：{result.case.sex}" in result.case.raw_case_text
    assert service.agent_case(case.id).case_text.startswith(
        f"年龄：{result.case.age}岁\n性别：{result.case.sex}\n"
    )
    assert "患者b2" not in result.case.raw_case_text
    assert "1360000002" not in result.case.raw_case_text


def test_submit_emr_disabled_mode_bypasses_gate(repository: Repository) -> None:
    patient, case = _owned_case(repository, suffix="b3")
    service = CaseService(
        repository, critical_agent=None, settings=_settings(mode="disabled"),
    )
    _intake(service, patient.id, case.id, "上腹钝痛持续三天")

    # No assessment at all, yet submit succeeds (decision C).
    result = service.submit(case.id, "submit-disabled-1", expected_revision=1)
    assert result.case.status == "analyzing"


def test_submit_emr_extracts_explicit_red_flags_before_agent_runtime(
    repository: Repository,
) -> None:
    patient, case = _owned_case(repository, suffix="b6")
    service = CaseService(
        repository, critical_agent=None, settings=_settings(mode="disabled"),
    )
    _intake(service, patient.id, case.id, "今天突然呕血并且头晕")

    result = service.submit(case.id, "submit-emr-red-flag", expected_revision=1)

    assert result.safety.urgency == "emergency"
    assert result.safety.flags == ["hematemesis"]
    assert result.case.base_urgency == "emergency"


def test_submit_emr_does_not_promote_explicitly_negated_red_flag(
    repository: Repository,
) -> None:
    patient, case = _owned_case(repository, suffix="b7")
    service = CaseService(
        repository, critical_agent=None, settings=_settings(mode="disabled"),
    )
    _intake(service, patient.id, case.id, "无呕血，只有上腹隐痛一天")

    result = service.submit(case.id, "submit-emr-negated-flag", expected_revision=1)

    assert result.safety.urgency == "routine"
    assert result.safety.flags == []


def test_submit_emr_keeps_coordinated_negative_symptom_list_routine(
    repository: Repository,
) -> None:
    patient, case = _owned_case(repository, suffix="b8")
    service = CaseService(
        repository, critical_agent=None, settings=_settings(mode="disabled"),
    )
    _intake(
        service,
        patient.id,
        case.id,
        "伴恶心和嗳气，无呕血、黑便、发热、胸痛或晕厥；尚未用药。",
    )

    result = service.submit(case.id, "submit-emr-negated-list", expected_revision=1)

    assert result.safety.urgency == "routine"
    assert result.safety.flags == []
    assert result.case.base_urgency == "routine"


def test_submit_emr_requires_chief_complaint(repository: Repository) -> None:
    patient, case = _owned_case(repository, suffix="b4")
    service = CaseService(
        repository, critical_agent=None, settings=_settings(mode="disabled"),
    )
    # No intake saved -> empty chief_complaint.
    with pytest.raises(ProblemException) as empty:
        service.submit(case.id, "submit-empty-1", expected_revision=0)
    assert _code(empty) == "VALIDATION_ERROR"


def test_submit_legacy_questionnaire_path_preserved_when_required(
    repository: Repository,
) -> None:
    patient, case = _owned_case(repository, suffix="b5")
    service = CaseService(
        repository, critical_agent=None,
        settings=_settings(mode="disabled", questionnaire=True),
    )
    # questionnaire_required=True takes the legacy path: missing CORE_QUESTIONS
    # answers -> VALIDATION_ERROR, and the sufficiency gate is never consulted.
    with pytest.raises(ProblemException) as legacy:
        service.submit(case.id, "submit-legacy-1", expected_revision=0)
    assert _code(legacy) == "VALIDATION_ERROR"
