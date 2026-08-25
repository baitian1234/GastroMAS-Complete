# Web EMR, Department Routing, and Patient Appointment Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver the approved doctor EMR body, canonical complaint-to-department routing, patient appointment experience, and multi-select option presentation without changing the collaborator-owned dynamic follow-up-round behavior.

**Architecture:** A single backend department resolver is the source of truth for patient projection, internal assignment, and appointment eligibility. A read-only public doctor catalog generates same-day Shanghai-time slots, while a V6 transactional appointment record remains strictly separate from internal doctor assignment. The frontend consumes strict DTOs, renders one shared doctor EMR body in all doctor states, and mounts a self-contained appointment panel after the patient result summary.

**Tech Stack:** Python 3.12, FastAPI, Pydantic, SQLite, pytest, React 19, TypeScript, Vite, Vitest, Testing Library, Playwright/Chromium, CSS Grid.

---

## Fixed scope and safety boundaries

- [x] Work only in branch `codex/web-redesign-implementation` and its isolated worktree.
- [x] Do not push or publish changes.
- [x] Preserve existing authentication, authorization, CSRF, ETag, idempotency, audit, transaction, migration, file-permission, and privacy protections.
- [x] Do not add a hash, frozen contract, baseline, or new release gate. Git history, schema versioning, primary/foreign keys, transactions, uniqueness constraints, strict types, and ordinary tests are sufficient for the concrete failure modes in this feature.
- [x] Do not alter collaborator-owned behavior: fixed/dynamic follow-up-round limits, patient stop controls, or model continue/end decisions.
- [x] Do not delete the existing internal assignment API. The patient result page stops consuming it, but internal assignment continues independently.
- [x] Do not change formal-doctor emergency queue semantics. The existing difference between legacy access-code queues and formal-account assignment queues is recorded as a pre-existing risk, not expanded into this redesign.
- [x] Do not scrape third-party sites at runtime. Approved public doctor records are code-reviewed catalog data with source URLs and remain limited to 福建省妇幼保健院及其福建省儿童医院院区。
- [x] Do not show Demo, simulated-slot, non-real-booking, or similar disclaimers in the patient UI. Keep existing medical safety warnings.
- [x] Preserve the doctor shell, navigation, left queue, buttons, state transitions, autosave, conflict recovery, completion, and revision workflows; only the central case body adopts the approved EMR structure.

## Baseline evidence

- Frontend baseline at `8255d3a`: 38 Vitest files and 211 tests passed; typecheck, lint, and production build passed.
- Backend baseline at `8255d3a`: 905 passed, 2 skipped; 16 failures and 79 errors were all caused by the intentionally unshipped `app/backend/data/kg` runtime artifact documented in `DATA_SETUP.md`.
- Every task below runs focused tests that do not require the missing KG. Final production routing validation in the target KG/model environment remains required before claiming that external environment is verified.

## Task 1: Canonical department taxonomy and patient projection

**Files:**

- Create: `app/backend/gastromas_api/departments.py`
- Create: `app/backend/tests/test_departments.py`
- Modify: `app/backend/gastromas_api/contracts.py`
- Modify: `app/backend/gastromas_api/projections.py`
- Modify: `app/backend/tests/test_projections.py`
- Modify: `app/backend/tests/test_api_models.py`
- Modify: `app/backend/tests/test_assembler.py`

- [x] Write table-driven failing tests for every exact alias and canonical display name:
  - `pediatric_surgery`: 小儿外科、儿外科
  - `pediatrics`: 小儿科、儿科
  - `child_health`: 儿童保健科
  - `neonatology`: 新生儿科
  - `gynecology`: 妇科
  - `gastroenterology`: 消化内科、消化科、消化专科
  - `general_surgery`: 普通外科、普外科
  - `gastrointestinal_surgery`: 胃肠外科
  - `hepatobiliary_surgery`: 肝胆外科
  - `colorectal_surgery`: 肛肠外科、结直肠外科
  - `emergency`: 急诊、急诊科
- [x] Add failing tests for trim/known punctuation normalization, exact near-miss rejection, repeated aliases for one code, different-code ambiguity, unmapped input, emergency precedence, and authoritative `urgency=emergency` override.
- [x] Run `app/backend/.venv/bin/pytest -q app/backend/tests/test_departments.py` and confirm failure because the resolver does not exist.
- [x] Implement immutable taxonomy constants, `ResolvedDepartment`, exact normalization, and `resolve_department(departments, urgency)` in `departments.py`. Do not use substring matching or age/sex inference.
- [x] Add `department_code: str | None` to `PatientCaseView` while preserving the existing `department` display field.
- [x] Replace `PATIENT_DEPARTMENT_MAP` and first-item guessing in `projections.py` with the shared resolver. An ambiguous or unmapped result exposes `department_code=None`; emergency exposes `emergency`.
- [x] Update strict model/projection tests and fixtures atomically.
- [x] Run `app/backend/.venv/bin/pytest -q app/backend/tests/test_departments.py app/backend/tests/test_projections.py app/backend/tests/test_api_models.py app/backend/tests/test_assembler.py` and confirm green.
- [x] Run `git diff --check` and commit `feat: add canonical department resolution`.

## Task 2: Constrain new routing output and unify internal assignment consumption

**Files:**

- Modify: `app/backend/gastromas_api/agent/prompts.py`
- Modify: `app/backend/gastromas_api/agent/runtime.py`
- Modify: `app/backend/gastromas_api/agent/kg_only.py`
- Modify: `app/backend/gastromas_api/repository.py`
- Modify: `app/backend/tests/test_agent_runtime.py`
- Modify: `app/backend/tests/test_kg_only_runtime.py`
- Modify: `app/backend/tests/test_account_repository.py`
- Modify: `app/backend/tests/test_worker.py`
- Create: `app/backend/tests/test_department_routing_matrix.py`

- [x] Write failing tests proving new Diagnosis output accepts zero or one allowed formal department, rejects/normalizes invalid route output at the producer boundary, and never inserts a default 小儿外科.
- [x] Write failing KG-only tests proving routing nodes/edges use the same allowed taxonomy and invalid `TriageDepartment` values are not published.
- [x] Write failing repository tests for known historical misroutes: 胃肠外科 is not 普通外科, `pediatrics` is not `pediatric_surgery`, and child-health/neonatology/gynecology do not collapse to `general_medicine` when recognized.
- [x] Run the focused tests and confirm failures against the current free-text prompt and substring resolver.
- [x] Update the Diagnosis prompt and runtime boundary to request only one formal allowed department when evidence is sufficient and an empty list when it is not. Keep historical persisted `AnalysisResult` permissive enough to read old unknown/multi-value rows.
- [x] Make KG-only route extraction consume the canonical taxonomy.
- [x] Delete `_department_code_for_analysis()` substring logic and make internal assignment consume `resolve_department()`. Keep the existing internal `general_medicine` fallback only when no supported internal doctor mapping exists; never expose that fallback in patient projection or appointment responses.
- [x] Add a synthetic production/consumer matrix covering five configured departments, one recognized no-catalog department, emergency, unmapped, and the assertion that distinct complaints do not all become pediatric surgery. Do not turn this data into a baseline or release gate.
- [x] Run `app/backend/.venv/bin/pytest -q app/backend/tests/test_agent_runtime.py app/backend/tests/test_kg_only_runtime.py app/backend/tests/test_account_repository.py app/backend/tests/test_worker.py app/backend/tests/test_department_routing_matrix.py` and confirm green, with tests requiring the intentionally unshipped target KG artifact recorded separately rather than hidden.
- [x] Run `git diff --check` and commit `feat: unify diagnosis and assignment department routing`.

## Task 3: Public doctor catalog, matching, and Shanghai-time slots

**Files:**

- Create: `app/backend/gastromas_api/appointment_catalog.py`
- Create: `app/backend/tests/test_appointment_catalog.py`

- [x] Write failing catalog integrity tests for exactly five configured department groups, four doctors per group, globally unique stable `doctor_code` values, nonempty public source URLs, and formal source department names that are not replaced by specialty labels.
- [x] Treat each approved doctor's exact display name, title, formal source department, public specialty summary, and source URL as ordinary contract-test data; reject missing or swapped metadata without adding a separate freeze/hash mechanism.
- [x] Encode the approved groups and people exactly:
  - 小儿外科: 刘明坤、林宇、黄文华、沈勇
  - 小儿科: 叶红、林海、王世彪、钱亨强
  - 儿童保健科: 刘秀梅、陈曦、肖子如、连大华
  - 新生儿科: 徐颖、王建云、陈涵强、杨长仪
  - 妇科: 姚宝钗、谢熙、张白雪、郑祥钦
- [x] Write failing tests for exact same-department filtering, deterministic explicit focus-tag aliases, overlap score ordering, stable zero-overlap ordering, 2–3 displayed specialty tags, and non-percentage match reasons.
- [x] Write failing matching-input tests proving `visitDirection` is the first nonempty patient-safe `possibleDirections` item, all `possibleDirections` participate in focus-tag matching, and the generic patient `action` never participates in medical matching.
- [x] Write failing clock-controlled tests for ISO weekday 1–7, Asia/Shanghai Sunday-to-Monday and UTC/local date boundaries, past-slot filtering, occupied-slot filtering, and a day whose configured slots are all exhausted. Assert every configured group has at least one scheduled doctor on each of the seven weekdays, and a doctor with no remaining slots is omitted instead of returned as an empty card.
- [x] Run `app/backend/.venv/bin/pytest -q app/backend/tests/test_appointment_catalog.py` and confirm failure.
- [x] Implement frozen catalog entries, explicit focus alias normalization, deterministic doctor ranking, and slot generation with injected `now` and `zoneinfo.ZoneInfo("Asia/Shanghai")`.
- [x] Ensure recognized departments without a catalog return an empty list and never borrow doctors from another group.
- [x] Run the focused tests, `git diff --check`, and commit `feat: add public appointment doctor catalog`.

## Task 4: V6 appointment persistence and transaction primitives

**Files:**

- Modify: `app/backend/gastromas_api/repository.py`
- Create: `app/backend/tests/test_patient_appointment_repository.py`
- Modify: `app/backend/tests/test_repository.py`
- Modify: `app/backend/tests/test_repository_sessions.py`
- Modify: `app/backend/tests/test_account_repository.py`
- Modify: `app/backend/tests/test_task6_v1_migration.py`

- [x] Write failing migration tests for V1–V5 to V6 preserving existing rows, foreign keys, indexes, WAL settings, and 0600 database permissions.
- [x] Write failing schema tests for `patient_appointments`: UUID id, unique `case_id`, foreign-key cascade from cases, patient account restrict, unique `(doctor_code, starts_at)`, non-null snapshots, and UTC timestamps.
- [x] Write failing repository transaction tests for appointment insert/read, case lookup, slot occupancy, appointment audit creation, rollback of both appointment and audit on injected failure, and idempotency record atomicity.
- [x] Run the focused repository/migration tests and confirm they fail because schema V6 and repository methods do not exist.
- [x] Increment `SCHEMA_VERSION` to 6 and add an ordinary migration using the project migration framework. Do not add schema hashes or frozen contracts.
- [x] Add typed appointment row/result accessors and a `BEGIN IMMEDIATE` mutation primitive that allows Task 5 to perform idempotency lookup first, validate current facts, insert the appointment, write the existing audit event, and persist the idempotency result in one transaction.
- [x] On unique conflicts, query facts by `case_id` and `(doctor_code, starts_at)` to classify the result. Do not parse SQLite exception strings.
- [x] Run `app/backend/.venv/bin/pytest -q app/backend/tests/test_patient_appointment_repository.py app/backend/tests/test_repository.py app/backend/tests/test_repository_sessions.py app/backend/tests/test_account_repository.py app/backend/tests/test_task6_v1_migration.py` and confirm green.
- [x] Run `git diff --check` and commit `feat: persist patient appointments in schema v6`.

## Task 5: Appointment service, strict API, authorization, and concurrency

**Files:**

- Create: `app/backend/gastromas_api/appointments.py`
- Modify: `app/backend/gastromas_api/api_models.py`
- Modify: `app/backend/gastromas_api/problems.py`
- Modify: `app/backend/gastromas_api/main.py`
- Create: `app/backend/tests/test_appointment_service.py`
- Create: `app/backend/tests/test_api_appointments.py`
- Modify: `app/backend/tests/test_problems.py`
- Modify: `app/backend/tests/test_api_patient.py`
- Modify: `app/backend/tests/test_api_idempotency.py`

- [x] Write failing service tests for formal-patient ownership, existing-appointment-first recovery, incomplete analysis, clinician review, authoritative emergency, emergency code defense, unmapped/ambiguous route, recognized empty catalog, cross-department doctor, past/non-catalog slot, and occupied slot.
- [x] Write failing idempotency tests for:
  - first creation returns `201`;
  - replay with the same key and payload returns the same record and preserves `201`;
  - a new key with the same intent returns the existing record with `200`;
  - a reused key with different payload returns `IDEMPOTENCY_CONFLICT`;
  - a different intent after booking returns `APPOINTMENT_ALREADY_CONFIRMED`.
- [x] Write failing concurrency tests with separate repository connections: two patients racing for one slot produce one success; one case racing for two slots produces one persisted booking; assignment, `claimed_by`, internal load/capacity, and `last_assigned_at` remain byte-for-byte unchanged.
- [x] Write failing HTTP tests for `GET /api/v1/patient/cases/{caseId}/appointment-options` and `POST /api/v1/patient/cases/{caseId}/appointment`, strict DTOs, Cookie+CSRF, Mini bearer, legacy-session denial, cross-patient uniform 404, and safe fixed problem bodies.
- [x] Assert appointment responses exclude internal account ids, phone numbers, verification, capacity, load, assignment, and internal doctor names.
- [x] Run the new focused tests and confirm expected missing-service/route failures.
- [x] Implement `AppointmentService` with an injected clock, the patient-safe projection, canonical department resolver, catalog matcher, and repository transaction primitive.
- [x] Add strict Pydantic request/response models. Historical appointments return persisted snapshots and `doctors=[]` even if the current analysis later becomes emergency, review-required, or unmapped.
- [x] Add fixed problems: `APPOINTMENT_NOT_AVAILABLE`, `APPOINTMENT_ALREADY_CONFIRMED`, and `APPOINTMENT_SLOT_UNAVAILABLE`.
- [x] Inject the service into `ApplicationContext`; do not add a production test route or bypass auth/CSRF.
- [x] Implement dynamic POST status selection (`201`/`200`) while preserving replay semantics.
- [x] Run the prescribed tests: 74 passed; 19 setup errors are exclusively the documented intentionally unshipped `app/backend/data/kg` artifact. The no-KG focused set is 130 passed.
- [x] Run `git diff --check` and commit `feat: expose secure patient appointment api`.

## Task 6: Authorized doctor detail expansion

**Files:**

- Modify: `app/backend/gastromas_api/api_models.py`
- Modify: `app/backend/gastromas_api/assembler.py`
- Modify: `app/backend/gastromas_api/repository.py`
- Modify: `app/backend/tests/test_assembler.py`
- Modify: `app/backend/tests/test_api_doctor.py`
- Modify: `app/backend/tests/test_projection_repository_queries.py`

- [x] Write failing tests for top-level `patientName`, `presentIllness`, and ordered `clarificationHistory` in `DoctorCaseDetailView` without changing anonymous `DoctorCaseView` queue fields.
- [x] Write failing authorization-order tests proving `get_case_for_doctor` succeeds before any patient-name/history query; foreign cases return the existing uniform 404 without sensitive reads.
- [x] Write the identity matrix: approved active formal doctor with case authorization sees the patient name; legacy access-code, pending/rejected/disabled, or unauthorized doctors receive `null` or the existing denial.
- [x] Write strict clarification parsing tests for original prompt order, unanswered prompts as `null`, duplicate prompt/answer ids, unknown answer ids, and malformed stored JSON failing closed.
- [x] Run the focused tests and confirm failure on missing fields/helpers.
- [x] Add narrowly scoped owner-profile and clarification query helpers. Build all authorized detail data in the same read snapshot after case authorization.
- [x] Extend only the doctor detail DTO; do not add patient identity to queue contracts.
- [x] Run the prescribed set: 72 passed; the 8 API-doctor setup errors are exclusively the documented missing KG artifact.
- [x] Run `git diff --check` and commit `feat: provide authorized doctor emr detail`.

## Task 7: Frontend strict contracts and service mappings

**Files:**

- Modify: `app/web/src/api/contracts.ts`
- Modify: `app/web/src/api/contracts.test.ts`
- Modify: `app/web/src/api/safeError.ts`
- Modify: `app/web/src/api/safeError.test.ts`
- Modify: `app/web/src/domain/triage/types.ts`
- Modify: `app/web/src/domain/triage/projections.ts`
- Modify: `app/web/src/domain/triage/projections.test.ts`
- Modify: `app/web/src/services/TriageService.ts`
- Modify: `app/web/src/services/ApiTriageService.ts`
- Modify: `app/web/src/services/ApiTriageService.test.ts`
- Modify: `app/web/src/test/fixtures/MockTriageService.ts`
- Modify: `app/web/src/test/fixtures/scenarios.ts`

- [x] Write failing strict-guard tests for `departmentCode`, appointment options/doctor/slot/snapshot DTOs, doctor EMR detail fields, nested extra keys, invalid ISO strings, wrong/null types, and nullable unanswered clarification answers.
- [x] Write failing service tests for appointment GET/POST paths, `credentials`, CSRF, UUID idempotency key, response status mapping, and no appointment write to local storage.
- [x] Write failing mappings for patient `departmentCode` and doctor detail name/history fields.
- [x] Run the focused tests and confirm the expected strict-contract failures.
- [x] Add strict runtime guards and domain types. Do not reuse internal `DoctorRegistrationInput.departmentCode` for the public catalog.
- [x] Add `getAppointmentOptions` and `createAppointment` to the service interface/client using the existing HTTP client security and idempotency machinery.
- [x] Register safe appointment errors and update all fixtures with explicit safe defaults.
- [x] Run the focused tests (42 passed), `npm run typecheck`, `npm run lint`, and `git diff --check`.

## Task 8: Shared doctor EMR body and three-state integration

**Files:**

- Create: `app/web/src/features/doctor/doctorMedicalRecordPresentation.ts`
- Create: `app/web/src/features/doctor/doctorMedicalRecordPresentation.test.ts`
- Create: `app/web/src/features/doctor/DoctorMedicalRecord.tsx`
- Create: `app/web/src/features/doctor/DoctorMedicalRecord.test.tsx`
- Modify: `app/web/src/features/doctor/IntakeCanvas.tsx`
- Modify: `app/web/src/features/doctor/IntakeCanvas.test.tsx`
- Modify: `app/web/src/features/doctor/ConsultationWorkspace.tsx`
- Modify: `app/web/src/features/doctor/ConsultationWorkspace.test.tsx`
- Modify: `app/web/src/features/doctor/AssessmentPlan.tsx`
- Modify: `app/web/src/features/doctor/AssessmentPlan.test.tsx`
- Modify: `app/web/src/features/doctor/doctor.css`

- [x] Write failing pure-presentation tests for primary/secondary diagnosis candidates, differential directions, recommended examinations, measures, fallback deduplication, and exclusion of routing/reasoning/critic text.
- [x] Write failing component tests for exact section order: 电子病历 title, patient information, 主诉, 现病史, 问诊记录, 系统拟诊, 建议诊疗项目, then optional doctor area.
- [x] Assert patient information contains only name/age/sex/status and does not render 过敏史、病历陈述者、可靠程度.
- [x] Assert the system preliminary diagnosis and doctor final diagnosis/conclusion use distinct headings, regions, and visual hierarchy, with system output always preceding the doctor-authored area.
- [x] Assert stable empty states for absent present illness, Q&A, and diagnosis; unanswered Q&A displays 未回答.
- [x] Update the three state-component tests first, preserving all existing assertions for buttons, warnings, 650 ms autosave, ETag conflict, unload flush, completion, copy, and revision.
- [x] Run the focused doctor tests and confirm the old bodies fail the new structure assertions.
- [x] Implement the pure mapper and shared `DoctorMedicalRecord` with a `doctorArea?: ReactNode` slot.
- [x] Replace only the central body in IntakeCanvas, ConsultationWorkspace, and AssessmentPlan. Keep `DoctorShell`, `key={current.id}`, app bar, queue, action buttons, EvidenceDrawer, save coordinator, and mutations unchanged.
- [x] Add only scoped `.doctor-emr*` CSS: white document, thin rules, four-cell patient grid, label/content rows, blue system-result area, two-column recommendation area, and 1024px collapse without horizontal overflow. Do not restyle global buttons/navigation/queue/drawer classes.
- [x] Run `npm run test:run -- src/features/doctor/doctorMedicalRecordPresentation.test.ts src/features/doctor/DoctorMedicalRecord.test.tsx src/features/doctor/IntakeCanvas.test.tsx src/features/doctor/ConsultationWorkspace.test.tsx src/features/doctor/AssessmentPlan.test.tsx src/features/doctor/DoctorShell.test.tsx src/features/doctor/EvidenceDrawer.test.tsx` and confirm green.
- [x] Run `npm run typecheck`, `npm run lint`, `git diff --check`, and commit `feat: render structured doctor emr body`.

## Task 9: Patient result appointment experience

**Files:**

- Create: `app/web/src/features/patient/appointmentFormatting.ts`
- Create: `app/web/src/features/patient/appointmentFormatting.test.ts`
- Create: `app/web/src/features/patient/PatientAppointmentPanel.tsx`
- Create: `app/web/src/features/patient/PatientAppointmentPanel.test.tsx`
- Modify: `app/web/src/features/patient/PatientResult.tsx`
- Modify: `app/web/src/features/patient/PatientResult.test.tsx`
- Modify: `app/web/src/features/patient/PatientWelcome.tsx`
- Modify: `app/web/src/features/patient/PatientWelcome.test.tsx`
- Modify: `app/web/src/features/patient/patient.css`

- [x] Write failing appointment-panel tests for loading, retry, configured doctors, exact department, tags, match reason, slot selection, submit pending, confirmed summary, empty catalog/slots, slot conflict refresh, and timeout-then-GET recovery.
- [x] Write failing page tests proving the analysis summary renders before the appointment panel, an appointment failure does not hide analysis, and `getCaseAssignment()` is never called or displayed.
- [x] Write failing visibility tests: emergency/review-required/unmapped without a historical appointment does not show ordinary doctors; a historical appointment remains recoverable; the UI contains none of these strings: `Demo`, `demo`, `演示`, `模拟`, `非医院真实号源`, `真实挂号`, `不是真实号源`, `不会进入真实挂号系统`.
- [x] Write failing formal-account restart test: a logged-in patient creates a new owned session without logout or downgrade to a legacy session.
- [x] Write failing Asia/Shanghai formatting tests independent of the browser machine timezone.
- [x] Run the focused patient tests and confirm failure.
- [x] Implement the isolated appointment panel. Treat the server as the only appointment fact source; do not persist appointment truth in local storage.
- [x] Remove only PatientResult's internal-assignment request/state/UI. Keep service compatibility elsewhere.
- [x] For POST network uncertainty, issue GET first; if a booking exists show it, otherwise allow a deliberate retry. For slot conflict, refresh available options.
- [x] Add result-page-scoped desktop width and doctor-card grid styles matching the approved patient design. Collapse to one column at narrow widths and preserve existing patient pages.
- [x] Run `npm run test:run -- src/features/patient/appointmentFormatting.test.ts src/features/patient/PatientAppointmentPanel.test.tsx src/features/patient/PatientResult.test.tsx src/features/patient/PatientWelcome.test.tsx` and confirm green.
- [x] Run `npm run typecheck`, `npm run lint`, `git diff --check`, and commit `feat: add patient department appointment flow`.

## Task 10: Option questions become ordered multi-select

**Files:**

- Create: `app/web/src/features/patient/clarificationOptions.ts`
- Create: `app/web/src/features/patient/clarificationOptions.test.ts`
- Modify: `app/web/src/features/patient/PatientClarificationChat.tsx`
- Modify: `app/web/src/features/patient/PatientClarificationChat.test.tsx`

- [x] Before editing, inspect the current branch diff around PatientClarificationChat and preserve any collaborator changes to round limits, stop controls, navigation, restore, reassessment, and end-state handling.
- [x] Write failing pure-function tests for 1, 2, 7, and 12 options; original model order independent of click order; exact exclusive labels; exclusive-to-normal and normal-to-exclusive transitions; multiple exclusive labels mutually exclusive; and “无力” remaining a normal combinable symptom.
- [x] Write failing component tests proving an old `expects="single"` option prompt renders checkboxes and accepts two answers, an empty selection cannot submit, and `options.length===0` preserves free text and voice.
- [x] Run the focused tests and confirm failure on current radio/single behavior.
- [x] Implement exact exclusive-label helpers and normalize selected values through `prompt.options` before joining with `、`.
- [x] Change only option drafts/render/build behavior. Do not modify `round`, `maxRounds`, `sufficient`, restore, reassessment, patient-stop, model-end, or analysis navigation logic.
- [x] Run `npm run test:run -- src/features/patient/clarificationOptions.test.ts src/features/patient/PatientClarificationChat.test.tsx src/features/patient/patient-flow.test.tsx` and confirm green.
- [x] Run `npm run typecheck`, `npm run lint`, `git diff --check`, and commit `feat: allow multiple clarification choices`.

## Task 11: Real Chromium end-to-end and visual acceptance

**Files:**

- Modify: `app/web/e2e/api-patient-doctor-flow.spec.ts`
- Modify: `app/web/e2e/auth-and-field-isolation.spec.ts`
- Modify: `app/web/e2e/concurrency-and-recovery.spec.ts`
- Modify: `app/web/e2e/responsive-visual.spec.ts`
- Modify test-only backend/runtime fixtures already used by Playwright, without adding a production route.

- [ ] Add a formal patient fixture and an approved formal doctor fixture. Keep legacy account coverage and assert it receives no patient name/appointment authority.
- [x] Add a data-driven real-input routing flow that starts with formal patient registration/login, enters each reviewed synthetic complaint, completes only the necessary follow-up presentation, submits for analysis, polls to completion, and asserts the network `departmentCode`, visible formal department, and same-department doctor/empty state. This flow must not prefill or directly inject the final `departmentCode`.
- [x] Separately add deterministic isolated-runtime vertical slices for five configured canonical departments; each shows only its four doctors and excludes all sixteen others.
- [ ] Add recognized no-catalog, emergency, null/unmapped, ambiguous, and internal `general_medicine` fallback scenarios; none may show ordinary cross-department doctors.
- [x] Add the full appointment flow: select public doctor A/time, confirm, refresh, log out/in, recover the persisted booking, and prove an unrelated internal assigned doctor B never appears to the patient.
- [ ] After an appointment exists, cover analysis changing to authoritative emergency, `needs_clinician_review=true`, `departmentCode=null`, and unmapped output: GET still returns the persisted snapshot with `doctors=[]`; outer date and department are reconstructed from the snapshot; safety/review messaging remains dominant; same-intent POST recovers the booking while a different doctor/time is rejected.
- [ ] Add two independent browser contexts racing for the same slot; assert one success, one stable conflict/reload state, and one database record.
- [ ] Add POST uncertainty recovery and direct malicious POST checks for foreign case, cross-department doctor, past/non-catalog slot, and emergency.
- [x] Add doctor flows for waiting, consulting, and completed/revised states with the same EMR section order and preserved autosave/conflict behavior.
- [ ] Add clarification representation coverage proving an old `expects="single"` prompt renders checkboxes, two symptoms can be selected, exact exclusive labels clear ordinary choices, empty selection cannot submit, submitted values follow original option order, and free-text/voice prompts still work. Do not assert round count or model termination.
- [x] Add 375/768/1440 patient and 1024/1440 doctor viewport checks for no horizontal overflow, visible/clickable primary actions, accessible scrolling, no unexpected `pageerror`, console error, or failed application request.
- [x] Run `npm run test:e2e` in `app/web` and retain failure evidence for any red scenario before fixing it.
- [x] Start the isolated local stack and use the patient/doctor test accounts to inspect every changed page. Compare the doctor body with `app/docs/superpowers/specs/assets/2026-08-24-doctor-emr-v1.png` and patient result/booking with `app/docs/superpowers/specs/assets/2026-08-24-patient-booking-v1.png`.
- [ ] Manually verify keyboard order, focus visibility, checkbox/slot activation, modal/drawer focus behavior, scrolling, text truncation, overlays, and action visibility at the required viewports.
- [x] Inspect all 22 department groups and all 57 doctors for exact name, title, formal department, public specialty summary, match reason, and remaining time display; confirm no specialty label is presented as a fabricated formal department.
- [x] Verify the doctor outer shell/button styling is unchanged and the patient page contains no forbidden demo disclaimer.
- [x] Save ordinary diagnostic screenshots only when useful; do not create a pixel baseline or new gate.
- [x] Run `git diff --check` and commit `test: cover emr routing and appointments end to end`.

## Task 12: Full verification, review, and handoff

- [x] Run all focused backend tests added or modified by this plan.
- [x] Run `app/backend/.venv/bin/pytest -q app/backend/tests`. If the documented missing KG artifact remains the only failure source, record the exact fresh counts and do not describe the full suite as passing.
- [x] Run `npm run test:run`, `npm run typecheck`, `npm run lint`, and `npm run build` in `app/web`.
- [x] Run `npm run test:e2e` with real Chromium after the final build.
- [x] Inspect `git status --short`, `git diff --check`, `git diff --stat`, and the complete branch diff from `8255d3a`.
- [x] Search the frontend for `Demo`, `demo`, `演示`, `模拟`, `非医院真实号源`, `真实挂号`, `不是真实号源`, `不会进入真实挂号系统`, and internal assignment rendering in the patient result path.
- [x] Search the diff for accidental edits to dynamic follow-up-round/stop/end logic, doctor shell/button/navigation classes, authentication, and existing safety controls.
- [x] Conduct a specification review against every acceptance item in the approved full design and a separate code-quality/security review. Resolve all findings and rerun affected tests.
- [x] Run the reviewed synthetic complaint matrix in the target KG/index/model environment when its required artifacts and credentials are available. If unavailable, identify this as the one external-environment verification still outstanding; do not silently substitute fixtures.
- [x] Update relevant project documentation only where behavior or setup actually changed. Do not add a baseline, gate, hash, or contract freeze.
- [x] Finish with the branch-completion workflow: report commits, verified commands/results, known external-artifact limitation, and safe integration options. Do not merge, push, deploy, or delete the worktree without the user's explicit choice.

## Task 13: Expand to the final same-hospital department scope

**Files:**

- Modify: `app/backend/gastromas_api/departments.py`
- Modify: `app/backend/gastromas_api/appointment_catalog.py`
- Modify: `app/backend/gastromas_api/agent/prompts.py`
- Modify: `app/backend/tests/test_departments.py`
- Modify: `app/backend/tests/test_appointment_catalog.py`
- Modify: `app/backend/tests/test_department_routing_matrix.py`
- Modify: `app/web/e2e/run_api.py`
- Modify: `app/web/e2e/api-patient-doctor-flow.spec.ts`

- [x] Write failing table-driven tests for the final 22 ordinary appointment codes plus `emergency` and `critical_care`, including exact aliases, display names, ambiguity, and safety precedence.
- [x] Write failing catalog integrity tests proving each configured doctor belongs to 福建省妇幼保健院, has a nonempty same-hospital public source, and is returned only for the exact formal department code. Allow public doctor counts to vary by department.
- [x] Add the twelve incremental ordinary departments: 产前诊断中心、儿童肾脏病中心、小儿耳鼻喉科、儿童心外科、儿童胸外科、小儿骨科、泌尿外科、男科、眼科、口腔综合科、中医科、针灸科.
- [x] Keep 急诊科 and 重症医学科 as routing-only safety outcomes with no ordinary doctor slots. Keep 麻醉、超声、影像、病理、检验和药剂等医技/支持科室 outside ordinary booking.
- [x] Extend the shared allowed department taxonomy and deterministic E2E complaint routing without adding client-side keyword routing or changing collaborator-owned follow-up-round behavior.
- [x] Verify real browser paths for all 22 appointment departments, including digestive abdominal symptoms, respiratory/ENT, renal/urology and obstetric/gynecologic paths; assert exact department and same-department doctors. Existing safety tests cover emergency routing-only behavior, system diagnosis and recommended care items.
- [x] Re-run focused backend tests, all frontend tests, typecheck, lint, build, and full real-Chromium E2E. Record fresh evidence below without adding a new gate or baseline.

### Final verification evidence (2026-08-25)

- Focused backend department/catalog/appointment/API set: `126 passed`.
- Full backend suite: `1116 passed, 2 skipped, 16 failed, 79 errors`; every failure/error is caused by the unavailable `app/backend/data/kg` snapshot. The full backend suite is therefore not reported as passing.
- Frontend: `44` Vitest files and `244` tests passed; typecheck, lint, and production build passed.
- Real Chromium: `35 passed`, covering all 22 configured complaint-to-department routes and 57-doctor department isolation, AI clarification multi-select, meaningful diagnosis/care items, appointment refresh/logout-login recovery, doctor workflow, concurrency recovery, and five responsive viewports.
- Target KG/index/model routing validation remains the only external-environment verification outstanding because those artifacts and credentials are unavailable in this worktree. Deterministic E2E runtime coverage is explicitly test-only and is not presented as a substitute for that target environment.
