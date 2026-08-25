# Fujian Children's Hospital Catalog Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the appointment directory with a complete, source-backed snapshot of Fujian Children's Hospital's 29 departments and 109 public department-doctor memberships while preserving the existing three-day booking UI and direct doctor-profile links.

**Architecture:** Store hospital, department, and doctor metadata in a focused Python data module, then let the existing catalog layer consume it, generate deterministic three-day slots, and rank doctors within the resolved formal department. Department resolution will include all 29 formal names but mark six diagnostic/support departments as unavailable for ordinary first-visit booking. The frontend keeps its existing card layout and opens each doctor's public Haodf profile.

**Tech Stack:** Python 3.12, dataclasses, FastAPI service layer, pytest, React 19, TypeScript, Vitest, Playwright.

---

## File map

- Create `app/backend/gastromas_api/fujian_children_hospital_catalog.py`: static snapshot containing hospital metadata, 29 formal departments, and 109 department-doctor memberships.
- Modify `app/backend/gastromas_api/departments.py`: replace the old cross-hospital taxonomy with the 29 formal Fujian Children's Hospital departments and a first-visit booking flag.
- Modify `app/backend/gastromas_api/appointment_catalog.py`: load the static snapshot, support doctors without a published personal specialty, and keep deterministic within-department ranking and three-day slots.
- Modify `app/backend/gastromas_api/appointments.py`: reject ordinary booking for diagnostic/support departments and preserve safe unresolved behavior.
- Rewrite `app/backend/tests/test_appointment_catalog.py`: prove source fidelity, 29/109 coverage, old-source removal, ranking, fallback, and schedule behavior.
- Modify `app/backend/tests/test_departments.py`: prove exact formal-name resolution, approved aliases, and non-bookable department metadata.
- Modify `app/backend/tests/test_appointment_service.py`: use new formal departments/doctors and prove clinical-only appointment options.
- Modify `app/web/e2e/api-patient-doctor-flow.spec.ts`: assert new hospital doctors, direct personal profile URLs, schedule expansion, and booking recovery.
- Modify affected frontend unit fixtures only where they contain old doctor or department expectations; no production UI redesign.

### Task 1: Add the hospital snapshot and integrity tests

**Files:**
- Create: `app/backend/gastromas_api/fujian_children_hospital_catalog.py`
- Rewrite: `app/backend/tests/test_appointment_catalog.py`

- [ ] **Step 1: Write failing source-integrity tests**

Add imports and assertions that define the exact public-directory boundary:

```python
from gastromas_api.fujian_children_hospital_catalog import (
    FUJIAN_CHILDREN_HOSPITAL,
    PUBLIC_DEPARTMENTS,
)


def test_public_snapshot_covers_the_complete_hospital_directory() -> None:
    assert FUJIAN_CHILDREN_HOSPITAL.name == "福建省儿童医院"
    assert FUJIAN_CHILDREN_HOSPITAL.source_url == (
        "https://www.haodf.com/hospital/6972159809/keshi/list.html"
    )
    assert len(PUBLIC_DEPARTMENTS) == 29
    assert sum(len(item.doctors) for item in PUBLIC_DEPARTMENTS) == 109
    assert len({item.name for item in PUBLIC_DEPARTMENTS}) == 29


def test_every_snapshot_link_uses_the_requested_hospital_or_a_doctor_profile() -> None:
    assert all(
        department.source_url.startswith(
            "https://www.haodf.com/hospital/6972159809/keshi/"
        )
        for department in PUBLIC_DEPARTMENTS
    )
    assert all(
        doctor.profile_url.startswith("https://www.haodf.com/doctor/")
        for department in PUBLIC_DEPARTMENTS
        for doctor in department.doctors
    )
    serialized = repr(PUBLIC_DEPARTMENTS)
    assert "/hospital/686/" not in serialized
    assert "youlai.cn" not in serialized
    assert "fjdaily.com" not in serialized
    assert "bohe.cn" not in serialized
    assert "doc.39.net" not in serialized
```

Add exact department classification assertions:

```python
NON_INITIAL_VISIT_DEPARTMENTS = {
    "护理部", "超声科", "检验科", "放射科", "放疗科", "药剂科",
}


def test_only_six_support_departments_are_not_initial_visit_bookable() -> None:
    actual = {
        department.name
        for department in PUBLIC_DEPARTMENTS
        if not department.initial_visit_bookable
    }
    assert actual == NON_INITIAL_VISIT_DEPARTMENTS
```

- [ ] **Step 2: Run the tests and verify the missing module failure**

Run:

```bash
cd app/backend
pytest tests/test_appointment_catalog.py -q
```

Expected: collection fails because `fujian_children_hospital_catalog` does not exist.

- [ ] **Step 3: Add the snapshot types and all reviewed public records**

Create the focused data module with these exact types:

```python
from dataclasses import dataclass


@dataclass(slots=True)
class PublicDoctor:
    public_id: str
    name: str
    title: str
    profile_url: str
    specialty: str | None


@dataclass(slots=True)
class PublicDepartment:
    code: str
    name: str
    source_url: str
    category: str
    initial_visit_bookable: bool
    doctors: tuple[PublicDoctor, ...]


@dataclass(slots=True)
class PublicHospital:
    name: str
    source_url: str


FUJIAN_CHILDREN_HOSPITAL = PublicHospital(
    name="福建省儿童医院",
    source_url="https://www.haodf.com/hospital/6972159809/keshi/list.html",
)
```

Populate `PUBLIC_DEPARTMENTS` from the 29 reviewed department pages. Preserve each page's doctor order, public ID, name, title, direct profile URL, and the personal-page `擅长` paragraph. Use `specialty=None` when the personal page does not publish a specialty; never derive one from another doctor, patient reviews, or the department's disease list. Keep cross-listed doctors as separate department memberships, but reject duplicate `public_id` values inside one department.

- [ ] **Step 4: Cover uniqueness with ordinary tests**

Use normal pytest assertions rather than an import-time gate:

```python
def test_public_snapshot_has_unique_codes_and_memberships() -> None:
    assert len({item.code for item in PUBLIC_DEPARTMENTS}) == 29
    for department in PUBLIC_DEPARTMENTS:
        public_ids = [doctor.public_id for doctor in department.doctors]
        assert len(public_ids) == len(set(public_ids))
```

- [ ] **Step 5: Run the focused integrity tests**

Run `pytest tests/test_appointment_catalog.py -q`.

Expected: new snapshot integrity tests pass; remaining legacy catalog assertions fail because the catalog adapter has not been replaced.

- [ ] **Step 6: Commit the snapshot and integrity boundary**

```bash
git add app/backend/gastromas_api/fujian_children_hospital_catalog.py app/backend/tests/test_appointment_catalog.py
git commit -m "feat: add Fujian Children's Hospital public catalog"
```

### Task 2: Replace the department taxonomy with formal hospital departments

**Files:**
- Modify: `app/backend/gastromas_api/departments.py`
- Modify: `app/backend/tests/test_departments.py`

- [ ] **Step 1: Write failing taxonomy tests**

Add tests for exact formal names, approved aliases, and the clinical boundary:

```python
def test_taxonomy_uses_all_formal_fujian_children_hospital_departments() -> None:
    assert len(DEPARTMENT_TAXONOMY) == 30  # 29 public departments plus emergency
    assert DEPARTMENT_TAXONOMY["pediatric_general_surgery"].name == "小儿普外科"
    assert DEPARTMENT_TAXONOMY["pediatrics"].name == "儿科"
    assert resolve_department(["小儿外科"]).name == "小儿普外科"
    assert resolve_department(["小儿科"]).name == "儿科"


def test_support_departments_resolve_but_are_not_initial_visit_bookable() -> None:
    resolved = resolve_department(["超声科"])
    assert resolved.status == "single"
    assert resolved.code == "ultrasound"
    assert not DEPARTMENT_TAXONOMY[resolved.code].initial_visit_bookable
```

Update the unknown, ambiguous, punctuation, and emergency tests to retain their present exact-match safety behavior.

- [ ] **Step 2: Run focused tests and verify failure**

Run `pytest tests/test_departments.py -q`.

Expected: failures show old department names and the missing `initial_visit_bookable` field.

- [ ] **Step 3: Add the booking flag and derive definitions from the snapshot**

Extend the definition:

```python
@dataclass(frozen=True, slots=True)
class DepartmentDefinition:
    code: str
    name: str
    aliases: tuple[str, ...]
    initial_visit_bookable: bool = True
```

Create one definition for every `PUBLIC_DEPARTMENTS` entry, using the exact formal name. Approved aliases are limited to complete, unambiguous variants explicitly visible in the public pages, including `小儿外科 -> 小儿普外科` and `小儿科 -> 儿科`. Add the existing `emergency` definition separately. Remove all departments belonging only to the previous hospital.

- [ ] **Step 4: Run taxonomy tests**

Run `pytest tests/test_departments.py -q`.

Expected: all department tests pass.

- [ ] **Step 5: Commit taxonomy replacement**

```bash
git add app/backend/gastromas_api/departments.py app/backend/tests/test_departments.py
git commit -m "feat: align department taxonomy with Fujian Children's Hospital"
```

### Task 3: Adapt the appointment catalog to the public snapshot

**Files:**
- Modify: `app/backend/gastromas_api/appointment_catalog.py`
- Modify: `app/backend/tests/test_appointment_catalog.py`

- [ ] **Step 1: Write failing catalog-adapter and fallback tests**

Add assertions that the runtime catalog mirrors every public membership and preserves direct profile URLs:

```python
def test_runtime_catalog_mirrors_every_public_membership() -> None:
    assert len(APPOINTMENT_DOCTOR_CATALOG) == 109
    assert {
        (entry.department_name, entry.display_name, entry.source_url)
        for entry in APPOINTMENT_DOCTOR_CATALOG
    } == {
        (department.name, doctor.name, doctor.profile_url)
        for department in PUBLIC_DEPARTMENTS
        for doctor in department.doctors
    }


def test_doctor_without_public_specialty_is_kept_without_invention() -> None:
    entry = next(item for item in APPOINTMENT_DOCTOR_CATALOG if not item.specialties)
    assert entry.focus_tags == ()
    assert entry.bio == "公开主页暂未列出个人擅长"
```

Add representative ranking tests for at least five clinical departments. Each test must select a real public specialty phrase from that department and assert that the matching doctor ranks before non-overlapping doctors. Preserve tests for timezone-aware inputs, three Shanghai calendar days, occupied-slot removal, deterministic order, and invalid slot rules.

- [ ] **Step 2: Run focused tests and verify adapter failure**

Run `pytest tests/test_appointment_catalog.py -q`.

Expected: failures show legacy doctors/sources and rejection of empty specialties.

- [ ] **Step 3: Relax only the personal-specialty requirement**

Change `AppointmentDoctorCatalogEntry.__post_init__` so empty `specialties` and `focus_tags` tuples are valid, while non-empty values must remain non-empty strings. Keep all text-field, URL, tuple, weekly-rule, uniqueness, and overlap checks.

- [ ] **Step 4: Replace handwritten legacy entries with a snapshot adapter**

Build `APPOINTMENT_DOCTOR_CATALOG` from `PUBLIC_DEPARTMENTS`. For each membership:

```python
AppointmentDoctorCatalogEntry(
    doctor_code=f"fjec-{department.code}-{doctor.public_id}",
    display_name=doctor.name,
    title=doctor.title,
    department_code=department.code,
    department_name=department.name,
    source_department_name=department.name,
    specialties=extract_public_specialty_tags(doctor.specialty),
    focus_tags=extract_public_specialty_tags(doctor.specialty),
    bio=doctor.specialty or "公开主页暂未列出个人擅长",
    source_url=doctor.profile_url,
    weekly_slot_rules=deterministic_slot_rules(department_index, doctor_index),
)
```

`extract_public_specialty_tags` may normalize punctuation and select concise phrases from the same doctor's published `擅长`; it must not introduce disease names absent from that field. `deterministic_slot_rules` must continue producing non-overlapping slots on every ISO weekday without using network data.

- [ ] **Step 5: Make matching safe when a doctor has no specialty**

Keep exact focus-tag overlap ranking. When no tag overlaps:

```python
reason = (
    f"擅长{'、'.join(matched)}相关诊疗"
    if matched
    else f"收录于福建省儿童医院{entry.department_name}公开医生名单"
)
```

An empty specialty list produces no UI chips. Stable source order remains the tie-breaker.

- [ ] **Step 6: Run catalog tests**

Run `pytest tests/test_appointment_catalog.py -q`.

Expected: all catalog tests pass with 29 departments, 109 memberships, direct doctor URLs, and no legacy sources.

- [ ] **Step 7: Commit the catalog adapter**

```bash
git add app/backend/gastromas_api/appointment_catalog.py app/backend/tests/test_appointment_catalog.py
git commit -m "feat: serve appointments from the new hospital catalog"
```

### Task 4: Enforce clinical-only first-visit booking in the service

**Files:**
- Modify: `app/backend/gastromas_api/appointments.py`
- Modify: `app/backend/tests/test_appointment_service.py`

- [ ] **Step 1: Write failing service tests**

Add table-driven tests for one clinical department and all six support departments:

```python
@pytest.mark.parametrize(
    ("department", "suffix"),
    [
        ("护理部", "71"),
        ("超声科", "72"),
        ("检验科", "73"),
        ("放射科", "74"),
        ("放疗科", "75"),
        ("药剂科", "76"),
    ],
)
def test_support_department_is_not_offered_as_an_initial_visit(
    tmp_path: Path,
    department: str,
    suffix: str,
) -> None:
    repository = Repository(tmp_path / f"support-{suffix}.sqlite3")
    patient_id = _create_patient(repository, suffix)
    case_id = _seed_case(
        repository,
        patient_id,
        analysis=_analysis(str(uuid4()), departments=(department,)),
    )
    service = _service(repository)

    with pytest.raises(ProblemException, match="APPOINTMENT_NOT_AVAILABLE"):
        service.get_options(case_id, _principal(patient_id))
```

Update representative appointment creation, conflict, idempotency, authorization, and recovery fixtures to use real new-hospital doctor codes and formal departments.

- [ ] **Step 2: Run service tests and verify failure**

Run `pytest tests/test_appointment_service.py -q`.

Expected: support departments currently expose doctors and legacy fixture codes no longer match.

- [ ] **Step 3: Reject non-initial-visit departments after exact resolution**

In the existing resolved-department path, require both a known definition and `definition.initial_visit_bookable`. Raise the existing public-safe `APPOINTMENT_NOT_AVAILABLE` problem otherwise. Do not add a new error contract.

- [ ] **Step 4: Run appointment service tests**

Run `pytest tests/test_appointment_service.py -q`.

Expected: all service tests pass, including authentication, authorization, uniqueness, transaction rollback, slot conflicts, timeout recovery, and support-department rejection.

- [ ] **Step 5: Commit service enforcement**

```bash
git add app/backend/gastromas_api/appointments.py app/backend/tests/test_appointment_service.py
git commit -m "feat: restrict initial booking to clinical departments"
```

### Task 5: Update patient-facing fixtures and the browser flow

**Files:**
- Modify: `app/web/e2e/api-patient-doctor-flow.spec.ts`
- Modify: `app/web/src/features/patient/PatientAppointmentPanel.test.tsx` only if fixture names/sources are legacy
- Modify: `app/web/src/features/patient/PatientResult.test.tsx` only if fixture departments are legacy

- [ ] **Step 1: Update the browser test before production-facing changes**

Change the formal pediatric booking scenario to assert:

```ts
await expect(page.getByText('儿科', { exact: true }).first()).toBeVisible()
await expect(page.getByRole('heading', { name: '推荐预约医生名单' })).toBeVisible()
const cards = page.locator('.appointment-doctor')
await expect(cards).toHaveCount(4)

const firstCard = cards.first()
const profile = firstCard.getByRole('link', { name: '查看医生公开资料' })
await expect(profile).toHaveAttribute('href', /^https:\/\/www\.haodf\.com\/doctor\/\d+\.html$/)
await expect(firstCard.getByRole('button', { name: '未来三天排班' }))
  .toHaveAttribute('aria-expanded', 'false')
```

Click the schedule, select a slot, confirm, reload, and compare the recovered confirmation exactly as the existing test does. Do not click the external profile during E2E; its exact `href` proves the integration without leaving the local app.

- [ ] **Step 2: Run the isolated E2E test and verify failure against old expectations**

Run:

```bash
cd app/web
GASTROMAS_E2E_API_PORT=18080 GASTROMAS_E2E_WEB_PORT=14173 \
  npm run test:e2e -- --project=api-desktop \
  --grep "a formal patient selects and recovers"
```

Expected: failure until backend fixtures and expected new-hospital doctors align.

- [ ] **Step 3: Update only legacy frontend fixtures**

Keep the production JSX and CSS unchanged. Replace old hospital IDs, doctor names, and department names in test fixtures with real snapshot entries. Keep assertions for:

- title “推荐预约医生名单”;
- first four doctors plus “查看全部推荐医生”;
- fixed “未来三天排班” button label and `aria-expanded` transition;
- direct personal profile URL;
- slot selection and confirmation recovery;
- no Demo/simulation disclaimer.

- [ ] **Step 4: Run frontend unit checks**

Run:

```bash
npm run test:run -- PatientAppointmentPanel.test.tsx PatientResult.test.tsx
npm run typecheck
npm run lint
```

Expected: all commands exit 0.

- [ ] **Step 5: Run the isolated real-browser flow**

Run the Task 5 Step 2 Playwright command again.

Expected: one test passes, the first four cards come from the resolved formal department, the direct doctor URL matches, the schedule expands, and appointment recovery survives reload.

- [ ] **Step 6: Commit browser-fixture alignment**

```bash
git add app/web/e2e/api-patient-doctor-flow.spec.ts \
  app/web/src/features/patient/PatientAppointmentPanel.test.tsx \
  app/web/src/features/patient/PatientResult.test.tsx
git commit -m "test: cover new hospital appointment flow"
```

### Task 6: Full regression and browser acceptance

**Files:**
- Modify only files required by failures that directly result from this hospital replacement.

- [ ] **Step 1: Run the complete focused backend appointment suite**

```bash
cd app/backend
pytest tests/test_departments.py tests/test_appointment_catalog.py tests/test_appointment_service.py -q
```

Expected: all tests pass with no legacy source or doctor assertion.

- [ ] **Step 2: Run the complete frontend suite and production build**

```bash
cd app/web
npm run test:run
npm run typecheck
npm run lint
npm run build
```

Expected: 44 test files and at least 246 tests pass; typecheck, lint, and Vite build exit 0.

- [ ] **Step 3: Run multi-complaint browser acceptance**

Using the local API-backed preview and the patient test account, submit at least these five complaints:

1. “孩子右下腹持续疼痛并伴恶心” — verify a formal surgical or pediatric clinical result, not a support department.
2. “孩子反复咳嗽喘息” — verify a respiratory or pediatric clinical result.
3. “孩子排尿疼痛并且尿频” — verify a urinary or renal clinical result.
4. “孩子反复抽搐并伴意识异常” — verify a neurology clinical result.
5. “孩子皮肤反复红疹并瘙痒” — verify dermatology or allergy clinical result.

For every completed result, verify that every displayed doctor belongs to the formal recommended department and every “查看医生公开资料” `href` is the corresponding `https://www.haodf.com/doctor/<id>.html` URL. Verify at least one department with more than four doctors exposes the full-list control.

- [ ] **Step 4: Inspect the doctor EMR regression path**

Open one newly created patient case with the doctor test account and verify the unchanged EMR page still displays patient demographics, complaint, current history, Q&A record, system differential, and suggested diagnostic/treatment items.

- [ ] **Step 5: Review the final diff for forbidden scope expansion**

Run:

```bash
git diff --check
rg -n "hospital/686|youlai\.cn|fjdaily\.com|bohe\.cn|doc\.39\.net" \
  app/backend/gastromas_api app/web/src app/web/e2e
```

Expected: `git diff --check` exits 0 and the legacy-source scan returns no appointment-directory matches. Confirm no new hash, frozen contract, baseline, or gate was added; no authentication, data-safety, transaction, uniqueness, or irreversible-release safeguard was removed.

- [ ] **Step 6: Commit any direct regression fixes**

If Step 1–5 required direct in-scope fixes, stage only those files and commit:

```bash
git add app/backend/gastromas_api/fujian_children_hospital_catalog.py \
  app/backend/gastromas_api/departments.py \
  app/backend/gastromas_api/appointment_catalog.py \
  app/backend/gastromas_api/appointments.py \
  app/backend/tests/test_departments.py \
  app/backend/tests/test_appointment_catalog.py \
  app/backend/tests/test_appointment_service.py \
  app/web/e2e/api-patient-doctor-flow.spec.ts \
  app/web/src/features/patient/PatientAppointmentPanel.test.tsx \
  app/web/src/features/patient/PatientResult.test.tsx
git commit -m "fix: complete new hospital catalog regression coverage"
```

If no fixes were needed, do not create an empty commit.
