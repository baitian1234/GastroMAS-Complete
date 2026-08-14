# Task 8B Schema V3 and Opaque Session Authentication Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an atomic SQLite schema-v3 session store and a route-independent authentication domain that issues opaque patient/doctor credentials without persisting raw secrets.

**Architecture:** `repository.py` stores only strict session records and HMAC digests and performs v2-to-v3 migration in the existing migration transaction. New `auth.py` owns raw token generation, domain-separated hashing, principals, Web/Mini policy, CSRF validation, rate limiting, replay-session issuance, expiry, revocation, and scope checks. HTTP/config integration remains outside this task.

**Tech Stack:** Python 3.12 standard library (`secrets`, `hmac`, `hashlib`, `sqlite3`, `threading`), Pydantic 2, pytest, existing SQLite repository.

## Global Constraints

- Base commit is exactly `19387e2`; branch is `agent/task8b-auth` in `/private/tmp/gastroagent-task8b`.
- Do not modify `config.py`, `pyproject.toml`, routes/app/worker files, `api_models.py`, or `questionnaire.py`.
- Do not install dependencies, push, log credentials, persist raw session tokens, or expose secrets in exceptions.
- Raw access and CSRF material uses at least `secrets.token_urlsafe(32)`.
- Patient/doctor auth and access/CSRF digests use distinct HMAC-SHA256 domains and constant-time comparison.
- Preserve v1-to-v2 migration semantics while making fresh-v3, v1-to-v3, and v2-to-v3 schema contracts equivalent.

---

### Task 1: Freeze the schema-v3 and session repository contract

**Files:**
- Modify: `backend/gastromas_api/repository.py`
- Modify: `backend/tests/test_repository.py`
- Modify: `backend/tests/test_task6_v1_migration.py`
- Create: `backend/tests/test_repository_sessions.py`

**Interfaces:**
- Produces: `PatientSessionRecord`, `DoctorSessionRecord`, and explicit create/get/find/touch/revoke/purge repository methods.
- Produces: schema version 3 with exact patient/doctor session tables and lookup/scope/lifecycle indexes.
- Consumes: existing `Repository.transaction()`, strict record validators, timestamp/UUID helpers, cases foreign key.

- [ ] **Step 1: Write failing fresh/migrated/rollback and repository-session tests**

```python
def test_fresh_and_migrated_v2_have_identical_v3_contract(tmp_path):
    fresh = Repository(tmp_path / "fresh.sqlite3")
    create_exact_v2_database(tmp_path / "migrated.sqlite3")
    migrated = Repository(tmp_path / "migrated.sqlite3")
    assert schema_signature(fresh.path) == schema_signature(migrated.path)

def test_v2_to_v3_failure_rolls_back_all_session_ddl(tmp_path, monkeypatch):
    path = tmp_path / "v2.sqlite3"
    create_exact_v2_database(path)
    monkeypatch.setattr(Repository, "_migrate_v2_to_v3", failing_migration)
    with pytest.raises(RepositoryDataError):
        Repository(path)
    assert migration_versions(path) == [1, 2]
    assert "patient_sessions" not in table_names(path)

def test_session_repository_lifecycle(repository, case):
    created = repository.create_patient_session(
        case_id=case.id,
        token_hash="a" * 64,
        csrf_hash="b" * 64,
        channel="web",
        expires_at=datetime(2026, 7, 13, tzinfo=UTC),
        created_at=datetime(2026, 7, 12, tzinfo=UTC),
    )
    assert repository.find_patient_session_by_token_hash(created.token_hash) == created
    assert repository.touch_patient_session(created.id, seen_at=later).last_seen_at == later
    assert repository.revoke_patient_session(created.id, revoked_at=later).revoked_at == later
    assert repository.purge_sessions(as_of=later) == 1
```

- [ ] **Step 2: Run repository session tests and verify RED**

Run: `cd backend && <existing-venv-python> -m pytest tests/test_repository_sessions.py tests/test_repository.py tests/test_task6_v1_migration.py -q`

Expected: import/schema failures because schema v3 and session record methods do not exist.

- [ ] **Step 3: Implement schema v3 and strict repository APIs**

```python
class PatientSessionRecord(StrictRecord):
    id: str
    case_id: str
    token_hash: str
    csrf_hash: str | None
    channel: Literal["web", "mini"]
    expires_at: datetime
    revoked_at: datetime | None
    created_at: datetime
    last_seen_at: datetime

class DoctorSessionRecord(StrictRecord):
    id: str
    doctor_id: str
    display_name: str
    token_hash: str
    csrf_hash: str | None
    channel: Literal["web", "mini"]
    expires_at: datetime
    revoked_at: datetime | None
    created_at: datetime
    last_seen_at: datetime
```

Add `patient_sessions` and `doctor_sessions`, unique token-hash indexes, principal/scope indexes, and lifecycle indexes. Validate the exact v2 contract before applying session DDL, insert migration 3 only after successful DDL, set `PRAGMA user_version = 3`, and validate the exact v3 contract before commit.

- [ ] **Step 4: Run repository tests and verify GREEN**

Run: `cd backend && <existing-venv-python> -m pytest tests/test_repository_sessions.py tests/test_repository.py tests/test_task6_v1_migration.py -q`

Expected: all selected migration/repository tests pass.

### Task 2: Build opaque session, CSRF, role/scope, and login-rate-limit domain

**Files:**
- Create: `backend/gastromas_api/auth.py`
- Create: `backend/tests/test_auth.py`

**Interfaces:**
- Consumes: repository session digest methods only; raw tokens never cross into repository APIs.
- Produces: `AuthService`, `AuthError`, `PatientPrincipal`, `DoctorPrincipal`, secret-masked issuance grants, `LoginRateLimiter`, `validate_csrf`, `authorize_patient_case`, and high-entropy replay credential validation.

- [ ] **Step 1: Write failing auth-domain tests**

```python
def test_raw_tokens_are_never_persisted(auth, repository, case):
    grant = auth.issue_patient_session(case.id, channel="web", replay_credential=HIGH_ENTROPY_KEY)
    raw = grant.access_token.get_secret_value()
    assert raw not in dump_database_cells(repository.path)
    assert len(repository.find_patient_session_by_token_hash(auth.patient_token_hash(raw)).token_hash) == 64

def test_web_mutation_requires_matching_csrf_cookie_header_hash_and_origin(auth, case):
    grant = auth.issue_patient_session(case.id, channel="web", replay_credential=HIGH_ENTROPY_KEY)
    principal = auth.authenticate_patient(cookie_token=grant.raw_token, mutation=True, csrf_header=grant.raw_csrf, csrf_cookie=grant.raw_csrf, origin=ALLOWED_ORIGIN)
    assert principal.case_id == case.id

def test_mini_bearer_role_scope_expiry_revoke_and_ambiguity_fail_closed(auth, case):
    grant = auth.issue_patient_session(
        case.id, channel="mini", replay_credential=HIGH_ENTROPY_KEY
    )
    raw = grant.access_token.get_secret_value()
    assert auth.authenticate_patient(bearer_token=raw).case_id == case.id
    with pytest.raises(AuthError, match="AUTHENTICATION_FAILED"):
        auth.authenticate_doctor(bearer_token=raw)
    with pytest.raises(AuthError, match="AUTHENTICATION_FAILED"):
        auth.authenticate_patient(cookie_token=raw, bearer_token=raw)
    with pytest.raises(AuthError, match="RESOURCE_NOT_FOUND"):
        authorize_patient_case(
            auth.authenticate_patient(bearer_token=raw), str(uuid4())
        )

def test_doctor_access_code_is_constant_time_and_rate_limiter_is_bounded(auth):
    for value in ("wrong-one", "wrong-two"):
        with pytest.raises(AuthError, match="AUTHENTICATION_FAILED"):
            auth.login_doctor(value, channel="mini", rate_limit_key="client-a")
    with pytest.raises(AuthError, match="RATE_LIMITED"):
        auth.login_doctor("wrong-three", channel="mini", rate_limit_key="client-a")
    assert auth.login_rate_limiter.entry_count <= auth.login_rate_limiter.max_entries
```

- [ ] **Step 2: Run auth tests and verify RED**

Run: `cd backend && <existing-venv-python> -m pytest tests/test_auth.py -q`

Expected: import failure because `gastromas_api.auth` does not exist.

- [ ] **Step 3: Implement minimal auth domain**

```python
def _domain_digest(secret: bytes, domain: bytes, value: str) -> str:
    message = domain + b"\x00" + value.encode("utf-8")
    return hmac.new(secret, message, hashlib.sha256).hexdigest()

def authorize_patient_case(principal: PatientPrincipal, case_id: str) -> None:
    if not hmac.compare_digest(principal.case_id, case_id):
        raise AuthError("RESOURCE_NOT_FOUND")
```

Implement these exact public methods: `AuthService.issue_patient_session(case_id, *, channel, replay_credential) -> PatientSessionGrant`, `AuthService.login_doctor(access_code, *, channel, rate_limit_key) -> DoctorSessionGrant`, `AuthService.authenticate_patient(*, cookie_token=None, bearer_token=None, mutation=False, csrf_header=None, csrf_cookie=None, origin=None) -> PatientPrincipal`, and `AuthService.authenticate_doctor(*, cookie_token=None, bearer_token=None, mutation=False, csrf_header=None, csrf_cookie=None, origin=None) -> DoctorPrincipal`.

Use four domain strings (`patient/access`, `patient/csrf`, `doctor/access`, `doctor/csrf`), compare fixed-size digests with `hmac.compare_digest`, enforce cookie=`web` and bearer=`mini`, update `last_seen_at` only for live sessions, and make every public exception contain a fixed code only. `LoginRateLimiter` uses a lock and bounded ordered state, expires windows, and resets the caller bucket after successful login.

- [ ] **Step 4: Run auth tests and verify GREEN**

Run: `cd backend && <existing-venv-python> -m pytest tests/test_auth.py tests/test_repository_sessions.py -q`

Expected: all auth and session lifecycle tests pass.

### Task 3: Integration regression, privacy self-review, and commit

**Files:**
- Review: all Task 8B changes only.

**Interfaces:**
- Produces: one committed, non-pushed branch suitable for later Phase C/D route integration.

- [ ] **Step 1: Run focused tests**

Run: `cd backend && <existing-venv-python> -m pytest tests/test_auth.py tests/test_repository_sessions.py tests/test_repository.py tests/test_task6_v1_migration.py -q`

- [ ] **Step 2: Run full tests and compilation**

Run: `cd backend && <existing-venv-python> -m pytest -q`

Run: `cd backend && PYTHONPYCACHEPREFIX=/private/tmp/task8b-pycache <existing-venv-python> -m compileall -q gastromas_api`

- [ ] **Step 3: Run privacy and diff checks**

Run: `git diff --check`

Run source/database probes proving no raw token/access code appears in storage, exception text, repr, or captured logs.

- [ ] **Step 4: Self-review against every Phase B bullet and fix only with a failing regression test first**

- [ ] **Step 5: Commit without pushing**

```bash
git add docs/superpowers/plans/2026-07-12-task8b-session-auth.md backend/gastromas_api/repository.py backend/gastromas_api/auth.py backend/tests/test_repository.py backend/tests/test_task6_v1_migration.py backend/tests/test_repository_sessions.py backend/tests/test_auth.py
git commit -m "feat: add opaque session authentication"
```
