from __future__ import annotations

from collections.abc import Callable

from gastromas_api.agent.diagnosis import AgentRuntimeDiagnosisAdapter
from gastromas_api.agent.runtime import AgentCase


def test_diagnosis_adapter_delegates_case_progress_and_result_unchanged() -> None:
    expected_result = object()

    class Runtime:
        def __init__(self) -> None:
            self.case: AgentCase | None = None
            self.progress: Callable[[str, int], None] | None = None

        def run(
            self,
            case: AgentCase,
            progress: Callable[[str, int], None],
        ) -> object:
            self.case = case
            self.progress = progress
            return expected_result

    runtime = Runtime()
    adapter = AgentRuntimeDiagnosisAdapter(runtime)  # type: ignore[arg-type]
    case = AgentCase(case_id="case-adapter", case_text="主诉：上腹痛三天")
    progress_calls: list[tuple[str, int]] = []

    result = adapter.diagnose(case, lambda stage, pct: progress_calls.append((stage, pct)))

    assert result is expected_result
    assert runtime.case == case
    assert runtime.progress is not None
    runtime.progress("diagnosis", 72)
    assert progress_calls == [("diagnosis", 72)]
