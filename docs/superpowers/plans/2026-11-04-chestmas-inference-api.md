# ChestMAS inference API Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Independent knowledge/input tasks use superpowers:dispatching-parallel-agents; the coordinator integrates and validates the result.

**Goal:** Run the system on ChestMAS and expose M1–M4 inference tools to Nexent.

**Architecture:** Shared verified graph/index/provider, four API groups, persisted revisioned case runs. Nexent owns S1–S5 orchestration; the backend owns state transitions and provenance.

**Tech Stack:** Existing Python/FastAPI/Pydantic/SQLite/httpx/NumPy stack; pypdf for text PDFs.

**Spec:** `docs/superpowers/specs/2026-11-04-chestmas-inference-api-design.md`

## Global Constraints

- Do not edit ChestMAS source artifacts or commit any real corpus, graph, clinical data, keys or runtime state.
- Only inference M1–M4; no E1/E2 knowledge update services.
- The same `infer_cross_layer` executes E→M and M→D; evidence, paths, version and round identity survive both calls.
- Genuine provider adapters; no fabricated fallback, no real clinical external requests.
- Integrate with the current `feat/voice-agent-flow` base, preserving unrelated application features.

## Review Focus

- Concurrent / repeated stage requests must not overwrite newer state or charge another call for a completed retry.
- Negative, ambiguous, unmapped and Chinese evidence must not be silently converted into positive English facts.
- Mechanism/decision references must remain bound to observed evidence and the same graph version.
- Missing metadata / sources / model configuration must produce explicit limits or errors.
- Auth, upload bounds and errors must not expose secrets, clinical request bodies or arbitrary local files.

### Task 1: ChestMAS runtime knowledge

**Files:** `agent/chestmas.py`, import script, config, graph/runtime/prompts/kg_only adapters and focused tests.
**Interfaces:** Existing `GraphSnapshot.load`, `KnowledgeIndex.build/load`; imported snapshot works with both existing and new runtimes. Canonical English IDs/names preserved. Default graph/index paths select ChestMAS.
- [x] Test import counts, traceability and Chinese/negative matching; watch missing behavior fail.
- [x] Implement import and runtime adaptation without rewriting source data.
- [x] Verify local import/index and old compatible contracts; record any baseline failure separately.

### Task 2: M1 input service

**Files:** `inference/inputs.py`, `inference/input_models.py`, focused input tests, dependency metadata.
**Interfaces:** `extract_text(TextExtractionRequest) -> TextExtractionResult`; `ImageInferenceClient.from_env()` and `.infer(ImageInferenceRequest) -> ImageInferenceResult`; `InputError(code, status_code)`.
- [x] Test text/PDF source spans, empty/scanned PDF errors, input bounds, invalid image-model output and unconfigured mode.
- [x] Implement bounded text/PDF extraction and real configured HTTP image adapter.
- [x] Verify all focused cases, without external medical data.

### Task 3: Persisted M2/M4/M3 service and API

**Files:** `inference/models.py`, `store.py`, `engine.py`, `api.py`, `main.py`, new tests.
**Interfaces:** Strict run/command contracts; SQLite run store with revision CAS and idempotency; `InferenceEngine` exposes map, expand, infer, review, verify and missing-info methods. `create_app` provides injectable graph/index/provider/store for tests and environment configuration for real deployments.
- [x] Write service/API tests for full two-stage round, follow-up round, polarity, mismatched version, out-of-order stages, retry, invalid model references and concurrent stale updates; observe failures.
- [x] Implement structured graph context and provenance, persisted stages and explicit kg_only / agents behavior.
- [x] Expose all ten documented tools with stable operation IDs, four tags, API-key auth and sanitized errors.
- [x] Run targeted API and state tests, including real graph/index synthetic cases.

### Task 4: Integration, Nexent handoff and validation

**Files:** OpenAPI export / smoke scripts, `docs/nexent/` five Skill instructions, backend and root README / DATA_SETUP / API guide.
- [x] Produce per-group OpenAPI, synthetic request walkthrough, runtime env instructions and five Nexent skills.
- [x] Verify new default knowledge in the existing runtime and API; document real-provider availability accurately.
- [x] Run full backend suite; address related regressions and explicitly identify pre-existing failures.
- [x] Obtain independent review, fix material findings and rerun affected checks.
- [ ] Integrate reviewed changes into the user's checkout and verify source delivery data remains unchanged.
