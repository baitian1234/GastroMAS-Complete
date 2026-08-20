"""Diagnosis Agent protocol and the AgentRuntime adapter (decision point A).

The worker depends only on ``DiagnosisAgent``; the default implementation wraps
the existing four-stage ``AgentRuntime`` (evidence → mechanism → diagnosis →
critic) so the diagnosis side needs no new work yet. To replace it with a new
diagnosis agent, implement ``DiagnosisAgent`` and switch the factory branch in
``runtime_factory`` — do not touch the worker, HTTP, or frontend.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol, runtime_checkable

from .runtime import AGENT_VERSION, AgentCase, AgentRuntime, AnalysisResult


@runtime_checkable
class DiagnosisAgent(Protocol):
    """Produce an ``AnalysisResult`` from a redacted EMR-derived case.

    Runs on the background worker; report progress via ``progress(stage, pct)``.
    ``case.case_text`` is built by the framework from the EMR
    (``chief_complaint`` + ``present_illness``) and redacted before this call —
    it no longer contains questionnaire answers (decision G).
    """

    agent_version: str

    def diagnose(
        self,
        case: AgentCase,
        progress: Callable[[str, int], None],
    ) -> AnalysisResult: ...


class AgentRuntimeDiagnosisAdapter:
    """Adapt the existing ``AgentRuntime`` to the ``DiagnosisAgent`` protocol."""

    agent_version = AGENT_VERSION

    def __init__(self, runtime: AgentRuntime) -> None:
        self._runtime = runtime

    def diagnose(
        self,
        case: AgentCase,
        progress: Callable[[str, int], None],
    ) -> AnalysisResult:
        return self._runtime.run(case, progress)


__all__ = ["AgentRuntimeDiagnosisAdapter", "DiagnosisAgent"]