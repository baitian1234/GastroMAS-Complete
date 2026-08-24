from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

import gastromas_api.repository as repository_module
import gastromas_api.service as service_module
from gastromas_api.agent.runtime import AnalysisResult
from gastromas_api.repository import Repository, RepositoryDataError
from gastromas_api.problems import ProblemException
from gastromas_api.service import CaseService


ACTIVE_CASE = "11111111-1111-4111-8111-111111111111"
WAITING_CASE = "22222222-2222-4222-8222-222222222222"
EXHAUSTED_CASE = "33333333-3333-4333-8333-333333333333"
OLDER_JOB = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1"
NEWER_JOB = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa2"
SUCCEEDED_JOB = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1"
NEWER_SUCCEEDED_JOB = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb2"
EXHAUSTED_JOB = "dddddddd-dddd-4ddd-8ddd-ddddddddddd1"
ACTIVE_SUCCEEDED_JOB = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeee1"
FIRST_FEEDBACK = "cccccccc-cccc-4ccc-8ccc-ccccccccccc1"
SECOND_FEEDBACK = "cccccccc-cccc-4ccc-8ccc-ccccccccccc2"
LEGACY_KEY_ONE = "legacy-feed-001"
LEGACY_KEY_TWO = "legacy-feed-002"
LEGACY_SUBMIT_KEY = "legacy-submit-01"
REVISION_ID = "ffffffff-ffff-4fff-8fff-fffffffffff1"
LONG_FEEDBACK = "cccccccc-cccc-4ccc-8ccc-ccccccccccc4"
BLANK_FEEDBACK = "cccccccc-cccc-4ccc-8ccc-ccccccccccc5"


@pytest.fixture(autouse=True)
def freeze_legacy_migration_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep hard-coded v1 idempotency rows active regardless of wall clock."""

    frozen = datetime(2026, 7, 13, tzinfo=UTC)
    monkeypatch.setattr(repository_module, "_now", lambda: frozen)
    monkeypatch.setattr(service_module, "_now", lambda: frozen)


V1_SCHEMA = """
CREATE TABLE schema_migrations (
    version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL
);
CREATE TABLE cases (
    id TEXT PRIMARY KEY, source TEXT NOT NULL, status TEXT NOT NULL,
    analysis_status TEXT NOT NULL, base_urgency TEXT NOT NULL,
    age INTEGER, sex TEXT NOT NULL, chief_complaint TEXT NOT NULL,
    raw_case_text TEXT NOT NULL, redacted_case_text TEXT NOT NULL,
    redaction_count INTEGER NOT NULL, claimed_by TEXT, revision INTEGER NOT NULL,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE answers (
    case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    question_id TEXT NOT NULL, value_json TEXT NOT NULL, updated_at TEXT NOT NULL,
    PRIMARY KEY(case_id, question_id)
);
CREATE TABLE analysis_jobs (
    id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    status TEXT NOT NULL, stage TEXT NOT NULL, progress INTEGER NOT NULL,
    attempt_count INTEGER NOT NULL, max_attempts INTEGER NOT NULL,
    claimed_by TEXT, error TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE analyses (
    case_id TEXT PRIMARY KEY REFERENCES cases(id) ON DELETE CASCADE,
    job_id TEXT NOT NULL UNIQUE REFERENCES analysis_jobs(id) ON DELETE CASCADE,
    result_json TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE consultations (
    case_id TEXT PRIMARY KEY REFERENCES cases(id) ON DELETE CASCADE,
    doctor_id TEXT NOT NULL, transcript_json TEXT NOT NULL,
    doctor_notes TEXT NOT NULL, assessment TEXT NOT NULL, plan TEXT NOT NULL,
    version INTEGER NOT NULL, saved_at TEXT NOT NULL, completed_at TEXT
);
CREATE TABLE revisions (
    id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    field TEXT NOT NULL, previous_json TEXT NOT NULL, next_json TEXT NOT NULL,
    reason TEXT NOT NULL, actor TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE feedback (
    id TEXT PRIMARY KEY, case_id TEXT NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    feedback_type TEXT NOT NULL, comment TEXT NOT NULL, actor TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE idempotency_records (
    actor TEXT NOT NULL, operation TEXT NOT NULL, resource_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL, payload_hash TEXT NOT NULL,
    response_type TEXT NOT NULL, response_ref TEXT NOT NULL,
    response_revision INTEGER, created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
    PRIMARY KEY(actor, operation, resource_id, idempotency_key)
);
CREATE TABLE audit_events (
    id TEXT PRIMARY KEY, actor TEXT NOT NULL, action TEXT NOT NULL,
    resource_type TEXT NOT NULL, resource_id TEXT NOT NULL,
    revision INTEGER NOT NULL, request_id TEXT, created_at TEXT NOT NULL
);
CREATE INDEX idx_jobs_claim ON analysis_jobs(status, created_at, id);
CREATE INDEX idx_cases_queue ON cases(status, base_urgency, created_at);
"""


def legacy_feedback_hash(
    feedback_type: str,
    comment: str,
    expected_revision: int,
) -> str:
    payload = json.dumps(
        {
            "feedback_type": feedback_type,
            "comment": comment,
            "expected_revision": expected_revision,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def strict_analysis_payload(case_id: str) -> dict[str, object]:
    actions = {
        "closed_nodes": [],
        "cut_edges": [],
        "rollback_required": False,
        "rewrite_required": False,
        "trigger_followup_questions": [],
    }
    payload: dict[str, object] = {
        "case_id": case_id,
        "evidence": {"evidence_nodes": [], "missing_key_evidence": []},
        "mechanisms": {"mechanisms": [], "uncertainties": []},
        "decisions": {
            "diagnoses": [],
            "differential_diagnoses": [],
            "recommended_exams": [],
            "management": [],
            "triage_departments": [],
            "reasoning_paths": [],
        },
        "critic": {
            "flags": [],
            "missing_info": [],
            "actions": actions,
            "can_conclude": True,
        },
        "review_recommendations": actions,
        "needs_clinician_review": False,
        "provenance": {
            "agent_version": "agent-v1",
            "prompt_version": "prompt-v1",
            "provider": "fixture",
            "provider_model": "fixture-model",
            "provider_api_version": "fixture-api-v1",
            "kg_version": "kg-v1",
            "index_version": "index-v1",
            "embedder_version": "embedder-v1",
            "retrieval_used": True,
        },
        "knowledge_citations": [],
        "generated_at": datetime(2026, 7, 12, 0, 2, 30, tzinfo=UTC),
    }
    return AnalysisResult.model_validate(payload).model_dump(mode="json")


def create_v1_database(path: Path) -> None:
    connection = sqlite3.connect(path)
    connection.executescript(V1_SCHEMA)
    connection.execute("PRAGMA user_version = 1")
    connection.execute(
        "INSERT INTO schema_migrations(version, applied_at) VALUES (1, ?)",
        ("2026-07-12T00:00:00+00:00",),
    )
    cases = (
        (
            ACTIVE_CASE, "web", "analyzing", "running", "routine", 42, "未知",
            "合成腹痛", "主要不适：合成腹痛", "主要不适：合成腹痛", 0, None, 2,
            "2026-07-12T00:00:00+00:00", "2026-07-12T00:02:00+00:00",
        ),
        (
            WAITING_CASE, "web", "waiting", "succeeded", "routine", 42, "未知",
            "合成腹胀", "主要不适：合成腹胀", "主要不适：合成腹胀", 0, None, 3,
            "2026-07-12T00:00:00+00:00", "2026-07-12T00:03:00+00:00",
        ),
        (
            EXHAUSTED_CASE, "web", "analyzing", "running", "routine", 42, "未知",
            "合成乏力", "主要不适：合成乏力", "主要不适：合成乏力", 0, None, 4,
            "2026-07-12T00:00:00+00:00", "2026-07-12T00:04:00+00:00",
        ),
    )
    connection.executemany(
        """INSERT INTO cases(
            id, source, status, analysis_status, base_urgency, age, sex,
            chief_complaint, raw_case_text, redacted_case_text, redaction_count,
            claimed_by, revision, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        cases,
    )
    jobs = (
        (
            OLDER_JOB, ACTIVE_CASE, "queued", "queued", 0, 0, 3, None, None,
            "2026-07-12T00:01:00+00:00", "2026-07-12T00:01:00+00:00",
        ),
        (
            NEWER_JOB, ACTIVE_CASE, "running", "retrieving", 20, 1, 3,
            "legacy-worker", None, "2026-07-12T00:02:00+00:00",
            "2026-07-12T00:02:00+00:00",
        ),
        (
            SUCCEEDED_JOB, WAITING_CASE, "succeeded", "succeeded", 100, 1, 3,
            "legacy-worker", None, "2026-07-12T00:03:00+00:00",
            "2026-07-12T00:03:00+00:00",
        ),
        (
            NEWER_SUCCEEDED_JOB, WAITING_CASE,
            "succeeded", "succeeded", 100, 1, 3,
            "legacy-worker", None, "2026-07-12T00:03:30+00:00",
            "2026-07-12T00:03:30+00:00",
        ),
        (
            EXHAUSTED_JOB, EXHAUSTED_CASE, "running", "retrieving", 30, 3, 3,
            "legacy-worker", None, "2026-07-12T00:04:00+00:00",
            "2026-07-12T00:04:00+00:00",
        ),
    )
    connection.executemany(
        """INSERT INTO analysis_jobs(
            id, case_id, status, stage, progress, attempt_count, max_attempts,
            claimed_by, error, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        jobs,
    )
    connection.execute(
        """INSERT INTO analyses(case_id, job_id, result_json, created_at)
           VALUES (?, ?, ?, ?)""",
        (
            WAITING_CASE,
            SUCCEEDED_JOB,
            json.dumps(strict_analysis_payload(WAITING_CASE), ensure_ascii=False),
            "2026-07-12T00:03:00+00:00",
        ),
    )
    feedback = (
        (
            FIRST_FEEDBACK, WAITING_CASE, "analysis_quality", "  合成反馈  ",
            "doctor-1", "2026-07-12T00:01:00+00:00",
        ),
        (
            SECOND_FEEDBACK, WAITING_CASE,
            "analysis_quality", "合成反馈", "doctor-1",
            "2026-07-12T00:02:00+00:00",
        ),
        (
            "cccccccc-cccc-4ccc-8ccc-ccccccccccc3", WAITING_CASE,
            "helpful", "另一条反馈", "doctor-1",
            "2026-07-12T00:03:00+00:00",
        ),
    )
    connection.executemany(
        """INSERT INTO feedback(
            id, case_id, feedback_type, comment, actor, created_at
        ) VALUES (?, ?, ?, ?, ?, ?)""",
        feedback,
    )
    connection.executemany(
        """INSERT INTO idempotency_records(
            actor, operation, resource_id, idempotency_key, payload_hash,
            response_type, response_ref, response_revision, created_at, expires_at
        ) VALUES (?, 'feedback', ?, ?, ?, 'feedback', ?, ?, ?, ?)""",
        (
            (
                "doctor-1", WAITING_CASE, LEGACY_KEY_ONE,
                legacy_feedback_hash("analysis_quality", "  合成反馈  ", 1),
                FIRST_FEEDBACK, 2, "2026-07-12T00:01:00+00:00",
                "2026-07-13T00:01:00+00:00",
            ),
            (
                "doctor-1", WAITING_CASE, LEGACY_KEY_TWO,
                legacy_feedback_hash("analysis_quality", "合成反馈", 2),
                SECOND_FEEDBACK, 3, "2026-07-12T00:02:00+00:00",
                "2026-07-13T00:02:00+00:00",
            ),
        ),
    )
    connection.execute(
        """INSERT INTO idempotency_records(
            actor, operation, resource_id, idempotency_key, payload_hash,
            response_type, response_ref, response_revision, created_at, expires_at
        ) VALUES ('patient', 'submit', ?, ?, ?, 'job', ?, 2, ?, ?)""",
        (
            ACTIVE_CASE,
            LEGACY_SUBMIT_KEY,
            "a" * 64,
            NEWER_JOB,
            "2026-07-12T00:02:00+00:00",
            "2026-07-13T00:02:00+00:00",
        ),
    )
    connection.commit()
    connection.close()


def test_real_v1_data_migrates_to_claimable_consistent_v3(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database = tmp_path / "legacy.sqlite3"
    create_v1_database(database)
    monkeypatch.setattr(
        repository_module,
        "_now",
        lambda: datetime(2026, 7, 13, tzinfo=UTC),
    )

    repository = Repository(database)

    active = repository.get_case(ACTIVE_CASE)
    assert active is not None
    assert active.analysis_status == "queued"
    assert active.current_job_id == NEWER_JOB
    assert active.revision == 3
    assert active.updated_at == datetime(2026, 7, 13, tzinfo=UTC)
    migrated_current = repository.get_job(NEWER_JOB)
    assert migrated_current.status == "queued"
    assert migrated_current.updated_at == datetime(2026, 7, 13, tzinfo=UTC)
    displaced = repository.get_job(OLDER_JOB)
    assert displaced.status == "failed"
    assert displaced.error == "ANALYSIS_FAILED"
    assert displaced.updated_at == datetime(2026, 7, 13, tzinfo=UTC)
    terminal = repository.get_case(WAITING_CASE)
    assert terminal is not None and terminal.current_job_id == SUCCEEDED_JOB
    assert terminal.revision == 4
    assert repository.get_analysis(WAITING_CASE).case_id == WAITING_CASE
    exhausted = repository.get_case(EXHAUSTED_CASE)
    assert exhausted is not None
    assert exhausted.status == "analysis_failed"
    assert exhausted.analysis_status == "failed"
    assert exhausted.current_job_id == EXHAUSTED_JOB
    assert exhausted.revision == 5
    exhausted_job = repository.get_job(EXHAUSTED_JOB)
    assert exhausted_job.status == "failed"
    assert exhausted_job.error == "ANALYSIS_FAILED"

    claimed = repository.claim_next_job("worker-v2", lease_seconds=10)
    assert claimed is not None and claimed.id == NEWER_JOB
    with repository.transaction() as connection:
        connection.execute(
            "UPDATE analysis_jobs SET lease_expires_at = ? WHERE id = ?",
            ("2000-01-01T00:00:00+00:00", claimed.id),
        )
    assert repository.recover_running_jobs(max_attempts=3) == 1
    assert repository.get_job(NEWER_JOB).status == "queued"

    migrated_feedback = repository.list_feedback(WAITING_CASE)
    assert len(migrated_feedback) == 2
    assert migrated_feedback[0].id == FIRST_FEEDBACK
    assert migrated_feedback[0].comment == "  合成反馈  "
    assert migrated_feedback[0].category == "other"
    assert migrated_feedback[0].target == "analysis"
    assert migrated_feedback[0].content_hash == hashlib.sha256(
        "合成反馈".encode("utf-8")
    ).hexdigest()
    assert migrated_feedback[1].category == "helpful"

    with repository.connect() as connection:
        migrated_refs = {
            row["idempotency_key"]: row["response_ref"]
            for row in connection.execute(
                """SELECT idempotency_key, response_ref
                   FROM idempotency_records WHERE operation = 'feedback'"""
            ).fetchall()
        }
        submit_record = connection.execute(
            """SELECT response_type, response_ref, response_revision
               FROM idempotency_records WHERE idempotency_key = ?""",
            (LEGACY_SUBMIT_KEY,),
        ).fetchone()
    assert migrated_refs == {
        LEGACY_KEY_ONE: FIRST_FEEDBACK,
        LEGACY_KEY_TWO: FIRST_FEEDBACK,
    }
    assert tuple(submit_record) == ("job", NEWER_JOB, 2)

    service = CaseService(repository)
    duplicate = service.feedback(
        WAITING_CASE,
        category="other",
        target="analysis",
        comment="合成反馈",
        doctor_id="doctor-1",
        expected_revision=terminal.revision,
        idempotency_key="feedback-v1dupe",
    )
    assert duplicate.id == FIRST_FEEDBACK
    replay_one = service.feedback(
        WAITING_CASE,
        category="other",
        target="analysis",
        comment="合成反馈",
        doctor_id="doctor-1",
        expected_revision=1,
        idempotency_key=LEGACY_KEY_ONE,
    )
    replay_two = service.feedback(
        WAITING_CASE,
        category="other",
        target="analysis",
        comment="合成反馈",
        doctor_id="doctor-1",
        expected_revision=2,
        idempotency_key=LEGACY_KEY_TWO,
    )
    assert replay_one.id == FIRST_FEEDBACK
    assert replay_two.id == FIRST_FEEDBACK
    with pytest.raises(ProblemException, match="IDEMPOTENCY_CONFLICT"):
        service.feedback(
            WAITING_CASE,
            category="other",
            target="analysis",
            comment="不同内容",
            doctor_id="doctor-1",
            expected_revision=1,
            idempotency_key=LEGACY_KEY_ONE,
        )
    assert len(repository.list_feedback(WAITING_CASE)) == 2

    with repository.connect() as connection:
        versions = [
            row[0]
            for row in connection.execute(
                "SELECT version FROM schema_migrations ORDER BY version"
            )
        ]
    assert versions == [1, 2, 3, 4, 5, 6]


def test_v1_feedback_hash_migration_failure_rolls_back_every_schema_change(
    tmp_path: Path,
) -> None:
    database = tmp_path / "legacy-corrupt.sqlite3"
    create_v1_database(database)
    connection = sqlite3.connect(database)
    original_hash = connection.execute(
        """SELECT payload_hash FROM idempotency_records
           WHERE idempotency_key = ?""",
        (LEGACY_KEY_ONE,),
    ).fetchone()[0]
    connection.execute(
        """UPDATE idempotency_records SET response_revision = NULL
           WHERE idempotency_key = ?""",
        (LEGACY_KEY_ONE,),
    )
    connection.commit()
    connection.close()

    with pytest.raises(RepositoryDataError, match="DATABASE_CORRUPT") as exc_info:
        Repository(database)
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None

    connection = sqlite3.connect(database)
    versions = [
        row[0]
        for row in connection.execute(
            "SELECT version FROM schema_migrations ORDER BY version"
        ).fetchall()
    ]
    case_columns = {
        row[1] for row in connection.execute("PRAGMA table_info(cases)").fetchall()
    }
    feedback_count = connection.execute("SELECT COUNT(*) FROM feedback").fetchone()[0]
    preserved_hash = connection.execute(
        """SELECT payload_hash FROM idempotency_records
           WHERE idempotency_key = ?""",
        (LEGACY_KEY_ONE,),
    ).fetchone()[0]
    connection.close()

    assert versions == [1]
    assert "current_job_id" not in case_columns
    assert feedback_count == 3
    assert preserved_hash == original_hash


def assert_v1_rollback(
    database: Path,
    *,
    expected_hash: str | None = None,
    expected_response_revision: int | None = None,
    job_id: str | None = None,
    expected_attempts: tuple[int, int] | None = None,
) -> None:
    connection = sqlite3.connect(database)
    versions = [
        row[0]
        for row in connection.execute(
            "SELECT version FROM schema_migrations ORDER BY version"
        ).fetchall()
    ]
    columns = {
        table: {
            row[1]
            for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
        }
        for table in ("cases", "analysis_jobs", "feedback")
    }
    assert versions == [1]
    assert "current_job_id" not in columns["cases"]
    assert {"claim_token", "lease_expires_at"}.isdisjoint(
        columns["analysis_jobs"]
    )
    assert {"category", "target", "content_hash"}.isdisjoint(columns["feedback"])
    assert connection.execute("SELECT COUNT(*) FROM feedback").fetchone()[0] == 3
    feedback = connection.execute(
        """SELECT feedback_type, comment FROM feedback
           WHERE id = ?""",
        (FIRST_FEEDBACK,),
    ).fetchone()
    assert feedback == ("analysis_quality", "  合成反馈  ")
    if expected_hash is not None:
        idempotency = connection.execute(
            """SELECT payload_hash, response_revision FROM idempotency_records
               WHERE idempotency_key = ?""",
            (LEGACY_KEY_ONE,),
        ).fetchone()
        assert idempotency[0] == expected_hash
        if expected_response_revision is not None:
            assert idempotency[1] == expected_response_revision
    if job_id is not None and expected_attempts is not None:
        values = connection.execute(
            """SELECT status, stage, progress, attempt_count, max_attempts,
                      claimed_by, error
               FROM analysis_jobs
               WHERE id = ?""",
            (job_id,),
        ).fetchone()
        assert tuple(values) == (
            "queued", "queued", 0, *expected_attempts, None, None,
        )
    connection.close()


def v1_snapshot(database: Path) -> tuple[str, int]:
    connection = sqlite3.connect(database)
    snapshot = "\n".join(connection.iterdump())
    user_version = connection.execute("PRAGMA user_version").fetchone()[0]
    connection.close()
    return snapshot, user_version


def assert_v1_rejected_unchanged(database: Path) -> None:
    before = v1_snapshot(database)
    with pytest.raises(RepositoryDataError, match="DATABASE_CORRUPT") as exc_info:
        Repository(database)
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None
    assert v1_snapshot(database) == before


def insert_succeeded_job_and_analysis(
    connection: sqlite3.Connection,
    *,
    case_id: str,
    job_id: str,
) -> None:
    connection.execute(
        """INSERT INTO analysis_jobs(
            id, case_id, status, stage, progress, attempt_count, max_attempts,
            claimed_by, error, created_at, updated_at
        ) VALUES (?, ?, 'succeeded', 'succeeded', 100, 1, 3,
                  'legacy-worker', NULL, ?, ?)""",
        (
            job_id,
            case_id,
            "2026-07-12T00:02:30+00:00",
            "2026-07-12T00:02:30+00:00",
        ),
    )
    connection.execute(
        """INSERT INTO analyses(case_id, job_id, result_json, created_at)
           VALUES (?, ?, ?, ?)""",
        (
            case_id,
            job_id,
            json.dumps(strict_analysis_payload(case_id), ensure_ascii=False),
            "2026-07-12T00:02:30+00:00",
        ),
    )


def insert_consultation(
    connection: sqlite3.Connection,
    *,
    case_id: str = WAITING_CASE,
    doctor_id: str = "doctor-1",
    completed_at: str | None = None,
    saved_at: str = "2026-07-12T00:03:30+00:00",
    transcript: list[str] | None = None,
    doctor_notes: str = "",
    assessment: str = "",
    plan: str = "",
) -> None:
    connection.execute(
        """INSERT INTO consultations(
            case_id, doctor_id, transcript_json, doctor_notes,
            assessment, plan, version, saved_at, completed_at
        ) VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)""",
        (
            case_id,
            doctor_id,
            json.dumps(transcript or [], ensure_ascii=False),
            doctor_notes,
            assessment,
            plan,
            saved_at,
            completed_at,
        ),
    )


def insert_revision(
    connection: sqlite3.Connection,
    *,
    case_id: str = WAITING_CASE,
    actor: str = "doctor-1",
    reason: str = "合成修订",
    created_at: str = "2026-07-12T00:04:00+00:00",
) -> None:
    connection.execute(
        """INSERT INTO revisions(
            id, case_id, field, previous_json, next_json,
            reason, actor, created_at
        ) VALUES (?, ?, 'assessment', ?, ?, ?, ?, ?)""",
        (
            REVISION_ID,
            case_id,
            json.dumps("旧内容", ensure_ascii=False),
            json.dumps("新内容", ensure_ascii=False),
            reason,
            actor,
            created_at,
        ),
    )


def test_v1_feedback_tampered_hash_fails_and_rolls_back(tmp_path: Path) -> None:
    database = tmp_path / "legacy-tampered-hash.sqlite3"
    create_v1_database(database)
    tampered = "0" * 64
    connection = sqlite3.connect(database)
    connection.execute(
        "UPDATE idempotency_records SET payload_hash = ? WHERE idempotency_key = ?",
        (tampered, LEGACY_KEY_ONE),
    )
    connection.commit()
    connection.close()

    with pytest.raises(RepositoryDataError, match="DATABASE_CORRUPT") as exc_info:
        Repository(database)
    assert exc_info.value.__cause__ is None
    assert exc_info.value.__context__ is None
    assert_v1_rollback(
        database,
        expected_hash=tampered,
        expected_response_revision=2,
    )


def test_v1_feedback_response_revision_cannot_exceed_case_revision(
    tmp_path: Path,
) -> None:
    database = tmp_path / "legacy-future-revision.sqlite3"
    create_v1_database(database)
    response_revision = 99
    expected_hash = legacy_feedback_hash(
        "analysis_quality",
        "  合成反馈  ",
        response_revision - 1,
    )
    connection = sqlite3.connect(database)
    connection.execute(
        """UPDATE idempotency_records
           SET response_revision = ?, payload_hash = ?
           WHERE idempotency_key = ?""",
        (response_revision, expected_hash, LEGACY_KEY_ONE),
    )
    connection.commit()
    connection.close()

    with pytest.raises(RepositoryDataError, match="DATABASE_CORRUPT"):
        Repository(database)
    assert_v1_rollback(
        database,
        expected_hash=expected_hash,
        expected_response_revision=response_revision,
    )


@pytest.mark.parametrize(
    ("attempt_count", "max_attempts"),
    [(4, 3), (-1, 3), (0, 0), (0, 21)],
)
def test_v1_invalid_job_attempt_bounds_roll_back_unchanged(
    tmp_path: Path,
    attempt_count: int,
    max_attempts: int,
) -> None:
    database = tmp_path / f"legacy-attempt-{attempt_count}-{max_attempts}.sqlite3"
    create_v1_database(database)
    connection = sqlite3.connect(database)
    connection.execute(
        """UPDATE analysis_jobs SET attempt_count = ?, max_attempts = ?
           WHERE id = ?""",
        (attempt_count, max_attempts, OLDER_JOB),
    )
    connection.commit()
    connection.close()

    with pytest.raises(RepositoryDataError, match="DATABASE_CORRUPT"):
        Repository(database)
    assert_v1_rollback(
        database,
        job_id=OLDER_JOB,
        expected_attempts=(attempt_count, max_attempts),
    )


def test_v1_post_migration_case_job_semantics_fail_closed(tmp_path: Path) -> None:
    database = tmp_path / "legacy-cross-table.sqlite3"
    create_v1_database(database)
    connection = sqlite3.connect(database)
    connection.execute(
        """UPDATE cases SET status = 'draft', analysis_status = 'not_started'
           WHERE id = ?""",
        (ACTIVE_CASE,),
    )
    connection.commit()
    connection.close()

    with pytest.raises(RepositoryDataError, match="DATABASE_CORRUPT"):
        Repository(database)
    assert_v1_rollback(database)
    connection = sqlite3.connect(database)
    assert connection.execute(
        "SELECT status, analysis_status FROM cases WHERE id = ?",
        (ACTIVE_CASE,),
    ).fetchone() == ("draft", "not_started")
    connection.close()


@pytest.mark.parametrize(
    ("assignment", "values"),
    [
        ("stage = ?", ("queued",)),
        ("progress = ?", (0,)),
        ("claimed_by = ?", (None,)),
        ("error = ?", ("ANALYSIS_FAILED",)),
        ("attempt_count = ?", (0,)),
        ("updated_at = ?", ("2026-07-11T23:59:00+00:00",)),
        ("id = ?", ("not-a-uuid",)),
    ],
)
def test_v1_full_job_state_is_validated_before_normalization(
    tmp_path: Path,
    assignment: str,
    values: tuple[object, ...],
) -> None:
    database = tmp_path / f"legacy-bad-job-{assignment[:5]}.sqlite3"
    create_v1_database(database)
    connection = sqlite3.connect(database)
    connection.execute(
        f"UPDATE analysis_jobs SET {assignment} WHERE id = ?",
        (*values, NEWER_JOB),
    )
    connection.commit()
    connection.close()

    assert_v1_rejected_unchanged(database)


@pytest.mark.parametrize(
    "corruption",
    ["created_at", "identifier", "feedback_type", "comment"],
)
def test_v1_feedback_is_validated_before_duplicate_deletion(
    tmp_path: Path,
    corruption: str,
) -> None:
    database = tmp_path / f"legacy-bad-feedback-{corruption}.sqlite3"
    create_v1_database(database)
    connection = sqlite3.connect(database)
    if corruption == "created_at":
        connection.execute(
            "UPDATE feedback SET created_at = 'not-a-time' WHERE id = ?",
            (SECOND_FEEDBACK,),
        )
    elif corruption == "identifier":
        connection.execute(
            "UPDATE feedback SET id = 'not-a-uuid' WHERE id = ?",
            (SECOND_FEEDBACK,),
        )
        connection.execute(
            """UPDATE idempotency_records SET response_ref = 'not-a-uuid'
               WHERE idempotency_key = ?""",
            (LEGACY_KEY_TWO,),
        )
    else:
        feedback_type = (
            "x" * 101 if corruption == "feedback_type" else "analysis_quality"
        )
        comment = (
            "合成反馈" if corruption == "feedback_type" else "合成反馈" + " " * 2001
        )
        connection.execute(
            """UPDATE feedback SET feedback_type = ?, comment = ?
               WHERE id = ?""",
            (feedback_type, comment, SECOND_FEEDBACK),
        )
        connection.execute(
            """UPDATE idempotency_records SET payload_hash = ?
               WHERE idempotency_key = ?""",
            (
                legacy_feedback_hash(feedback_type, comment, 2),
                LEGACY_KEY_TWO,
            ),
        )
    connection.commit()
    connection.close()

    assert_v1_rejected_unchanged(database)


@pytest.mark.parametrize(
    "corruption",
    [
        "missing",
        "result_case",
        "wrong_job",
        "malformed_result",
        "created_at",
        "residual_non_succeeded",
    ],
)
def test_v1_analysis_relationships_and_payload_fail_closed(
    tmp_path: Path,
    corruption: str,
) -> None:
    database = tmp_path / f"legacy-bad-analysis-{corruption}.sqlite3"
    create_v1_database(database)
    connection = sqlite3.connect(database)
    if corruption == "missing":
        connection.execute("DELETE FROM analyses WHERE case_id = ?", (WAITING_CASE,))
    elif corruption == "result_case":
        connection.execute(
            "UPDATE analyses SET result_json = ? WHERE case_id = ?",
            (
                json.dumps(strict_analysis_payload(ACTIVE_CASE), ensure_ascii=False),
                WAITING_CASE,
            ),
        )
    elif corruption == "wrong_job":
        connection.execute(
            "UPDATE analyses SET job_id = ? WHERE case_id = ?",
            (NEWER_JOB, WAITING_CASE),
        )
    elif corruption == "malformed_result":
        connection.execute(
            "UPDATE analyses SET result_json = '{}' WHERE case_id = ?",
            (WAITING_CASE,),
        )
    elif corruption == "created_at":
        connection.execute(
            "UPDATE analyses SET created_at = 'not-a-time' WHERE case_id = ?",
            (WAITING_CASE,),
        )
    else:
        insert_succeeded_job_and_analysis(
            connection,
            case_id=ACTIVE_CASE,
            job_id=ACTIVE_SUCCEEDED_JOB,
        )
    connection.commit()
    connection.close()

    assert_v1_rejected_unchanged(database)


@pytest.mark.parametrize(
    "corruption",
    [
        "in_consultation_missing",
        "doctor_mismatch",
        "open_case_completed_record",
        "completed_missing",
        "completed_open_record",
        "unexpected_waiting_record",
        "saved_at",
    ],
)
def test_v1_consultation_case_relationships_fail_closed(
    tmp_path: Path,
    corruption: str,
) -> None:
    database = tmp_path / f"legacy-bad-consultation-{corruption}.sqlite3"
    create_v1_database(database)
    connection = sqlite3.connect(database)
    if corruption.startswith("completed"):
        connection.execute(
            "UPDATE cases SET status = 'completed', claimed_by = 'doctor-1' WHERE id = ?",
            (WAITING_CASE,),
        )
        if corruption == "completed_open_record":
            insert_consultation(connection, completed_at=None)
    elif corruption == "unexpected_waiting_record":
        insert_consultation(connection)
    else:
        connection.execute(
            """UPDATE cases SET status = 'in_consultation', claimed_by = 'doctor-1'
               WHERE id = ?""",
            (WAITING_CASE,),
        )
        if corruption == "doctor_mismatch":
            insert_consultation(connection, doctor_id="doctor-2")
        elif corruption == "open_case_completed_record":
            insert_consultation(
                connection,
                completed_at="2026-07-12T00:03:30+00:00",
            )
        elif corruption == "saved_at":
            insert_consultation(connection, saved_at="not-a-time")
    connection.commit()
    connection.close()

    assert_v1_rejected_unchanged(database)


@pytest.mark.parametrize(
    "corruption",
    ["revision_without_completed_consultation", "revision_actor", "revision_time"],
)
def test_v1_revision_requires_matching_completed_consultation(
    tmp_path: Path,
    corruption: str,
) -> None:
    database = tmp_path / f"legacy-bad-revision-{corruption}.sqlite3"
    create_v1_database(database)
    connection = sqlite3.connect(database)
    if corruption == "revision_without_completed_consultation":
        insert_revision(connection)
    else:
        connection.execute(
            "UPDATE cases SET status = 'completed', claimed_by = 'doctor-1' WHERE id = ?",
            (WAITING_CASE,),
        )
        completed_at = (
            "2026-07-12T00:05:00+00:00"
            if corruption == "revision_time"
            else "2026-07-12T00:03:30+00:00"
        )
        insert_consultation(
            connection,
            completed_at=completed_at,
            saved_at="2026-07-12T00:05:00+00:00",
        )
        insert_revision(
            connection,
            actor="doctor-2" if corruption == "revision_actor" else "doctor-1",
        )
    connection.commit()
    connection.close()

    assert_v1_rejected_unchanged(database)


@pytest.mark.parametrize("corruption", ["draft_with_jobs", "submitted", "cancelled"])
def test_v1_case_job_state_matrix_fails_closed(
    tmp_path: Path,
    corruption: str,
) -> None:
    database = tmp_path / f"legacy-bad-case-state-{corruption}.sqlite3"
    create_v1_database(database)
    connection = sqlite3.connect(database)
    if corruption == "draft_with_jobs":
        connection.execute(
            """UPDATE cases SET status = 'draft', analysis_status = 'not_started'
               WHERE id = ?""",
            (ACTIVE_CASE,),
        )
        connection.execute(
            """UPDATE analysis_jobs SET status = 'failed', stage = 'failed',
               error = 'ANALYSIS_FAILED' WHERE case_id = ?""",
            (ACTIVE_CASE,),
        )
    elif corruption == "submitted":
        connection.execute(
            "UPDATE cases SET status = 'submitted', analysis_status = 'queued' WHERE id = ?",
            (ACTIVE_CASE,),
        )
    else:
        connection.execute(
            """UPDATE cases SET status = 'waiting', analysis_status = 'cancelled'
               WHERE id = ?""",
            (WAITING_CASE,),
        )
        connection.execute(
            """UPDATE analysis_jobs SET status = 'cancelled', stage = 'cancelled',
               error = 'ANALYSIS_CANCELLED' WHERE id = ?""",
            (SUCCEEDED_JOB,),
        )
    connection.commit()
    connection.close()

    assert_v1_rejected_unchanged(database)


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("created_at", "not-a-time"),
        ("expires_at", "not-a-time"),
        ("payload_hash", "not-a-hash"),
        ("response_ref", "not-a-ref"),
        ("response_revision", 999),
        ("response_type", "case"),
        ("operation", "unknown_operation"),
    ],
)
def test_v1_active_idempotency_records_are_structurally_validated(
    tmp_path: Path,
    column: str,
    value: object,
) -> None:
    database = tmp_path / f"legacy-bad-idempotency-{column}.sqlite3"
    create_v1_database(database)
    connection = sqlite3.connect(database)
    connection.execute(
        f"UPDATE idempotency_records SET {column} = ? WHERE idempotency_key = ?",
        (value, LEGACY_SUBMIT_KEY),
    )
    connection.commit()
    connection.close()

    assert_v1_rejected_unchanged(database)


def test_v1_expired_idempotency_is_deleted_before_payload_validation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database = tmp_path / "legacy-expired-idempotency.sqlite3"
    create_v1_database(database)
    connection = sqlite3.connect(database)
    connection.execute(
        """UPDATE idempotency_records
           SET payload_hash = 'tampered', response_ref = 'not-a-ref',
               response_revision = 999, expires_at = '2000-01-01T00:00:00+00:00'
           WHERE idempotency_key = ?""",
        (LEGACY_SUBMIT_KEY,),
    )
    connection.commit()
    connection.close()
    monkeypatch.setattr(
        repository_module,
        "_now",
        lambda: datetime(2026, 7, 13, tzinfo=UTC),
    )

    repository = Repository(database)

    with repository.connect() as connection:
        assert connection.execute(
            "SELECT 1 FROM idempotency_records WHERE idempotency_key = ?",
            (LEGACY_SUBMIT_KEY,),
        ).fetchone() is None


def test_v1_expired_idempotency_with_malformed_time_rolls_back(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database = tmp_path / "legacy-expired-malformed-time.sqlite3"
    create_v1_database(database)
    connection = sqlite3.connect(database)
    connection.execute(
        """UPDATE idempotency_records
           SET created_at = 'not-a-time', expires_at = '2026-07-12T23:00:00+00:00'
           WHERE idempotency_key = ?""",
        (LEGACY_SUBMIT_KEY,),
    )
    connection.commit()
    connection.close()
    monkeypatch.setattr(
        repository_module,
        "_now",
        lambda: datetime(2026, 7, 13, tzinfo=UTC),
    )

    assert_v1_rejected_unchanged(database)


def feedback_index_shape(connection: sqlite3.Connection) -> tuple[int, int, list[str]]:
    index_row = next(
        row
        for row in connection.execute("PRAGMA index_list(feedback)").fetchall()
        if row[1] == "idx_feedback_content_unique"
    )
    columns = [
        row[2]
        for row in connection.execute(
            "PRAGMA index_info(idx_feedback_content_unique)"
        ).fetchall()
    ]
    return index_row[2], index_row[4], columns


def test_v1_wrong_named_feedback_index_is_rebuilt(tmp_path: Path) -> None:
    database = tmp_path / "legacy-wrong-index.sqlite3"
    create_v1_database(database)
    connection = sqlite3.connect(database)
    connection.execute(
        "CREATE UNIQUE INDEX idx_feedback_content_unique ON feedback(id)"
    )
    connection.commit()
    connection.close()

    repository = Repository(database)

    with repository.connect() as connection:
        assert feedback_index_shape(connection) == (
            1,
            0,
            ["case_id", "actor", "category", "target", "content_hash"],
        )


def test_v2_reopen_rejects_wrong_named_feedback_index(tmp_path: Path) -> None:
    database = tmp_path / "v2-wrong-index.sqlite3"
    repository = Repository(database)
    with repository.transaction() as connection:
        connection.execute("DROP INDEX idx_feedback_content_unique")
        connection.execute(
            "CREATE UNIQUE INDEX idx_feedback_content_unique ON feedback(id)"
        )

    with pytest.raises(RepositoryDataError, match="DATABASE_CORRUPT"):
        Repository(database)


def database_schema_signature(database: Path) -> dict[str, object]:
    connection = sqlite3.connect(database)
    tables = sorted(
        row[0]
        for row in connection.execute(
            """SELECT name FROM sqlite_master
               WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"""
        )
    )
    signature: dict[str, object] = {}
    for table in tables:
        columns = tuple(
            sorted(
                (
                    row[1],
                    row[2].upper(),
                    row[3],
                    row[4],
                    row[5],
                )
                for row in connection.execute(f"PRAGMA table_info({table})")
            )
        )
        foreign_keys = tuple(
            sorted(
                (
                    row[2], row[3], row[4], row[5], row[6], row[7]
                )
                for row in connection.execute(f"PRAGMA foreign_key_list({table})")
            )
        )
        indexes = []
        for row in connection.execute(f"PRAGMA index_list({table})"):
            index_name = row[1]
            index_columns = tuple(
                item[2]
                for item in connection.execute(f"PRAGMA index_info({index_name})")
            )
            indexes.append((row[2], row[3], row[4], index_columns))
        signature[table] = (
            columns,
            foreign_keys,
            tuple(sorted(indexes, key=repr)),
        )
    connection.close()
    return signature


def test_migrated_v1_accepts_new_feedback_with_revision_and_idempotency(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migrated_path = tmp_path / "migrated.sqlite3"
    create_v1_database(migrated_path)
    monkeypatch.setattr(
        repository_module,
        "_now",
        lambda: datetime(2026, 7, 13, tzinfo=UTC),
    )
    migrated = Repository(migrated_path)

    service = CaseService(migrated)
    before = service.get_case(WAITING_CASE)
    added = service.feedback(
        WAITING_CASE,
        category="incorrect",
        target="analysis",
        comment="迁移后新增反馈",
        doctor_id="doctor-2",
        expected_revision=before.revision,
        idempotency_key="migrated-feedback-001",
    )
    after = service.get_case(WAITING_CASE)
    assert added.comment == "迁移后新增反馈"
    assert after.revision == before.revision + 1
    with migrated.connect() as connection:
        stored = connection.execute(
            """SELECT response_type, response_ref, response_revision
               FROM idempotency_records
               WHERE actor = 'doctor-2' AND operation = 'feedback'
                 AND resource_id = ? AND idempotency_key = ?""",
            (WAITING_CASE, "migrated-feedback-001"),
        ).fetchone()
    assert tuple(stored) == ("feedback", added.id, after.revision)


def test_migrated_v1_schema_matches_fresh_v3(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migrated_path = tmp_path / "migrated-schema.sqlite3"
    fresh_path = tmp_path / "fresh-schema.sqlite3"
    create_v1_database(migrated_path)
    monkeypatch.setattr(
        repository_module,
        "_now",
        lambda: datetime(2026, 7, 13, tzinfo=UTC),
    )

    Repository(migrated_path)
    Repository(fresh_path)

    assert database_schema_signature(migrated_path) == database_schema_signature(
        fresh_path
    )


@pytest.mark.parametrize("table", ["cases", "feedback"])
def test_v2_schema_validation_rejects_extra_columns(
    tmp_path: Path,
    table: str,
) -> None:
    database = tmp_path / f"extra-column-{table}.sqlite3"
    repository = Repository(database)
    with repository.transaction() as connection:
        connection.execute(f"ALTER TABLE {table} ADD COLUMN rogue TEXT")

    with pytest.raises(RepositoryDataError, match="DATABASE_CORRUPT"):
        Repository(database)


def test_legacy_consultation_maxima_are_preserved_without_v2_input_relaxation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database = tmp_path / "legacy-large-consultation.sqlite3"
    create_v1_database(database)
    long_item = "条" * 3_000
    long_notes = "诊" * 10_000
    connection = sqlite3.connect(database)
    connection.execute(
        """UPDATE cases SET status = 'in_consultation', claimed_by = 'doctor-1'
           WHERE id = ?""",
        (WAITING_CASE,),
    )
    insert_consultation(
        connection,
        transcript=[long_item],
        doctor_notes=long_notes,
    )
    connection.commit()
    connection.close()
    monkeypatch.setattr(
        repository_module,
        "_now",
        lambda: datetime(2026, 7, 13, tzinfo=UTC),
    )

    repository = Repository(database)
    consultation = repository.get_consultation(WAITING_CASE)

    assert consultation is not None
    assert consultation.transcript == [long_item]
    assert consultation.doctor_notes == long_notes


def test_legacy_revision_reason_2000_is_preserved(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database = tmp_path / "legacy-long-revision.sqlite3"
    create_v1_database(database)
    reason = "因" * 2_000
    connection = sqlite3.connect(database)
    connection.execute(
        "UPDATE cases SET status = 'completed', claimed_by = 'doctor-1' WHERE id = ?",
        (WAITING_CASE,),
    )
    insert_consultation(
        connection,
        completed_at="2026-07-12T00:04:00+00:00",
        saved_at="2026-07-12T00:05:00+00:00",
    )
    insert_revision(
        connection,
        reason=reason,
        created_at="2026-07-12T00:04:30+00:00",
    )
    connection.commit()
    connection.close()
    monkeypatch.setattr(
        repository_module,
        "_now",
        lambda: datetime(2026, 7, 13, tzinfo=UTC),
    )

    repository = Repository(database)
    revision = repository.get_revision(REVISION_ID)

    assert revision is not None
    assert revision.reason == reason


def test_legacy_feedback_2000_and_blank_comments_are_preserved(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database = tmp_path / "legacy-feedback-boundaries.sqlite3"
    create_v1_database(database)
    long_comment = "医" * 2_000
    connection = sqlite3.connect(database)
    connection.executemany(
        """INSERT INTO feedback(
            id, case_id, feedback_type, comment, actor, created_at
        ) VALUES (?, ?, ?, ?, ?, ?)""",
        (
            (
                LONG_FEEDBACK, WAITING_CASE, "other", long_comment,
                "doctor-1", "2026-07-12T00:04:00+00:00",
            ),
            (
                BLANK_FEEDBACK, WAITING_CASE, "other", "",
                "doctor-1", "2026-07-12T00:05:00+00:00",
            ),
        ),
    )
    connection.commit()
    connection.close()
    monkeypatch.setattr(
        repository_module,
        "_now",
        lambda: datetime(2026, 7, 13, tzinfo=UTC),
    )

    repository = Repository(database)
    records = {record.id: record for record in repository.list_feedback(WAITING_CASE)}

    assert records[LONG_FEEDBACK].comment == long_comment
    assert records[BLANK_FEEDBACK].comment == ""
    assert records[LONG_FEEDBACK].content_hash == hashlib.sha256(
        long_comment.encode("utf-8")
    ).hexdigest()
    assert records[BLANK_FEEDBACK].content_hash == hashlib.sha256(b"").hexdigest()


@pytest.mark.parametrize(
    ("table", "column"),
    [
        ("schema_migrations", "applied_at"),
        ("cases", "chief_complaint"),
        ("answers", "value_json"),
        ("analysis_jobs", "progress"),
        ("analyses", "result_json"),
        ("consultations", "doctor_notes"),
        ("revisions", "reason"),
        ("feedback", "comment"),
        ("idempotency_records", "payload_hash"),
        ("audit_events", "action"),
    ],
)
def test_missing_v1_column_fails_closed_before_loading_rows(
    tmp_path: Path,
    table: str,
    column: str,
) -> None:
    database = tmp_path / f"missing-{table}-{column}.sqlite3"
    create_v1_database(database)
    connection = sqlite3.connect(database)
    connection.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
    connection.commit()
    connection.close()

    assert_v1_rejected_unchanged(database)


def test_missing_v1_table_fails_closed(tmp_path: Path) -> None:
    database = tmp_path / "missing-v1-table.sqlite3"
    create_v1_database(database)
    connection = sqlite3.connect(database)
    connection.execute("DROP TABLE audit_events")
    connection.commit()
    connection.close()

    assert_v1_rejected_unchanged(database)


@pytest.mark.parametrize(
    ("created_at", "expires_at", "valid"),
    [
        (
            "2026-07-13T00:01:00+00:00",
            "2026-07-14T00:01:00+00:00",
            False,
        ),
        (
            "2026-07-13T02:00:00+00:00",
            "2026-07-13T01:00:00+00:00",
            False,
        ),
        (
            "2026-07-12T12:00:00+00:00",
            "2026-07-13T00:30:00+00:00",
            False,
        ),
        (
            "2026-07-12T00:00:00+00:00",
            "2026-07-14T00:00:00+00:00",
            False,
        ),
        (
            "2026-07-13T00:00:00+00:00",
            "2026-07-14T00:00:00+00:00",
            True,
        ),
        (
            "2026-07-12T00:00:00+00:00",
            "2026-07-13T00:00:00+00:00",
            True,
        ),
    ],
)
def test_v1_active_idempotency_enforces_real_24h_window(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    created_at: str,
    expires_at: str,
    valid: bool,
) -> None:
    database = tmp_path / f"idempotency-window-{created_at[11:16]}-{valid}.sqlite3"
    create_v1_database(database)
    connection = sqlite3.connect(database)
    connection.execute(
        """UPDATE idempotency_records SET created_at = ?, expires_at = ?
           WHERE idempotency_key = ?""",
        (created_at, expires_at, LEGACY_SUBMIT_KEY),
    )
    connection.commit()
    connection.close()
    monkeypatch.setattr(
        repository_module,
        "_now",
        lambda: datetime(2026, 7, 13, tzinfo=UTC),
    )

    if valid:
        repository = Repository(database)
        with repository.connect() as connection:
            assert connection.execute(
                """SELECT 1 FROM idempotency_records
                   WHERE idempotency_key = ?""",
                (LEGACY_SUBMIT_KEY,),
            ).fetchone() is not None
    else:
        assert_v1_rejected_unchanged(database)
