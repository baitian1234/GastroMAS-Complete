"""Critical Agent protocol: the pre-diagnosis EMR sufficiency gate.

The framework calls ``CriticalAgent.assess`` once per round with the current
EMR; the agent is stateless and never reads or writes the database directly.
Implementers raise ``CriticalAgentError`` for unavailable/invalid responses;
the framework maps those to stable problem codes and surfaces them without
leaking clinical content. See ``critical-diagnosis-agent-handoff.md`` §3.
"""

from __future__ import annotations

from typing import Literal, Protocol, runtime_checkable

from ..problems import ProblemException
from .critical_contract import CriticalAgentCase, SufficiencyVerdict

#: Stable, non-leaking failure codes a Critical Agent may raise.
CRITICAL_AGENT_UNAVAILABLE = "CRITICAL_AGENT_UNAVAILABLE"
CRITICAL_AGENT_RESPONSE_INVALID = "CRITICAL_AGENT_RESPONSE_INVALID"


class CriticalAgentError(ProblemException):
    """Stable Critical Agent failure that never embeds clinical or model text."""

    code: Literal[
        "CRITICAL_AGENT_UNAVAILABLE",
        "CRITICAL_AGENT_RESPONSE_INVALID",
    ]

    def __init__(
        self,
        code: Literal[
            "CRITICAL_AGENT_UNAVAILABLE",
            "CRITICAL_AGENT_RESPONSE_INVALID",
        ],
    ) -> None:
        super().__init__(code)


@runtime_checkable
class CriticalAgent(Protocol):
    """Assess EMR sufficiency and, when insufficient, produce follow-ups.

    Synchronous and bounded (cloud-call deadline <= 60s); the framework applies
    the round limit and persistence. ``agent_version`` must be a stable label.
    """

    agent_version: str

    def assess(self, case: CriticalAgentCase) -> SufficiencyVerdict: ...

    def close(self) -> None: ...


__all__ = [
    "CRITICAL_AGENT_RESPONSE_INVALID",
    "CRITICAL_AGENT_UNAVAILABLE",
    "CriticalAgent",
    "CriticalAgentError",
]
