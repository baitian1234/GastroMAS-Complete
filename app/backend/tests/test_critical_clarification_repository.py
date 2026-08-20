from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from gastromas_api.repository import Repository


@pytest.fixture
def repository(tmp_path: Path) -> Repository:
    return Repository(tmp_path / "gastromas.sqlite3")


def _case_id(repository: Repository) -> str:
    account, _profile = repository.create_patient_account(
        username="critical_repo_a",
        username_normalized="critical_repo_a",
        password_hash="scrypt$repo",
        display_name="患者repo",
        phone="13600000001",
        birth_date="1990-01-01",
        sex="女",
        emergency_contact_name=None,
        emergency_contact_phone=None,
    )
    case = repository.create_case_for_patient(patient_id=account.id, source="web")
    return case.id


def _prompts_json() -> str:
    return json.dumps(
        [
            {
                "id": "clarify_location",
                "dimension": "location",
                "prompt_text": "腹部哪个区域不舒服？",
                "expects": "free_text",
                "options": [],
            }
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    )


def _answers_json() -> str:
    return json.dumps(
        [{"prompt_id": "clarify_location", "value": "上腹正中"}],
        ensure_ascii=False,
        separators=(",", ":"),
    )


def test_present_illness_defaults_to_empty_and_round_trips(
    repository: Repository,
) -> None:
    case_id = _case_id(repository)
    assert repository.get_present_illness(case_id) == ""

    stamp = datetime(2026, 8, 18, 9, tzinfo=UTC)
    with repository.transaction() as connection:
        repository.upsert_present_illness(
            case_id, "上腹钝痛，餐后加重", updated_at=stamp, connection=connection,
        )
    assert repository.get_present_illness(case_id) == "上腹钝痛，餐后加重"

    later = stamp + timedelta(minutes=5)
    with repository.transaction() as connection:
        repository.upsert_present_illness(
            case_id, "上腹钝痛，餐后加重，已三天", updated_at=later,
            connection=connection,
        )
    assert repository.get_present_illness(case_id) == "上腹钝痛，餐后加重，已三天"
    with repository.connect() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM case_present_illness WHERE case_id = ?",
            (case_id,),
        ).fetchone()[0] == 1


def test_critical_assessment_latest_wins_by_assessed_at_then_id(
    repository: Repository,
) -> None:
    case_id = _case_id(repository)
    base = datetime(2026, 8, 18, 9, tzinfo=UTC)
    with repository.transaction() as connection:
        repository.insert_critical_assessment(
            connection=connection, case_id=case_id, mode="stub", sufficient=False,
            missing_dimensions_json="[]", follow_up_prompts_json=_prompts_json(),
            confidence=0.3, agent_version="gastromas-critical-stub-v0",
            round=0, max_rounds=5, notice=None, assessed_at=base,
        )
        repository.insert_critical_assessment(
            connection=connection, case_id=case_id, mode="stub", sufficient=True,
            missing_dimensions_json="[]", follow_up_prompts_json="[]",
            confidence=1.0, agent_version="gastromas-critical-stub-v0",
            round=1, max_rounds=5, notice=None, assessed_at=base + timedelta(seconds=1),
        )

    latest = repository.get_latest_critical_assessment(case_id)
    assert latest is not None
    assert latest.sufficient is True
    assert latest.round == 1
    assert latest.mode == "stub"


def test_critical_assessment_returns_none_when_absent(
    repository: Repository,
) -> None:
    case_id = _case_id(repository)
    assert repository.get_latest_critical_assessment(case_id) is None


def test_clarification_exchange_count_insert_list_and_round_order(
    repository: Repository,
) -> None:
    case_id = _case_id(repository)
    assert repository.count_clarification_exchanges(case_id) == 0
    assert repository.list_clarification_exchanges(case_id) == []

    base = datetime(2026, 8, 18, 10, tzinfo=UTC)
    with repository.transaction() as connection:
        first = repository.insert_clarification_exchange(
            connection=connection, case_id=case_id, round=1,
            prompts_json=_prompts_json(), answers_json=_answers_json(),
            appended_present_illness="问：腹部哪个区域不舒服？\n答：上腹正中",
            created_at=base,
        )
        second = repository.insert_clarification_exchange(
            connection=connection, case_id=case_id, round=2,
            prompts_json=_prompts_json(), answers_json=_answers_json(),
            appended_present_illness="问：腹部哪个区域不舒服？\n答：仍在上腹",
            created_at=base + timedelta(minutes=1),
        )

    assert repository.count_clarification_exchanges(case_id) == 2
    rows = repository.list_clarification_exchanges(case_id)
    assert [row.id for row in rows] == [first, second]
    assert [row.round for row in rows] == [1, 2]
    assert rows[0].appended_present_illness == (
        "问：腹部哪个区域不舒服？\n答：上腹正中"
    )


def test_critical_assessment_and_clarification_cascade_with_case(
    repository: Repository,
) -> None:
    case_id = _case_id(repository)
    with repository.transaction() as connection:
        repository.insert_critical_assessment(
            connection=connection, case_id=case_id, mode="stub", sufficient=False,
            missing_dimensions_json="[]", follow_up_prompts_json=_prompts_json(),
            confidence=0.3, agent_version="gastromas-critical-stub-v0",
            round=0, max_rounds=5, notice=None,
            assessed_at=datetime(2026, 8, 18, 9, tzinfo=UTC),
        )
        repository.insert_clarification_exchange(
            connection=connection, case_id=case_id, round=1,
            prompts_json=_prompts_json(), answers_json=_answers_json(),
            appended_present_illness="上腹正中",
            created_at=datetime(2026, 8, 18, 10, tzinfo=UTC),
        )
        repository.upsert_present_illness(
            case_id, "上腹正中", updated_at=datetime(2026, 8, 18, 10, tzinfo=UTC),
            connection=connection,
        )

    with repository.transaction() as connection:
        connection.execute("DELETE FROM cases WHERE id = ?", (case_id,))

    assert repository.get_present_illness(case_id) == ""
    assert repository.get_latest_critical_assessment(case_id) is None
    assert repository.list_clarification_exchanges(case_id) == []
    assert repository.count_clarification_exchanges(case_id) == 0