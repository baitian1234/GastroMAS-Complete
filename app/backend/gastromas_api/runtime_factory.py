"""Construct one explicit real Agent or conservative KG-only runtime."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from typing import Callable

from .agent.graph import GraphSnapshot, GraphSnapshotError
from .agent.kg_only import KgOnlyRuntime
from .agent.provider import JsonLlmClient, ProviderError
from .agent.retrieval import KnowledgeIndex, RetrievalError
from .agent.runtime import AgentRuntime
from .config import Settings


class RuntimeFactoryError(RuntimeError):
    """Stable startup failure that never embeds paths, keys, or provider details."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


_SAFE_PROVIDER_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,99}\Z")
_SAFE_MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}\Z")
_MISSING = object()


@dataclass
class RuntimeBundle:
    graph: GraphSnapshot
    index: KnowledgeIndex
    runtime: AgentRuntime | KgOnlyRuntime
    provider: object | None = None
    _closed: bool = field(default=False, init=False, repr=False)
    _close_lock: object = field(default_factory=Lock, init=False, repr=False)

    def close(self) -> None:
        """Close the provider once; shutdown failures remain private and non-fatal."""

        with self._close_lock:  # type: ignore[attr-defined]
            if self._closed:
                return
            self._closed = True
        try:
            close = getattr(self.provider, "close", None)
        except Exception:
            return
        if callable(close):
            try:
                close()
            except Exception:
                return


def build_runtime(
    settings: Settings,
    *,
    graph: GraphSnapshot | None = None,
    index: KnowledgeIndex | None = None,
    provider_factory: Callable[..., object] = JsonLlmClient,
) -> RuntimeBundle:
    """Build the selected mode without any implicit cross-mode fallback."""

    if settings.agent_mode == "agents":
        blockers = settings.readiness_errors()
        if blockers:
            raise RuntimeFactoryError(blockers[0])
    loaded_graph = graph or _load_graph(settings.kg_dir)
    loaded_index = index or _load_index(settings.index_dir, settings.kg_dir)

    if settings.agent_mode == "kg_only":
        return RuntimeBundle(
            graph=loaded_graph,
            index=loaded_index,
            runtime=KgOnlyRuntime(graph=loaded_graph, index=loaded_index),
        )

    assert settings.llm_api_key is not None
    try:
        provider = provider_factory(
            api_key=settings.llm_api_key,
            base_url=settings.llm_base_url,
            allowed_hosts=settings.llm_allowed_hosts,
            model=settings.llm_model,
            thinking=settings.llm_thinking,
            reasoning_effort=settings.llm_reasoning_effort,
            max_tokens=settings.llm_max_tokens,
            temperature=settings.llm_temperature,
            timeout_seconds=settings.llm_timeout_seconds,
            max_attempts=settings.llm_max_attempts,
            retry_base_seconds=settings.llm_retry_base_seconds,
            max_backoff_seconds=settings.llm_max_backoff_seconds,
            max_retry_after_seconds=settings.llm_max_retry_after_seconds,
            max_response_bytes=settings.llm_max_response_bytes,
        )
    except ProviderError as exc:
        code = (
            exc.code
            if exc.code == "MODEL_PROVIDER_NOT_CONFIGURED"
            else "MODEL_PROVIDER_NOT_CONFIGURED"
        )
        raise RuntimeFactoryError(code) from None
    except Exception:
        raise RuntimeFactoryError("MODEL_PROVIDER_NOT_CONFIGURED") from None
    try:
        if not _provider_is_ready(provider):
            raise ValueError("provider protocol is incomplete")
        runtime = AgentRuntime(
            graph=loaded_graph,
            index=loaded_index,
            provider=provider,  # type: ignore[arg-type]
        )
    except Exception:
        _close_provider(provider)
        raise RuntimeFactoryError("MODEL_PROVIDER_NOT_CONFIGURED") from None
    return RuntimeBundle(
        graph=loaded_graph,
        index=loaded_index,
        runtime=runtime,
        provider=provider,
    )


def _provider_is_ready(provider: object) -> bool:
    """Validate the provider protocol before it becomes runtime-visible."""

    try:
        complete = getattr(provider, "complete")
        provider_name = getattr(provider, "provider_name")
        model = getattr(provider, "model")
        close = getattr(provider, "close", _MISSING)
    except Exception:
        return False
    return (
        callable(complete)
        and isinstance(provider_name, str)
        and _SAFE_PROVIDER_NAME.fullmatch(provider_name) is not None
        and isinstance(model, str)
        and _SAFE_MODEL_NAME.fullmatch(model) is not None
        and (close is _MISSING or callable(close))
    )


def _close_provider(provider: object) -> None:
    """Best-effort disposal for a provider rejected before publication."""

    try:
        close = getattr(provider, "close", None)
    except Exception:
        return
    if not callable(close):
        return
    try:
        close()
    except Exception:
        return


def _load_graph(path: Path) -> GraphSnapshot:
    try:
        return GraphSnapshot.load(path)
    except GraphSnapshotError:
        raise RuntimeFactoryError("KG_UNAVAILABLE") from None
    except Exception:
        raise RuntimeFactoryError("KG_UNAVAILABLE") from None


def _load_index(index_dir: Path, kg_dir: Path) -> KnowledgeIndex:
    try:
        return KnowledgeIndex.load(index_dir, kg_dir)
    except RetrievalError:
        raise RuntimeFactoryError("RAG_UNAVAILABLE") from None
    except Exception:
        raise RuntimeFactoryError("RAG_UNAVAILABLE") from None
