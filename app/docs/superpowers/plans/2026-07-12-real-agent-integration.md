# GastroAgent Real Agent Integration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the runtime synthetic-data services in the React web app and native WeChat Mini Program with a durable FastAPI backend that runs the real GastroMAS KG, rebuilt non-empty retrieval, and the Evidence → Mechanism → Diagnosis → Critic Agent chain.

**Architecture:** A same-origin FastAPI BFF owns authentication, versioned questionnaires, case state, patient/doctor projections, consultation writes and a SQLite-backed persistent analysis queue. The worker loads the merged KG once, queries a locally rebuilt same-space hash index, calls the four provider-neutral Agents sequentially, validates every stage and stores only normalized outputs. Web and Mini Program consume the same `/api/v1` contract; frontend synthetic services remain test-only fixtures.

**Tech Stack:** Python 3.12, FastAPI, Uvicorn, Pydantic v2, SQLite WAL, NumPy, HTTPX, Pytest; React 19, TypeScript 6, Vite, Vitest, Playwright; native WeChat Mini Program JavaScript and Node test runner.

## Global Constraints

- Do not read, copy or upload `data 2`, hospital cases, DOCX/OCR, medical images or experiment run inputs/outputs.
- Runtime KG assets are limited to the five files from `external/GastroMAS/kg/local_pediatric_merged`.
- Default UI service is the real API; synthetic scenarios are available only to tests or an explicit development flag.
- `agents` mode never silently falls back to deterministic output; missing provider configuration or invalid model output is a typed failure.
- External LLM transmission is disabled unless `GASTROMAS_EXTERNAL_LLM_ENABLED=true`; secrets are environment-only.
- The patient projection never contains diagnoses, mechanisms, evidence paths, model raw output, reasoning content, consultation fields or internal KG structures.
- Emergency action is determined before LLM calls and cannot be downgraded by Agent output.
- Web stores no bearer token or clinical text in `localStorage`; Mini Program stores only short-lived tokens, opaque IDs and an outbox.
- Preserve the accepted visual system and layout; add only necessary auth, progress, offline, conflict and error states.
- No remote push is part of this plan.

---

### Task 1: Backend package, settings and strict API contracts

**Files:**
- Create: `backend/pyproject.toml`
- Create: `backend/.env.example`
- Create: `backend/gastromas_api/__init__.py`
- Create: `backend/gastromas_api/config.py`
- Create: `backend/gastromas_api/contracts.py`
- Create: `backend/gastromas_api/problems.py`
- Test: `backend/tests/test_config.py`
- Test: `backend/tests/test_contracts.py`

**Interfaces:**
- Produces: `Settings.from_env()`, `Problem`, `Question`, `Answer`, `PatientCaseView`, `DoctorQueueItem`, `DoctorCaseView`, `AnalysisJobView`.
- All Pydantic request models use `ConfigDict(extra="forbid")`.

- [ ] **Step 1: Write failing settings and projection-isolation tests**

```python
def test_agents_mode_requires_explicit_external_llm_enablement(tmp_path):
    settings = Settings(agent_mode="agents", external_llm_enabled=False, kg_dir=tmp_path)
    assert "EXTERNAL_LLM_DISABLED" in settings.readiness_errors()

def test_patient_projection_forbids_doctor_fields():
    fields = set(PatientCaseView.model_fields)
    assert fields == {"id", "status", "analysis_status", "urgency", "department", "action", "preparation", "safety_notice", "job", "updated_at", "revision"}
```

- [ ] **Step 2: Run tests and verify RED**

Run: `cd backend && python -m pytest tests/test_config.py tests/test_contracts.py -q`

Expected: import failure because `gastromas_api.config` and contracts do not exist.

- [ ] **Step 3: Implement package metadata, configuration and contracts**

```python
class Settings(BaseModel):
    environment: Literal["development", "production"] = "development"
    agent_mode: Literal["agents", "kg_only"] = "agents"
    external_llm_enabled: bool = False
    llm_base_url: str = "https://api.deepseek.com"
    llm_model: str = "deepseek-v4-flash"
    llm_api_key: SecretStr | None = None
    doctor_access_code: SecretStr | None = None
    database_path: Path
    kg_dir: Path
    index_dir: Path

    def readiness_errors(self) -> list[str]:
        errors: list[str] = []
        if self.agent_mode == "agents" and not self.external_llm_enabled:
            errors.append("EXTERNAL_LLM_DISABLED")
        if self.agent_mode == "agents" and self.llm_api_key is None:
            errors.append("MODEL_PROVIDER_NOT_CONFIGURED")
        return errors
```

- [ ] **Step 4: Run tests and verify GREEN**

Run: `cd backend && python -m pytest tests/test_config.py tests/test_contracts.py -q`

Expected: all tests pass.

- [ ] **Step 5: Commit**

```bash
git add backend/pyproject.toml backend/.env.example backend/gastromas_api backend/tests/test_config.py backend/tests/test_contracts.py
git commit -m "feat: define backend configuration and API contracts"
```

### Task 2: Import and verify the real merged KG snapshot

**Files:**
- Create: `backend/data/kg/{nodes.jsonl,edges.jsonl,node_index.json,gastro_docs.csv,graph_summary.json}`
- Create: `backend/data/kg/manifest.json`
- Create: `backend/gastromas_api/agent/graph.py`
- Create: `backend/gastromas_api/agent/__init__.py`
- Test: `backend/tests/test_graph_snapshot.py`

**Interfaces:**
- Produces: `GraphSnapshot.load(path: Path)`, `GraphSnapshot.score_paths(case_text: str)`, `GraphManifest`.
- Manifest records SHA-256 and exact counts: nodes 348, edges 1599, documents 2591.

- [ ] **Step 1: Write failing graph-integrity tests**

```python
def test_merged_graph_snapshot_has_expected_integrity(kg_dir):
    graph = GraphSnapshot.load(kg_dir)
    assert len(graph.nodes) == 348
    assert len(graph.edges) == 1599
    assert all(edge["source"] in graph.nodes and edge["target"] in graph.nodes for edge in graph.edges)
    assert graph.document_count == 2591

def test_manifest_hash_mismatch_is_rejected(tmp_path, kg_dir):
    copy_snapshot(kg_dir, tmp_path)
    (tmp_path / "nodes.jsonl").write_text("{}\n", encoding="utf-8")
    with pytest.raises(GraphSnapshotError, match="KG_MANIFEST_MISMATCH"):
        GraphSnapshot.load(tmp_path)
```

- [ ] **Step 2: Run graph tests and verify RED**

Run: `cd backend && python -m pytest tests/test_graph_snapshot.py -q`

Expected: import failure because graph loader does not exist.

- [ ] **Step 3: Copy only the five approved KG files and implement loader/scorer**

```python
@dataclass(frozen=True)
class GraphSnapshot:
    nodes: dict[str, dict[str, Any]]
    edges: tuple[dict[str, Any], ...]
    alias_index: dict[str, tuple[str, ...]]
    outgoing: dict[str, tuple[dict[str, Any], ...]]
    document_count: int
    version: str

    @classmethod
    def load(cls, directory: Path) -> "GraphSnapshot":
        verify_manifest(directory)
        return build_snapshot(directory)

    def score_paths(self, case_text: str) -> dict[str, Any]:
        return score_kg_paths(case_text, self)
```

- [ ] **Step 4: Run graph tests and verify GREEN**

Run: `cd backend && python -m pytest tests/test_graph_snapshot.py -q`

Expected: exact counts and integrity tests pass.

- [ ] **Step 5: Commit**

```bash
git add backend/data/kg backend/gastromas_api/agent backend/tests/test_graph_snapshot.py
git commit -m "feat: add verified merged knowledge graph snapshot"
```

### Task 3: Build a non-empty same-space local knowledge index

**Files:**
- Create: `backend/gastromas_api/agent/retrieval.py`
- Create: `backend/scripts/build_knowledge_index.py`
- Test: `backend/tests/test_retrieval.py`
- Modify: `.gitignore`

**Interfaces:**
- Produces: `HashingEmbedder`, `KnowledgeIndex.build(kg_dir, index_dir)`, `KnowledgeIndex.load(index_dir, kg_dir)`, `KnowledgeIndex.search(text, top_k)`.
- Search returns non-empty `text_units`, `entities`, and `communities` collections.

- [ ] **Step 1: Write failing same-space and readiness tests**

```python
def test_index_uses_same_embedder_for_documents_and_queries(tmp_path, kg_dir):
    index = KnowledgeIndex.build(kg_dir, tmp_path)
    result = index.search("黑便伴头晕，血红蛋白下降", {"text_units": 5, "entities": 5, "communities": 2})
    assert result["text_units"]
    assert result["entities"]
    assert result["communities"]
    assert index.manifest.vector_dimension == 1536
    assert index.manifest.embedder == "blake2b-char-ngram-v1"

def test_empty_or_stale_index_is_not_ready(tmp_path, kg_dir):
    with pytest.raises(RetrievalError, match="RAG_UNAVAILABLE"):
        KnowledgeIndex.load(tmp_path, kg_dir)
```

- [ ] **Step 2: Run retrieval tests and verify RED**

Run: `cd backend && python -m pytest tests/test_retrieval.py -q`

Expected: import failure because retrieval module does not exist.

- [ ] **Step 3: Implement deterministic index build, manifest and cosine search**

```python
class HashingEmbedder:
    dimension = 1536
    fingerprint = "blake2b-char-ngram-v1"

    def embed(self, text: str) -> np.ndarray:
        vector = np.zeros(self.dimension, dtype=np.float32)
        for token, count in Counter(char_ngrams(text)).items():
            digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
            bucket = int.from_bytes(digest[:4], "little") % self.dimension
            vector[bucket] += (1.0 if digest[4] & 1 else -1.0) * (1.0 + math.log1p(count))
        norm = np.linalg.norm(vector)
        return vector if norm == 0 else vector / norm
```

- [ ] **Step 4: Build the real index and verify GREEN**

Run: `cd backend && python scripts/build_knowledge_index.py --kg-dir data/kg --index-dir var/knowledge-index && python -m pytest tests/test_retrieval.py -q`

Expected: manifest reports 2591 text units, 348 entities and at least 1 mechanism community; all tests pass.

- [ ] **Step 5: Commit source and tests, not generated vectors**

```bash
git add .gitignore backend/gastromas_api/agent/retrieval.py backend/scripts/build_knowledge_index.py backend/tests/test_retrieval.py
git commit -m "feat: build verified local knowledge retrieval index"
```

### Task 4: Extract and validate the four-stage Agent runtime

**Files:**
- Create: `backend/gastromas_api/agent/prompts.py`
- Create: `backend/gastromas_api/agent/provider.py`
- Create: `backend/gastromas_api/agent/runtime.py`
- Test: `backend/tests/test_agent_runtime.py`
- Test: `backend/tests/test_provider.py`

**Interfaces:**
- Consumes: `GraphSnapshot`, `KnowledgeIndex`.
- Produces: `AgentRuntime.run(case, progress) -> AnalysisResult`, `JsonLlmClient.complete(stage, system_prompt, payload)`.

- [ ] **Step 1: Write failing order, isolation and no-fallback tests**

```python
def test_agent_runtime_runs_all_stages_in_order(runtime_with_fake_provider):
    result, provider = runtime_with_fake_provider.run(SYNTHETIC_CASE)
    assert provider.calls == ["evidence", "mechanism", "diagnosis", "critic"]
    assert result.provenance.retrieval_used is True
    assert result.evidence and result.mechanisms and result.decisions

def test_raw_reasoning_never_enters_next_stage(runtime_with_fake_provider):
    runtime_with_fake_provider.run(SYNTHETIC_CASE)
    for call in runtime_with_fake_provider.provider.payloads[1:]:
        serialized = json.dumps(call, ensure_ascii=False)
        assert "raw_response" not in serialized
        assert "reasoning_content" not in serialized

def test_provider_failure_is_not_deterministic_success(runtime_with_failing_provider):
    with pytest.raises(AgentRunError, match="MODEL_PROVIDER_UNAVAILABLE"):
        runtime_with_failing_provider.run(SYNTHETIC_CASE)
```

- [ ] **Step 2: Run Agent tests and verify RED**

Run: `cd backend && python -m pytest tests/test_agent_runtime.py tests/test_provider.py -q`

Expected: import failure because Agent runtime does not exist.

- [ ] **Step 3: Implement versioned prompts, provider retries and strict stage models**

```python
class AgentRuntime:
    def run(self, case: AgentCase, progress: Callable[[str, int], None]) -> AnalysisResult:
        progress("retrieving", 10)
        kg = self.graph.score_paths(case.case_text)
        retrieved = self.index.search(case.case_text, {"text_units": 5, "entities": 5, "communities": 2})
        progress("evidence", 25)
        evidence = self.provider.complete("evidence", EVIDENCE_PROMPT, evidence_payload(case, kg))
        progress("mechanism", 50)
        mechanism = self.provider.complete("mechanism", MECHANISM_PROMPT, mechanism_payload(case, evidence, kg, retrieved))
        progress("diagnosis", 72)
        diagnosis = self.provider.complete("diagnosis", DIAGNOSIS_PROMPT, diagnosis_payload(case, evidence, mechanism, kg, retrieved))
        progress("critic", 90)
        critic = self.provider.complete("critic", CRITIC_PROMPT, critic_payload(case, evidence, mechanism, diagnosis))
        return normalize_analysis(case, kg, retrieved, evidence, mechanism, diagnosis, critic)
```

- [ ] **Step 4: Run Agent tests and verify GREEN**

Run: `cd backend && python -m pytest tests/test_agent_runtime.py tests/test_provider.py -q`

Expected: order, schema, retry and no-fallback tests pass.

- [ ] **Step 5: Commit**

```bash
git add backend/gastromas_api/agent backend/tests/test_agent_runtime.py backend/tests/test_provider.py
git commit -m "feat: add strict four-stage graph agent runtime"
```

### Task 5: Add redaction, safety gate and server-side patient/doctor projections

**Files:**
- Create: `backend/gastromas_api/security.py`
- Create: `backend/gastromas_api/projections.py`
- Test: `backend/tests/test_security.py`
- Test: `backend/tests/test_projections.py`

**Interfaces:**
- Produces: `redact_clinical_text`, `evaluate_red_flags`, `to_patient_view`, `to_doctor_queue_item`, `to_doctor_case_view`.

- [ ] **Step 1: Write failing redaction and field-isolation tests**

```python
def test_redaction_removes_direct_identifiers():
    value, count = redact_clinical_text("手机号13800138000，身份证11010519491231002X，住院号A12345")
    assert "13800138000" not in value
    assert "11010519491231002X" not in value
    assert "A12345" not in value
    assert count == 3

def test_emergency_cannot_be_downgraded_by_analysis():
    safety = evaluate_red_flags(["hematemesis"])
    patient = to_patient_view(case_fixture(urgency="routine"), analysis_fixture(), safety)
    assert patient.urgency == "emergency"
    assert patient.department == "急诊科"

def test_patient_json_contains_no_doctor_or_agent_fields():
    payload = to_patient_view(case_fixture(), analysis_fixture(), SafetyResult.routine()).model_dump()
    forbidden = {"diagnoses", "mechanisms", "evidence", "critic", "consultation", "retrieved", "kg_result", "reasoning_content"}
    assert forbidden.isdisjoint(payload)
```

- [ ] **Step 2: Run tests and verify RED**

Run: `cd backend && python -m pytest tests/test_security.py tests/test_projections.py -q`

Expected: import failure because security and projections do not exist.

- [ ] **Step 3: Implement coded red flags, DLP redaction and explicit DTO allowlists**

```python
EMERGENCY_FLAGS = {"hematemesis", "massive_hematochezia", "syncope", "severe_dyspnea", "altered_consciousness"}

def evaluate_red_flags(values: Iterable[str]) -> SafetyResult:
    active = sorted(EMERGENCY_FLAGS.intersection(values))
    if active:
        return SafetyResult(urgency="emergency", department="急诊科", action="请立即联系急救或前往最近急诊，不要自行驾车。", flags=active)
    return SafetyResult.routine()
```

- [ ] **Step 4: Run tests and verify GREEN**

Run: `cd backend && python -m pytest tests/test_security.py tests/test_projections.py -q`

Expected: all tests pass.

- [ ] **Step 5: Commit**

```bash
git add backend/gastromas_api/security.py backend/gastromas_api/projections.py backend/tests/test_security.py backend/tests/test_projections.py
git commit -m "feat: enforce clinical safety and projection isolation"
```

### Task 6: Implement SQLite repository, idempotency and state transitions

**Files:**
- Create: `backend/gastromas_api/repository.py`
- Create: `backend/gastromas_api/service.py`
- Test: `backend/tests/test_repository.py`
- Test: `backend/tests/test_case_service.py`

**Interfaces:**
- Produces: `Repository`, `CaseService.create_case/save_answers/submit/start/save_consultation/complete/revise/feedback`.
- Every write accepts `expected_revision`; idempotent mutations accept `idempotency_key`.

- [ ] **Step 1: Write failing transaction, state and idempotency tests**

```python
def test_same_idempotency_key_and_payload_returns_same_job(case_service):
    created = case_service.create_case("web", "create-1")
    case_service.save_answers(created.id, VALID_ANSWERS, created.revision)
    first = case_service.submit(created.id, "submit-1")
    second = case_service.submit(created.id, "submit-1")
    assert first.job.id == second.job.id

def test_same_key_with_different_payload_is_conflict(case_service):
    case_service.create_case("web", "same-key")
    with pytest.raises(ProblemException, match="IDEMPOTENCY_CONFLICT"):
        case_service.create_case("mini", "same-key")

def test_stale_revision_cannot_overwrite_doctor_draft(case_service, completed_analysis_case):
    started = case_service.start_consultation(completed_analysis_case.id, "doctor-1", "start-1")
    case_service.save_consultation(started.id, DRAFT_A, started.revision)
    with pytest.raises(ProblemException, match="VERSION_CONFLICT"):
        case_service.save_consultation(started.id, DRAFT_B, started.revision)
```

- [ ] **Step 2: Run service tests and verify RED**

Run: `cd backend && python -m pytest tests/test_repository.py tests/test_case_service.py -q`

Expected: import failure because repository and service do not exist.

- [ ] **Step 3: Implement WAL schema and transactional service methods**

```python
class Repository:
    def transaction(self) -> Iterator[sqlite3.Connection]:
        connection = self.connect()
        connection.execute("BEGIN IMMEDIATE")
        try:
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()
```

- [ ] **Step 4: Run service tests and verify GREEN**

Run: `cd backend && python -m pytest tests/test_repository.py tests/test_case_service.py -q`

Expected: state, idempotency, revision and audit tests pass.

- [ ] **Step 5: Commit**

```bash
git add backend/gastromas_api/repository.py backend/gastromas_api/service.py backend/tests/test_repository.py backend/tests/test_case_service.py
git commit -m "feat: persist cases and consultation state"
```

### Task 7: Add persistent analysis worker and recovery

**Files:**
- Create: `backend/gastromas_api/worker.py`
- Test: `backend/tests/test_worker.py`

**Interfaces:**
- Produces: `AnalysisWorker.start/stop/wake`, persisted progress and retry state.
- Consumes: `CaseService`, `AgentRuntime`.

- [ ] **Step 1: Write failing progress, restart and failure tests**

```python
def test_worker_persists_stage_progress(worker, repository, queued_job):
    worker.run_once()
    job = repository.get_job(queued_job.id)
    assert job.status == "succeeded"
    assert job.stage == "succeeded"
    assert job.progress == 100

def test_running_job_is_requeued_after_restart(repository, queued_job):
    repository.mark_job_running(queued_job.id, "mechanism", 50)
    repository.recover_interrupted_jobs()
    assert repository.get_job(queued_job.id).status == "queued"

def test_agent_failure_is_persisted_without_fake_result(worker_with_failure, repository, queued_job):
    worker_with_failure.run_once()
    job = repository.get_job(queued_job.id)
    assert job.status == "failed"
    assert job.error_code == "MODEL_PROVIDER_UNAVAILABLE"
    assert repository.get_analysis(queued_job.case_id) is None
```

- [ ] **Step 2: Run worker tests and verify RED**

Run: `cd backend && python -m pytest tests/test_worker.py -q`

Expected: import failure because worker does not exist.

- [ ] **Step 3: Implement bounded worker pool and restart recovery**

```python
class AnalysisWorker:
    def run_once(self) -> bool:
        job = self.repository.claim_next_job()
        if job is None:
            return False
        try:
            result = self.runtime.run(self.service.agent_case(job.case_id), lambda stage, progress: self.repository.update_job_progress(job.id, stage, progress))
            self.service.finish_analysis(job, result)
        except AgentRunError as error:
            self.service.fail_analysis(job, error.code, error.retryable)
        return True
```

- [ ] **Step 4: Run worker tests and verify GREEN**

Run: `cd backend && python -m pytest tests/test_worker.py -q`

Expected: progress, recovery, retry and no-fake-result tests pass.

- [ ] **Step 5: Commit**

```bash
git add backend/gastromas_api/worker.py backend/tests/test_worker.py
git commit -m "feat: add recoverable analysis job worker"
```

### Task 8: Expose authenticated FastAPI endpoints and health checks

**Files:**
- Create: `backend/gastromas_api/auth.py`
- Create: `backend/gastromas_api/main.py`
- Test: `backend/tests/test_api_patient.py`
- Test: `backend/tests/test_api_doctor.py`
- Test: `backend/tests/test_health.py`

**Interfaces:**
- Produces: `create_app(settings, runtime=None) -> FastAPI` and the `/api/v1` contract in the design spec.

- [ ] **Step 1: Write failing auth, HTTP contract and readiness tests**

```python
def test_patient_token_cannot_read_other_case(client):
    first = create_patient_case(client)
    second = create_patient_case(client)
    response = client.get(f"/api/v1/patient/cases/{second.case_id}", headers=patient_header(first.token))
    assert response.status_code == 404

def test_doctor_endpoint_requires_doctor_session(client):
    assert client.get("/api/v1/doctor/cases").status_code == 401

def test_agents_readiness_is_503_without_key(client_without_key):
    response = client_without_key.get("/api/v1/health/ready")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "MODEL_PROVIDER_NOT_CONFIGURED"

def test_kg_only_readiness_reports_real_counts(kg_only_client):
    payload = kg_only_client.get("/api/v1/health/ready").json()
    assert payload["kg"] == {"nodes": 348, "edges": 1599, "documents": 2591}
    assert payload["index"]["textUnits"] == 2591
```

- [ ] **Step 2: Run API tests and verify RED**

Run: `cd backend && python -m pytest tests/test_api_patient.py tests/test_api_doctor.py tests/test_health.py -q`

Expected: import failure because app factory does not exist.

- [ ] **Step 3: Implement cookie/Bearer auth, CSRF, no-store, CORS and endpoints**

```python
def create_app(settings: Settings, runtime: AgentRuntime | None = None) -> FastAPI:
    app = FastAPI(title="GastroAgent API", version="1.0.0")
    app.add_middleware(CORSMiddleware, allow_origins=settings.allowed_origins, allow_credentials=True, allow_methods=["GET", "POST", "PUT", "DELETE"], allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "If-Match", "X-CSRF-Token", "X-Request-Id"])
    register_problem_handlers(app)
    register_health_routes(app)
    register_patient_routes(app)
    register_doctor_routes(app)
    return app
```

- [ ] **Step 4: Run API tests and full backend suite**

Run: `cd backend && python -m pytest -q`

Expected: all backend tests pass.

- [ ] **Step 5: Commit**

```bash
git add backend/gastromas_api/auth.py backend/gastromas_api/main.py backend/tests/test_api_patient.py backend/tests/test_api_doctor.py backend/tests/test_health.py
git commit -m "feat: expose authenticated GastroAgent API"
```

### Task 9: Replace Web runtime mock with the real API client

**Files:**
- Create: `web/src/api/contracts.ts`
- Create: `web/src/api/problem.ts`
- Create: `web/src/config/runtime.ts`
- Create: `web/src/services/httpClient.ts`
- Create: `web/src/services/ApiTriageService.ts`
- Create: `web/src/services/patientResumeRepository.ts`
- Modify: `web/src/services/TriageService.ts`
- Modify: `web/src/app/providers.tsx`
- Modify: `web/vite.config.ts`
- Test: `web/src/services/httpClient.test.ts`
- Test: `web/src/services/ApiTriageService.test.ts`
- Test: `web/src/services/patientResumeRepository.test.ts`

**Interfaces:**
- Produces: typed HTTP client, production `TriageService`, opaque-only resume storage.

- [ ] **Step 1: Write failing transport and adapter tests**

```typescript
it('does not persist clinical answers or bearer tokens', () => {
  const storage = new MemoryStorage()
  new PatientResumeRepository(storage).save({ caseId: 'case_1', currentQuestionId: 'chief_complaint', etag: '"2"' })
  const raw = storage.getItem('gastromas-web:resume:v2') ?? ''
  expect(raw).not.toContain('黑便')
  expect(raw).not.toContain('token')
})

it('maps problem details and never retries non-idempotent mutation with a new key', async () => {
  const fetcher = sequenceFetch(problem(503, 'MODEL_PROVIDER_UNAVAILABLE'))
  const client = new HttpClient({ fetcher, baseUrl: '/api/v1' })
  await expect(client.post('/patient/cases/x/submit', {}, { idempotencyKey: 'submit-1' })).rejects.toMatchObject({ code: 'MODEL_PROVIDER_UNAVAILABLE' })
  expect(fetcher).toHaveBeenCalledTimes(1)
})
```

- [ ] **Step 2: Run service tests and verify RED**

Run: `cd web && npm run test:run -- src/services/httpClient.test.ts src/services/ApiTriageService.test.ts src/services/patientResumeRepository.test.ts`

Expected: module-not-found failures.

- [ ] **Step 3: Implement API contracts, transport and provider default**

```typescript
export class ApiTriageService implements TriageService {
  constructor(private readonly client: HttpClient, private readonly resume: PatientResumeRepository) {}
  createSession(): Promise<TriageSession> { return this.client.post('/patient/cases', { channel: 'web' }, { idempotencyKey: crypto.randomUUID() }) }
  saveAnswers(session: TriageSession, answers: TriageAnswer[]): Promise<TriageSession> { return this.client.put(`/patient/cases/${session.id}/answers`, { questionnaireVersion: session.questionnaireVersion, expectedRevision: session.revision, answers }, { ifMatch: String(session.revision) }) }
  submitTriage(session: TriageSession): Promise<SubmitResult> { return this.client.post(`/patient/cases/${session.id}/submit`, { expectedRevision: session.revision }, { idempotencyKey: crypto.randomUUID() }) }
}
```

- [ ] **Step 4: Run service and existing Web tests**

Run: `cd web && npm run test:run && npm run lint && npm run typecheck`

Expected: all tests pass and provider defaults to API, not Mock.

- [ ] **Step 5: Commit**

```bash
git add web/src/api web/src/config web/src/services web/src/app/providers.tsx web/vite.config.ts
git commit -m "feat: connect web runtime to GastroAgent API"
```

### Task 10: Complete Web patient and doctor flows against real resources

**Files:**
- Modify: `web/src/domain/triage/types.ts`
- Modify: `web/src/app/router.tsx`
- Modify: `web/src/app/RoleEntrance.tsx`
- Modify: `web/src/features/patient/{PatientWelcome,QuestionCanvas,AnswerReview,PatientResult}.tsx`
- Create: `web/src/features/patient/AnalysisPending.tsx`
- Create: `web/src/features/doctor/DoctorLogin.tsx`
- Modify: `web/src/features/doctor/{DoctorShell,WaitingQueue,DoctorQueueDrawer,IntakeCanvas,ConsultationWorkspace,AssessmentPlan,EvidenceDrawer,FeedbackDialog}.tsx`
- Modify: `web/src/features/patient/patient.css`
- Modify: `web/src/features/doctor/doctor.css`
- Modify: `web/src/styles/components.css`
- Test: component tests next to modified files
- Test: `web/e2e/api-patient-doctor-flow.spec.ts`
- Test: `web/e2e/auth-and-field-isolation.spec.ts`
- Test: `web/e2e/concurrency-and-recovery.spec.ts`

**Interfaces:**
- Consumes: `ApiTriageService`, server questionnaire and patient/doctor DTOs.
- Produces: real patient flow, doctor login, queue, single-flight autosave, atomic completion, revision and feedback.

- [ ] **Step 1: Write failing component tests for server questions, pending analysis, auth, conflicts and feedback**

```typescript
it('renders versioned server questions instead of importing synthetic questions', async () => {
  renderPatientFlow(apiServiceReturningQuestions([AGE_QUESTION, SEX_QUESTION, CHIEF_COMPLAINT]))
  expect(await screen.findByRole('heading', { name: AGE_QUESTION.prompt })).toBeVisible()
})

it('shows pending analysis without treating it as a failure', () => {
  render(<PatientResult resource={patientCase({ analysisStatus: 'running', job: { stage: 'mechanism', progress: 50 } })} />)
  expect(screen.getByText('正在整理接诊信息')).toBeVisible()
  expect(screen.queryByText('未能生成')).not.toBeInTheDocument()
})

it('submits real feedback and never announces success on failure', async () => {
  const onSubmit = vi.fn().mockRejectedValue(new Error('network'))
  render(<FeedbackDialog onSubmit={onSubmit} />)
  await userEvent.click(screen.getByRole('button', { name: '提交反馈' }))
  expect(screen.getByRole('alert')).toHaveTextContent('提交失败')
})
```

- [ ] **Step 2: Run focused tests and verify RED**

Run: `cd web && npm run test:run -- src/features/patient src/features/doctor`

Expected: tests fail because production components still use synthetic resources/no-op feedback.

- [ ] **Step 3: Implement patient status UI and doctor authenticated resource flow**

```typescript
type SaveCoordinator = {
  enqueue(patch: ConsultationPatch): Promise<DoctorCaseView>
  flush(finalPatch: ConsultationPatch): Promise<DoctorCaseView>
}

function createSaveCoordinator(save: (patch: ConsultationPatch, revision: number) => Promise<DoctorCaseView>): SaveCoordinator {
  let inFlight: Promise<DoctorCaseView> | null = null
  let latest: ConsultationPatch | null = null
  return {
    enqueue(patch) { latest = patch; if (!inFlight) inFlight = drain(); return inFlight },
    async flush(finalPatch) { latest = finalPatch; if (inFlight) await inFlight; return drain() },
  }
}
```

- [ ] **Step 4: Run all Web checks and API-backed Playwright E2E**

Run: `cd web && npm run test:run && npm run lint && npm run typecheck && npm run build && npm run test:e2e`

Expected: unit, visual and real local API E2E tests pass.

- [ ] **Step 5: Commit**

```bash
git add web/src web/e2e web/package.json web/package-lock.json web/playwright.config.ts
git commit -m "feat: complete web patient and doctor API flows"
```

### Task 11: Add Mini Program HTTP adapter, minimal storage and recovery

**Files:**
- Create: `wechat-mini-program/miniprogram/config/runtime.js`
- Create: `wechat-mini-program/miniprogram/services/api-errors.js`
- Create: `wechat-mini-program/miniprogram/services/wx-http-client.js`
- Create: `wechat-mini-program/miniprogram/services/remote-triage-service.js`
- Create: `wechat-mini-program/miniprogram/services/request-coordinator.js`
- Create: `wechat-mini-program/miniprogram/services/outbox.js`
- Rename: `wechat-mini-program/miniprogram/services/triage-service.js` to `mock-triage-service.js`
- Modify: `wechat-mini-program/miniprogram/services/storage.js`
- Modify: `wechat-mini-program/miniprogram/app.js`
- Modify: `wechat-mini-program/project.config.json`
- Test: `wechat-mini-program/tests/http-client.test.js`
- Test: `wechat-mini-program/tests/remote-service.test.js`
- Test: `wechat-mini-program/tests/recovery.test.js`
- Test: `wechat-mini-program/tests/security.test.js`

**Interfaces:**
- Produces: `createWxHttpClient`, `createRemoteTriageService`, storage v2, single-flight request coordinator.

- [ ] **Step 1: Write failing transport, 202 polling, abort and storage tests**

```javascript
test('HTTP 503 in wx.request success callback is rejected as a problem', async () => {
  const wxLike = fakeWxRequest({ statusCode: 503, data: { error: { code: 'RAG_UNAVAILABLE', message: '索引不可用', retryable: false } } })
  const client = createWxHttpClient(wxLike, { baseUrl: 'http://127.0.0.1:8000/api/v1' })
  await assert.rejects(client.get('/health/ready'), (error) => error.code === 'RAG_UNAVAILABLE')
})

test('storage v2 never uploads legacy synthetic state', () => {
  const storage = createStorageAdapter(fakeWxWithValue('gastromas-mini:v1', LEGACY_STATE))
  assert.equal(storage.readResume(), null)
  assert.deepEqual(storage.readOutbox(), [])
})

test('page abort cancels polling but not the server job', async () => {
  const task = fakeRequestTask()
  const request = createWxHttpClient(task.wx, CONFIG).get('/patient/analysis-jobs/job-1')
  request.abort()
  assert.equal(task.aborted, true)
})
```

- [ ] **Step 2: Run focused Mini tests and verify RED**

Run: `cd wechat-mini-program && node --test tests/http-client.test.js tests/remote-service.test.js tests/recovery.test.js tests/security.test.js`

Expected: module-not-found failures.

- [ ] **Step 3: Implement request adapter, API facade and minimal outbox**

```javascript
function request(path, options = {}) {
  let task
  const promise = new Promise((resolve, reject) => {
    task = wxLike.request({
      url: `${baseUrl}${path}`,
      method: options.method || 'GET',
      data: options.body,
      timeout: options.timeout || 12000,
      header: buildHeaders(options),
      success(response) {
        if (response.statusCode >= 200 && response.statusCode < 300) resolve(response.data)
        else reject(problemFromResponse(response))
      },
      fail(error) { reject(networkProblem(error)) },
    })
  })
  promise.abort = () => task && task.abort()
  return promise
}
```

- [ ] **Step 4: Run Mini transport and existing tests**

Run: `cd wechat-mini-program && npm test && npm run check`

Expected: all tests pass and `app.js` defaults to remote service.

- [ ] **Step 5: Commit**

```bash
git add wechat-mini-program/miniprogram wechat-mini-program/tests wechat-mini-program/project.config.json
git commit -m "feat: connect mini program to GastroAgent API"
```

### Task 12: Complete Mini Program patient and doctor remote flows

**Files:**
- Modify: `wechat-mini-program/miniprogram/pages/home/index.js`
- Modify: patient welcome/triage/review/result page JS and minimal WXML state blocks
- Create: `wechat-mini-program/miniprogram/pages/doctor-login/index.{js,json,wxml,wxss}`
- Modify: doctor queue/intake/consultation/result page JS and minimal WXML state blocks
- Modify: `wechat-mini-program/miniprogram/app.json`
- Modify: `wechat-mini-program/miniprogram/data/questions.js`
- Modify: `wechat-mini-program/miniprogram/pages/scenarios/index.js`
- Test: `wechat-mini-program/tests/page-behavior.test.js`
- Test: `wechat-mini-program/tests/mobile-layout.test.js`
- Test: `wechat-mini-program/tests/api-page-flow.test.js`

**Interfaces:**
- Consumes: remote service, server questionnaire, patient/doctor tokens.
- Produces: recoverable polling, doctor login, conflict-safe autosave, real revisions and feedback.

- [ ] **Step 1: Write failing page tests**

```javascript
test('doctor queue never seeds synthetic cases in remote mode', async () => {
  const service = fakeRemoteService({ cases: [] })
  const page = loadPage('doctor-queue', { service })
  await page.loadQueue()
  assert.equal(service.calls.includes('ensureDoctorQueue'), false)
  assert.equal(page.data.visibleCases.length, 0)
})

test('analysis polling pauses on hide and resumes from run id on show', async () => {
  const page = loadPage('patient-result', { runId: 'job-1' })
  page.onHide()
  assert.equal(page.pollTask.aborted, true)
  page.onShow()
  assert.equal(page.service.lastRequestedJobId, 'job-1')
})

test('doctor autosave is latest-wins and serial', async () => {
  const page = loadConsultationPage(slowRemoteService())
  page.input('assessment', '版本一')
  page.input('assessment', '版本二')
  await page.flushPendingDraft()
  assert.equal(page.service.maxConcurrentSaves, 1)
  assert.equal(page.service.savedAssessment, '版本二')
})
```

- [ ] **Step 2: Run page tests and verify RED**

Run: `cd wechat-mini-program && node --test tests/page-behavior.test.js tests/api-page-flow.test.js`

Expected: failures because pages still call local synthetic APIs.

- [ ] **Step 3: Implement remote patient/doctor page orchestration without visual redesign**

```javascript
async function pollAnalysis(runId) {
  const delays = [1000, 2000, 3000]
  for (let attempt = 0; this.visible; attempt += 1) {
    const job = await this.service.getAnalysisJob(runId)
    this.setData({ analysisStage: job.stage, analysisProgress: job.progress })
    if (job.status === 'succeeded' || job.status === 'failed') return job
    await wait(delays[Math.min(attempt, delays.length - 1)])
  }
  return null
}
```

- [ ] **Step 4: Run all Mini tests and syntax checks**

Run: `cd wechat-mini-program && npm test && npm run check`

Expected: all Node tests and JavaScript syntax checks pass.

- [ ] **Step 5: Compile in official WeChat Developer Tools**

Run: `/Applications/wechatwebdevtools.app/Contents/MacOS/cli open --project "$PWD/wechat-mini-program" --port 9420 --lang zh`

Expected: project compiles in simulator with personal `project.private.config.json` setting `urlCheck=false`; committed `project.config.json` keeps `urlCheck=true`.

- [ ] **Step 6: Commit**

```bash
git add wechat-mini-program/miniprogram wechat-mini-program/tests wechat-mini-program/README.md
git commit -m "feat: complete mini program real-data flows"
```

### Task 13: One-command local stack, API-backed E2E and documentation

**Files:**
- Create: `Makefile`
- Create: `scripts/dev.sh`
- Create: `scripts/verify.sh`
- Modify: `.gitignore`
- Modify: `README.md`
- Modify: `web/README.md`
- Modify: `wechat-mini-program/README.md`
- Create: `backend/README.md`
- Create: `backend/tests/test_privacy_boundary.py`
- Create: `web/e2e/real-api-flow.spec.ts`

**Interfaces:**
- Produces: `make setup`, `make index`, `make dev`, `make verify`; documented agents and kg-only modes.

- [ ] **Step 1: Write failing privacy/tree and cross-client contract tests**

```python
def test_repository_contains_no_forbidden_medical_sources(repo_root):
    tracked = subprocess.check_output(["git", "ls-files"], cwd=repo_root, text=True).splitlines()
    forbidden = ("data 2/", "experiments/runs/", "病例整理", "review_cases.jsonl", ".env")
    assert not any(any(marker in path for marker in forbidden) for path in tracked)

def test_openapi_patient_schema_has_no_doctor_fields(app):
    schema = app.openapi()["components"]["schemas"]["PatientCaseView"]
    forbidden = {"diagnoses", "mechanisms", "evidence", "consultation", "revisions"}
    assert forbidden.isdisjoint(schema["properties"])
```

- [ ] **Step 2: Run full verification once and record any failures**

Run: `make verify`

Expected before scripts/docs: command fails because Makefile does not exist.

- [ ] **Step 3: Implement setup/dev/verify scripts and documentation**

```makefile
setup:
	cd backend && python3.12 -m venv .venv && .venv/bin/pip install -e '.[dev]'
	cd web && npm ci

index:
	cd backend && .venv/bin/python scripts/build_knowledge_index.py --kg-dir data/kg --index-dir var/knowledge-index

verify:
	cd backend && .venv/bin/python -m pytest -q
	cd web && npm run test:run && npm run lint && npm run typecheck && npm run build
	cd wechat-mini-program && npm test && npm run check
```

- [ ] **Step 4: Run full unit/build verification**

Run: `make verify`

Expected: backend, Web and Mini Program checks all pass.

- [ ] **Step 5: Run local API-backed Web E2E**

Run: `GASTROMAS_AGENT_MODE=kg_only make dev` in one terminal, then `cd web && npm run test:e2e`.

Expected: patient submission creates a persisted case, patient endpoint stays field-isolated, the same case appears in authenticated doctor queue, consultation completes, revision and feedback persist.

- [ ] **Step 6: Run secret, path and artifact scans**

Run: `git status --short && git diff --check && rg -n -i "(api[_-]?key\s*[:=]\s*[^$<{]|/Users/[^/]+|住院号|病案号|review_cases|data 2/)" --glob '!docs/**' --glob '!backend/data/kg/**' .`

Expected: no secret, local absolute path, hospital-case source or generated artifact is tracked; documentation may name prohibited boundaries without containing data.

- [ ] **Step 7: Commit final integration docs**

```bash
git add Makefile scripts README.md backend/README.md backend/tests/test_privacy_boundary.py web/README.md web/e2e/real-api-flow.spec.ts wechat-mini-program/README.md .gitignore
git commit -m "docs: add complete GastroAgent local integration workflow"
```

## Plan Self-Review

- Spec coverage: backend runtime, real KG, rebuilt retrieval, strict four stages, persistence, auth, safety projections, Web, Mini Program, recovery, privacy and docs are each assigned to a task.
- Placeholder scan: every task has concrete files, interfaces, commands and expected outcomes; no unresolved marker remains.
- Type consistency: `caseId`, `jobId`, `expectedRevision`, `Idempotency-Key`, `PatientCaseView`, `DoctorQueueItem`, `DoctorCaseView` and the eight analysis stages use the same names throughout.
- Scope boundary: public deployment, production hospital SSO, Postgres/Redis, formal compliance approval and GitHub push are not silently claimed; local complete implementation is fully testable and keeps replaceable interfaces for those deployment concerns.
