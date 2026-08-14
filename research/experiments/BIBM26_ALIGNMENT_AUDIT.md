# BIBM26 Alignment Audit

This audit checks whether the current experiment framework follows the internal
`BIBM26.pdf` reference. That reference is not included in this code-only
repository and must be supplied separately when authorized.

## Verdict

The current framework is directionally aligned with BIBM26 and now exposes the
main objects required by the report:

- Three-layer graph: Evidence -> Mechanism -> Decision.
- Graph-constrained reasoning instead of direct symptom-to-diagnosis jumping.
- Multi-agent structured outputs.
- Patient instance graph `G_P`.
- Mechanism candidate set `M`.
- Reasoning trace graph `G_R`.
- Critic flags plus editable closed-loop action fields.
- Held-out clinical case evaluation.

However, this is still an experiment scaffold, not the final full system. The
LLM-based agents, true interactive follow-up loop, and real clinician-labeled
evaluation still need to be added when the hospital cases are ready.

## 1. Core Goal

BIBM26 requirement:

- Build a trustworthy, transparent, corrigible digestive clinical reasoning
  framework.
- Evaluate reliability, interpretability, and safety on real digestive clinical
  data.

Current status:

- Implemented as a deterministic experiment scaffold.
- Supports diagnosis, mechanism, exam, management, triage, and Critic metrics.
- Real hospital cases are not included yet, but the JSONL interface is ready.

Status: `partially satisfied`

Required next step:

- Import de-identified hospital cases and doctor labels.
- Add clinician review fields for interpretability and safety scoring.

## 2. Three-Layer KG

BIBM26 requirement:

- Evidence Layer: symptoms, negative symptoms, signs, histories, labs, endoscopy,
  imaging, pathology, disease course.
- Mechanism Layer: inflammation, bleeding, acid-related mucosal injury,
  hepatocellular injury, cholestasis, infection, tumor risk, anemia/nutrition,
  obstruction risk.
- Decision Layer: diagnosis, differential diagnosis, risk level, recommended
  exam, management, referral/triage.

Current status:

- Offline KG exists with 150 nodes and 794 edges.
- Experiment script uses Evidence -> Mechanism -> Decision paths.
- Current KG has no explicit `RiskLevel` output in the experiment runner yet.
- Imaging exists in schema conceptually, but earlier project choice removed raw
  CT/MR images. Textual imaging or ultrasound report findings are still allowed.

Status: `mostly satisfied`

Required next step:

- Add `RiskLevel` prediction extraction if risk nodes are added to KG.
- Keep textual imaging/exam findings, not image files.

## 3. Offline KG vs Online Patient Instance Graph

BIBM26 requirement:

- Offline graph uses medical knowledge sources.
- Online inference builds a local patient instance graph `G_P` from case evidence.

Current status:

- Offline KG and local index are already built from cleaned textbook knowledge.
- Cases are treated as evaluation inputs only.
- Experiment predictions now include:
  - `agent_outputs.evidence_agent.patient_instance_graph`

Status: `satisfied for scaffold`

Required next step:

- In real cases, include source span, section name, timestamp, and confidence for
  each evidence node.

## 4. Multi-Agent Design

BIBM26 requirement:

- Evidence Agent extracts and standardizes evidence.
- Mechanism Agent activates mechanism candidates.
- Diagnosis Agent generates diagnosis and clinical decisions.
- Critic Agent checks logic gaps, missing negative evidence, conflicts, and
  evidence sufficiency.
- Query/Follow-up Agent is optional.

Current status:

- Implemented as deterministic modules inside one runner, not separate LLM
  services.
- Output is structured by agent:
  - `evidence_agent`
  - `mechanism_agent`
  - `diagnosis_agent`
  - `critic_agent`
- Query/Follow-up is represented through Critic `trigger_followup_questions`,
  but not yet a separate agent.

Status: `partially satisfied`

Required next step:

- Later replace deterministic modules with actual LLM/agent calls while keeping
  the same structured I/O.
- Optionally split Query Agent as a separate module.

## 5. Shared Intermediate Objects

BIBM26 requirement:

- `G_P`: patient instance graph.
- `M`: mechanism candidate set.
- `G_R`: reasoning trace graph.

Current status:

- Added to predictions:
  - `agent_outputs.evidence_agent.patient_instance_graph`
  - `agent_outputs.mechanism_agent.mechanism_candidate_set`
  - `agent_outputs.critic_agent.reasoning_trace_graph`

Status: `satisfied for scaffold`

Required next step:

- Add persistent graph snapshots per reasoning round when interactive follow-up
  is implemented.

## 6. Critic Closed-Loop Editing

BIBM26 requirement:

Critic should not only review but also:

- Close nodes.
- Cut edges.
- Roll back unreliable paths.
- Rewrite reasoning paths.
- Trigger follow-up.
- Update reasoning memory.

Current status:

- Critic output now contains action fields:
  - `closed_nodes`
  - `cut_edges`
  - `rollback_required`
  - `rewrite_required`
  - `trigger_followup_questions`
- At present these are control signals, not actual graph mutation operations.

Status: `partially satisfied`

Required next step:

- Implement actual pruning/re-ranking based on `closed_nodes` and `cut_edges`.
- Run a second inference pass after rewrite signals.

## 7. Experiment Baselines and Ablation

BIBM26 requirement:

- Demonstrate the advantage of graph-constrained multi-agent reasoning over
  direct generation/RAG-style reasoning.
- Show the value of mechanism layer and Critic.

Current status:

Internal ablations implemented:

- `kg_only`
- `rag_only`
- `kg_rag`
- `full`

Missing external baselines:

- `direct_llm`
- `generic_rag_llm`
- `no_mechanism_layer`
- `no_critic`

Status: `partially satisfied`

Required next step:

- Add external LLM baselines after model/API choice is finalized.
- Add a stricter `no_mechanism_layer` baseline that permits Evidence -> Decision
  shortcuts, for direct comparison with the proposed mechanism constraint.

## 8. Evaluation Metrics

BIBM26 requirement:

- Reliability.
- Interpretability.
- Safety.
- Ability to trigger supplementary evidence collection.

Current status:

Implemented:

- Diagnosis top-k metrics.
- Mechanism recall.
- Triage metrics.
- Exam/management recall.
- Missing information recall.
- Safety flag rate.

Missing:

- Doctor-rated explanation quality.
- Doctor-rated clinical safety.
- Path validity score.
- Critic edit success rate.

Status: `partially satisfied`

Required next step:

- Add clinician scoring fields once doctors review outputs.

## 9. Main Corrections Already Applied

After auditing against BIBM26, the framework was updated to include:

- `G_P`, `M`, and `G_R` objects in `predictions.jsonl`.
- Agent-specific output blocks.
- Critic action fields for closed-loop control.
- Automatic re-execution with the GraphRAG Python environment, so RAG retrieval
  uses the local LanceDB index reliably.

## 10. Bottom Line

The current framework is acceptable as a BIBM26-aligned experimental scaffold.
It is not yet the final full implementation claimed in the report.

For the next implementation step, the priority should be:

1. Add real case import and doctor labels.
2. Add `no_mechanism_layer` and `no_critic` ablations explicitly.
3. Implement actual Critic-driven pruning/rewrite, not only action fields.
4. Add clinician-rated explanation/safety metrics.
