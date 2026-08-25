"""FastAPI BFF for the real GastroMAS graph-agent runtime."""

from __future__ import annotations

import sqlite3
import hashlib
import json
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from typing import AsyncIterator, Literal
from uuid import uuid4

from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from starlette.concurrency import run_in_threadpool
from starlette.formparsers import MultiPartParser
from starlette.types import Message, Receive, Scope, Send

from .agent.kg_only import KG_ONLY_AGENT_VERSION, KgOnlyRuntime
from .agent.runtime import AGENT_VERSION, AgentRuntime
from .api_models import (
    AccountIdentityView,
    AccountLoginRequest,
    AnalysisAcceptedView,
    AnswersView,
    CompleteConsultationRequest,
    CaseAssignmentView,
    ClarificationAnswerView,
    ClarificationExchangeView,
    CreatePatientCaseRequest,
    CreateAppointmentRequest,
    CreateFeedbackRequest,
    CreateRevisionRequest,
    CriticalAssessmentView,
    DoctorCaseDetailView,
    DoctorProfileView,
    DoctorProfileUpdateRequest,
    DoctorRegisterRequest,
    DeclineAssignmentRequest,
    DoctorLoginRequest,
    DoctorQueueView,
    FeedbackView,
    IndexHealthView,
    KgHealthView,
    LiveHealthView,
    MetaView,
    MissingDimensionView,
    FollowUpPromptView,
    MiniDoctorIdentityView,
    MiniPatientCaseCreatedView,
    PatientCaseListView,
    AppointmentOptionsView,
    AppointmentView,
    PatientIntakeRequest,
    PatientMedicalRecordView,
    PatientProfileView,
    PatientProfileUpdateRequest,
    PasswordChangeRequest,
    PatientRegisterRequest,
    QuestionnaireView,
    ReadyHealthView,
    RetryAnalysisRequest,
    RuntimeVersionView,
    SaveAnswersRequest,
    SaveClarificationRequest,
    SaveConsultationRequest,
    SpeechTranscriptionView,
    StartConsultationRequest,
    SubmitCaseRequest,
    RevisionView,
    WebDoctorIdentityView,
    WebPatientCaseCreatedView,
    WorkerHealthView,
)
from .assembler import DoctorQueueUrgency, ProjectionAssembler
from .appointments import AppointmentService
from .auth import (
    AuthError,
    AuthService,
    DoctorPrincipal,
    LoginRateLimiter,
    PatientPrincipal,
)
from .config import Settings
from .error_handlers import register_problem_handlers
from .http_security import (
    ApiBoundaryMiddleware,
    derive_transport_channel,
    require_idempotency_key,
    strong_case_etag,
    validate_if_match,
)
from .problems import ProblemException, build_problem
from .patient_intake import PatientIntakeError, PatientMedicalRecord
from .agent.critical import CriticalAgent
from .agent.critical_contract import (
    ClarificationAnswer,
    ClarificationExchange,
    CriticalAssessment,
    FollowUpPrompt,
    MissingDimension,
)
from .repository import (
    ConsultationDraft,
    DoctorQueueStatus,
    Repository,
    RepositoryDataError,
    RepositoryStateError,
)
from .runtime_factory import (
    RuntimeBundle,
    RuntimeFactoryError,
    build_critical_agent,
    build_diagnosis_agent,
    build_runtime,
)
from .service import CaseService
from .speech import (
    DEFAULT_QWEN3_ASR_MODEL,
    DEFAULT_QWEN3_ASR_REVISION,
    DashScopeQwenSpeechProvider,
    DisabledSpeechToTextProvider,
    FasterWhisperProvider,
    Qwen3AsrProvider,
    SPEECH_AUDIO_INVALID,
    SPEECH_AUDIO_TOO_LARGE,
    SPEECH_AUDIO_TOO_LONG,
    SPEECH_NO_SPEECH,
    SPEECH_REQUEST_INVALID,
    SPEECH_TRANSCRIPT_TOO_LONG,
    SpeechToTextError,
    SpeechToTextProvider,
    validate_audio_upload,
)
from .worker import AnalysisWorker, WorkerError
from .contracts import Answer
from .contracts import PatientAnalysisJobView, PatientCaseView


EXPECTED_KG_COUNTS = (348, 1599, 2591)
EXPECTED_INDEX_COUNTS = {
    "text_units": 2591,
    "entities": 348,
    "communities": 37,
}


class ProblemCORSMiddleware(CORSMiddleware):
    """Keep rejected preflights inside the single public Problem contract."""

    async def __call__(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        origins = [
            value.decode("latin-1")
            for name, value in scope.get("headers", [])
            if name.lower() == b"origin"
        ]
        if origins and (
            len(origins) != 1
            or (not self.allow_all_origins and origins[0] not in self.allow_origins)
        ):
            await self._send_problem(scope, send)
            return
        is_preflight = (
            scope.get("type") == "http"
            and str(scope.get("method", "")).upper() == "OPTIONS"
            and any(
                name.lower() == b"access-control-request-method"
                for name, _value in scope.get("headers", [])
            )
        )
        if not is_preflight:
            await super().__call__(scope, receive, send)
            return
        messages: list[Message] = []

        async def capture(message: Message) -> None:
            messages.append(message)

        await super().__call__(scope, receive, capture)
        start = next(
            (item for item in messages if item["type"] == "http.response.start"),
            None,
        )
        if start is None or start.get("status") != 400:
            for message in messages:
                await send(message)
            return
        await self._send_problem(
            scope,
            send,
            preserved_headers=start.get("headers", []),
        )

    @staticmethod
    async def _send_problem(
        scope: Scope,
        send: Send,
        *,
        preserved_headers: list[tuple[bytes, bytes]] | None = None,
    ) -> None:
        state = scope.get("state")
        request_id = state.get("request_id") if isinstance(state, dict) else None
        problem = build_problem(
            ProblemException("CORS_ORIGIN_DENIED"),
            request_id=request_id,
        )
        body = json.dumps(
            problem.model_dump(mode="json", by_alias=True),
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        preserved = [
            (name, value)
            for name, value in (preserved_headers or [])
            if name.lower() not in {b"content-type", b"content-length"}
        ]
        preserved.extend(
            [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
            ]
        )
        await send(
            {
                "type": "http.response.start",
                "status": 400,
                "headers": preserved,
            }
        )
        await send({"type": "http.response.body", "body": body})


@dataclass
class ApplicationContext:
    """Process-local services; no raw credential or clinical payload is stored."""

    settings: Settings
    repository: Repository | None = None
    case_service: CaseService | None = None
    auth_service: AuthService | None = None
    assembler: ProjectionAssembler | None = None
    appointment_service: AppointmentService | None = None
    runtime_bundle: RuntimeBundle | None = None
    critical_agent: CriticalAgent | None = None
    worker: AnalysisWorker | None = None
    speech_provider: SpeechToTextProvider | None = None
    startup_error: str | None = None
    accepting_mutations: bool = False


def _auth_service(repository: Repository, settings: Settings) -> AuthService:
    if settings.session_hmac_secret is None or settings.doctor_access_code is None:
        raise ProblemException("AUTHENTICATION_UNAVAILABLE")
    return AuthService(
        repository,
        session_secret=settings.session_hmac_secret,
        patient_session_ttl=timedelta(seconds=settings.patient_session_ttl_seconds),
        doctor_session_ttl=timedelta(seconds=settings.doctor_session_ttl_seconds),
        doctor_id=settings.doctor_id,
        doctor_display_name=settings.doctor_display_name,
        doctor_access_code=settings.doctor_access_code,
        allowed_origins=settings.allowed_origins,
        doctor_registration_code=settings.doctor_registration_code,
        login_rate_limiter=LoginRateLimiter(
            max_attempts=settings.login_rate_limit_attempts,
            window=timedelta(seconds=settings.login_rate_limit_window_seconds),
            max_entries=10_000,
        ),
    )


def _speech_provider(settings: Settings) -> SpeechToTextProvider:
    if settings.speech_provider == "disabled":
        return DisabledSpeechToTextProvider()
    if settings.speech_provider == "dashscope_qwen":
        if settings.dashscope_api_key is None:
            return DisabledSpeechToTextProvider()
        return DashScopeQwenSpeechProvider(
            api_key=settings.dashscope_api_key,
            base_url=settings.dashscope_base_url,
            allowed_hosts=settings.dashscope_allowed_hosts,
            model=settings.dashscope_model,
            medical_context=settings.speech_context,
            timeout_seconds=settings.dashscope_timeout_seconds,
            max_attempts=settings.dashscope_max_attempts,
            max_audio_bytes=settings.speech_max_audio_bytes,
            max_duration_seconds=float(settings.speech_max_duration_seconds),
        )
    common_options = {
        "model_size_or_path": settings.speech_model,
        "device": settings.speech_device,
        "compute_type": settings.speech_compute_type,
        "max_audio_bytes": settings.speech_max_audio_bytes,
        "max_duration_seconds": float(settings.speech_max_duration_seconds),
    }
    if settings.speech_provider == "qwen3_asr":
        model_revision = settings.speech_model_revision
        if model_revision is None and settings.speech_model == DEFAULT_QWEN3_ASR_MODEL:
            model_revision = DEFAULT_QWEN3_ASR_REVISION
        return Qwen3AsrProvider(
            **common_options,
            model_revision=model_revision,
            medical_context=settings.speech_context,
        )
    return FasterWhisperProvider(**common_options)


def _startup(
    settings: Settings,
    injected_runtime: RuntimeBundle | None,
    injected_speech_provider: SpeechToTextProvider | None,
) -> ApplicationContext:
    context = ApplicationContext(
        settings=settings,
        runtime_bundle=injected_runtime,
        speech_provider=injected_speech_provider or _speech_provider(settings),
    )
    try:
        context.repository = Repository(settings.database_path)
        context.case_service = CaseService(context.repository, settings=settings)
        context.assembler = ProjectionAssembler(
            context.repository,
            questionnaire_required=settings.questionnaire_required,
        )
        context.appointment_service = AppointmentService(
            context.repository,
            projection_assembler=context.assembler,
        )
    except (RepositoryDataError, sqlite3.Error, OSError):
        context.startup_error = "DATABASE_UNAVAILABLE"
        return context

    blockers = settings.readiness_errors()
    if blockers:
        context.startup_error = blockers[0]
        return context

    try:
        context.runtime_bundle = injected_runtime or build_runtime(settings)
    except RuntimeFactoryError as error:
        context.startup_error = error.code
        return context

    runtime_problem = _runtime_integrity_problem(settings, context.runtime_bundle)
    if runtime_problem is not None:
        context.startup_error = runtime_problem
        return context

    try:
        context.critical_agent = build_critical_agent(settings)
        context.case_service.critical_agent = context.critical_agent
    except RuntimeFactoryError as error:
        context.startup_error = error.code
        return context

    try:
        context.auth_service = _auth_service(context.repository, settings)
        context.worker = AnalysisWorker(
            context.case_service,
            build_diagnosis_agent(context.runtime_bundle.runtime),  # type: ignore[arg-type]
            concurrency=settings.analysis_workers,
            lease_seconds=settings.analysis_lease_seconds,
            heartbeat_seconds=settings.analysis_heartbeat_seconds,
            poll_seconds=settings.analysis_poll_interval_seconds,
            recovery_seconds=settings.analysis_reaper_interval_seconds,
            max_recovery_attempts=settings.worker_max_recovery_attempts,
        )
        context.worker.start()
        context.accepting_mutations = True
    except ProblemException as error:
        context.startup_error = error.code
    except WorkerError:
        context.startup_error = "WORKER_UNAVAILABLE"
    except Exception:
        context.startup_error = "INTERNAL_ERROR"
    return context


def _runtime_integrity_problem(
    settings: Settings,
    bundle: RuntimeBundle,
) -> str | None:
    graph = bundle.graph
    if (
        len(graph.nodes),
        len(graph.edges),
        graph.document_count,
    ) != EXPECTED_KG_COUNTS:
        return "KG_UNAVAILABLE"
    try:
        graph_probe = graph.score_paths("呕血 黑便 晕厥")
    except Exception:
        return "KG_UNAVAILABLE"
    if not isinstance(graph_probe, dict) or any(
        not isinstance(graph_probe.get(name), list) or not graph_probe[name]
        for name in ("evidence_hits", "mechanisms", "decisions")
    ):
        return "KG_UNAVAILABLE"
    index = bundle.index
    if index.manifest.counts != EXPECTED_INDEX_COUNTS:
        return "RAG_UNAVAILABLE"
    try:
        probe = index.search(
            "呕血 黑便 晕厥",
            {"text_units": 1, "entities": 1, "communities": 1},
        )
    except Exception:
        return "RAG_UNAVAILABLE"
    if set(probe) != set(EXPECTED_INDEX_COUNTS) or any(
        not probe[name] for name in EXPECTED_INDEX_COUNTS
    ):
        return "RAG_UNAVAILABLE"
    selected = bundle.runtime
    if settings.agent_mode == "kg_only":
        if not isinstance(selected, KgOnlyRuntime):
            return "RAG_UNAVAILABLE"
    elif not isinstance(selected, AgentRuntime):
        return "MODEL_PROVIDER_NOT_CONFIGURED"
    return None


def _readiness_problem(context: ApplicationContext) -> str | None:
    if context.startup_error is not None:
        return context.startup_error
    if (
        context.repository is None
        or context.runtime_bundle is None
        or context.worker is None
    ):
        return "INTERNAL_ERROR"
    try:
        with context.repository.read_snapshot() as connection:
            if connection.execute("SELECT 1").fetchone()[0] != 1:
                return "DATABASE_UNAVAILABLE"
    except Exception:
        return "DATABASE_UNAVAILABLE"

    runtime_problem = _runtime_integrity_problem(
        context.settings,
        context.runtime_bundle,
    )
    if runtime_problem is not None:
        return runtime_problem
    if not context.worker.is_healthy:
        return "WORKER_UNAVAILABLE"
    return None


def _ready_view(context: ApplicationContext) -> ReadyHealthView:
    assert context.runtime_bundle is not None
    assert context.worker is not None
    graph = context.runtime_bundle.graph
    index = context.runtime_bundle.index
    return ReadyHealthView(
        mode=context.settings.agent_mode,
        kg=KgHealthView(
            version=graph.version,
            nodes=len(graph.nodes),
            edges=len(graph.edges),
            documents=graph.document_count,
        ),
        index=IndexHealthView(
            version=index.manifest.version,
            embedder=index.manifest.embedder,
            text_units=index.manifest.counts["text_units"],
            entities=index.manifest.counts["entities"],
            communities=index.manifest.counts["communities"],
        ),
        worker=WorkerHealthView(workers=context.worker.worker_count),
    )


def _request_id(request: Request) -> str:
    value = getattr(request.state, "request_id", None)
    return value if isinstance(value, str) else ""


def _set_version_context(
    request: Request,
    *,
    case_id: str,
    submitted_revision: int,
) -> None:
    request.state.version_case_id = case_id
    request.state.submitted_revision = submitted_revision


def _single_request_header(request: Request, name: bytes) -> str | None:
    values: list[str] = []
    for raw_name, raw_value in request.scope.get("headers", []):
        if raw_name.lower() == name:
            values.append(raw_value.decode("latin-1"))
    return values[0] if len(values) == 1 else None


def _bearer_token(request: Request) -> str | None:
    authorization = _single_request_header(request, b"authorization")
    if authorization is None:
        return None
    prefix = "Bearer "
    if not authorization.startswith(prefix) or authorization.count(" ") != 1:
        return ""
    return authorization[len(prefix) :]


def _patient_principal(
    request: Request,
    *,
    mutation: bool,
) -> PatientPrincipal:
    context: ApplicationContext = request.app.state.context
    if context.auth_service is None:
        raise ProblemException(context.startup_error or "AUTHENTICATION_UNAVAILABLE")
    config = context.settings
    cookie = request.cookies.get(config.patient_auth_cookie)
    bearer = _bearer_token(request)
    marker = _single_request_header(request, b"x-gastromas-client")
    if bearer is not None:
        if (
            marker != "wechat-mini-program"
            or request.headers.get("origin") is not None
            or any(
                request.cookies.get(name) is not None
                for name in (
                    config.patient_auth_cookie,
                    config.doctor_auth_cookie,
                )
            )
        ):
            raise AuthError("AUTHENTICATION_FAILED")
    elif marker is not None:
        raise AuthError("AUTHENTICATION_FAILED")
    return context.auth_service.authenticate_patient(
        cookie_token=cookie,
        bearer_token=bearer,
        mutation=mutation,
        csrf_header=_single_request_header(request, b"x-csrf-token"),
        csrf_cookie=request.cookies.get(config.patient_csrf_cookie),
        origin=request.headers.get("origin"),
    )


def _require_accepting_mutations(context: ApplicationContext) -> None:
    if (
        not context.accepting_mutations
        or context.worker is None
        or not context.worker.is_healthy
    ):
        raise ProblemException(context.startup_error or "WORKER_UNAVAILABLE")


def _patient_read(request: Request) -> PatientPrincipal:
    return _patient_principal(request, mutation=False)


def _patient_mutation(request: Request) -> PatientPrincipal:
    context: ApplicationContext = request.app.state.context
    _require_accepting_mutations(context)
    return _patient_principal(request, mutation=True)


def _patient_session_mutation(request: Request) -> PatientPrincipal:
    """Authenticate a session mutation without depending on the analysis worker."""

    return _patient_principal(request, mutation=True)


def _patient_services(
    request: Request,
) -> tuple[ApplicationContext, CaseService, ProjectionAssembler]:
    context: ApplicationContext = request.app.state.context
    if context.case_service is None or context.assembler is None:
        raise ProblemException(context.startup_error or "INTERNAL_ERROR")
    return context, context.case_service, context.assembler


def _medical_record_view(record: PatientMedicalRecord) -> PatientMedicalRecordView:
    return PatientMedicalRecordView(
        case_id=record.case_id,
        patient_name=record.patient_name,
        age=record.age,
        sex=record.sex,
        chief_complaint=record.chief_complaint,
        present_illness=record.present_illness,
        revision=record.revision,
        updated_at=record.updated_at,
    )


def _missing_dimension_view(dimension: MissingDimension) -> MissingDimensionView:
    return MissingDimensionView(
        dimension=dimension.dimension, reason=dimension.reason,
    )


def _follow_up_prompt_view(prompt: FollowUpPrompt) -> FollowUpPromptView:
    return FollowUpPromptView(
        id=prompt.id,
        dimension=prompt.dimension,
        prompt_text=prompt.prompt_text,
        expects=prompt.expects,
        options=list(prompt.options),
    )


def _critical_assessment_view(
    assessment: CriticalAssessment,
) -> CriticalAssessmentView:
    return CriticalAssessmentView(
        case_id=assessment.case_id,
        mode=assessment.mode,
        sufficient=assessment.sufficient,
        missing_dimensions=[
            _missing_dimension_view(d) for d in assessment.missing_dimensions
        ],
        follow_up_prompts=[
            _follow_up_prompt_view(p) for p in assessment.follow_up_prompts
        ],
        confidence=assessment.confidence,
        agent_version=assessment.agent_version,
        assessed_at=assessment.assessed_at,
        round=assessment.round,
        max_rounds=assessment.max_rounds,
        notice=assessment.notice,
    )


def _clarification_exchange_view(
    exchange: ClarificationExchange,
) -> ClarificationExchangeView:
    return ClarificationExchangeView(
        id=exchange.id,
        case_id=exchange.case_id,
        round=exchange.round,
        prompts=[_follow_up_prompt_view(p) for p in exchange.prompts],
        answers=[
            ClarificationAnswerView(prompt_id=a.prompt_id, value=a.value)
            for a in exchange.answers
        ],
        appended_present_illness=exchange.appended_present_illness,
        created_at=exchange.created_at,
    )


def _speech_problem(error: SpeechToTextError) -> ProblemException:
    if error.code == SPEECH_AUDIO_INVALID:
        return ProblemException("UNSUPPORTED_AUDIO")
    if error.code == SPEECH_AUDIO_TOO_LARGE:
        return ProblemException("PAYLOAD_TOO_LARGE")
    if error.code == SPEECH_AUDIO_TOO_LONG:
        return ProblemException("AUDIO_TOO_LONG")
    if error.code == SPEECH_NO_SPEECH:
        return ProblemException("NO_SPEECH_DETECTED")
    if error.code in {SPEECH_REQUEST_INVALID, SPEECH_TRANSCRIPT_TOO_LONG}:
        return ProblemException("VALIDATION_ERROR")
    return ProblemException("SPEECH_UNAVAILABLE")


def _set_patient_web_cookies(
    response: Response,
    *,
    context: ApplicationContext,
    access_token: str,
    csrf_token: str,
) -> None:
    max_age = context.settings.patient_session_ttl_seconds
    common = {
        "secure": context.settings.cookie_secure,
        "samesite": "lax",
        "path": "/",
        "max_age": max_age,
    }
    response.set_cookie(
        context.settings.patient_auth_cookie,
        access_token,
        httponly=True,
        **common,  # type: ignore[arg-type]
    )
    response.set_cookie(
        context.settings.patient_csrf_cookie,
        csrf_token,
        httponly=False,
        **common,  # type: ignore[arg-type]
    )


def _clear_patient_cookies(response: Response, settings: Settings) -> None:
    for name, httponly in (
        (settings.patient_auth_cookie, True),
        (settings.patient_csrf_cookie, False),
    ):
        response.delete_cookie(
            name,
            path="/",
            secure=settings.cookie_secure,
            httponly=httponly,
            samesite="lax",
        )


def _doctor_principal(request: Request, *, mutation: bool) -> DoctorPrincipal:
    context: ApplicationContext = request.app.state.context
    if context.auth_service is None:
        raise ProblemException(context.startup_error or "AUTHENTICATION_UNAVAILABLE")
    config = context.settings
    cookie = request.cookies.get(config.doctor_auth_cookie)
    bearer = _bearer_token(request)
    marker = _single_request_header(request, b"x-gastromas-client")
    if bearer is not None:
        if (
            marker != "wechat-mini-program"
            or request.headers.get("origin") is not None
            or any(
                request.cookies.get(name) is not None
                for name in (
                    config.patient_auth_cookie,
                    config.doctor_auth_cookie,
                )
            )
        ):
            raise AuthError("AUTHENTICATION_FAILED")
    elif marker is not None:
        raise AuthError("AUTHENTICATION_FAILED")
    return context.auth_service.authenticate_doctor(
        cookie_token=cookie,
        bearer_token=bearer,
        mutation=mutation,
        csrf_header=_single_request_header(request, b"x-csrf-token"),
        csrf_cookie=request.cookies.get(config.doctor_csrf_cookie),
        origin=request.headers.get("origin"),
    )


def _doctor_read(request: Request) -> DoctorPrincipal:
    return _doctor_principal(request, mutation=False)


def _doctor_mutation(request: Request) -> DoctorPrincipal:
    context: ApplicationContext = request.app.state.context
    _require_accepting_mutations(context)
    return _doctor_principal(request, mutation=True)


def _doctor_session_mutation(request: Request) -> DoctorPrincipal:
    """Authenticate a session mutation without depending on the analysis worker."""

    return _doctor_principal(request, mutation=True)


def _doctor_services(
    request: Request,
) -> tuple[ApplicationContext, CaseService, ProjectionAssembler]:
    return _patient_services(request)


def _set_doctor_web_cookies(
    response: Response,
    *,
    context: ApplicationContext,
    access_token: str,
    csrf_token: str,
) -> None:
    common = {
        "secure": context.settings.cookie_secure,
        "samesite": "lax",
        "path": "/",
        "max_age": context.settings.doctor_session_ttl_seconds,
    }
    response.set_cookie(
        context.settings.doctor_auth_cookie,
        access_token,
        httponly=True,
        **common,  # type: ignore[arg-type]
    )
    response.set_cookie(
        context.settings.doctor_csrf_cookie,
        csrf_token,
        httponly=False,
        **common,  # type: ignore[arg-type]
    )


def _clear_doctor_cookies(response: Response, settings: Settings) -> None:
    for name, httponly in (
        (settings.doctor_auth_cookie, True),
        (settings.doctor_csrf_cookie, False),
    ):
        response.delete_cookie(
            name,
            path="/",
            secure=settings.cookie_secure,
            httponly=httponly,
            samesite="lax",
        )


def _login_rate_key(request: Request) -> str:
    host = request.client.host if request.client is not None else "unknown"
    digest = hashlib.sha256(host.encode("utf-8", errors="ignore")).hexdigest()
    return f"login:{digest}"


def create_app(
    settings: Settings | None = None,
    runtime: RuntimeBundle | None = None,
    speech_provider: SpeechToTextProvider | None = None,
) -> FastAPI:
    """Create one single-process API application with one persistent worker."""

    selected_settings = settings or Settings.from_env()
    speech_request_body_limit = min(
        max(
            selected_settings.max_request_body_bytes,
            selected_settings.speech_max_audio_bytes + 65_536,
        ),
        10_485_760,
    )
    # Starlette's UploadFile normally spills after 1 MiB. API middleware already
    # bounds this one route, so raise the spool threshold to keep clinical audio
    # in memory until it is released after transcription.
    MultiPartParser.spool_max_size = max(
        MultiPartParser.spool_max_size,
        speech_request_body_limit + 1,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        context = _startup(selected_settings, runtime, speech_provider)
        app.state.context = context
        try:
            yield
        finally:
            context.accepting_mutations = False
            worker_stopped = True
            if context.worker is not None:
                try:
                    worker_stopped = context.worker.stop(
                        timeout_seconds=(
                            selected_settings.worker_shutdown_timeout_seconds
                        )
                    )
                except Exception:
                    worker_stopped = False
                if not worker_stopped:
                    context.startup_error = "WORKER_UNAVAILABLE"
            if worker_stopped and context.runtime_bundle is not None:
                context.runtime_bundle.close()
            if context.critical_agent is not None:
                context.critical_agent.close()
                context.critical_agent = None
            if worker_stopped:
                context.worker = None
                context.runtime_bundle = None
                context.auth_service = None
                context.assembler = None
                context.appointment_service = None
                context.case_service = None
                context.repository = None
                context.speech_provider = None

    app = FastAPI(
        title="GastroAgent API",
        version="1.0.0",
        lifespan=lifespan,
    )
    register_problem_handlers(app)

    @app.get("/api/v1/health/live", response_model=LiveHealthView)
    async def live() -> LiveHealthView:
        return LiveHealthView()

    @app.get("/api/v1/health/ready", response_model=ReadyHealthView)
    async def ready(request: Request) -> ReadyHealthView:
        context: ApplicationContext = request.app.state.context
        problem = _readiness_problem(context)
        if problem is not None:
            raise ProblemException(problem)
        return _ready_view(context)

    @app.get("/api/v1/meta", response_model=MetaView)
    async def meta(request: Request) -> MetaView:
        context: ApplicationContext = request.app.state.context
        bundle = context.runtime_bundle
        runtime_view = None
        if bundle is not None:
            runtime_view = RuntimeVersionView(
                agent_version=(
                    KG_ONLY_AGENT_VERSION
                    if selected_settings.agent_mode == "kg_only"
                    else AGENT_VERSION
                ),
                kg_version=bundle.graph.version,
                index_version=bundle.index.manifest.version,
                embedder_version=bundle.index.manifest.embedder,
            )
        return MetaView(
            agent_mode=selected_settings.agent_mode,
            questionnaire=QuestionnaireView.from_authority(),
            runtime=runtime_view,
        )

    def account_channel(request: Request, context: ApplicationContext) -> str:
        return derive_transport_channel(
            origin=request.headers.get("origin"),
            client_marker=_single_request_header(request, b"x-gastromas-client"),
            allowed_origins=context.settings.allowed_origins,
        )

    def patient_identity(
        context: ApplicationContext,
        grant: object,
        response: Response,
    ) -> AccountIdentityView:
        principal = grant.principal  # type: ignore[attr-defined]
        profile = context.repository.get_patient_profile(principal.account_id)  # type: ignore[union-attr]
        if profile is None:
            raise ProblemException("INTERNAL_ERROR")
        access_token = None
        if principal.channel == "mini":
            access_token = grant.access_token.get_secret_value()  # type: ignore[attr-defined]
        else:
            csrf = grant.csrf_token  # type: ignore[attr-defined]
            if csrf is None:
                raise ProblemException("INTERNAL_ERROR")
            _set_patient_web_cookies(
                response, context=context,
                access_token=grant.access_token.get_secret_value(),  # type: ignore[attr-defined]
                csrf_token=csrf.get_secret_value(),
            )
        return AccountIdentityView(
            account_id=principal.account_id, role="patient",
            display_name=profile.display_name, expires_at=principal.expires_at,
            access_token=access_token,
        )

    def doctor_identity(
        context: ApplicationContext,
        grant: object,
        response: Response,
    ) -> AccountIdentityView:
        principal = grant.principal  # type: ignore[attr-defined]
        access_token = None
        if principal.channel == "mini":
            access_token = grant.access_token.get_secret_value()  # type: ignore[attr-defined]
        else:
            csrf = grant.csrf_token  # type: ignore[attr-defined]
            if csrf is None:
                raise ProblemException("INTERNAL_ERROR")
            _set_doctor_web_cookies(
                response, context=context,
                access_token=grant.access_token.get_secret_value(),  # type: ignore[attr-defined]
                csrf_token=csrf.get_secret_value(),
            )
        return AccountIdentityView(
            account_id=principal.doctor_id, role="doctor",
            display_name=principal.display_name, expires_at=principal.expires_at,
            access_token=access_token,
        )

    @app.post(
        "/api/v1/auth/patients/register",
        status_code=status.HTTP_201_CREATED,
        response_model=AccountIdentityView,
        response_model_exclude_none=True,
    )
    async def register_patient_account(
        payload: PatientRegisterRequest,
        request: Request,
        response: Response,
    ) -> AccountIdentityView:
        context: ApplicationContext = request.app.state.context
        _require_accepting_mutations(context)
        if context.auth_service is None or context.repository is None:
            raise ProblemException("AUTHENTICATION_UNAVAILABLE")
        grant = context.auth_service.register_patient(
            username=payload.username, password=payload.password,
            display_name=payload.display_name, phone=payload.phone,
            birth_date=payload.birth_date, sex=payload.sex,
            emergency_contact_name=payload.emergency_contact_name,
            emergency_contact_phone=payload.emergency_contact_phone,
            channel=account_channel(request, context),  # type: ignore[arg-type]
        )
        return patient_identity(context, grant, response)

    @app.post(
        "/api/v1/auth/patients/login",
        response_model=AccountIdentityView,
        response_model_exclude_none=True,
    )
    async def login_patient_account(
        payload: AccountLoginRequest,
        request: Request,
        response: Response,
    ) -> AccountIdentityView:
        context: ApplicationContext = request.app.state.context
        if context.auth_service is None or context.repository is None:
            raise ProblemException("AUTHENTICATION_UNAVAILABLE")
        grant = context.auth_service.login_account(
            username=payload.username, password=payload.password,
            expected_role="patient", channel=account_channel(request, context),  # type: ignore[arg-type]
            rate_limit_key=f"patient:{_login_rate_key(request)}",
        )
        return patient_identity(context, grant, response)

    @app.post(
        "/api/v1/auth/doctors/register",
        status_code=status.HTTP_201_CREATED,
        response_model=AccountIdentityView,
        response_model_exclude_none=True,
    )
    async def register_doctor_account(
        payload: DoctorRegisterRequest,
        request: Request,
        response: Response,
    ) -> AccountIdentityView:
        context: ApplicationContext = request.app.state.context
        _require_accepting_mutations(context)
        if context.auth_service is None:
            raise ProblemException("AUTHENTICATION_UNAVAILABLE")
        grant = context.auth_service.register_doctor(
            username=payload.username, password=payload.password,
            display_name=payload.display_name, phone=payload.phone,
            license_number=payload.license_number,
            department_code=payload.department_code, title=payload.title,
            specialties=tuple(payload.specialties), bio=payload.bio,
            registration_code=payload.registration_code,
            channel=account_channel(request, context),  # type: ignore[arg-type]
        )
        return doctor_identity(context, grant, response)

    @app.post(
        "/api/v1/auth/doctors/login",
        response_model=AccountIdentityView,
        response_model_exclude_none=True,
    )
    async def login_doctor_account(
        payload: AccountLoginRequest,
        request: Request,
        response: Response,
    ) -> AccountIdentityView:
        context: ApplicationContext = request.app.state.context
        if context.auth_service is None:
            raise ProblemException("AUTHENTICATION_UNAVAILABLE")
        grant = context.auth_service.login_account(
            username=payload.username, password=payload.password,
            expected_role="doctor", channel=account_channel(request, context),  # type: ignore[arg-type]
            rate_limit_key=f"doctor-account:{_login_rate_key(request)}",
        )
        return doctor_identity(context, grant, response)

    @app.get("/api/v1/patient/me", response_model=PatientProfileView)
    async def get_patient_profile(
        request: Request,
        principal: PatientPrincipal = Depends(_patient_read),
    ) -> PatientProfileView:
        context: ApplicationContext = request.app.state.context
        if principal.account_id is None or context.repository is None:
            raise ProblemException("AUTHENTICATION_FAILED")
        account = context.repository.get_account(principal.account_id)
        profile = context.repository.get_patient_profile(principal.account_id)
        if account is None or profile is None:
            raise ProblemException("RESOURCE_NOT_FOUND")
        return PatientProfileView(
            account_id=account.id, username=account.username,
            display_name=profile.display_name, phone=profile.phone,
            birth_date=profile.birth_date, sex=profile.sex,
            emergency_contact_name=profile.emergency_contact_name,
            emergency_contact_phone=profile.emergency_contact_phone,
        )

    @app.patch("/api/v1/patient/me", response_model=PatientProfileView)
    async def update_patient_profile(
        payload: PatientProfileUpdateRequest,
        request: Request,
        principal: PatientPrincipal = Depends(_patient_mutation),
    ) -> PatientProfileView:
        context: ApplicationContext = request.app.state.context
        if principal.account_id is None or context.repository is None:
            raise ProblemException("AUTHENTICATION_FAILED")
        try:
            profile = context.repository.update_patient_profile(
                principal.account_id, display_name=payload.display_name,
                phone=payload.phone, birth_date=payload.birth_date, sex=payload.sex,
                emergency_contact_name=payload.emergency_contact_name,
                emergency_contact_phone=payload.emergency_contact_phone,
            )
        except sqlite3.IntegrityError:
            raise ProblemException("ACCOUNT_ALREADY_EXISTS") from None
        account = context.repository.get_account(principal.account_id)
        assert account is not None
        return PatientProfileView(
            account_id=account.id, username=account.username,
            display_name=profile.display_name, phone=profile.phone,
            birth_date=profile.birth_date, sex=profile.sex,
            emergency_contact_name=profile.emergency_contact_name,
            emergency_contact_phone=profile.emergency_contact_phone,
        )

    @app.put(
        "/api/v1/patient/me/password", status_code=status.HTTP_204_NO_CONTENT,
    )
    async def change_patient_password(
        payload: PasswordChangeRequest,
        request: Request,
        principal: PatientPrincipal = Depends(_patient_mutation),
    ) -> None:
        context: ApplicationContext = request.app.state.context
        if principal.account_id is None or context.auth_service is None:
            raise ProblemException("AUTHENTICATION_FAILED")
        context.auth_service.change_password(
            account_id=principal.account_id,
            current_password=payload.current_password,
            new_password=payload.new_password,
        )

    @app.get("/api/v1/doctor/me", response_model=DoctorProfileView)
    async def get_doctor_profile(
        request: Request,
        principal: DoctorPrincipal = Depends(_doctor_read),
    ) -> DoctorProfileView:
        context: ApplicationContext = request.app.state.context
        if context.repository is None:
            raise ProblemException("DATABASE_UNAVAILABLE")
        account = context.repository.get_account(principal.doctor_id)
        profile = context.repository.get_doctor_profile(principal.doctor_id)
        if account is None or profile is None:
            raise ProblemException("RESOURCE_NOT_FOUND")
        return DoctorProfileView(
            account_id=account.id, username=account.username,
            display_name=profile.display_name, phone=profile.phone,
            license_number=profile.license_number,
            department_code=profile.department_code, title=profile.title,
            specialties=list(profile.specialties), bio=profile.bio,
            verification_status=profile.verification_status,
            accepting_cases=profile.accepting_cases,
            max_active_cases=profile.max_active_cases,
        )

    @app.patch("/api/v1/doctor/me", response_model=DoctorProfileView)
    async def update_doctor_profile(
        payload: DoctorProfileUpdateRequest,
        request: Request,
        principal: DoctorPrincipal = Depends(_doctor_mutation),
    ) -> DoctorProfileView:
        context: ApplicationContext = request.app.state.context
        if context.repository is None:
            raise ProblemException("DATABASE_UNAVAILABLE")
        account = context.repository.get_account(principal.doctor_id)
        current = context.repository.get_doctor_profile(principal.doctor_id)
        if account is None or current is None:
            raise ProblemException("RESOURCE_NOT_FOUND")
        accepting = payload.accepting_cases and current.verification_status == "approved"
        try:
            profile = context.repository.update_doctor_profile(
                principal.doctor_id, display_name=payload.display_name,
                phone=payload.phone, title=payload.title,
                specialties=tuple(payload.specialties), bio=payload.bio,
                accepting_cases=accepting,
                max_active_cases=payload.max_active_cases,
            )
        except sqlite3.IntegrityError:
            raise ProblemException("ACCOUNT_ALREADY_EXISTS") from None
        if profile.accepting_cases:
            context.repository.rebalance_waiting_cases()
        return DoctorProfileView(
            account_id=account.id, username=account.username,
            display_name=profile.display_name, phone=profile.phone,
            license_number=profile.license_number,
            department_code=profile.department_code, title=profile.title,
            specialties=list(profile.specialties), bio=profile.bio,
            verification_status=profile.verification_status,
            accepting_cases=profile.accepting_cases,
            max_active_cases=profile.max_active_cases,
        )

    @app.put(
        "/api/v1/doctor/me/password", status_code=status.HTTP_204_NO_CONTENT,
    )
    async def change_doctor_password(
        payload: PasswordChangeRequest,
        request: Request,
        principal: DoctorPrincipal = Depends(_doctor_mutation),
    ) -> None:
        context: ApplicationContext = request.app.state.context
        if context.auth_service is None or context.repository is None:
            raise ProblemException("AUTHENTICATION_UNAVAILABLE")
        if context.repository.get_account(principal.doctor_id) is None:
            raise ProblemException("AUTHENTICATION_FAILED")
        context.auth_service.change_password(
            account_id=principal.doctor_id,
            current_password=payload.current_password,
            new_password=payload.new_password,
        )

    @app.post(
        "/api/v1/patient/me/cases",
        status_code=status.HTTP_201_CREATED,
        response_model=PatientCaseView,
        response_model_exclude_none=False,
    )
    async def create_owned_patient_case(
        payload: CreatePatientCaseRequest,
        request: Request,
        response: Response,
        principal: PatientPrincipal = Depends(_patient_session_mutation),
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ) -> PatientCaseView:
        del payload
        context, service, assembler = _patient_services(request)
        if principal.account_id is None:
            raise ProblemException("AUTHENTICATION_FAILED")
        case = service.create_case_for_patient(
            principal.account_id, principal.channel,
            require_idempotency_key(idempotency_key),
            request_id=_request_id(request),
        )
        view = assembler.build_patient_case(case.id, principal)
        response.headers["Location"] = f"/api/v1/patient/cases/{case.id}"
        response.headers["ETag"] = strong_case_etag(case.id, view.revision)
        return view

    @app.get("/api/v1/patient/me/cases", response_model=PatientCaseListView)
    async def list_owned_patient_cases(
        request: Request,
        principal: PatientPrincipal = Depends(_patient_read),
    ) -> PatientCaseListView:
        context, _service, assembler = _patient_services(request)
        if principal.account_id is None or context.repository is None:
            raise ProblemException("AUTHENTICATION_FAILED")
        cases = context.repository.list_cases_for_patient(principal.account_id)
        return PatientCaseListView(
            items=[assembler.build_patient_case(case.id, principal) for case in cases]
        )

    @app.get(
        "/api/v1/patient/cases/{case_id}/assignment",
        response_model=CaseAssignmentView,
        response_model_exclude_none=True,
    )
    async def get_patient_case_assignment(
        case_id: str,
        request: Request,
        principal: PatientPrincipal = Depends(_patient_read),
    ) -> CaseAssignmentView:
        context, _service, assembler = _patient_services(request)
        assembler.build_patient_case(case_id, principal)
        assert context.repository is not None
        assignments = context.repository.list_assignments(case_id)
        if not assignments:
            return CaseAssignmentView(case_id=case_id, status="waiting")
        assignment = assignments[-1]
        profile = context.repository.get_doctor_profile(assignment.doctor_id)
        public_status = (
            assignment.status if assignment.status in {"assigned", "accepted", "completed"}
            else "waiting"
        )
        return CaseAssignmentView(
            case_id=case_id, status=public_status,
            doctor_id=assignment.doctor_id,
            doctor_name=None if profile is None else profile.display_name,
            department_code=assignment.department_code,
            assigned_at=assignment.assigned_at,
        )

    @app.get(
        "/api/v1/patient/cases/{case_id}/appointment-options",
        response_model=AppointmentOptionsView,
        response_model_exclude_none=False,
    )
    async def get_patient_appointment_options(
        case_id: str,
        request: Request,
        principal: PatientPrincipal = Depends(_patient_read),
    ) -> AppointmentOptionsView:
        context: ApplicationContext = request.app.state.context
        if context.appointment_service is None:
            raise ProblemException(context.startup_error or "DATABASE_UNAVAILABLE")
        return context.appointment_service.get_options(case_id, principal)

    @app.post(
        "/api/v1/patient/cases/{case_id}/appointment",
        status_code=status.HTTP_201_CREATED,
        response_model=AppointmentView,
    )
    async def create_patient_appointment(
        case_id: str,
        payload: CreateAppointmentRequest,
        request: Request,
        response: Response,
        principal: PatientPrincipal = Depends(_patient_session_mutation),
        idempotency_key: str | None = Header(
            default=None,
            alias="Idempotency-Key",
        ),
    ) -> AppointmentView:
        context: ApplicationContext = request.app.state.context
        if context.appointment_service is None:
            raise ProblemException(context.startup_error or "DATABASE_UNAVAILABLE")
        result = context.appointment_service.create_appointment(
            case_id,
            principal,
            doctor_code=payload.doctor_code,
            starts_at=payload.starts_at,
            idempotency_key=require_idempotency_key(idempotency_key),
        )
        response.status_code = result.http_status
        return result.appointment

    @app.post(
        "/api/v1/patient/cases",
        status_code=status.HTTP_201_CREATED,
        response_model=WebPatientCaseCreatedView | MiniPatientCaseCreatedView,
    )
    async def create_patient_case(
        payload: CreatePatientCaseRequest,
        request: Request,
        response: Response,
        idempotency_key: str | None = Header(
            default=None,
            alias="Idempotency-Key",
        ),
    ) -> WebPatientCaseCreatedView | MiniPatientCaseCreatedView:
        del payload
        context, service, assembler = _patient_services(request)
        _require_accepting_mutations(context)
        if context.auth_service is None:
            raise ProblemException(
                context.startup_error or "AUTHENTICATION_UNAVAILABLE"
            )
        key = require_idempotency_key(idempotency_key)
        channel = derive_transport_channel(
            origin=request.headers.get("origin"),
            client_marker=_single_request_header(
                request,
                b"x-gastromas-client",
            ),
            allowed_origins=context.settings.allowed_origins,
        )
        case = service.create_case(
            channel,
            key,
            request_id=_request_id(request),
        )
        grant = context.auth_service.issue_patient_session(
            case.id,
            channel=channel,
            replay_credential=key,
        )
        view = assembler.build_patient_case(case.id, grant.principal)
        response.headers["Location"] = f"/api/v1/patient/cases/{case.id}"
        response.headers["ETag"] = strong_case_etag(case.id, view.revision)
        questionnaire = QuestionnaireView.from_authority()
        if channel == "mini":
            return MiniPatientCaseCreatedView(
                case=view,
                expires_at=grant.principal.expires_at,
                questionnaire=questionnaire,
                access_token=grant.access_token.get_secret_value(),
            )
        csrf = grant.csrf_token
        if csrf is None:
            raise ProblemException("INTERNAL_ERROR")
        _set_patient_web_cookies(
            response,
            context=context,
            access_token=grant.access_token.get_secret_value(),
            csrf_token=csrf.get_secret_value(),
        )
        return WebPatientCaseCreatedView(
            case=view,
            expires_at=grant.principal.expires_at,
            questionnaire=questionnaire,
        )

    @app.get(
        "/api/v1/patient/cases/{case_id}",
        response_model=PatientCaseView,
        response_model_exclude_none=False,
    )
    async def get_patient_case(
        case_id: str,
        request: Request,
        response: Response,
        principal: PatientPrincipal = Depends(_patient_read),
    ) -> PatientCaseView:
        _context, _service, assembler = _patient_services(request)
        view = assembler.build_patient_case(case_id, principal)
        response.headers["ETag"] = strong_case_etag(case_id, view.revision)
        return view

    @app.get(
        "/api/v1/patient/cases/{case_id}/answers",
        response_model=AnswersView,
    )
    async def get_patient_answers(
        case_id: str,
        request: Request,
        response: Response,
        principal: PatientPrincipal = Depends(_patient_read),
    ) -> AnswersView:
        _context, _service, assembler = _patient_services(request)
        view = assembler.build_patient_answers(case_id, principal)
        response.headers["ETag"] = strong_case_etag(case_id, view.revision)
        return view

    @app.post(
        "/api/v1/patient/cases/{case_id}/speech/transcriptions",
        response_model=SpeechTranscriptionView,
    )
    async def transcribe_patient_speech(
        case_id: str,
        request: Request,
        audio: UploadFile = File(...),
        language: Literal["zh-CN"] = Form(default="zh-CN"),
        duration_ms: int = Form(
            default=0,
            alias="durationMs",
            ge=0,
            le=300_000,
        ),
        principal: PatientPrincipal = Depends(_patient_session_mutation),
        idempotency_key: str | None = Header(
            default=None,
            alias="Idempotency-Key",
        ),
    ) -> SpeechTranscriptionView:
        context, _service, assembler = _patient_services(request)
        require_idempotency_key(idempotency_key)
        assembler.build_patient_case(case_id, principal)
        provider = context.speech_provider
        if provider is None:
            raise ProblemException("SPEECH_UNAVAILABLE")
        mime_type = audio.content_type or ""
        try:
            payload = await audio.read(context.settings.speech_max_audio_bytes + 1)
        finally:
            await audio.close()
        try:
            validate_audio_upload(
                payload,
                mime_type,
                max_bytes=context.settings.speech_max_audio_bytes,
            )
            result = await run_in_threadpool(
                provider.transcribe,
                payload,
                mime_type=mime_type,
                language=language,
                duration_seconds=(duration_ms / 1_000 if duration_ms else None),
            )
        except SpeechToTextError as error:
            raise _speech_problem(error) from None
        finally:
            payload = b""
        return SpeechTranscriptionView(
            transcription_id=str(uuid4()),
            text=result.text,
            language=result.language,
            duration_ms=round(result.duration_seconds * 1_000),
        )

    @app.put(
        "/api/v1/patient/cases/{case_id}/intake",
        response_model=PatientMedicalRecordView,
    )
    async def save_patient_intake(
        case_id: str,
        payload: PatientIntakeRequest,
        request: Request,
        response: Response,
        principal: PatientPrincipal = Depends(_patient_session_mutation),
        if_match: str | None = Header(default=None, alias="If-Match"),
        idempotency_key: str | None = Header(
            default=None,
            alias="Idempotency-Key",
        ),
    ) -> PatientMedicalRecordView:
        context, service, assembler = _patient_services(request)
        assembler.build_patient_case(case_id, principal)
        if principal.account_id is None:
            raise ProblemException("AUTHENTICATION_FAILED")
        _set_version_context(
            request,
            case_id=case_id,
            submitted_revision=payload.expected_revision,
        )
        validate_if_match(
            if_match,
            case_id=case_id,
            expected_revision=payload.expected_revision,
        )
        key = require_idempotency_key(idempotency_key)
        try:
            record = service.save_patient_intake(
                case_id,
                principal.account_id,
                payload.chief_complaint,
                payload.expected_revision,
                idempotency_key=key,
                source=payload.source,
                transcription_id=payload.transcription_id,
                request_id=_request_id(request),
            )
        except PatientIntakeError as error:
            raise ProblemException(error.code) from None
        view = _medical_record_view(record)
        response.headers["ETag"] = strong_case_etag(case_id, view.revision)
        return view

    @app.get(
        "/api/v1/patient/cases/{case_id}/medical-record",
        response_model=PatientMedicalRecordView,
    )
    async def get_patient_medical_record(
        case_id: str,
        request: Request,
        response: Response,
        principal: PatientPrincipal = Depends(_patient_read),
    ) -> PatientMedicalRecordView:
        _context, service, assembler = _patient_services(request)
        assembler.build_patient_case(case_id, principal)
        if principal.account_id is None:
            raise ProblemException("AUTHENTICATION_FAILED")
        try:
            record = service.get_patient_medical_record(
                case_id,
                principal.account_id,
            )
        except PatientIntakeError as error:
            raise ProblemException(error.code) from None
        view = _medical_record_view(record)
        response.headers["ETag"] = strong_case_etag(case_id, view.revision)
        return view

    @app.post(
        "/api/v1/patient/cases/{case_id}/critical-assessment",
        response_model=CriticalAssessmentView,
    )
    async def assess_critical_case(
        case_id: str,
        request: Request,
        principal: PatientPrincipal = Depends(_patient_mutation),
        idempotency_key: str | None = Header(
            default=None,
            alias="Idempotency-Key",
        ),
    ) -> CriticalAssessmentView:
        """Run one Critical Agent sufficiency round over the current EMR."""

        _context, service, assembler = _patient_services(request)
        assembler.build_patient_case(case_id, principal)
        if principal.account_id is None:
            raise ProblemException("AUTHENTICATION_FAILED")
        key = require_idempotency_key(idempotency_key)
        # ``llm`` mode performs bounded synchronous provider I/O. Keep it off
        # the ASGI event loop so health checks and unrelated requests remain
        # responsive while a Critical assessment is in flight.
        assessment = await run_in_threadpool(
            service.assess_critical,
            case_id,
            principal.account_id,
            idempotency_key=key,
            request_id=_request_id(request),
        )
        return _critical_assessment_view(assessment)

    @app.get(
        "/api/v1/patient/cases/{case_id}/critical-assessment",
        response_model=CriticalAssessmentView,
    )
    async def get_latest_critical_assessment(
        case_id: str,
        request: Request,
        principal: PatientPrincipal = Depends(_patient_read),
    ) -> CriticalAssessmentView:
        """Return the newest stored sufficiency assessment for the case."""

        _context, service, assembler = _patient_services(request)
        assembler.build_patient_case(case_id, principal)
        if principal.account_id is None:
            raise ProblemException("AUTHENTICATION_FAILED")
        assessment = service.get_latest_critical_assessment(
            case_id, principal.account_id
        )
        if assessment is None:
            raise ProblemException("RESOURCE_NOT_FOUND")
        return _critical_assessment_view(assessment)

    @app.put(
        "/api/v1/patient/cases/{case_id}/clarification",
        response_model=ClarificationExchangeView,
    )
    async def save_clarification(
        case_id: str,
        payload: SaveClarificationRequest,
        request: Request,
        response: Response,
        principal: PatientPrincipal = Depends(_patient_mutation),
        if_match: str | None = Header(default=None, alias="If-Match"),
        idempotency_key: str | None = Header(
            default=None,
            alias="Idempotency-Key",
        ),
    ) -> ClarificationExchangeView:
        """Append one clarification round to the present illness (decision B)."""

        _context, service, assembler = _patient_services(request)
        assembler.build_patient_case(case_id, principal)
        if principal.account_id is None:
            raise ProblemException("AUTHENTICATION_FAILED")
        _set_version_context(
            request,
            case_id=case_id,
            submitted_revision=payload.expected_revision,
        )
        validate_if_match(
            if_match,
            case_id=case_id,
            expected_revision=payload.expected_revision,
        )
        key = require_idempotency_key(idempotency_key)
        answers = [
            ClarificationAnswer(prompt_id=item.prompt_id, value=item.value)
            for item in payload.answers
        ]
        result = service.save_clarification(
            case_id,
            principal.account_id,
            answers,
            payload.expected_revision,
            idempotency_key=key,
            request_id=_request_id(request),
        )
        response.headers["ETag"] = strong_case_etag(case_id, result.case.revision)
        return _clarification_exchange_view(result.exchange)

    @app.put(
        "/api/v1/patient/cases/{case_id}/answers",
        response_model=AnswersView,
    )
    async def save_patient_answers(
        case_id: str,
        payload: SaveAnswersRequest,
        request: Request,
        response: Response,
        principal: PatientPrincipal = Depends(_patient_mutation),
        if_match: str | None = Header(default=None, alias="If-Match"),
        idempotency_key: str | None = Header(
            default=None,
            alias="Idempotency-Key",
        ),
    ) -> AnswersView:
        context, service, assembler = _patient_services(request)
        assembler.build_patient_case(case_id, principal)
        _set_version_context(
            request,
            case_id=case_id,
            submitted_revision=payload.expected_revision,
        )
        validate_if_match(
            if_match,
            case_id=case_id,
            expected_revision=payload.expected_revision,
        )
        key = require_idempotency_key(idempotency_key)
        normalized = [
            Answer(question_id=item.question_id, value=item.value)
            for item in payload.answers
        ]
        case = service.save_answers(
            case_id,
            normalized,
            payload.expected_revision,
            idempotency_key=key,
            request_id=_request_id(request),
        )
        answer_view = assembler.build_patient_answers(case_id, principal)
        response.headers["ETag"] = strong_case_etag(case_id, case.revision)
        return answer_view

    @app.post(
        "/api/v1/patient/cases/{case_id}/submit",
        status_code=status.HTTP_202_ACCEPTED,
        response_model=AnalysisAcceptedView,
    )
    async def submit_patient_case(
        case_id: str,
        payload: SubmitCaseRequest,
        request: Request,
        response: Response,
        principal: PatientPrincipal = Depends(_patient_mutation),
        if_match: str | None = Header(default=None, alias="If-Match"),
        idempotency_key: str | None = Header(
            default=None,
            alias="Idempotency-Key",
        ),
    ) -> AnalysisAcceptedView:
        context, service, assembler = _patient_services(request)
        assembler.build_patient_case(case_id, principal)
        _set_version_context(
            request,
            case_id=case_id,
            submitted_revision=payload.expected_revision,
        )
        validate_if_match(
            if_match,
            case_id=case_id,
            expected_revision=payload.expected_revision,
        )
        key = require_idempotency_key(idempotency_key)
        result = service.submit(
            case_id,
            key,
            expected_revision=payload.expected_revision,
            request_id=_request_id(request),
        )
        if context.worker is None:
            raise ProblemException("WORKER_UNAVAILABLE")
        context.worker.wake()
        case_view = assembler.build_patient_case(case_id, principal)
        job_view = assembler.build_patient_job(result.job.id, principal)
        response.headers["ETag"] = strong_case_etag(case_id, case_view.revision)
        response.headers["Location"] = (
            f"/api/v1/patient/analysis-jobs/{result.job.id}"
        )
        response.headers["Retry-After"] = "1"
        return AnalysisAcceptedView(case=case_view, job=job_view)

    @app.get(
        "/api/v1/patient/analysis-jobs/{job_id}",
        response_model=PatientAnalysisJobView,
    )
    async def get_patient_job(
        job_id: str,
        request: Request,
        principal: PatientPrincipal = Depends(_patient_read),
    ) -> PatientAnalysisJobView:
        _context, _service, assembler = _patient_services(request)
        return assembler.build_patient_job(job_id, principal)

    @app.post(
        "/api/v1/patient/analysis-jobs/{job_id}/retry",
        status_code=status.HTTP_202_ACCEPTED,
        response_model=AnalysisAcceptedView,
    )
    async def retry_patient_job(
        job_id: str,
        payload: RetryAnalysisRequest,
        request: Request,
        response: Response,
        principal: PatientPrincipal = Depends(_patient_mutation),
        if_match: str | None = Header(default=None, alias="If-Match"),
        idempotency_key: str | None = Header(
            default=None,
            alias="Idempotency-Key",
        ),
    ) -> AnalysisAcceptedView:
        context, service, assembler = _patient_services(request)
        assembler.build_patient_job(job_id, principal)
        case_id = assembler.resolve_patient_job_case_id(job_id, principal)
        assembler.build_patient_case(case_id, principal)
        _set_version_context(
            request,
            case_id=case_id,
            submitted_revision=payload.expected_revision,
        )
        validate_if_match(
            if_match,
            case_id=case_id,
            expected_revision=payload.expected_revision,
        )
        key = require_idempotency_key(idempotency_key)
        result = service.retry_analysis(
            case_id,
            key,
            expected_revision=payload.expected_revision,
            expected_job_id=job_id,
            request_id=_request_id(request),
        )
        if context.worker is None:
            raise ProblemException("WORKER_UNAVAILABLE")
        context.worker.wake()
        case_view = assembler.build_patient_case(case_id, principal)
        job_view = assembler.build_patient_job(result.job.id, principal)
        response.headers["ETag"] = strong_case_etag(
            case_id,
            case_view.revision,
        )
        response.headers["Location"] = (
            f"/api/v1/patient/analysis-jobs/{result.job.id}"
        )
        response.headers["Retry-After"] = "1"
        return AnalysisAcceptedView(case=case_view, job=job_view)

    @app.delete(
        "/api/v1/patient/sessions/current",
        status_code=status.HTTP_204_NO_CONTENT,
    )
    async def logout_patient(
        request: Request,
        response: Response,
        principal: PatientPrincipal = Depends(_patient_session_mutation),
    ) -> None:
        context: ApplicationContext = request.app.state.context
        if context.auth_service is None:
            raise ProblemException("AUTHENTICATION_UNAVAILABLE")
        context.auth_service.logout_patient(principal)
        if principal.channel == "web":
            _clear_patient_cookies(response, context.settings)
        return None

    @app.post(
        "/api/v1/doctor/sessions",
        status_code=status.HTTP_201_CREATED,
        response_model=WebDoctorIdentityView | MiniDoctorIdentityView,
    )
    async def login_doctor(
        payload: DoctorLoginRequest,
        request: Request,
        response: Response,
    ) -> WebDoctorIdentityView | MiniDoctorIdentityView:
        context: ApplicationContext = request.app.state.context
        if context.auth_service is None:
            raise ProblemException(
                context.startup_error or "AUTHENTICATION_UNAVAILABLE"
            )
        channel = derive_transport_channel(
            origin=request.headers.get("origin"),
            client_marker=_single_request_header(
                request,
                b"x-gastromas-client",
            ),
            allowed_origins=context.settings.allowed_origins,
        )
        grant = context.auth_service.login_doctor(
            payload.access_code,
            channel=channel,
            rate_limit_key=_login_rate_key(request),
        )
        base = {
            "doctor_id": grant.principal.doctor_id,
            "display_name": grant.principal.display_name,
            "expires_at": grant.principal.expires_at,
        }
        if channel == "mini":
            return MiniDoctorIdentityView(
                **base,
                access_token=grant.access_token.get_secret_value(),
            )
        csrf = grant.csrf_token
        if csrf is None:
            raise ProblemException("INTERNAL_ERROR")
        _set_doctor_web_cookies(
            response,
            context=context,
            access_token=grant.access_token.get_secret_value(),
            csrf_token=csrf.get_secret_value(),
        )
        return WebDoctorIdentityView(**base)

    @app.delete(
        "/api/v1/doctor/sessions/current",
        status_code=status.HTTP_204_NO_CONTENT,
    )
    async def logout_doctor(
        request: Request,
        response: Response,
        principal: DoctorPrincipal = Depends(_doctor_session_mutation),
    ) -> None:
        context: ApplicationContext = request.app.state.context
        if context.auth_service is None:
            raise ProblemException("AUTHENTICATION_UNAVAILABLE")
        context.auth_service.logout_doctor(principal)
        if principal.channel == "web":
            _clear_doctor_cookies(response, context.settings)
        return None

    @app.get(
        "/api/v1/doctor/cases",
        response_model=DoctorQueueView,
    )
    async def get_doctor_queue(
        request: Request,
        principal: DoctorPrincipal = Depends(_doctor_read),
        status_filter: DoctorQueueStatus | None = Query(default=None, alias="status"),
        urgency: DoctorQueueUrgency | None = Query(default=None),
    ) -> DoctorQueueView:
        _context, _service, assembler = _doctor_services(request)
        return assembler.build_doctor_queue(
            principal.doctor_id,
            status=status_filter,
            urgency=urgency,
        )

    @app.get(
        "/api/v1/doctor/cases/{case_id}",
        response_model=DoctorCaseDetailView,
    )
    async def get_doctor_case(
        case_id: str,
        request: Request,
        response: Response,
        principal: DoctorPrincipal = Depends(_doctor_read),
    ) -> DoctorCaseDetailView:
        _context, _service, assembler = _doctor_services(request)
        detail = assembler.build_doctor_case(case_id, principal.doctor_id)
        response.headers["ETag"] = strong_case_etag(
            case_id,
            detail.case.revision,
        )
        return detail

    @app.post(
        "/api/v1/doctor/cases/{case_id}/decline",
        response_model=DoctorQueueView,
    )
    async def decline_doctor_case(
        case_id: str,
        payload: DeclineAssignmentRequest,
        request: Request,
        principal: DoctorPrincipal = Depends(_doctor_mutation),
    ) -> DoctorQueueView:
        context, _service, assembler = _doctor_services(request)
        if context.repository is None:
            raise ProblemException("DATABASE_UNAVAILABLE")
        try:
            context.repository.decline_assignment(
                case_id, doctor_id=principal.doctor_id, reason=payload.reason,
            )
        except RepositoryStateError:
            raise ProblemException("RESOURCE_NOT_FOUND") from None
        return assembler.build_doctor_queue(principal.doctor_id)

    @app.post(
        "/api/v1/doctor/cases/{case_id}/start",
        response_model=DoctorCaseDetailView,
    )
    async def start_doctor_consultation(
        case_id: str,
        payload: StartConsultationRequest,
        request: Request,
        response: Response,
        principal: DoctorPrincipal = Depends(_doctor_mutation),
        if_match: str | None = Header(default=None, alias="If-Match"),
        idempotency_key: str | None = Header(
            default=None,
            alias="Idempotency-Key",
        ),
    ) -> DoctorCaseDetailView:
        _context, service, assembler = _doctor_services(request)
        assembler.build_doctor_case(case_id, principal.doctor_id)
        _set_version_context(
            request,
            case_id=case_id,
            submitted_revision=payload.expected_revision,
        )
        validate_if_match(
            if_match,
            case_id=case_id,
            expected_revision=payload.expected_revision,
        )
        key = require_idempotency_key(idempotency_key)
        case = service.start_consultation(
            case_id,
            principal.doctor_id,
            key,
            expected_revision=payload.expected_revision,
            request_id=_request_id(request),
        )
        detail = assembler.build_doctor_case(case_id, principal.doctor_id)
        response.headers["ETag"] = strong_case_etag(case_id, case.revision)
        return detail

    @app.put(
        "/api/v1/doctor/cases/{case_id}/consultation",
        response_model=DoctorCaseDetailView,
    )
    async def save_doctor_consultation(
        case_id: str,
        payload: SaveConsultationRequest,
        request: Request,
        response: Response,
        principal: DoctorPrincipal = Depends(_doctor_mutation),
        if_match: str | None = Header(default=None, alias="If-Match"),
        idempotency_key: str | None = Header(
            default=None,
            alias="Idempotency-Key",
        ),
    ) -> DoctorCaseDetailView:
        _context, service, assembler = _doctor_services(request)
        assembler.build_doctor_case(case_id, principal.doctor_id)
        _set_version_context(
            request,
            case_id=case_id,
            submitted_revision=payload.expected_revision,
        )
        validate_if_match(
            if_match,
            case_id=case_id,
            expected_revision=payload.expected_revision,
        )
        key = require_idempotency_key(idempotency_key)
        draft = ConsultationDraft(
            doctor_id=principal.doctor_id,
            **payload.draft.model_dump(),
        )
        case = service.save_consultation(
            case_id,
            draft,
            payload.expected_revision,
            idempotency_key=key,
            request_id=_request_id(request),
        )
        detail = assembler.build_doctor_case(case_id, principal.doctor_id)
        response.headers["ETag"] = strong_case_etag(case_id, case.revision)
        return detail

    @app.post(
        "/api/v1/doctor/cases/{case_id}/complete",
        response_model=DoctorCaseDetailView,
    )
    async def complete_doctor_consultation(
        case_id: str,
        payload: CompleteConsultationRequest,
        request: Request,
        response: Response,
        principal: DoctorPrincipal = Depends(_doctor_mutation),
        if_match: str | None = Header(default=None, alias="If-Match"),
        idempotency_key: str | None = Header(
            default=None,
            alias="Idempotency-Key",
        ),
    ) -> DoctorCaseDetailView:
        _context, service, assembler = _doctor_services(request)
        assembler.build_doctor_case(case_id, principal.doctor_id)
        _set_version_context(
            request,
            case_id=case_id,
            submitted_revision=payload.expected_revision,
        )
        validate_if_match(
            if_match,
            case_id=case_id,
            expected_revision=payload.expected_revision,
        )
        key = require_idempotency_key(idempotency_key)
        draft = ConsultationDraft(
            doctor_id=principal.doctor_id,
            **payload.final_draft.model_dump(),
        )
        case = service.complete(
            case_id,
            draft,
            payload.expected_revision,
            key,
            request_id=_request_id(request),
        )
        detail = assembler.build_doctor_case(case_id, principal.doctor_id)
        response.headers["ETag"] = strong_case_etag(case_id, case.revision)
        return detail

    @app.post(
        "/api/v1/doctor/cases/{case_id}/revisions",
        status_code=status.HTTP_201_CREATED,
        response_model=RevisionView,
    )
    async def revise_doctor_consultation(
        case_id: str,
        payload: CreateRevisionRequest,
        request: Request,
        response: Response,
        principal: DoctorPrincipal = Depends(_doctor_mutation),
        if_match: str | None = Header(default=None, alias="If-Match"),
        idempotency_key: str | None = Header(
            default=None,
            alias="Idempotency-Key",
        ),
    ) -> RevisionView:
        _context, service, assembler = _doctor_services(request)
        assembler.build_doctor_case(case_id, principal.doctor_id)
        _set_version_context(
            request,
            case_id=case_id,
            submitted_revision=payload.expected_revision,
        )
        validate_if_match(
            if_match,
            case_id=case_id,
            expected_revision=payload.expected_revision,
        )
        key = require_idempotency_key(idempotency_key)
        record = service.revise(
            case_id,
            field=payload.field,
            next_value=payload.next_value,
            reason=payload.reason,
            actor=principal.doctor_id,
            expected_revision=payload.expected_revision,
            idempotency_key=key,
            request_id=_request_id(request),
        )
        detail = assembler.build_doctor_case(case_id, principal.doctor_id)
        safe = next((item for item in detail.revisions if item.id == record.id), None)
        if safe is None:
            raise ProblemException("INTERNAL_ERROR")
        response.headers["ETag"] = strong_case_etag(
            case_id,
            detail.case.revision,
        )
        response.headers["Location"] = (
            f"/api/v1/doctor/cases/{case_id}/revisions/{record.id}"
        )
        return safe

    @app.post(
        "/api/v1/doctor/cases/{case_id}/feedback",
        status_code=status.HTTP_201_CREATED,
        response_model=FeedbackView,
    )
    async def create_doctor_feedback(
        case_id: str,
        payload: CreateFeedbackRequest,
        request: Request,
        response: Response,
        principal: DoctorPrincipal = Depends(_doctor_mutation),
        if_match: str | None = Header(default=None, alias="If-Match"),
        idempotency_key: str | None = Header(
            default=None,
            alias="Idempotency-Key",
        ),
    ) -> FeedbackView:
        _context, service, assembler = _doctor_services(request)
        assembler.build_doctor_case(case_id, principal.doctor_id)
        _set_version_context(
            request,
            case_id=case_id,
            submitted_revision=payload.expected_revision,
        )
        validate_if_match(
            if_match,
            case_id=case_id,
            expected_revision=payload.expected_revision,
        )
        key = require_idempotency_key(idempotency_key)
        record = service.feedback(
            case_id,
            category=payload.category,
            target=payload.target,
            comment=payload.comment,
            doctor_id=principal.doctor_id,
            expected_revision=payload.expected_revision,
            idempotency_key=key,
            request_id=_request_id(request),
        )
        detail = assembler.build_doctor_case(case_id, principal.doctor_id)
        response.headers["ETag"] = strong_case_etag(
            case_id,
            detail.case.revision,
        )
        response.headers["Location"] = (
            f"/api/v1/doctor/cases/{case_id}/feedback/{record.id}"
        )
        return FeedbackView(
            id=record.id,
            category=record.category,
            target=record.target,
            comment=record.comment,
            created_at=record.created_at,
            revision=detail.case.revision,
        )

    app.add_middleware(
        ProblemCORSMiddleware,
        allow_origins=list(selected_settings.allowed_origins),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Idempotency-Key",
            "If-Match",
            "X-CSRF-Token",
            "X-GastroMAS-Client",
            "X-Request-Id",
        ],
        expose_headers=["ETag", "Location", "Retry-After", "X-Request-Id"],
        max_age=600,
    )
    app.add_middleware(
        ApiBoundaryMiddleware,
        max_body_bytes=selected_settings.max_request_body_bytes,
        max_speech_body_bytes=speech_request_body_limit,
    )
    return app


app = create_app()
