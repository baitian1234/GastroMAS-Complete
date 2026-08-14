"""FastAPI exception handlers for the single public Problem envelope."""

from __future__ import annotations

import sqlite3

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .auth import AuthError
from .http_security import normalize_request_id, strong_case_etag
from .problems import PROBLEM_SPECS, ProblemException, build_problem
from .projections import ProjectionError
from .repository import RepositoryDataError, RepositoryStateError
from .runtime_factory import RuntimeFactoryError
from .worker import WorkerError


def _request_id(request: Request) -> str:
    state = request.scope.get("state")
    value = state.get("request_id") if isinstance(state, dict) else None
    return normalize_request_id(value)


def _response(
    request: Request,
    code: object,
    *,
    retry_after_seconds: object = None,
    field: object = None,
    reason: object = None,
    expected: object = None,
    actual: object = None,
    extra_headers: dict[str, str] | None = None,
) -> JSONResponse:
    exception = ProblemException(code)
    headers: dict[str, str] = {}
    if (
        exception.code == "RATE_LIMITED"
        and type(retry_after_seconds) is int
        and 1 <= retry_after_seconds <= 86_400
    ):
        headers["Retry-After"] = str(retry_after_seconds)
    if extra_headers:
        headers.update(extra_headers)
    problem = build_problem(
        exception,
        request_id=_request_id(request),
        field=field,
        reason=reason,
        expected=expected,
        actual=actual,
    )
    return JSONResponse(
        status_code=exception.status_code,
        content=problem.model_dump(by_alias=True),
        headers=headers,
    )


async def _problem_handler(
    request: Request,
    exception: ProblemException,
) -> JSONResponse:
    if exception.code == "VERSION_CONFLICT":
        state = request.scope.get("state")
        case_id = state.get("version_case_id") if isinstance(state, dict) else None
        submitted = (
            state.get("submitted_revision") if isinstance(state, dict) else None
        )
        context = getattr(request.app.state, "context", None)
        repository = getattr(context, "repository", None)
        if isinstance(case_id, str) and type(submitted) is int and repository is not None:
            try:
                case = repository.get_case(case_id)
                if case is not None:
                    return _response(
                        request,
                        exception.code,
                        field="revision",
                        reason="stale",
                        expected=case.revision,
                        actual=submitted,
                        extra_headers={
                            "ETag": strong_case_etag(case.id, case.revision)
                        },
                    )
            except Exception:
                pass
    return _response(request, exception.code)


async def _auth_handler(request: Request, exception: AuthError) -> JSONResponse:
    code = (
        exception.code
        if isinstance(exception.code, str) and exception.code in PROBLEM_SPECS
        else "AUTHENTICATION_FAILED"
    )
    return _response(
        request,
        code,
        retry_after_seconds=exception.retry_after_seconds,
    )


async def _request_validation_handler(
    request: Request,
    _exception: RequestValidationError,
) -> JSONResponse:
    return _response(request, "VALIDATION_ERROR")


async def _http_handler(
    request: Request,
    exception: StarletteHTTPException,
) -> JSONResponse:
    if exception.status_code == 404:
        code = "RESOURCE_NOT_FOUND"
    elif exception.status_code == 405:
        code = "METHOD_NOT_ALLOWED"
    else:
        code = "BAD_REQUEST"
    return _response(request, code)


async def _repository_data_handler(
    request: Request,
    _exception: Exception,
) -> JSONResponse:
    return _response(request, "DATABASE_UNAVAILABLE")


async def _repository_state_handler(
    request: Request,
    _exception: RepositoryStateError,
) -> JSONResponse:
    return _response(request, "INVALID_STATE_TRANSITION")


async def _projection_handler(
    request: Request,
    _exception: ProjectionError,
) -> JSONResponse:
    return _response(request, "INTERNAL_ERROR")


async def _worker_handler(
    request: Request,
    _exception: WorkerError,
) -> JSONResponse:
    return _response(request, "WORKER_UNAVAILABLE")


async def _runtime_factory_handler(
    request: Request,
    exception: RuntimeFactoryError,
) -> JSONResponse:
    code = (
        exception.code
        if isinstance(exception.code, str) and exception.code in PROBLEM_SPECS
        else "INTERNAL_ERROR"
    )
    return _response(request, code)


async def _unexpected_handler(
    request: Request,
    _exception: Exception,
) -> JSONResponse:
    return _response(request, "INTERNAL_ERROR")


def register_problem_handlers(app: FastAPI) -> None:
    """Register fixed, non-leaking handlers for framework and service failures."""

    app.add_exception_handler(ProblemException, _problem_handler)  # type: ignore[arg-type]
    app.add_exception_handler(AuthError, _auth_handler)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, _request_validation_handler)  # type: ignore[arg-type]
    app.add_exception_handler(StarletteHTTPException, _http_handler)  # type: ignore[arg-type]
    app.add_exception_handler(RepositoryDataError, _repository_data_handler)
    app.add_exception_handler(sqlite3.Error, _repository_data_handler)
    app.add_exception_handler(RepositoryStateError, _repository_state_handler)  # type: ignore[arg-type]
    app.add_exception_handler(ProjectionError, _projection_handler)  # type: ignore[arg-type]
    app.add_exception_handler(WorkerError, _worker_handler)  # type: ignore[arg-type]
    app.add_exception_handler(RuntimeFactoryError, _runtime_factory_handler)  # type: ignore[arg-type]
    app.add_exception_handler(Exception, _unexpected_handler)
