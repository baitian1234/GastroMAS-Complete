# Remove Doctor Match Reason Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Remove the visible match-reason block from patient appointment doctor cards without changing API or booking behavior.

**Architecture:** Keep the appointment DTO unchanged and remove only the React rendering boundary. Protect the behavior with a component test that asserts both the label and supplied reason are absent while public profile and schedule controls remain.

**Tech Stack:** React, TypeScript, Vitest, Testing Library, Playwright

---

### Task 1: Remove the visible match reason

**Files:**
- Modify: `app/web/src/features/patient/PatientAppointmentPanel.test.tsx`
- Modify: `app/web/src/features/patient/PatientAppointmentPanel.tsx`

- [x] **Step 1: Write the failing test**

Change the existing rendering test to assert that neither `匹配理由` nor the fixture value `擅长方向与本次就诊方向相符。` appears.

- [x] **Step 2: Run test to verify it fails**

Run: `npm run test:run -- src/features/patient/PatientAppointmentPanel.test.tsx`

Expected: FAIL because the existing card still renders both strings.

- [x] **Step 3: Write minimal implementation**

Delete the `appointment-doctor__reason` paragraph from `DoctorCard`; do not change DTOs or backend matching.

- [x] **Step 4: Verify the change**

Run the component test, full frontend tests, typecheck, build, lint, and the relevant Playwright responsive flow. Expected: all pass and the browser DOM contains no match-reason block.

- [x] **Step 5: Commit and push**

Commit the UI, test, spec, and plan on `codex/web-redesign-implementation`, then push only that branch.
