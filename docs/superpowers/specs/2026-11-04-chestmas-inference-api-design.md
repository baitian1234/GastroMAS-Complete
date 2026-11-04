# ChestMAS inference API design

The user approved this scope in chat on 2026-11-04: replace the operational knowledge base with ChestMAS-Delivery and expose the inference line from `医疗可进化决策智能体_Nexent整体技术路径_双MCP修订版.md` as REST APIs / OpenAPI for Nexent API-to-MCP. No knowledge evolution, ChangeSets, approvals, publication or rollback services are included.

## Knowledge and existing application

Import the delivery package without changing it. Build a separate ignored runtime snapshot and index, preserving all 195 nodes, 388 relations, 2667 documents, textbook citations and the distinction between SCHEMA and document support. A manifest identifies and hashes the snapshot. Default application configuration selects ChestMAS. Preserve the old snapshot for regression, never commit textbook/clinical data. Adapt English/Chinese terminology, radiographic node types and specialty prompts. The existing application runtime continues to work with the new knowledge base; the new APIs reuse its provider and validated stage contracts.

## Four API groups

Use a separate FastAPI entry point under `gastromas_api.inference`, sharing the existing graph, index and LLM provider implementation. This is one deployment with four OpenAPI tags, not four mandatory processes. A deployment API key authenticates Nexent as a trusted backend client. The existing patient web authentication is independent.

- M1 `case-data`: `extract_text`, `infer_images`. Text and PDF extraction preserve page/segment references. An explicitly configured image-model REST adapter returns observations with source and model version. Unconfigured models fail with a stable error, not fabricated observations. Input APIs do not accept arbitrary filesystem paths or fetch user-controlled URLs.
- M2 `graph-engine`: `map_evidence_nodes`, `expand_reasoning_paths`. Create a persisted case round from structured observations and original text; map only Evidence nodes, retaining polarity, source spans and unmapped observations. Query only E→M or M→D relations. Query returns context; it does not invoke an LLM or decide diagnoses.
- M4 `cross-layer-reasoning`: one `infer_cross_layer` operation parameterized by `source_layer` and `target_layer`. E→M consumes mapped evidence; M→D consumes the saved mechanism result with original evidence and full support paths. Stage output is validated, persisted and provenance is recorded. Explicit `kg_only` mode produces labeled graph candidates and always requires clinical review; `agents` mode invokes the real configured provider with no silent fallback.
- M3 `critic-verification`: `get_case_run`, `critic_review`, `verify_support`, `need_more_info`, `get_missing_info`. Review both stages, retain independent structural/source checks, and expose missing information and reasons. Graph validity/source presence is not claimed to prove medical correctness. Unresolved or unmapped evidence remains visible.

## State and contracts

All inference requests bind a run, revision and `kg_version`. Runs have opaque IDs, case IDs, round numbers, parent-run references, original observations, mapped evidence, context, separate mechanism/decision stages, review, support verification and timestamps. SQLite transactions and optimistic revisions prevent concurrent stale writes. Idempotency IDs make retries safe. Follow-up evidence starts a new round; revising E→M invalidates downstream decisions and review. Saved results cannot be transplanted into another case/version. Mechanisms are explicitly inferred hypotheses, never observed evidence. Source citations are bounded and preserve node/edge/document IDs and page metadata. Audit/internal reasoning fields are rejected.

Nexent S1–S5 own orchestration, follow-up interaction, stopping decisions and final report generation. Supply five skill instruction files plus a synthetic walkthrough and exportable per-group OpenAPI documents. Do not put report/interaction implementations in the API.

## Validation and delivery

Exercise real temporary SQLite, graph data and retrieval locally. Test state order, invalid/stale versions, idempotent retry, concurrency, negative/unmapped evidence, missing sources, malformed model responses, PDF handling and HTTP image-adapter contracts. Run the existing backend suite and frontend checks if shared contracts change. No real hospital case is sent to any external service. An unavailable real image/LLM endpoint is reported as an integration limitation, not hidden by mocks.

Implementation choices: reuse FastAPI/Pydantic/SQLite, a separate API application to avoid changing web Cookie/CSRF transport, a separate local ChestMAS snapshot, and a real configurable image-model adapter. User approval of the scope authorizes implementation; no repeated plan approval is required.
