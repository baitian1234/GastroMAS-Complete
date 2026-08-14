# GastroMAS Dual-Audience Web UI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a complete Chinese-first GastroMAS web demo in `web/` where a patient can finish a mock triage flow and the resulting synthetic case can move through the doctor's waiting, consultation, and completed states.

**Architecture:** A React + TypeScript single-page application owns no medical backend logic. Pure domain functions define case types, role projections, validation, and state transitions; a `TriageService` interface isolates React from a deterministic `MockTriageService` and a versioned local repository. Patient and doctor feature folders consume different typed projections so doctor-only analysis never reaches patient pages.

**Tech Stack:** React, TypeScript, Vite, React Router, Vitest, React Testing Library, Playwright, plain CSS with CSS custom properties, and a small line-icon package only if the UI needs it.

## Global Constraints

- Implement inside `external/GastroMAS/web/`; do not modify KG, experiment, paper, or hospital-case artifacts.
- Use synthetic cases only. Do not read from `data 2/`, experiment outputs, DOCX/OCR files, or hospital case tables.
- All user-facing navigation, copy, errors, controls, and mock data are Chinese; English is limited to `GastroMAS` and technical abbreviations.
- Patient projections must not contain candidate diagnoses, mechanisms, scores, Critic details, evidence paths, or doctor notes.
- Do not call external LLMs, audio services, HIS/EMR, Neo4j, LanceDB, or existing experiment scripts.
- Do not add a large UI framework, dashboard template, KPI cards, a permanent three-column doctor layout, or a blue HIS visual theme.
- Preserve the approved warm-porcelain visual system: warm neutral canvas, ink typography, terracotta primary action, restrained sage status color, minimal rounding, and hairline separators.
- Patient baseline viewport is 375 × 812; doctor baseline viewport is 1440 × 900; doctor queue collapses below 1180 px and consultation stacks below 900 px.
- Every business transition goes through the domain state machine and service; React components do not mutate persisted cases directly.
- Follow TDD. Each task starts with a failing test, ends with focused verification, and commits only its own files.

---

## Locked File Map

```text
web/
├── index.html                       # Vite document shell and Chinese metadata
├── package.json                     # scripts and locked dependency ranges
├── playwright.config.ts             # desktop/mobile E2E projects and local server
├── vite.config.ts                   # Vite + Vitest configuration
├── src/
│   ├── main.tsx                     # React bootstrap
│   ├── app/
│   │   ├── App.tsx                  # provider composition
│   │   ├── router.tsx               # public, patient, doctor, and demo routes
│   │   ├── providers.tsx            # repository/service context
│   │   └── RoleEntrance.tsx         # Chinese role entry
│   ├── domain/triage/
│   │   ├── types.ts                 # canonical models and role views
│   │   ├── stateMachine.ts          # legal case transitions
│   │   ├── projections.ts           # patient/doctor view projection
│   │   └── validation.ts            # answer and completion checks
│   ├── services/
│   │   ├── TriageService.ts         # application-facing service contract
│   │   ├── MockTriageService.ts     # deterministic mock workflow
│   │   └── localCaseRepository.ts   # versioned localStorage adapter
│   ├── data/
│   │   ├── questions.ts             # Chinese question definitions
│   │   └── scenarios.ts             # seven synthetic scenario factories
│   ├── features/patient/
│   │   ├── PatientWelcome.tsx
│   │   ├── QuestionCanvas.tsx
│   │   ├── TriageProgress.tsx
│   │   ├── AnswerReview.tsx
│   │   └── PatientResult.tsx
│   ├── features/doctor/
│   │   ├── DoctorShell.tsx
│   │   ├── WaitingQueue.tsx
│   │   ├── IntakeCanvas.tsx
│   │   ├── ConsultationWorkspace.tsx
│   │   ├── AssessmentPlan.tsx
│   │   ├── EvidenceDrawer.tsx
│   │   └── FeedbackDialog.tsx
│   ├── features/demo/
│   │   └── DemoScenarioSwitcher.tsx
│   ├── ui/
│   │   ├── Button.tsx
│   │   ├── Drawer.tsx
│   │   ├── Dialog.tsx
│   │   └── InlineNotice.tsx
│   ├── styles/
│   │   ├── tokens.css
│   │   └── global.css
│   └── test/
│       └── setup.ts
├── e2e/
│   ├── patient-doctor-flow.spec.ts
│   ├── safety-and-recovery.spec.ts
│   └── responsive-visual.spec.ts
└── README.md                        # local run, demo routes, verification
```

---

### Task 1: Scaffold the Web App and Lock the Visual Foundation

**Files:**
- Create: `web/package.json`
- Create: `web/index.html`
- Create: `web/vite.config.ts`
- Create: `web/tsconfig.json`
- Create: `web/tsconfig.app.json`
- Create: `web/src/main.tsx`
- Create: `web/src/app/App.tsx`
- Create: `web/src/app/router.tsx`
- Create: `web/src/app/RoleEntrance.tsx`
- Create: `web/src/styles/tokens.css`
- Create: `web/src/styles/global.css`
- Create: `web/src/test/setup.ts`
- Test: `web/src/app/RoleEntrance.test.tsx`

**Interfaces:**
- Consumes: none.
- Produces: `App`, `appRouter`, route `/`, shared CSS tokens, and working `test`, `typecheck`, `build`, and `dev` scripts.

- [ ] **Step 1: Scaffold Vite and install the smallest dependency set**

Run from `external/GastroMAS/`:

```bash
npm create vite@latest web -- --template react-ts
cd web
npm install
npm install react-router-dom
npm install -D vitest jsdom @testing-library/react @testing-library/jest-dom @testing-library/user-event
```

Expected: `web/` exists, `package-lock.json` locks exact versions, and `npm audit` does not block installation.

- [ ] **Step 2: Add the failing role-entry test**

```tsx
// web/src/app/RoleEntrance.test.tsx
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import { RoleEntrance } from './RoleEntrance'

describe('RoleEntrance', () => {
  it('offers exactly the patient and doctor entrances in Chinese', () => {
    render(<MemoryRouter><RoleEntrance /></MemoryRouter>)
    expect(screen.getByRole('heading', { name: '今天，我们先把就医这件事理清楚' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '我是患者' })).toHaveAttribute('href', '/patient')
    expect(screen.getByRole('link', { name: '我是医生' })).toHaveAttribute('href', '/doctor')
    expect(screen.queryByText('运营大屏')).not.toBeInTheDocument()
  })
})
```

- [ ] **Step 3: Run the test to prove the feature is missing**

Run: `cd web && npm test -- --run src/app/RoleEntrance.test.tsx`
Expected: FAIL because `RoleEntrance` and the Vitest configuration do not exist.

- [ ] **Step 4: Configure scripts and Vitest**

Set these scripts in `web/package.json` without removing Vite's package metadata:

```json
{
  "scripts": {
    "dev": "vite",
    "build": "tsc -b && vite build",
    "typecheck": "tsc -b --pretty false",
    "test": "vitest",
    "test:run": "vitest run",
    "preview": "vite preview"
  }
}
```

```ts
// web/vite.config.ts
import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  test: {
    environment: 'jsdom',
    setupFiles: './src/test/setup.ts',
    css: true,
  },
})
```

```ts
// web/src/test/setup.ts
import '@testing-library/jest-dom/vitest'
```

- [ ] **Step 5: Implement the route shell and Chinese role entrance**

```tsx
// web/src/app/RoleEntrance.tsx
import { Link } from 'react-router-dom'

export function RoleEntrance() {
  return (
    <main className="role-entrance">
      <p className="eyebrow">GastroMAS · 消化健康导诊</p>
      <h1>今天，我们先把就医这件事理清楚</h1>
      <p className="role-intro">患者可以完成导诊，医生可以查看整理后的接诊稿。当前仅使用合成演示数据。</p>
      <div className="role-actions">
        <Link className="role-link role-link--primary" to="/patient">我是患者</Link>
        <Link className="role-link" to="/doctor">我是医生</Link>
      </div>
    </main>
  )
}
```

```tsx
// web/src/app/router.tsx
import { createBrowserRouter } from 'react-router-dom'
import { RoleEntrance } from './RoleEntrance'

export const appRouter = createBrowserRouter([
  { path: '/', element: <RoleEntrance /> },
  { path: '*', element: <RoleEntrance /> },
])
```

```tsx
// web/src/app/App.tsx
import { RouterProvider } from 'react-router-dom'
import { appRouter } from './router'

export function App() {
  return <RouterProvider router={appRouter} />
}
```

```tsx
// web/src/main.tsx
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { App } from './app/App'
import './styles/tokens.css'
import './styles/global.css'

createRoot(document.getElementById('root')!).render(
  <StrictMode><App /></StrictMode>,
)
```

```css
/* web/src/styles/tokens.css */
:root {
  --color-canvas: #e9e3d9;
  --color-paper: #faf6ee;
  --color-paper-muted: #f2ece2;
  --color-ink: #20231f;
  --color-muted: #74756d;
  --color-hairline: #d7d0c5;
  --color-sage: #355b51;
  --color-sage-soft: #dfe8e2;
  --color-clay: #b9553d;
  --color-clay-soft: #f0dfd5;
  --color-danger: #8e3028;
  --font-sans: -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC", sans-serif;
  --font-serif: "Songti SC", "STSong", serif;
  --focus-ring: 0 0 0 3px rgba(53, 91, 81, .28);
  --motion-fast: 160ms;
  --motion-normal: 220ms;
}
```

```css
/* web/src/styles/global.css */
*, *::before, *::after { box-sizing: border-box; }
html { color: var(--color-ink); background: var(--color-canvas); font-family: var(--font-sans); }
body { min-width: 320px; min-height: 100vh; margin: 0; background: var(--color-canvas); }
button, input, textarea, select { font: inherit; }
a, button, input, textarea, select { outline: none; }
:focus-visible { box-shadow: var(--focus-ring); }
.patient-page button, .patient-page a, .patient-page input, .patient-page select { min-height: 44px; }
.role-entrance { min-height: 100vh; display: grid; align-content: center; max-width: 860px; padding: 48px; margin: 0 auto; }
.role-entrance h1 { max-width: 760px; margin: 0 0 18px; font-family: var(--font-serif); font-size: clamp(2.5rem, 7vw, 5.5rem); line-height: 1.08; }
.role-actions { display: flex; gap: 12px; margin-top: 30px; }
.role-link { border-bottom: 1px solid var(--color-ink); padding: 12px 16px; color: inherit; text-decoration: none; }
.role-link--primary { border: 0; border-radius: 3px; color: white; background: var(--color-clay); }
@media (prefers-reduced-motion: reduce) { *, *::before, *::after { scroll-behavior: auto !important; transition-duration: .01ms !important; animation-duration: .01ms !important; } }
```

- [ ] **Step 6: Verify the foundation**

Run:

```bash
cd web
npm test -- --run src/app/RoleEntrance.test.tsx
npm run typecheck
npm run build
```

Expected: one passing test, TypeScript exits 0, and Vite writes `dist/`.

- [ ] **Step 7: Commit the foundation**

```bash
git add web
git commit -m "feat(web): scaffold Chinese dual-role app"
```

---

### Task 2: Implement the Domain Model, State Machine, and Role Projections

**Files:**
- Create: `web/src/domain/triage/types.ts`
- Create: `web/src/domain/triage/stateMachine.ts`
- Create: `web/src/domain/triage/projections.ts`
- Create: `web/src/domain/triage/validation.ts`
- Test: `web/src/domain/triage/stateMachine.test.ts`
- Test: `web/src/domain/triage/projections.test.ts`
- Test: `web/src/domain/triage/validation.test.ts`

**Interfaces:**
- Consumes: TypeScript test harness from Task 1.
- Produces: `TriageCase`, `PatientCaseView`, `DoctorCaseView`, `transitionCase`, `toPatientView`, `toDoctorView`, and `validateAnswer`.

- [ ] **Step 1: Write failing state and projection tests**

```ts
// stateMachine.test.ts
import { describe, expect, it } from 'vitest'
import { transitionCase } from './stateMachine'

describe('transitionCase', () => {
  it('allows the complete happy-path sequence', () => {
    expect(transitionCase('draft', 'SUBMIT')).toBe('submitted')
    expect(transitionCase('submitted', 'ANALYSIS_SUCCEEDED')).toBe('waiting')
    expect(transitionCase('waiting', 'START_CONSULTATION')).toBe('in_consultation')
    expect(transitionCase('in_consultation', 'COMPLETE_CONSULTATION')).toBe('completed')
  })

  it('rejects skipped transitions', () => {
    expect(() => transitionCase('waiting', 'COMPLETE_CONSULTATION')).toThrow('不允许的病例状态转换')
  })
})
```

```ts
// projections.test.ts
import { describe, expect, it } from 'vitest'
import { toDoctorView, toPatientView } from './projections'
import type { TriageCase } from './types'

function makeDomainFixture(criticGaps: string[] = []): TriageCase {
  return {
    id: 'case-domain-fixture',
    displayName: '周先生',
    age: 55,
    sex: '男',
    createdAt: '2026-07-10T09:36:00+08:00',
    status: 'waiting',
    urgency: 'priority',
    chiefComplaint: '黑便 2 天，伴头晕乏力',
    answers: [],
    patientResult: {
      department: '消化内科',
      action: '建议尽快就诊',
      preparation: ['携带已有检查结果'],
      safetyNotice: '如出现晕厥或生命体征不稳，请尽快急诊处理。',
    },
    clinicalAnalysis: {
      patientStory: ['患者自述近 2 天反复黑便。'],
      evidence: [],
      mechanisms: [],
      decisions: [],
      candidateDirections: ['上消化道出血可能'],
      criticGaps,
      sourceCount: { answers: 12, history: 3, knowledge: 8 },
    },
    consultation: { transcript: [], doctorNotes: '', assessment: '', plan: '', revisions: [] },
  }
}

describe('case projections', () => {
  it('removes every doctor-only field from the patient view', () => {
    const patient = toPatientView(makeDomainFixture())
    expect(patient).not.toHaveProperty('clinicalAnalysis')
    expect(JSON.stringify(patient)).not.toContain('上消化道出血可能')
    expect(patient.department).toBe('消化内科')
    expect(patient.urgency).toBe('priority')
  })

  it('maps Critic gaps to doctor priority questions', () => {
    const doctor = toDoctorView(makeDomainFixture(['当前血压、心率，是否出现晕厥或心悸？']))
    expect(doctor.priorityQuestions).toContain('当前血压、心率，是否出现晕厥或心悸？')
  })
})
```

Run: `cd web && npm test -- --run src/domain/triage`
Expected: FAIL because the domain files do not exist.

- [ ] **Step 2: Define the canonical types**

```ts
// types.ts
export type CaseStatus = 'draft' | 'submitted' | 'waiting' | 'in_consultation' | 'completed'
export type Urgency = 'routine' | 'priority' | 'emergency'
export type SourceKind = 'patient' | 'triage' | 'doctor' | 'doctor_revision' | 'mock_test' | 'knowledge'
export type AnswerValue = string | number | string[]

export interface TriageAnswer { questionId: string; value: AnswerValue }
export interface EvidenceItem { id: string; label: string; kind: 'positive' | 'negative' | 'risk'; source: SourceKind }
export interface MechanismItem { id: string; label: string; explanation: string }
export interface DecisionItem { id: string; label: string; detail: string }
export interface Revision { id: string; field: string; previous: string; next: string; createdAt: string }
export interface ConsultationRecord {
  transcript: string[]
  doctorNotes: string
  assessment: string
  plan: string
  revisions: Revision[]
  savedAt?: string
  completedAt?: string
}

export interface TriageCase {
  id: string
  displayName: string
  age: number
  sex: '男' | '女'
  createdAt: string
  status: CaseStatus
  urgency: Urgency
  chiefComplaint: string
  answers: TriageAnswer[]
  patientResult: {
    department: string
    action: string
    preparation: string[]
    safetyNotice: string
  }
  clinicalAnalysis: {
    patientStory: string[]
    evidence: EvidenceItem[]
    mechanisms: MechanismItem[]
    decisions: DecisionItem[]
    candidateDirections: string[]
    criticGaps: string[]
    sourceCount: { answers: number; history: number; knowledge: number }
  }
  consultation: ConsultationRecord
}

export interface PatientCaseView {
  id: string
  department: string
  urgency: Urgency
  action: string
  preparation: string[]
  safetyNotice: string
}

export interface DoctorCaseView extends TriageCase {
  priorityQuestions: string[]
}
```

- [ ] **Step 3: Implement legal transitions, validation, and projections**

```ts
// stateMachine.ts
import type { CaseStatus } from './types'

export type CaseEvent = 'SUBMIT' | 'ANALYSIS_SUCCEEDED' | 'ANALYSIS_FAILED' | 'START_CONSULTATION' | 'SAVE_DRAFT' | 'COMPLETE_CONSULTATION' | 'SAVE_REVISION'

const transitions: Record<CaseStatus, Partial<Record<CaseEvent, CaseStatus>>> = {
  draft: { SUBMIT: 'submitted' },
  submitted: { ANALYSIS_SUCCEEDED: 'waiting', ANALYSIS_FAILED: 'submitted' },
  waiting: { START_CONSULTATION: 'in_consultation' },
  in_consultation: { SAVE_DRAFT: 'in_consultation', COMPLETE_CONSULTATION: 'completed' },
  completed: { SAVE_REVISION: 'completed' },
}

export function transitionCase(status: CaseStatus, event: CaseEvent): CaseStatus {
  const next = transitions[status][event]
  if (!next) throw new Error(`不允许的病例状态转换：${status} -> ${event}`)
  return next
}
```

```ts
// projections.ts
import type { DoctorCaseView, PatientCaseView, TriageCase } from './types'

export function toPatientView(caseData: TriageCase): PatientCaseView {
  return {
    id: caseData.id,
    department: caseData.patientResult.department,
    urgency: caseData.urgency,
    action: caseData.patientResult.action,
    preparation: [...caseData.patientResult.preparation],
    safetyNotice: caseData.patientResult.safetyNotice,
  }
}

export function toDoctorView(caseData: TriageCase): DoctorCaseView {
  return { ...structuredClone(caseData), priorityQuestions: [...caseData.clinicalAnalysis.criticGaps] }
}
```

`validation.ts` must export `validateAnswer(required: boolean, value: AnswerValue | undefined): string | null`, returning `'请完成当前问题'` for empty required strings, empty arrays, and `undefined`, and `null` otherwise.

- [ ] **Step 4: Run all domain tests**

Run: `cd web && npm test -- --run src/domain/triage`
Expected: all transition, validation, and projection tests PASS.

- [ ] **Step 5: Commit the domain boundary**

```bash
git add web/src/domain
git commit -m "feat(web): add triage domain and role projections"
```

---

### Task 3: Add Deterministic Synthetic Scenarios, Repository, and Mock Service

**Files:**
- Create: `web/src/data/questions.ts`
- Create: `web/src/data/scenarios.ts`
- Create: `web/src/services/TriageService.ts`
- Create: `web/src/services/localCaseRepository.ts`
- Create: `web/src/services/MockTriageService.ts`
- Create: `web/src/app/providers.tsx`
- Test: `web/src/services/localCaseRepository.test.ts`
- Test: `web/src/services/MockTriageService.test.ts`

**Interfaces:**
- Consumes: `TriageCase`, projections, validation, and `transitionCase` from Task 2.
- Produces: `TriageService`, `MockTriageService`, `LocalCaseRepository`, `ServiceProvider`, `useTriageService`, `makeSyntheticCase`, and seven scenario IDs.

- [ ] **Step 1: Write failing persistence and determinism tests**

```ts
import { beforeEach, describe, expect, it } from 'vitest'
import { LocalCaseRepository } from './localCaseRepository'
import { MockTriageService } from './MockTriageService'

describe('mock triage data', () => {
  beforeEach(() => localStorage.clear())

  it('restores a saved case from the versioned namespace', async () => {
    const repo = new LocalCaseRepository(localStorage)
    const service = new MockTriageService(repo, { delayMs: 0 })
    await service.loadScenario('bleeding-risk')
    const cases = await service.listDoctorCases()
    expect(cases[0].chiefComplaint).toBe('黑便 2 天，伴头晕乏力')
    expect(localStorage.getItem('gastromas-web:v1')).toContain('bleeding-risk')
  })

  it('returns identical analysis for identical scenario input', async () => {
    const first = new MockTriageService(new LocalCaseRepository(localStorage), { delayMs: 0 })
    await first.loadScenario('missing-information')
    const a = await first.getDoctorCase('case-missing-information')
    localStorage.clear()
    const second = new MockTriageService(new LocalCaseRepository(localStorage), { delayMs: 0 })
    await second.loadScenario('missing-information')
    const b = await second.getDoctorCase('case-missing-information')
    expect(b).toEqual(a)
  })
})
```

Run: `cd web && npm test -- --run src/services`
Expected: FAIL because repository and mock service are missing.

- [ ] **Step 2: Define questions and all scenario IDs**

```ts
export type ScenarioId = 'routine-digestive' | 'bleeding-risk' | 'missing-information' | 'resume-draft' | 'analysis-retry' | 'missing-evidence' | 'emergency-red-flag'

export const scenarioCatalog: Array<{ id: ScenarioId; title: string; description: string }> = [
  { id: 'routine-digestive', title: '普通消化不适', description: '完整走通普通导诊' },
  { id: 'bleeding-risk', title: '出血风险', description: '在医生队列中标记为优先' },
  { id: 'missing-information', title: '信息缺失', description: '将 Critic 缺口转为优先补问' },
  { id: 'resume-draft', title: '中途恢复', description: '验证刷新后恢复回答和草稿' },
  { id: 'analysis-retry', title: '分析重试', description: '第一次失败，第二次成功' },
  { id: 'missing-evidence', title: '依据缺失', description: '显示真实依据空状态' },
  { id: 'emergency-red-flag', title: '危险信号', description: '提前结束导诊并给出紧急行动建议' },
]
```

`questions.ts` must define five stable IDs: `chief-complaint`, `duration`, `red-flags`, `medication`, and `additional-description`; every option label is Chinese and every required field declares `required: true`.

- [ ] **Step 3: Implement the versioned repository**

```ts
const STORAGE_KEY = 'gastromas-web:v1'
interface StoredState { version: 1; scenarioId: string; cases: TriageCase[]; attemptCount: number }

export class LocalCaseRepository {
  constructor(private readonly storage: Storage) {}
  read(): StoredState | null {
    const raw = this.storage.getItem(STORAGE_KEY)
    if (!raw) return null
    const value = JSON.parse(raw) as Partial<StoredState>
    if (value.version !== 1 || !Array.isArray(value.cases) || typeof value.scenarioId !== 'string') {
      throw new Error('演示数据版本不兼容')
    }
    return value as StoredState
  }
  write(state: StoredState): void { this.storage.setItem(STORAGE_KEY, JSON.stringify(state)) }
  reset(): void { this.storage.removeItem(STORAGE_KEY) }
}
```

- [ ] **Step 4: Implement the service contract and deterministic mock**

```ts
export interface TriageService {
  loadScenario(id: ScenarioId): Promise<void>
  resetDemo(): Promise<void>
  createSession(): Promise<string>
  saveAnswers(sessionId: string, answers: TriageAnswer[]): Promise<void>
  submitTriage(sessionId: string): Promise<PatientCaseView>
  listDoctorCases(): Promise<DoctorCaseView[]>
  getDoctorCase(caseId: string): Promise<DoctorCaseView>
  startConsultation(caseId: string): Promise<DoctorCaseView>
  saveConsultation(caseId: string, patch: Pick<ConsultationRecord, 'doctorNotes' | 'assessment' | 'plan'>): Promise<DoctorCaseView>
  completeConsultation(caseId: string): Promise<DoctorCaseView>
  saveRevision(caseId: string, field: 'assessment' | 'plan', next: string): Promise<DoctorCaseView>
}
```

`MockTriageService` must use one `delayMs` value, set `analysis-retry` to throw `'暂时无法生成导诊结果'` only on its first submission, and invoke `transitionCase` for every status change. No method may use `Math.random()`.

- [ ] **Step 5: Add the React provider**

`ServiceProvider` creates exactly one `MockTriageService` per app lifetime, accepts an optional injected service for tests, and `useTriageService()` throws a clear developer error when called outside the provider. Wrap `RouterProvider` with it in `App.tsx`.

```tsx
const ServiceContext = createContext<TriageService | null>(null)

export function ServiceProvider({ children, service }: { children: ReactNode; service?: TriageService }) {
  const defaultService = useRef<TriageService | null>(null)
  if (!defaultService.current) {
    defaultService.current = new MockTriageService(new LocalCaseRepository(window.localStorage), { delayMs: 450 })
  }
  return <ServiceContext.Provider value={service ?? defaultService.current}>{children}</ServiceContext.Provider>
}

export function useTriageService(): TriageService {
  const service = useContext(ServiceContext)
  if (!service) throw new Error('useTriageService 必须在 ServiceProvider 中使用')
  return service
}
```

- [ ] **Step 6: Verify repository and service behavior**

Run:

```bash
cd web
npm test -- --run src/services src/domain
npm run typecheck
```

Expected: deterministic scenarios, version validation, transition tests, and role projections all PASS.

- [ ] **Step 7: Commit the data boundary**

```bash
git add web/src/data web/src/services web/src/app/providers.tsx web/src/app/App.tsx
git commit -m "feat(web): add deterministic mock triage service"
```

---

### Task 4: Build Accessible Shared Controls Without a Card Framework

**Files:**
- Create: `web/src/ui/Button.tsx`
- Create: `web/src/ui/Drawer.tsx`
- Create: `web/src/ui/Dialog.tsx`
- Create: `web/src/ui/InlineNotice.tsx`
- Create: `web/src/styles/components.css`
- Test: `web/src/ui/Drawer.test.tsx`
- Test: `web/src/ui/Dialog.test.tsx`

**Interfaces:**
- Consumes: visual tokens from Task 1.
- Produces: `Button`, `Drawer`, `Dialog`, and `InlineNotice` used by patient, doctor, and demo features.

- [ ] **Step 1: Write failing focus and semantics tests**

```tsx
it('labels the evidence drawer and returns focus after close', async () => {
  const user = userEvent.setup()
  render(<Drawer triggerLabel="查看证据与推理路径" title="分析来源"><p>来源内容</p></Drawer>)
  const trigger = screen.getByRole('button', { name: '查看证据与推理路径' })
  await user.click(trigger)
  expect(screen.getByRole('dialog', { name: '分析来源' })).toBeInTheDocument()
  await user.click(screen.getByRole('button', { name: '关闭分析来源' }))
  expect(trigger).toHaveFocus()
})
```

Run: `cd web && npm test -- --run src/ui`
Expected: FAIL because the controls do not exist.

- [ ] **Step 2: Implement the controls with explicit contracts**

```tsx
export interface DrawerProps {
  triggerLabel: string
  title: string
  children: ReactNode
  side?: 'left' | 'right'
  fullScreenBelow?: number
}
```

`Drawer` and `Dialog` must use a native `<dialog>`, call `showModal()`, close on `Escape`, set an accessible heading, and restore focus to the trigger. `Button` supports `primary`, `secondary`, and `text` variants only. `InlineNotice` supports `info`, `warning`, `danger`, and `success`; it always renders an icon plus a text label and never relies on color alone.

- [ ] **Step 3: Add restrained component CSS**

Use square or 3 px radii for primary controls, hairline borders, no elevation on ordinary controls, and no generic `.card` class. Drawers use the paper color, a single border, and a maximum desktop width of 440 px. Under 900 px, drawers cover the viewport.

- [ ] **Step 4: Verify controls and commit**

Run: `cd web && npm test -- --run src/ui && npm run typecheck`
Expected: focus restoration and dialog semantics PASS.

```bash
git add web/src/ui web/src/styles/components.css
git commit -m "feat(web): add accessible restrained UI controls"
```

---

### Task 5: Implement the Patient Single-Question Triage Flow

**Files:**
- Create: `web/src/features/patient/PatientWelcome.tsx`
- Create: `web/src/features/patient/QuestionCanvas.tsx`
- Create: `web/src/features/patient/TriageProgress.tsx`
- Create: `web/src/features/patient/AnswerReview.tsx`
- Create: `web/src/features/patient/PatientResult.tsx`
- Create: `web/src/features/patient/patient.css`
- Modify: `web/src/app/router.tsx`
- Test: `web/src/features/patient/patient-flow.test.tsx`
- Test: `web/src/features/patient/PatientResult.test.tsx`

**Interfaces:**
- Consumes: `TriageService`, questions, `validateAnswer`, `Button`, and `InlineNotice`.
- Produces: patient routes, draft persistence, normal result, emergency result, and retry state.

- [ ] **Step 1: Write the failing normal-flow and privacy tests**

Define these helpers in `patient-flow.test.tsx` and `PatientResult.test.tsx`; `ServiceProvider` from Task 3 accepts the injected `service` prop:

```tsx
async function renderPatientRoute() {
  localStorage.clear()
  const service = new MockTriageService(new LocalCaseRepository(localStorage), { delayMs: 0 })
  await service.loadScenario('resume-draft')
  const sessionId = await service.createSession()
  render(
    <ServiceProvider service={service}>
      <MemoryRouter initialEntries={[`/patient/triage/${sessionId}`]}>
        <Routes><Route path="/patient/triage/:sessionId" element={<QuestionCanvas />} /></Routes>
      </MemoryRouter>
    </ServiceProvider>,
  )
}

function renderPatientResult(overrides: Partial<PatientCaseView> = {}) {
  const result: PatientCaseView = {
    id: 'case-patient-test',
    department: '消化内科',
    urgency: 'routine',
    action: '建议预约消化内科就诊',
    preparation: ['携带已有检查结果'],
    safetyNotice: '如症状明显加重，请及时就医。',
    ...overrides,
  }
  render(<MemoryRouter><PatientResult result={result} /></MemoryRouter>)
}
```

```tsx
it('asks one question at a time and restores the previous answer', async () => {
  const user = userEvent.setup()
  await renderPatientRoute()
  expect(screen.getByRole('heading', { name: '请用一句话说明最主要的不适' })).toBeInTheDocument()
  expect(screen.queryByText('症状持续了多久？')).not.toBeInTheDocument()
  await user.type(screen.getByLabelText('主要不适'), '反复上腹胀满')
  await user.click(screen.getByRole('button', { name: '继续' }))
  await user.click(screen.getByRole('button', { name: '上一步' }))
  expect(screen.getByLabelText('主要不适')).toHaveValue('反复上腹胀满')
})

it('never renders doctor-only analysis on the patient result', async () => {
  renderPatientResult({ urgency: 'priority' })
  expect(screen.getByText('建议科室')).toBeInTheDocument()
  expect(screen.queryByText('候选诊断')).not.toBeInTheDocument()
  expect(screen.queryByText('Evidence')).not.toBeInTheDocument()
  expect(screen.queryByText('上消化道出血可能')).not.toBeInTheDocument()
})
```

Run: `cd web && npm test -- --run src/features/patient`
Expected: FAIL because patient routes and components are missing.

- [ ] **Step 2: Implement the patient route flow**

`PatientWelcome` contains the local-demo and medical-assistance notice plus one primary action. `QuestionCanvas` owns only `{ questionIndex, answers, error, submitting }`, calls `saveAnswers` after each valid answer, and navigates to review after the last question. It renders exactly one question heading at a time.

```tsx
const error = validateAnswer(question.required, answers[question.id])
if (error) {
  setError(error)
  requestAnimationFrame(() => errorRef.current?.focus())
  return
}
await service.saveAnswers(
  sessionId,
  Object.entries(answers).map(([questionId, value]) => ({ questionId, value })),
)
setQuestionIndex((index) => index + 1)
```

`AnswerReview` lists only the five defined question answers, provides one edit link per answer, and submits through `service.submitTriage(sessionId)`. On failure it renders an inline message `暂时无法生成导诊结果` and a `重试` button without clearing answers.

- [ ] **Step 3: Implement the patient result variants**

`PatientResult` renders `department`, `urgency`, `action`, `preparation`, and `safetyNotice` only. Emergency uses the heading `请尽快寻求紧急医疗帮助`, an icon, and a primary action sentence; routine uses `建议下一步`. Neither variant renders a diagnosis list.

- [ ] **Step 4: Apply the approved patient visual system**

`patient.css` must keep content width between 320 and 640 px, use a single thin progress line, body text at least 16 px on mobile, 44 px actions, no page-level horizontal scroll, and no card grid. At 375 × 812 the question and main action must fit without overlapping.

- [ ] **Step 5: Verify patient behavior and commit**

Run:

```bash
cd web
npm test -- --run src/features/patient src/domain/triage/projections.test.ts
npm run typecheck
```

Expected: one-question behavior, draft restoration, retry, emergency copy, and privacy tests PASS.

```bash
git add web/src/features/patient web/src/app/router.tsx
git commit -m "feat(web): add patient single-question triage"
```

---

### Task 6: Implement the Doctor Queue and Warm-Porcelain Intake Canvas

**Files:**
- Create: `web/src/features/doctor/DoctorShell.tsx`
- Create: `web/src/features/doctor/WaitingQueue.tsx`
- Create: `web/src/features/doctor/IntakeCanvas.tsx`
- Create: `web/src/features/doctor/doctor.css`
- Modify: `web/src/app/router.tsx`
- Test: `web/src/features/doctor/IntakeCanvas.test.tsx`
- Test: `web/src/features/doctor/WaitingQueue.test.tsx`

**Interfaces:**
- Consumes: `listDoctorCases`, `getDoctorCase`, `startConsultation`, `DoctorCaseView`, `Button`, and `InlineNotice`.
- Produces: `/doctor`, `/doctor/cases/:caseId`, queue filtering, the approved intake document, and transition to `in_consultation`.

- [ ] **Step 1: Write the failing clinical-order and start tests**

Use this exact component boundary and helper in `IntakeCanvas.test.tsx`:

```tsx
export interface IntakeCanvasProps {
  caseData: DoctorCaseView
  onStart: (caseId: string) => Promise<unknown>
}

function renderDoctorCase(caseData: TriageCase, overrides: { startConsultation?: (caseId: string) => Promise<unknown> } = {}) {
  const startConsultation = overrides.startConsultation ?? vi.fn().mockResolvedValue(toDoctorView(caseData))
  render(
    <MemoryRouter>
      <IntakeCanvas caseData={toDoctorView(caseData)} onStart={startConsultation} />
    </MemoryRouter>,
  )
  return { startConsultation }
}
```

```tsx
it('renders the intake document in the approved clinical order', async () => {
  renderDoctorCase(makeSyntheticCase('bleeding-risk'))
  const headings = screen.getAllByRole('heading').map((node) => node.textContent)
  expect(headings.indexOf('接诊前先确认')).toBeLessThan(headings.indexOf('患者故事'))
  expect(headings.indexOf('患者故事')).toBeLessThan(headings.indexOf('优先补问'))
  expect(headings.indexOf('优先补问')).toBeLessThan(headings.indexOf('初步分析与计划'))
  expect(screen.getByRole('button', { name: '接诊并记录' })).toBeInTheDocument()
})

it('starts consultation through the service', async () => {
  const user = userEvent.setup()
  const startConsultation = vi.fn().mockResolvedValue({ status: 'in_consultation' })
  renderDoctorCase(makeSyntheticCase('bleeding-risk'), { startConsultation })
  await user.click(screen.getByRole('button', { name: '接诊并记录' }))
  expect(startConsultation).toHaveBeenCalledWith('case-bleeding-risk')
})
```

Run: `cd web && npm test -- --run src/features/doctor`
Expected: FAIL because doctor components are missing.

- [ ] **Step 2: Implement the queue and doctor shell**

`DoctorShell` loads cases once, selects the route case or the first waiting case, and renders one narrow `WaitingQueue` plus one main outlet. `WaitingQueue` supports only `全部` and `优先处理`; rows use separators and a 3 px current indicator, never individual rounded cards. An empty queue renders `当前没有待接诊病例` and a `加载演示病例` action.

- [ ] **Step 3: Implement the intake canvas**

`IntakeCanvas` renders these semantic sections in order:

```tsx
<InlineNotice tone="danger" title="接诊前先确认">{safetySentence}</InlineNotice>
<section aria-labelledby="patient-story"><h2 id="patient-story">患者故事</h2>{storyParagraphs}</section>
<section aria-labelledby="priority-questions"><h2 id="priority-questions">优先补问</h2>{priorityQuestions}</section>
<section aria-labelledby="preliminary-plan"><h2 id="preliminary-plan">初步分析与计划</h2>{candidateDirections}{decisions}</section>
<Button variant="primary" onClick={start}>接诊并记录</Button>
```

The right margin may show source counts and Critic gap count as editorial notes, but it is not a permanent tool panel. Only one primary button is visible.

- [ ] **Step 4: Reproduce the approved visual hierarchy in CSS**

Use a 232 px queue at desktop, a paper canvas, 34 px serif case heading, 13–16 px Chinese body hierarchy, terracotta primary action, hairline section rules, and no generic card shadows. At 1024 px the queue becomes a left drawer; at less than 900 px, margin notes move beneath the document.

- [ ] **Step 5: Verify and commit**

Run: `cd web && npm test -- --run src/features/doctor && npm run typecheck`
Expected: queue, order, primary-action, empty-state, and start-transition tests PASS.

```bash
git add web/src/features/doctor web/src/app/router.tsx
git commit -m "feat(web): add doctor intake canvas and queue"
```

---

### Task 7: Implement Evidence, Active Consultation, Completion, and Revision

**Files:**
- Create: `web/src/features/doctor/EvidenceDrawer.tsx`
- Create: `web/src/features/doctor/ConsultationWorkspace.tsx`
- Create: `web/src/features/doctor/AssessmentPlan.tsx`
- Create: `web/src/features/doctor/FeedbackDialog.tsx`
- Modify: `web/src/features/doctor/DoctorShell.tsx`
- Modify: `web/src/features/doctor/doctor.css`
- Test: `web/src/features/doctor/EvidenceDrawer.test.tsx`
- Test: `web/src/features/doctor/ConsultationWorkspace.test.tsx`
- Test: `web/src/features/doctor/AssessmentPlan.test.tsx`

**Interfaces:**
- Consumes: doctor service methods, `Drawer`, `Dialog`, and doctor view data.
- Produces: evidence empty/nonempty states, autosaved consultation draft, completion confirmation, copied summary, local feedback, and revision history.

- [ ] **Step 1: Write failing behavior tests**

Use these explicit props and test helpers:

```tsx
export interface EvidenceDrawerProps { caseData: DoctorCaseView }
export interface ConsultationWorkspaceProps {
  caseData: DoctorCaseView
  onSave: (patch: Pick<ConsultationRecord, 'doctorNotes' | 'assessment' | 'plan'>) => Promise<DoctorCaseView>
  onComplete: () => Promise<DoctorCaseView>
}

function renderEvidence(caseData: TriageCase) {
  render(<EvidenceDrawer caseData={toDoctorView(caseData)} />)
}

function renderConsultation(input: { assessment: string; plan: string; complete: ReturnType<typeof vi.fn> }) {
  const caseData = makeSyntheticCase('routine-digestive')
  caseData.status = 'in_consultation'
  caseData.consultation.assessment = input.assessment
  caseData.consultation.plan = input.plan
  render(
    <ConsultationWorkspace
      caseData={toDoctorView(caseData)}
      onSave={vi.fn().mockResolvedValue(toDoctorView(caseData))}
      onComplete={input.complete}
    />,
  )
}
```

```tsx
it('shows a truthful evidence empty state', async () => {
  const user = userEvent.setup()
  renderEvidence(makeSyntheticCase('missing-evidence'))
  await user.click(screen.getByRole('button', { name: '查看证据与推理路径' }))
  expect(screen.getByText('当前无可用依据')).toBeInTheDocument()
  expect(screen.queryByText(/\d+ 条知识依据/)).not.toBeInTheDocument()
})

it('requires assessment and plan before completion', async () => {
  const user = userEvent.setup()
  const complete = vi.fn().mockResolvedValue(undefined)
  renderConsultation({ assessment: '', plan: '', complete })
  await user.click(screen.getByRole('button', { name: '结束接诊' }))
  expect(screen.getByText('请先确认评估与计划')).toBeInTheDocument()
  expect(complete).not.toHaveBeenCalled()
})
```

Run: `cd web && npm test -- --run src/features/doctor`
Expected: FAIL because these states are missing.

- [ ] **Step 2: Implement the evidence drawer**

Render three labeled sections: `证据`, `机制`, and `决策建议`. Each row shows its source text when available. When all arrays are empty, render exactly `当前无可用依据` and no count. Keep the trigger as a text-level action beside the document source note.

- [ ] **Step 3: Implement active consultation**

`ConsultationWorkspace` renders simulated transcript/manual input and an editable note document. It saves after a 600 ms debounced change and exposes `保存中`, `已保存`, or `尚未保存` in an `aria-live="polite"` region. It must not request microphone permission or create audio elements.

```ts
useEffect(() => {
  if (!dirty) return
  setSaveState('saving')
  const id = window.setTimeout(async () => {
    try {
      await service.saveConsultation(caseId, draft)
      setSaveState('saved')
    } catch {
      setSaveState('failed')
    }
  }, 600)
  return () => window.clearTimeout(id)
}, [caseId, dirty, draft, service])
```

- [ ] **Step 4: Implement completion, copying, feedback, and revisions**

`AssessmentPlan` displays the confirmed assessment and plan as the main document. Copy uses `navigator.clipboard.writeText` and confirms `已复制结构化摘要`. Editing a completed case calls `saveRevision`, adds `已由医生修订`, and leaves the case in `completed`. `FeedbackDialog` stores one of `整理错误`, `信息缺失`, or `建议不当` plus optional notes in local state only.

- [ ] **Step 5: Verify and commit**

Run:

```bash
cd web
npm test -- --run src/features/doctor
npm run typecheck
```

Expected: evidence, focus restoration, autosave status, completion validation, copy, and revision tests PASS.

```bash
git add web/src/features/doctor
git commit -m "feat(web): complete doctor consultation workflow"
```

---

### Task 8: Add the Demo Controller, Recovery UX, and Responsive Integration

**Files:**
- Create: `web/src/features/demo/DemoScenarioSwitcher.tsx`
- Create: `web/src/features/demo/demo.css`
- Modify: `web/src/app/router.tsx`
- Modify: `web/src/styles/global.css`
- Modify: `web/src/features/patient/patient.css`
- Modify: `web/src/features/doctor/doctor.css`
- Test: `web/src/features/demo/DemoScenarioSwitcher.test.tsx`
- Test: `web/src/app/recovery.test.tsx`

**Interfaces:**
- Consumes: `scenarioCatalog`, `loadScenario`, `resetDemo`, repository errors, and all feature routes.
- Produces: `/demo`, explicit reset confirmation, incompatible-storage recovery, and locked breakpoints.

- [ ] **Step 1: Write failing demo and recovery tests**

Define the test renderers without hidden fixtures:

```tsx
function renderDemo() {
  const service = new MockTriageService(new LocalCaseRepository(localStorage), { delayMs: 0 })
  render(
    <ServiceProvider service={service}>
      <MemoryRouter><DemoScenarioSwitcher /></MemoryRouter>
    </ServiceProvider>,
  )
}

function renderApp() {
  render(<App />)
}
```

```tsx
it('loads a selected scenario and exposes its patient and doctor links', async () => {
  const user = userEvent.setup()
  renderDemo()
  await user.selectOptions(screen.getByLabelText('演示场景'), 'bleeding-risk')
  await user.click(screen.getByRole('button', { name: '加载场景' }))
  expect(screen.getByRole('link', { name: '查看患者结果' })).toBeInTheDocument()
  expect(screen.getByRole('link', { name: '查看医生接诊稿' })).toBeInTheDocument()
})

it('asks before resetting incompatible local data', async () => {
  localStorage.setItem('gastromas-web:v1', '{"version":0}')
  renderApp()
  expect(await screen.findByText('演示数据版本不兼容')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: '重置演示数据' })).toBeInTheDocument()
})
```

Run: `cd web && npm test -- --run src/features/demo src/app/recovery.test.tsx`
Expected: FAIL because demo and recovery screens are missing.

- [ ] **Step 2: Implement `/demo` and reset confirmation**

The page renders the seven fixed scenarios in a native `<select>`, one `加载场景` button, and links generated only after loading. Reset opens `Dialog` with the exact consequence `将清除当前导诊进度和医生草稿，然后恢复初始合成数据。`

- [ ] **Step 3: Implement storage recovery at provider level**

Catch `演示数据版本不兼容`, preserve the raw value until the user confirms reset, and render a recovery screen instead of silently clearing it. On confirmation call `resetDemo()` and navigate to `/demo`.

- [ ] **Step 4: Lock the responsive rules in CSS**

Add exact breakpoints:

```css
@media (max-width: 1179px) { .doctor-queue { display: none; } .doctor-queue-trigger { display: inline-flex; } }
@media (max-width: 899px) { .consultation-layout { grid-template-columns: 1fr; } .evidence-drawer { width: 100vw; } }
@media (min-width: 1180px) { .doctor-queue { display: block; width: 232px; } .doctor-queue-trigger { display: none; } }
@media (max-width: 480px) { .patient-page { padding-inline: 20px; } }
```

Do not reduce patient body copy below 16 px or doctor main-document copy below 13 px.

- [ ] **Step 5: Verify and commit**

Run: `cd web && npm test -- --run src/features/demo src/app && npm run typecheck`
Expected: demo, reset confirmation, and storage recovery tests PASS.

```bash
git add web/src/features/demo web/src/app web/src/styles web/src/features/patient/patient.css web/src/features/doctor/doctor.css
git commit -m "feat(web): add demo scenarios and recovery UX"
```

---

### Task 9: Add Playwright End-to-End and Fixed-Viewport Visual Checks

**Files:**
- Create: `web/playwright.config.ts`
- Create: `web/e2e/patient-doctor-flow.spec.ts`
- Create: `web/e2e/safety-and-recovery.spec.ts`
- Create: `web/e2e/responsive-visual.spec.ts`
- Modify: `web/package.json`

**Interfaces:**
- Consumes: complete routes and deterministic scenario IDs.
- Produces: `npm run test:e2e`, desktop/mobile projects, screenshot artifacts, and the end-to-end acceptance gate.

- [ ] **Step 1: Install Playwright and add the failing happy-path test**

Run:

```bash
cd web
npm install -D @playwright/test
npx playwright install chromium
```

```ts
test('patient submission appears in doctor queue and can be completed', async ({ page }) => {
  await page.goto('/demo')
  await page.getByLabel('演示场景').selectOption('routine-digestive')
  await page.getByRole('button', { name: '加载场景' }).click()
  await page.getByRole('link', { name: '查看医生接诊稿' }).click()
  await expect(page.getByRole('heading', { name: '患者故事' })).toBeVisible()
  await page.getByRole('button', { name: '接诊并记录' }).click()
  await page.getByLabel('评估').fill('医生已确认的合成演示评估')
  await page.getByLabel('计划').fill('完成模拟检查并根据结果复评')
  await page.getByRole('button', { name: '结束接诊' }).click()
  await expect(page.getByText('已完成')).toBeVisible()
})
```

Run: `cd web && npx playwright test e2e/patient-doctor-flow.spec.ts`
Expected: FAIL until the Playwright server and route details are configured.

- [ ] **Step 2: Configure deterministic Playwright projects**

```ts
import { defineConfig, devices } from '@playwright/test'

export default defineConfig({
  testDir: './e2e',
  use: { baseURL: 'http://127.0.0.1:4173', trace: 'retain-on-failure' },
  webServer: { command: 'npm run build && npm run preview -- --host 127.0.0.1', port: 4173, reuseExistingServer: false },
  projects: [
    { name: 'patient-mobile', use: { ...devices['Desktop Chrome'], viewport: { width: 375, height: 812 } } },
    { name: 'patient-tablet', use: { ...devices['Desktop Chrome'], viewport: { width: 768, height: 1024 } } },
    { name: 'doctor-desktop', use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 900 } } },
    { name: 'doctor-narrow', use: { ...devices['Desktop Chrome'], viewport: { width: 1024, height: 768 } } },
  ],
})
```

Add `"test:e2e": "playwright test"` to `package.json`.

- [ ] **Step 3: Add safety, retry, persistence, and privacy E2E cases**

`safety-and-recovery.spec.ts` must cover: emergency early exit; first analysis failure followed by successful retry; page reload restoring draft; missing evidence empty state; incompatible storage confirmation; and a patient-result DOM assertion that doctor-only terms are absent.

- [ ] **Step 4: Add fixed-viewport screenshot assertions**

For the four locked viewports, assert `document.documentElement.scrollWidth === document.documentElement.clientWidth`, check the primary action is visible, and write full-page screenshots to Playwright's test output. Do not accept baseline screenshots until they have been visually reviewed against the approved warm-porcelain mockup.

- [ ] **Step 5: Run and commit E2E coverage**

Run:

```bash
cd web
npm run test:e2e
```

Expected: all four viewport projects PASS; failures retain traces and screenshots.

```bash
git add web/package.json web/package-lock.json web/playwright.config.ts web/e2e
git commit -m "test(web): cover dual-audience workflows end to end"
```

---

### Task 10: Final Accessibility, Visual, Build, and Documentation Gate

**Files:**
- Create: `web/README.md`
- Modify: only files proven necessary by verification failures.

**Interfaces:**
- Consumes: the complete app and all tests.
- Produces: reproducible local run instructions and evidence that every acceptance gate passes.

- [ ] **Step 1: Write reproducible README commands**

`web/README.md` must document:

```bash
npm install
npm run dev
npm run typecheck
npm run test:run
npm run test:e2e
npm run build
npm run preview
```

It must list `/`, `/patient`, `/doctor`, and `/demo`; state that all data is synthetic and local; state that no external model or medical API is called; and explain how to reset demo data.

- [ ] **Step 2: Run the complete automated gate**

Run:

```bash
cd web
npm run typecheck
npm run test:run
npm run build
npm run test:e2e
```

Expected: every command exits 0. Record exact test counts in the completion report rather than estimating them.

- [ ] **Step 3: Inspect the app in a real browser**

Verify `/patient` at 375 × 812 and `/doctor` at 1440 × 900. Check all buttons, drawers, dialog focus, route refreshes, error recovery, no horizontal overflow, no tiny Chinese body text, no card wall, and no local-app console errors. Fix only concrete failures and rerun the smallest relevant test before the full gate.

- [ ] **Step 4: Verify sensitive-data and network boundaries**

Run from `external/GastroMAS/`:

```bash
rg -n "data 2|review_cases|doctor_diagnosis|病例整理|OPENAI_API_KEY|DEEPSEEK_API_KEY|fetch\(|axios" web/src web/e2e
```

Expected: no hospital-data paths, credentials, external API clients, or unreviewed network calls. Allowed matches are only explanatory test assertions or README statements and must be inspected manually.

- [ ] **Step 5: Commit documentation and any verified fixes**

```bash
git add web/README.md web
git commit -m "docs(web): document and verify the GastroMAS demo"
```

- [ ] **Step 6: Produce the completion report**

Report the implemented routes, test/build commands with exact counts, fixed-viewport visual checks, the synthetic-data boundary, and any intentionally deferred items from the approved design. Do not claim completion if any command is failing or any required flow is still static.
