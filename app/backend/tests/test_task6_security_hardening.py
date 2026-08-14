from __future__ import annotations

import math
import sqlite3
import stat
from pathlib import Path

import pytest

from gastromas_api.problems import ProblemException
from gastromas_api.repository import ConsultationDraft, Repository, RepositoryDataError
from gastromas_api.service import CaseService


VALID_ANSWERS = {
    "chief_complaint": "合成腹痛",
    "duration": "d1_3",
    "red_flags": ["none"],
    "medication": "none",
    "age": 42,
    "sex": "unknown",
    "medical_history": "无特殊",
    "additional_information": "饭后加重",
}


def assert_exception_is_sanitized(error: BaseException, secret: str) -> None:
    assert error.__cause__ is None
    assert error.__context__ is None
    assert secret not in repr(error)
    assert secret not in repr(vars(error))


def test_corrupt_json_error_has_no_reachable_sensitive_exception(
    tmp_path: Path,
) -> None:
    repository = Repository(tmp_path / "db.sqlite3")
    case = repository.create_case(source="web")
    secret = "private-json-patient-text"
    with repository.transaction() as connection:
        connection.execute(
            """INSERT INTO answers(case_id, question_id, value_json, updated_at)
               VALUES (?, ?, ?, ?)""",
            (case.id, "chief_complaint", "{" + secret, "2026-07-12T00:00:00+00:00"),
        )

    with pytest.raises(RepositoryDataError, match="CORRUPT_RECORD") as exc_info:
        repository.get_answers(case.id)

    assert_exception_is_sanitized(exc_info.value, secret)


def test_service_validation_error_has_no_pydantic_input_chain(tmp_path: Path) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    secret = "private-doctor-note-never-reachable"
    case = service.create_case("web", "create-safe-001")

    with pytest.raises(ProblemException, match="VALIDATION_ERROR") as exc_info:
        service.save_consultation(
            case.id,
            {"doctor_id": "doctor-1", "doctor_notes": secret, "raw": secret},
            case.revision,
        )

    assert_exception_is_sanitized(exc_info.value, secret)


@pytest.mark.parametrize(
    "key",
    [
        "short",
        "contains space",
        "contains\nline",
        "nul\x00inside",
        "中文不允许-token",
        "x" * 129,
    ],
)
def test_idempotency_key_is_bounded_ascii_token(tmp_path: Path, key: str) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))

    with pytest.raises(ProblemException, match="VALIDATION_ERROR"):
        service.create_case("web", key)


@pytest.mark.parametrize("revision", [True, False, -1, 1.0, "1"])
def test_expected_revision_requires_exact_nonnegative_int(
    tmp_path: Path,
    revision: object,
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    case = service.create_case("web", "create-safe-001")

    with pytest.raises(ProblemException, match="VALIDATION_ERROR"):
        service.save_answers(case.id, VALID_ANSWERS, revision)  # type: ignore[arg-type]


def test_submit_requires_expected_revision_argument(tmp_path: Path) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    case = service.create_case("web", "create-safe-001")
    saved = service.save_answers(case.id, VALID_ANSWERS, case.revision)

    with pytest.raises(TypeError):
        service.submit(case.id, "submit-safe-01")
    assert service.get_case(case.id).revision == saved.revision


@pytest.mark.parametrize(
    "updates",
    [
        {"chief_complaint": ""},
        {"chief_complaint": "腹" * 501},
        {"duration": "2天"},
        {"red_flags": ["hematemesis", "hematemesis"]},
        {"red_flags": ["none", "hematemesis"]},
        {"red_flags": ["unknown-code"]},
        {"medication": "无"},
        {"age": True},
        {"age": math.nan},
        {"sex": "未知"},
        {"unknown_question": "not accepted"},
        {"additional_information": "补" * 2001},
    ],
)
def test_versioned_answer_schema_rejects_invalid_values(
    tmp_path: Path,
    updates: dict[str, object],
) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    case = service.create_case("web", "create-safe-001")

    with pytest.raises(ProblemException, match="VALIDATION_ERROR") as exc_info:
        service.save_answers(case.id, {**VALID_ANSWERS, **updates}, case.revision)

    assert exc_info.value.__context__ is None


def test_versioned_answer_codes_render_fixed_chinese_text(tmp_path: Path) -> None:
    service = CaseService(Repository(tmp_path / "db.sqlite3"))
    case = service.create_case("web", "create-safe-001")
    saved = service.save_answers(case.id, VALID_ANSWERS, case.revision)

    submitted = service.submit(
        case.id,
        "submit-safe-01",
        expected_revision=saved.revision,
    )

    text = submitted.case.raw_case_text
    assert "持续时间：1–3天" in text
    assert "危险信号：无" in text
    assert "长期用药：无长期用药" in text
    assert "性别：未知" in text
    assert "d1_3" not in text


def test_consultation_text_and_json_caps_are_strict() -> None:
    with pytest.raises(Exception):
        ConsultationDraft(doctor_id="doctor-1", transcript=["x" * 2001])
    with pytest.raises(Exception):
        ConsultationDraft(doctor_id="doctor-1", transcript=["x" * 2000] * 11)
    with pytest.raises(Exception):
        ConsultationDraft(doctor_id="doctor-1", doctor_notes="x" * 8001)


def test_parent_directory_symlink_is_rejected(tmp_path: Path) -> None:
    actual = tmp_path / "actual"
    actual.mkdir()
    linked_parent = tmp_path / "linked"
    linked_parent.symlink_to(actual, target_is_directory=True)

    with pytest.raises(RepositoryDataError, match="DATABASE_PATH_UNSAFE"):
        Repository(linked_parent / "db.sqlite3")


def test_partial_schema_claiming_current_version_fails_closed(tmp_path: Path) -> None:
    database = tmp_path / "partial.sqlite3"
    connection = sqlite3.connect(database)
    connection.execute(
        "CREATE TABLE schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    connection.execute(
        "INSERT INTO schema_migrations(version, applied_at) VALUES (2, '2026-07-12T00:00:00+00:00')"
    )
    connection.commit()
    connection.close()

    with pytest.raises(RepositoryDataError, match="DATABASE_CORRUPT") as exc_info:
        Repository(database)

    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None


def test_database_and_live_sidecars_are_mode_0600(tmp_path: Path) -> None:
    repository = Repository(tmp_path / "db.sqlite3")
    connection = repository.connect()
    try:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("CREATE TABLE IF NOT EXISTS sidecar_probe(value TEXT)")
        sidecars = [repository.path, Path(str(repository.path) + "-wal"), Path(str(repository.path) + "-shm")]
        assert all(path.exists() for path in sidecars)
        assert all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in sidecars)
    finally:
        connection.rollback()
        connection.close()


def test_transaction_closes_connection_when_begin_immediate_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = Repository(tmp_path / "db.sqlite3")

    class FailingConnection:
        closed = False
        rolled_back = False

        def execute(self, statement: str):
            assert statement == "BEGIN IMMEDIATE"
            raise sqlite3.OperationalError("synthetic lock")

        def rollback(self) -> None:
            self.rolled_back = True

        def close(self) -> None:
            self.closed = True

    connection = FailingConnection()
    monkeypatch.setattr(repository, "connect", lambda: connection)

    with pytest.raises(sqlite3.OperationalError, match="synthetic lock"):
        with repository.transaction():
            raise AssertionError("unreachable")

    assert connection.closed is True
    assert connection.rolled_back is False


def test_foreign_key_corruption_is_rejected_on_reopen(tmp_path: Path) -> None:
    database = tmp_path / "db.sqlite3"
    Repository(database)
    connection = sqlite3.connect(database)
    connection.execute("PRAGMA foreign_keys = OFF")
    connection.execute(
        """INSERT INTO answers(case_id, question_id, value_json, updated_at)
           VALUES (?, ?, ?, ?)""",
        (
            "00000000-0000-4000-8000-000000000000",
            "chief_complaint",
            '"synthetic"',
            "2026-07-12T00:00:00+00:00",
        ),
    )
    connection.commit()
    connection.close()

    with pytest.raises(RepositoryDataError, match="DATABASE_CORRUPT") as exc_info:
        Repository(database)

    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None
