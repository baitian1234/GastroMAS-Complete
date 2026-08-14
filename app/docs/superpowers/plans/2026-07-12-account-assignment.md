# GastroMAS Account And Assignment Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build persistent patient and doctor accounts, profile management, multi-case patient ownership, and automatic doctor assignment across the real Web and WeChat Mini Program flows.

**Architecture:** Add V4 account, profile, account-session, case-ownership, and assignment tables without destroying V3 compatibility tables. Extend the existing auth boundary to recognize account sessions first and legacy sessions second, then route all new clients through account APIs. Run assignment transactionally after analysis and on doctor availability changes.

**Tech Stack:** Python 3.12–3.14, FastAPI, Pydantic v2, SQLite WAL, hashlib.scrypt, React 19, TypeScript 6, Vitest, Playwright, native WeChat Mini Program JavaScript/WXML/WXSS.

## Global Constraints

- Do not store raw passwords, access tokens, CSRF tokens, doctor registration codes, or model reasoning.
- Web authentication uses role-specific HttpOnly Cookie plus exact-Origin double-submit CSRF.
- Mini authentication uses role-specific bearer tokens held only in process memory.
- Patient resources must be authorized through `case_ownership`; foreign resources return `RESOURCE_NOT_FOUND`.
- Doctor queues and details expose only active assignments for that doctor or consultations already owned by that doctor.
- Hospital case files and `data 2/` remain outside runtime accounts, KG, seeds, and tests.
- Every production behavior starts with a failing test and follows RED → GREEN → refactor.

---

### Task 1: SQLite V4 Identity And Assignment Schema

**Files:**
- Modify: `backend/gastromas_api/repository.py`
- Modify: `backend/tests/test_repository.py`
- Modify: `backend/tests/test_repository_sessions.py`
- Modify: `backend/tests/test_task6_v1_migration.py`
- Create: `backend/tests/test_account_repository.py`

**Interfaces:**
- Produces: `AccountRecord`, `PatientProfileRecord`, `DoctorProfileRecord`, `AccountSessionRecord`, `CaseAssignmentRecord`.
- Produces repository methods `create_account`, `get_account_by_username`, `create_patient_profile`, `create_doctor_profile`, `create_account_session`, `find_account_session_by_token_hash`, `create_case_ownership`, `patient_owns_case`, `list_cases_for_patient`, and assignment CRUD helpers.

- [ ] **Step 1: Write failing V4 schema and migration tests**

```python
def test_v4_schema_contains_identity_and_assignment_tables(tmp_path: Path) -> None:
    repository = Repository(tmp_path / "v4.sqlite3")
    with repository.connect() as connection:
        tables = {row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
        assert {"accounts", "patient_profiles", "doctor_profiles",
                "account_sessions", "case_ownership", "case_assignments"} <= tables
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 4
```

- [ ] **Step 2: Run the focused tests and verify RED**

Run: `.venv/bin/python -m pytest tests/test_account_repository.py tests/test_repository.py -q`

Expected: schema version remains 3 and new tables are missing.

- [ ] **Step 3: Add V4 records, schema statements, indexes, and V1/V2/V3 migration path**

Set `SCHEMA_VERSION = 4`, define `_SCHEMA_V4_IDENTITY`, make fresh databases execute `(*_SCHEMA_V3, *_SCHEMA_V4_IDENTITY)`, and add `_migrate_v3_to_v4`. Preserve all V3 tables unchanged.

- [ ] **Step 4: Implement strict repository records and CRUD**

Use UUIDv4 IDs, UTC timestamps, exact enum validation, JSON array validation, and unique constraints for normalized username, phone, and license number.

- [ ] **Step 5: Verify GREEN and migration compatibility**

Run: `.venv/bin/python -m pytest tests/test_account_repository.py tests/test_repository.py tests/test_repository_sessions.py tests/test_task6_v1_migration.py -q`

- [ ] **Step 6: Commit**

```bash
git add backend/gastromas_api/repository.py backend/tests
git commit -m "feat: add persistent account and assignment schema"
```

### Task 2: Password Hashing And Account Identity Service

**Files:**
- Create: `backend/gastromas_api/identity.py`
- Modify: `backend/gastromas_api/auth.py`
- Modify: `backend/gastromas_api/config.py`
- Modify: `backend/gastromas_api/main.py`
- Create: `backend/tests/test_identity.py`
- Modify: `backend/tests/test_config.py`
- Modify: `backend/tests/test_auth.py`

**Interfaces:**
- Produces: `PasswordHasher.hash(password) -> str`, `PasswordHasher.verify(password, encoded) -> bool`.
- Produces: `IdentityService.register_patient`, `register_doctor`, `login`, `authenticate`, `logout`, `change_password`, and profile getters/updaters.
- Consumes: V4 Repository methods from Task 1.

- [ ] **Step 1: Write failing password and registration tests**

```python
def test_password_hasher_uses_random_scrypt_salts() -> None:
    hasher = PasswordHasher()
    first = hasher.hash("PatientDemo2026!")
    second = hasher.hash("PatientDemo2026!")
    assert first != second
    assert hasher.verify("PatientDemo2026!", first)
    assert not hasher.verify("wrong-password", first)
```

- [ ] **Step 2: Verify RED**

Run: `.venv/bin/python -m pytest tests/test_identity.py -q`

Expected: `gastromas_api.identity` is missing.

- [ ] **Step 3: Implement scrypt, normalization, invite verification, account locking, and account sessions**

Use `hashlib.scrypt(n=16384, r=8, p=1, dklen=32)`, 16 random salt bytes, URL-safe Base64, and `hmac.compare_digest`. Add settings `doctor_registration_enabled` and `doctor_registration_code`; production validation requires a strong code when registration is enabled.

- [ ] **Step 4: Extend principal/session authentication with account-session fallback**

Account sessions are checked before legacy `patient_sessions` or `doctor_sessions`. `PatientPrincipal` carries either `account_id` or legacy `case_id`; `DoctorPrincipal.doctor_id` is the account UUID for account sessions.

- [ ] **Step 5: Verify GREEN and all legacy auth tests**

Run: `.venv/bin/python -m pytest tests/test_identity.py tests/test_auth.py tests/test_config.py -q`

- [ ] **Step 6: Commit**

```bash
git add backend/gastromas_api/identity.py backend/gastromas_api/auth.py backend/gastromas_api/config.py backend/gastromas_api/main.py backend/tests
git commit -m "feat: add patient and doctor account authentication"
```

### Task 3: Account HTTP Contracts, Profiles, And Patient Ownership

**Files:**
- Modify: `backend/gastromas_api/api_models.py`
- Modify: `backend/gastromas_api/contracts.py`
- Modify: `backend/gastromas_api/main.py`
- Modify: `backend/gastromas_api/service.py`
- Modify: `backend/gastromas_api/assembler.py`
- Modify: `backend/gastromas_api/problems.py`
- Modify: `backend/gastromas_api/error_handlers.py`
- Create: `backend/tests/test_api_accounts.py`
- Create: `backend/tests/test_patient_ownership.py`

**Interfaces:**
- Produces HTTP endpoints from the design spec for register/login/me/password/case history.
- Produces `PatientIdentityView`, `DoctorIdentityView`, `PatientProfileView`, `DoctorProfileView`, `PatientCaseSummaryView`.

- [ ] **Step 1: Write failing API tests for Web and Mini registration/login**

```python
def test_web_patient_registration_sets_cookie_and_can_create_two_owned_cases(client):
    response = client.post("/api/v1/auth/patients/register", json={
        "username": "patient_demo", "password": "PatientDemo2026!",
        "displayName": "测试患者", "phone": "13800000001",
        "birthDate": "1990-01-01", "sex": "男",
    }, headers={"Origin": "http://127.0.0.1:5173"})
    assert response.status_code == 201
    assert "gastromas_patient_session" in response.cookies
```

- [ ] **Step 2: Verify RED**

Run: `.venv/bin/python -m pytest tests/test_api_accounts.py tests/test_patient_ownership.py -q`

- [ ] **Step 3: Add strict request/response DTOs and fixed problem codes**

Add `ACCOUNT_ALREADY_EXISTS`, `REGISTRATION_CODE_INVALID`, `ACCOUNT_SUSPENDED`, and `PASSWORD_POLICY_FAILED` to registered safe errors. DTOs use aliases and `extra=forbid`.

- [ ] **Step 4: Add account routes and cookie/bearer delivery**

Registration logs in immediately. Login never reveals whether username exists. Password changes revoke every other account session and rotate the current session.

- [ ] **Step 5: Make case creation account-aware and authorize every patient read/write through ownership**

For account principals, `CaseService.create_case(..., actor=f"patient:{account_id}")` writes `case_ownership` in the same transaction. Legacy principals keep exact single-case authorization.

- [ ] **Step 6: Verify GREEN and patient projection isolation**

Run: `.venv/bin/python -m pytest tests/test_api_accounts.py tests/test_patient_ownership.py tests/test_api_patient.py tests/test_projections.py -q`

- [ ] **Step 7: Commit**

```bash
git add backend/gastromas_api backend/tests
git commit -m "feat: expose account profiles and owned patient cases"
```

### Task 4: Transactional Automatic Assignment Engine

**Files:**
- Create: `backend/gastromas_api/assignment.py`
- Modify: `backend/gastromas_api/repository.py`
- Modify: `backend/gastromas_api/service.py`
- Modify: `backend/gastromas_api/worker.py`
- Modify: `backend/gastromas_api/assembler.py`
- Create: `backend/tests/test_assignment.py`
- Modify: `backend/tests/test_worker.py`
- Modify: `backend/tests/test_projection_repository_queries.py`

**Interfaces:**
- Produces: `AssignmentService.assign_case(case_id, connection)`, `rebalance_unassigned(connection)`, `accept(case_id, doctor_id, expected_revision)`, `decline(case_id, doctor_id, reason, expected_revision)`.
- Consumes: analysis `triage_departments`, doctor profile availability/capacity, assignment repository methods.

- [ ] **Step 1: Write failing assignment-selection tests**

```python
def test_assignment_prefers_matching_department_then_lowest_load(repository, analysis):
    gastro_busy = approved_doctor(repository, "gastro_busy", "gastroenterology", load=3)
    gastro_free = approved_doctor(repository, "gastro_free", "gastroenterology", load=0)
    general = approved_doctor(repository, "general", "general_medicine", load=0)
    assignment = AssignmentService(repository).assign_case(analysis.case_id)
    assert assignment.doctor_id == gastro_free.id
```

- [ ] **Step 2: Verify RED**

Run: `.venv/bin/python -m pytest tests/test_assignment.py -q`

- [ ] **Step 3: Implement canonical department mapping and stable weighted ordering**

Exact department precedes general fallback; within a tier sort by load ratio, absolute load, last assignment time, and doctor UUID. Emergency may fall back to any approved accepting doctor.

- [ ] **Step 4: Assign in the analysis-finish transaction and rebalance on availability changes**

`Repository.finish_job` persists analysis, updates case state, and calls assignment before commit. Doctor registration/profile availability calls `rebalance_unassigned`.

- [ ] **Step 5: Restrict doctor queue/detail to assignments and implement accept/decline/completion transitions**

Queue projection joins the active assignment. Start accepts the assignment and claims the case; decline records a bounded reason and immediately reassigns; completion marks assignment completed.

- [ ] **Step 6: Verify GREEN including race and capacity tests**

Run: `.venv/bin/python -m pytest tests/test_assignment.py tests/test_worker.py tests/test_projection_repository_queries.py tests/test_api_doctor.py -q`

- [ ] **Step 7: Commit**

```bash
git add backend/gastromas_api backend/tests
git commit -m "feat: assign analyzed cases to available doctors"
```

### Task 5: Web Account Contracts And API Transport

**Files:**
- Modify: `web/src/api/contracts.ts`
- Modify: `web/src/services/TriageService.ts`
- Modify: `web/src/services/ApiTriageService.ts`
- Modify: `web/src/services/ApiTriageService.test.ts`
- Modify: `web/src/api/safeError.ts`
- Modify: `web/src/api/safeError.test.ts`

**Interfaces:**
- Produces client methods `registerPatient`, `loginPatient`, `getPatientProfile`, `updatePatientProfile`, `changePatientPassword`, `listPatientCases`, `registerDoctor`, `loginDoctorAccount`, `getDoctorProfile`, `updateDoctorProfile`, `changeDoctorPassword`, and `declineCase`.

- [ ] **Step 1: Add failing exact-contract tests for every new endpoint**

Tests must reject hidden fields, raw tokens in Web DTOs, invalid enum values, and foreign-role payloads.

- [ ] **Step 2: Verify RED**

Run: `npm test -- --run src/services/ApiTriageService.test.ts src/api/safeError.test.ts`

- [ ] **Step 3: Implement strict DTO validators and transport methods**

Web credentials remain cookies; service state stores only non-clinical identity/profile objects in memory. Patient resume continues to store only opaque case metadata.

- [ ] **Step 4: Verify GREEN**

Run: `npm test -- --run src/services/ApiTriageService.test.ts src/api/safeError.test.ts`

- [ ] **Step 5: Commit**

```bash
git add web/src/api web/src/services
git commit -m "feat: add web account API transport"
```

### Task 6: Web Patient Account, Dashboard, Profile, And History

**Files:**
- Create: `web/src/features/patient/PatientAuth.tsx`
- Create: `web/src/features/patient/PatientAuth.test.tsx`
- Create: `web/src/features/patient/PatientDashboard.tsx`
- Create: `web/src/features/patient/PatientDashboard.test.tsx`
- Create: `web/src/features/patient/PatientProfile.tsx`
- Create: `web/src/features/patient/PatientProfile.test.tsx`
- Modify: `web/src/features/patient/PatientWelcome.tsx`
- Modify: `web/src/features/patient/patient.css`
- Modify: `web/src/app/router.tsx`

**Interfaces:**
- Consumes Web account API from Task 5.
- Produces `/patient/login`, `/patient/register`, `/patient`, `/patient/profile` routes.

- [ ] **Step 1: Write failing route and interaction tests**

Cover registration validation, login failure safety, authenticated dashboard, new case creation, multi-case history, assigned doctor display, profile update, password rotation, and logout.

- [ ] **Step 2: Verify RED**

Run: `npm test -- --run src/features/patient/PatientAuth.test.tsx src/features/patient/PatientDashboard.test.tsx src/features/patient/PatientProfile.test.tsx`

- [ ] **Step 3: Implement restrained account pages using the existing medical palette**

Keep one primary action per section, avoid dashboard card stacking, and show case history as a calm timeline/list with status and assigned-doctor text.

- [ ] **Step 4: Verify GREEN and existing patient flow**

Run: `npm test -- --run src/features/patient`

- [ ] **Step 5: Commit**

```bash
git add web/src/features/patient web/src/app/router.tsx
git commit -m "feat: add web patient accounts and case history"
```

### Task 7: Web Doctor Registration, Profile, Availability, And Assigned Queue

**Files:**
- Modify: `web/src/features/doctor/DoctorLogin.tsx`
- Modify: `web/src/features/doctor/DoctorLogin.test.tsx`
- Create: `web/src/features/doctor/DoctorProfile.tsx`
- Create: `web/src/features/doctor/DoctorProfile.test.tsx`
- Modify: `web/src/features/doctor/DoctorShell.tsx`
- Modify: `web/src/features/doctor/DoctorShell.test.tsx`
- Modify: `web/src/features/doctor/WaitingQueue.tsx`
- Modify: `web/src/features/doctor/doctor.css`
- Modify: `web/src/app/router.tsx`

**Interfaces:**
- Consumes doctor account/profile/decline methods from Task 5.
- Produces username/password login, invite-code registration, `/doctor/profile`, availability/capacity controls, and assigned-only queue.

- [ ] **Step 1: Write failing doctor-account and assignment UI tests**

Cover registration, invalid invite, login, profile, accepting toggle, empty assignment guidance, assigned case visibility, decline and reallocation response, auth expiry, and logout.

- [ ] **Step 2: Verify RED**

Run: `npm test -- --run src/features/doctor`

- [ ] **Step 3: Implement account and profile UI**

Replace the access-code field with username/password and a registration switch. Keep the global access-code endpoint out of production UI.

- [ ] **Step 4: Implement assignment-aware queue actions and patient identity display**

Queue empty copy explains how to create a patient case. Intake includes a bounded “退回重新分配” action requiring a reason.

- [ ] **Step 5: Verify GREEN**

Run: `npm test -- --run src/features/doctor`

- [ ] **Step 6: Commit**

```bash
git add web/src/features/doctor web/src/app/router.tsx
git commit -m "feat: add web doctor accounts and assigned queue"
```

### Task 8: Mini Program Account And Assignment Flows

**Files:**
- Modify: `wechat-mini-program/miniprogram/services/api-triage-service.js`
- Modify: `wechat-mini-program/miniprogram/app.js`
- Modify: `wechat-mini-program/miniprogram/app.json`
- Modify: `wechat-mini-program/miniprogram/pages/home/index.js`
- Create: `wechat-mini-program/miniprogram/pages/patient-auth/index.{js,json,wxml,wxss}`
- Create: `wechat-mini-program/miniprogram/pages/patient-cases/index.{js,json,wxml,wxss}`
- Create: `wechat-mini-program/miniprogram/pages/patient-profile/index.{js,json,wxml,wxss}`
- Create: `wechat-mini-program/miniprogram/pages/doctor-auth/index.{js,json,wxml,wxss}`
- Create: `wechat-mini-program/miniprogram/pages/doctor-profile/index.{js,json,wxml,wxss}`
- Modify: `wechat-mini-program/miniprogram/pages/doctor-queue/index.{js,wxml,wxss}`
- Modify: `wechat-mini-program/tests/api-service-flows.test.js`
- Modify: `wechat-mini-program/tests/page-real-api.test.js`

**Interfaces:**
- Mirrors the account API and assignment behavior from Tasks 3–4.
- Preserves bearer-in-memory and opaque resume storage boundaries.

- [ ] **Step 1: Write failing service and page contract tests**

Assert no access-code modal remains, credentials are never stored, registration/login payloads are exact, patient history restores, doctor profile controls availability, and the queue only displays assigned cases.

- [ ] **Step 2: Verify RED**

Run: `npm test`

- [ ] **Step 3: Implement Mini service methods and strict validators**

Account bearer is stored only in the existing in-memory credential closure. Logout clears bearer and opaque resume.

- [ ] **Step 4: Implement pages and navigation**

Reuse the hospital palette and existing page components; keep form fields vertically stacked and large enough for older users.

- [ ] **Step 5: Verify GREEN and syntax**

Run: `npm test && npm run check`

- [ ] **Step 6: Commit**

```bash
git add wechat-mini-program
git commit -m "feat: add mini program accounts and assigned care flow"
```

### Task 9: Local Seed, Real E2E, Documentation, And Final Verification

**Files:**
- Create: `backend/scripts/seed_local_accounts.py`
- Create: `backend/tests/test_seed_local_accounts.py`
- Modify: `web/e2e/apiHelpers.ts`
- Modify: `web/e2e/api-patient-doctor-flow.spec.ts`
- Modify: `wechat-mini-program/scripts/verify-real-api.js`
- Modify: `README.md`
- Modify: `web/README.md`
- Modify: `wechat-mini-program/README.md`
- Modify: `backend/.env.example`

**Interfaces:**
- Produces development accounts `patient_demo` and `doctor_demo` with the passwords defined in the design spec.
- Produces complete patient→analysis→assignment→doctor→completion E2E for Web and Mini.

- [ ] **Step 1: Write failing seed and E2E assertions**

Seed must be idempotent and fail closed outside development. E2E must assert the generated case ID appears only for the assigned doctor and the patient result identifies that doctor.

- [ ] **Step 2: Verify RED**

Run: `.venv/bin/python -m pytest tests/test_seed_local_accounts.py -q`

- [ ] **Step 3: Implement seed and update both E2E runners**

The seed script accepts explicit database path and session secret, never prints password hashes or tokens, and reports only account IDs/usernames/status.

- [ ] **Step 4: Run complete verification**

```bash
cd backend
.venv/bin/python -m pytest -q
.venv/bin/python -m compileall -q gastromas_api
.venv/bin/pip check

cd ../web
npm test -- --run
npm run typecheck
npm run lint
npm run build
GASTROMAS_E2E_API_PORT=18080 GASTROMAS_E2E_WEB_PORT=14173 npm run test:e2e

cd ../wechat-mini-program
npm test
npm run check
GASTROMAS_DOCTOR_USERNAME=doctor_demo \
GASTROMAS_DOCTOR_PASSWORD='DoctorDemo2026!' \
GASTROMAS_PATIENT_USERNAME=patient_demo \
GASTROMAS_PATIENT_PASSWORD='PatientDemo2026!' \
npm run test:real-api
```

- [ ] **Step 5: Start the final local runtime, seed accounts, and verify readiness**

Readiness must report the same non-zero KG/index counts and healthy workers. The local doctor queue is empty before a patient submission and contains the exact new case after analysis assignment.

- [ ] **Step 6: Commit**

```bash
git add backend web wechat-mini-program README.md
git commit -m "test: verify account-based automatic case assignment"
```
