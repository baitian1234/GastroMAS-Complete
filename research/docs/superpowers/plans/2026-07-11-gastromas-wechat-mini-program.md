# GastroMAS WeChat Mini Program Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a native Chinese WeChat Mini Program that reproduces the approved GastroMAS patient-triage and doctor-consultation workflows and compiles successfully in the official WeChat DevTools locally.

**Architecture:** A native WXML/WXSS/JavaScript mini program uses pure CommonJS domain modules, a deterministic local triage service, and a versioned `wx` storage adapter. Patient and doctor pages consume separate projections so physician-only analysis never reaches patient result pages.

**Tech Stack:** WeChat Mini Program native runtime, WXML, WXSS, JavaScript, Node.js built-in test runner, official WeChat DevTools stable build.

## Global Constraints

- Create all implementation files under `external/GastroMAS/wechat-mini-program/`.
- Leave AppID empty so the official DevTools uses its local guest identity; do not upload or publish.
- Do not add a cross-platform framework, WebView, cloud development, external API, microphone, audio, KG, HIS/EMR, Neo4j, LanceDB, or real hospital data.
- Preserve the warm-porcelain tokens: `#FAF6EE`, `#20231F`, `#B9553D`, `#355B51`, `#D7D0C5`.
- Keep the UI Chinese-first, cardless, document-led, and free of user-facing synthetic/demo-data disclosures.
- Keep all touch targets at least `88rpx` high and only one dominant primary action per screen.
- Persist state under storage key `gastromas-mini:v1` and never silently clear incompatible data.
- Do not run `git add`, `git commit`, `git push`, upload, preview-to-device, or release commands.

---

## Locked File Map

```text
wechat-mini-program/
├── project.config.json
├── package.json
├── README.md
├── tests/
│   ├── domain.test.js
│   └── service.test.js
└── miniprogram/
    ├── app.js
    ├── app.json
    ├── app.wxss
    ├── sitemap.json
    ├── data/
    │   ├── questions.js
    │   └── scenarios.js
    ├── domain/
    │   ├── state-machine.js
    │   ├── projections.js
    │   └── validation.js
    ├── services/
    │   ├── storage.js
    │   └── triage-service.js
    ├── components/
    │   ├── notice/
    │   └── bottom-sheet/
    └── pages/
        ├── home/
        ├── patient-welcome/
        ├── patient-triage/
        ├── patient-review/
        ├── patient-result/
        ├── doctor-queue/
        ├── doctor-intake/
        ├── doctor-consultation/
        ├── doctor-result/
        └── scenarios/
```

### Task 1: Install Official DevTools and Create a Compileable Shell

**Files:**
- Create: `wechat-mini-program/project.config.json`
- Create: `wechat-mini-program/miniprogram/app.js`
- Create: `wechat-mini-program/miniprogram/app.json`
- Create: `wechat-mini-program/miniprogram/app.wxss`
- Create: `wechat-mini-program/miniprogram/sitemap.json`

**Interfaces:**
- Produces a project importable by the official DevTools with `miniprogramRoot: "miniprogram/"`.

- [ ] Install the official stable cask with `brew install --cask wechatwebdevtools` and verify its code signature with `codesign -dv --verbose=4 <app-path>`.
- [ ] Locate the official CLI inside the application bundle and run its help command.
- [ ] Create `project.config.json` with an empty `appid`, ES6 enabled, postcss enabled, source-map upload disabled, and no cloud root.
- [ ] Create a one-page app shell registering `pages/home/index` and using navigation background `#FAF6EE`.
- [ ] Open the project through the DevTools CLI and compile once in the simulator.

### Task 2: Implement and Test the Pure Domain Layer

**Files:**
- Create: `wechat-mini-program/miniprogram/domain/state-machine.js`
- Create: `wechat-mini-program/miniprogram/domain/projections.js`
- Create: `wechat-mini-program/miniprogram/domain/validation.js`
- Create: `wechat-mini-program/tests/domain.test.js`

**Interfaces:**
- Produces `transitionCase(status, event)`, `toPatientView(caseData)`, `toDoctorView(caseData)`, `validateAnswer(required, value)`, and `validateConsultation(record)`.

- [ ] Write a failing Node test asserting `draft -> submitted -> waiting -> in_consultation -> completed`, illegal transition rejection, patient field exclusion, and completion validation.
- [ ] Run `node --test tests/domain.test.js`; expect failure because modules do not exist.
- [ ] Implement pure CommonJS modules with no `wx` access.
- [ ] Run the domain test; expect all assertions to pass.

Core transition map:

```js
const transitions = {
  draft: { SUBMIT: 'submitted' },
  submitted: { ANALYSIS_SUCCEEDED: 'waiting', ANALYSIS_FAILED: 'submitted' },
  waiting: { START_CONSULTATION: 'in_consultation' },
  in_consultation: { SAVE_DRAFT: 'in_consultation', COMPLETE_CONSULTATION: 'completed' },
  completed: { SAVE_REVISION: 'completed' },
}
```

### Task 3: Implement Deterministic Data and Versioned Local Storage

**Files:**
- Create: `wechat-mini-program/miniprogram/data/questions.js`
- Create: `wechat-mini-program/miniprogram/data/scenarios.js`
- Create: `wechat-mini-program/miniprogram/services/storage.js`
- Create: `wechat-mini-program/miniprogram/services/triage-service.js`
- Create: `wechat-mini-program/tests/service.test.js`

**Interfaces:**
- Produces `createStorageAdapter(wxLike)` and `createTriageService(storage, options)`.
- Service methods: `loadScenario`, `resetLocalData`, `createSession`, `getAnswers`, `saveAnswers`, `submitTriage`, `getPatientCase`, `listDoctorCases`, `getDoctorCase`, `startConsultation`, `saveConsultation`, `completeConsultation`, `saveRevision`.

- [ ] Write failing tests with an in-memory `wxLike` object implementing `getStorageSync`, `setStorageSync`, and `removeStorageSync`.
- [ ] Assert seven scenarios, deterministic output, answer-to-doctor-story projection, emergency early exit, retry-on-second-attempt, autosave persistence, and incompatible-version preservation.
- [ ] Run `node --test tests/service.test.js`; expect missing-module failures.
- [ ] Implement questions, scenarios, adapter, and service using storage key `gastromas-mini:v1`.
- [ ] Run both test files; expect all assertions to pass.

### Task 4: Build the Warm-Porcelain Foundation and Shared Components

**Files:**
- Modify: `wechat-mini-program/miniprogram/app.wxss`
- Create: `wechat-mini-program/miniprogram/components/notice/*`
- Create: `wechat-mini-program/miniprogram/components/bottom-sheet/*`

**Interfaces:**
- `notice` accepts `tone`, `title`, and a slot.
- `bottom-sheet` accepts `open`, `title`, emits `close`, traps taps inside the sheet, and closes on mask tap.

- [ ] Define global color, typography, separator, button, safe-area, page-entry, and reduced-motion-compatible classes.
- [ ] Implement a line-based notice with text and icon so risk is not color-only.
- [ ] Implement an animated bottom sheet with a `44px` minimum close target and `padding-bottom: env(safe-area-inset-bottom)`.
- [ ] Compile the shell in DevTools and verify components register without WXML/WXSS errors.

### Task 5: Implement Home, Scenario Selection, and Patient Flow

**Files:**
- Create: `wechat-mini-program/miniprogram/pages/home/*`
- Create: `wechat-mini-program/miniprogram/pages/scenarios/*`
- Create: `wechat-mini-program/miniprogram/pages/patient-welcome/*`
- Create: `wechat-mini-program/miniprogram/pages/patient-triage/*`
- Create: `wechat-mini-program/miniprogram/pages/patient-review/*`
- Create: `wechat-mini-program/miniprogram/pages/patient-result/*`

**Interfaces:**
- Pages obtain the singleton service from `getApp().globalData.triageService`.
- Navigation query names are `sessionId`, `caseId`, and `step`.

- [ ] Implement the poster-like home page with headline `让就医，从被理解开始` and three restrained entry actions.
- [ ] Implement scene selection as a separator list, not cards, with explicit reset confirmation.
- [ ] Implement patient welcome and one-question-per-screen triage with text, single, multi, back, validation focus, progress animation, and storage after every continue.
- [ ] Implement danger early exit by calling `submitTriage` immediately when a listed danger flag is selected.
- [ ] Implement answer review and patient result using only `toPatientView` output.
- [ ] Compile and manually walk ordinary, validation, back, reload, retry, and danger scenarios.

### Task 6: Implement the Doctor Queue and Intake Document

**Files:**
- Create: `wechat-mini-program/miniprogram/pages/doctor-queue/*`
- Create: `wechat-mini-program/miniprogram/pages/doctor-intake/*`

**Interfaces:**
- Queue navigates with `/pages/doctor-intake/index?caseId=<id>`.
- Intake starts consultation and redirects to `/pages/doctor-consultation/index?caseId=<id>`.

- [ ] Implement the queue as full-width rows with `全部` and `优先处理` filters, priority text, and a 6rpx clay current marker.
- [ ] Implement intake in the exact reading order: safety, patient story, priority questions, preliminary analysis, source note, one primary action.
- [ ] Render evidence, mechanism, decision, and truthful missing-evidence state inside the shared bottom sheet.
- [ ] Compile and verify routine, priority, emergency, missing-information, and missing-evidence cases.

### Task 7: Implement Consultation, Completion, Copy, and Revision

**Files:**
- Create: `wechat-mini-program/miniprogram/pages/doctor-consultation/*`
- Create: `wechat-mini-program/miniprogram/pages/doctor-result/*`

**Interfaces:**
- Consultation saves `{ doctorNotes, assessment, plan }` after a 650ms debounce.
- Result revisions call `saveRevision(caseId, field, next)` and keep status `completed`.

- [ ] Implement vertically stacked textareas with `saving`, `saved`, and `failed` utility states.
- [ ] Cancel pending autosave before manual completion, save once, validate required assessment and plan, then complete.
- [ ] Implement result document, `wx.setClipboardData`, explicit revision editor, and revision history.
- [ ] Compile and verify immediate completion, autosave race prevention, copy, revision, and empty-field validation.

### Task 8: Official DevTools Acceptance and Handoff

**Files:**
- Create: `wechat-mini-program/README.md`
- Modify only files proven necessary by compilation or simulator findings.

**Interfaces:**
- Produces reproducible local import, compile, test, and reset instructions.

- [ ] Run `node --test tests/*.test.js`; require zero failures.
- [ ] Open the project with the official DevTools CLI and compile with no errors.
- [ ] Inspect simulator at common iPhone sizes for overflow, safe-area collision, minimum target sizes, and one-primary-action hierarchy.
- [ ] Walk patient ordinary/danger/reload and doctor intake/consultation/completion/revision flows.
- [ ] Scan source for `wx.request`, microphone/audio APIs, API keys, real-case paths, and user-facing synthetic/demo disclosures; require no matches except internal scene module names.
- [ ] Write README with exact DevTools application path, CLI command, Node test command, storage key, page map, and limitations.
- [ ] Confirm `git status --short -- wechat-mini-program` shows only local uncommitted work.
