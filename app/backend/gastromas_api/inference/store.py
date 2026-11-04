"""SQLite case rounds, optimistic writes and durable idempotency receipts."""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time
from uuid import uuid4

from .models import CaseRun, InferenceError


def fingerprint(operation: str, payload: dict) -> str:
    return hashlib.sha256(
        json.dumps(
            [operation, payload],
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()


class RunStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.path.is_symlink() or (self.path.exists() and not self.path.is_file()):
            raise InferenceError("RUN_STORE_INVALID", 503)
        fd = os.open(
            self.path, os.O_CREAT | os.O_APPEND | os.O_WRONLY | os.O_NOFOLLOW, 0o600
        )
        os.close(fd)
        os.chmod(self.path, 0o600)
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS inference_runs (
                    run_id TEXT PRIMARY KEY, actor TEXT NOT NULL, case_id TEXT NOT NULL,
                    round_number INTEGER NOT NULL, revision INTEGER NOT NULL,
                    state TEXT NOT NULL, busy_until REAL NOT NULL DEFAULT 0,
                    UNIQUE(actor,case_id,round_number));
                CREATE TABLE IF NOT EXISTS inference_receipts (
                    actor TEXT NOT NULL, request_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
                    response TEXT NOT NULL, PRIMARY KEY(actor,request_id));
                CREATE TABLE IF NOT EXISTS inference_image_sources (
                    actor TEXT NOT NULL, source_id TEXT NOT NULL, result TEXT NOT NULL,
                    PRIMARY KEY(actor,source_id));
            """)
            if "claim_id" not in {
                r[1] for r in db.execute("PRAGMA table_info(inference_runs)")
            }:
                db.execute("ALTER TABLE inference_runs ADD COLUMN claim_id TEXT")

    @contextmanager
    def _db(self, *, write: bool = False):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _replay(db, actor, request_id, digest):
        row = db.execute(
            "SELECT fingerprint,response FROM inference_receipts WHERE actor=? AND request_id=?",
            (actor, request_id),
        ).fetchone()
        if row is None:
            return None
        if row["fingerprint"] != digest:
            raise InferenceError("IDEMPOTENCY_CONFLICT")
        return CaseRun.model_validate_json(row["response"])

    def replay(self, actor, request_id, digest):
        with self._db() as db:
            return self._replay(db, actor, request_id, digest)

    def register_image(self, actor: str, result: dict) -> None:
        value = json.dumps(result, sort_keys=True, ensure_ascii=False)
        with self._db(write=True) as db:
            previous = db.execute(
                "SELECT result FROM inference_image_sources WHERE actor=? AND source_id=?",
                (actor, result["source_id"]),
            ).fetchone()
            if previous is not None:
                if previous["result"] != value:
                    raise InferenceError("IMAGE_SOURCE_CONFLICT")
                return
            db.execute(
                "INSERT INTO inference_image_sources VALUES(?,?,?)",
                (actor, result["source_id"], value),
            )

    def image_source(self, actor: str, source_id: str) -> dict:
        with self._db() as db:
            row = db.execute(
                "SELECT result FROM inference_image_sources WHERE actor=? AND source_id=?",
                (actor, source_id),
            ).fetchone()
        if row is None:
            raise InferenceError("IMAGE_SOURCE_UNVERIFIED", 422)
        return json.loads(row["result"])

    def get(self, run_id: str, actor: str) -> CaseRun:
        with self._db() as db:
            row = db.execute(
                "SELECT state FROM inference_runs WHERE run_id=? AND actor=?",
                (run_id, actor),
            ).fetchone()
        if row is None:
            raise InferenceError("RUN_NOT_FOUND", 404)
        return CaseRun.model_validate_json(row["state"])

    def create(self, run: CaseRun, actor: str, request_id: str, digest: str) -> CaseRun:
        with self._db(write=True) as db:
            replay = self._replay(db, actor, request_id, digest)
            if replay is not None:
                return replay
            latest = (
                db.execute(
                    "SELECT MAX(round_number) AS n FROM inference_runs WHERE actor=? AND case_id=?",
                    (actor, run.case_id),
                ).fetchone()["n"]
                or 0
            )
            if run.round_number != latest + 1:
                raise InferenceError("CASE_ROUND_CONFLICT")
            value = run.model_dump_json()
            db.execute(
                "INSERT INTO inference_runs(run_id,actor,case_id,round_number,revision,state) VALUES(?,?,?,?,?,?)",
                (run.run_id, actor, run.case_id, run.round_number, run.revision, value),
            )
            db.execute(
                "INSERT INTO inference_receipts VALUES(?,?,?,?)",
                (actor, request_id, digest, value),
            )
        return run

    def claim(self, run_id, actor, expected_revision, request_id, digest):
        with self._db(write=True) as db:
            replay = self._replay(db, actor, request_id, digest)
            if replay is not None:
                return replay, None, None
            row = db.execute(
                "SELECT revision,busy_until,state FROM inference_runs WHERE run_id=? AND actor=?",
                (run_id, actor),
            ).fetchone()
            if row is None:
                raise InferenceError("RUN_NOT_FOUND", 404)
            if row["revision"] != expected_revision:
                raise InferenceError("REVISION_CONFLICT")
            if row["busy_until"] > time.time():
                raise InferenceError("RUN_BUSY")
            # Longer than the bounded provider deadline; a crashed worker cannot lock a run forever.
            claim_id = str(uuid4())
            db.execute(
                "UPDATE inference_runs SET busy_until=?,claim_id=? WHERE run_id=?",
                (time.time() + 600, claim_id, run_id),
            )
            claimed = CaseRun.model_validate_json(row["state"])
        return None, claimed, claim_id

    def release(self, run_id, actor, expected_revision, claim_id):
        with self._db(write=True) as db:
            db.execute(
                "UPDATE inference_runs SET busy_until=0,claim_id=NULL WHERE run_id=? AND actor=? AND revision=? AND claim_id=?",
                (run_id, actor, expected_revision, claim_id),
            )

    def commit(
        self, run: CaseRun, actor, expected_revision, request_id, digest, claim_id
    ):
        with self._db(write=True) as db:
            replay = self._replay(db, actor, request_id, digest)
            if replay is not None:
                return replay
            value = run.model_dump_json()
            cursor = db.execute(
                "UPDATE inference_runs SET revision=?,state=?,busy_until=0,claim_id=NULL WHERE run_id=? AND actor=? AND revision=? AND claim_id=?",
                (run.revision, value, run.run_id, actor, expected_revision, claim_id),
            )
            if cursor.rowcount != 1:
                raise InferenceError("REVISION_CONFLICT")
            db.execute(
                "INSERT INTO inference_receipts VALUES(?,?,?,?)",
                (actor, request_id, digest, value),
            )
        return run
