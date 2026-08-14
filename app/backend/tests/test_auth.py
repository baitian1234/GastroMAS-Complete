from __future__ import annotations

import hmac
import hashlib
import json
import logging
import re
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from pydantic import SecretStr

import gastromas_api.auth as auth_module
from gastromas_api.auth import (
    AuthError,
    AuthService,
    DoctorPrincipal,
    LoginRateLimiter,
    OpaqueTokenHasher,
    PatientPrincipal,
    authorize_patient_case,
    validate_csrf,
)
from gastromas_api.repository import Repository


SESSION_SECRET = SecretStr("session-pepper-" + "s" * 64)
DOCTOR_ACCESS_CODE = "doctor-access-" + "d" * 32
REPLAY_CREDENTIAL = "An0nCreate_7JmQ2vL9xP4sT8wK5cR1dF6gH3bN0zY"
ALLOWED_ORIGIN = "https://clinic.example"


class MutableClock:
    def __init__(self) -> None:
        self.current = datetime(2026, 7, 12, 8, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.current

    def advance(self, **kwargs: float) -> None:
        self.current += timedelta(**kwargs)


@pytest.fixture
def repository(tmp_path: Path) -> Repository:
    return Repository(tmp_path / "auth.sqlite3")


@pytest.fixture
def clock() -> MutableClock:
    return MutableClock()


@pytest.fixture
def limiter(clock: MutableClock) -> LoginRateLimiter:
    return LoginRateLimiter(
        max_attempts=2,
        window=timedelta(minutes=1),
        max_entries=3,
        clock=clock,
    )


@pytest.fixture
def auth(
    repository: Repository,
    clock: MutableClock,
    limiter: LoginRateLimiter,
) -> AuthService:
    return AuthService(
        repository,
        session_secret=SESSION_SECRET,
        patient_session_ttl=timedelta(minutes=30),
        doctor_session_ttl=timedelta(minutes=15),
        doctor_id="doctor-primary",
        doctor_display_name="接诊医生",
        doctor_access_code=SecretStr(DOCTOR_ACCESS_CODE),
        allowed_origins=(ALLOWED_ORIGIN,),
        login_rate_limiter=limiter,
        clock=clock,
    )


def issue_patient(
    auth: AuthService,
    repository: Repository,
    *,
    channel: str,
    replay_credential: str | None = None,
):
    now = auth._now()
    with repository.transaction() as connection:
        case = repository.create_case(source=channel, connection=connection)
        credential = replay_credential or f"Replay_{case.id}"
        payload_hash = hashlib.sha256(
            json.dumps(
                {"source": channel},
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
        ).hexdigest()
        connection.execute(
            """INSERT INTO idempotency_records(
                actor, operation, resource_id, idempotency_key, payload_hash,
                response_type, response_ref, response_revision,
                created_at, expires_at
            ) VALUES ('patient', 'create_case', 'new', ?, ?, 'case', ?, 0, ?, ?)""",
            (
                credential,
                payload_hash,
                case.id,
                now.isoformat(),
                (now + timedelta(hours=24)).isoformat(),
            ),
        )
    grant = auth.issue_patient_session(
        case.id,
        channel=channel,
        replay_credential=credential,
    )
    return case, grant


def raw(secret: SecretStr) -> str:
    return secret.get_secret_value()


def install_interleaving_touch(
    monkeypatch: pytest.MonkeyPatch,
    repository: Repository,
    clock: MutableClock,
    *,
    table: str,
    session_id: str,
) -> None:
    original_transaction = repository.transaction

    @contextmanager
    def transaction_with_newer_touch():
        with original_transaction() as connection:
            clock.advance(seconds=1)
            connection.execute(
                f"UPDATE {table} SET last_seen_at = ? WHERE id = ?",
                (clock.current.isoformat(), session_id),
            )
            yield connection

    monkeypatch.setattr(repository, "transaction", transaction_with_newer_touch)


def test_opaque_tokens_are_urlsafe_secret_masked_and_never_persisted(
    auth: AuthService,
    repository: Repository,
) -> None:
    case, grant = issue_patient(auth, repository, channel="web")
    access_token = raw(grant.access_token)
    assert grant.csrf_token is not None
    csrf_token = raw(grant.csrf_token)

    assert len(access_token) >= 43
    assert len(csrf_token) >= 43
    assert re.fullmatch(r"[A-Za-z0-9_-]+", access_token)
    assert re.fullmatch(r"[A-Za-z0-9_-]+", csrf_token)
    assert access_token not in repr(grant)
    assert csrf_token not in repr(grant)
    assert access_token not in grant.model_dump_json()
    assert csrf_token not in grant.model_dump_json()
    for database_file in repository.path.parent.glob(f"{repository.path.name}*"):
        persisted = database_file.read_bytes()
        assert access_token.encode() not in persisted
        assert csrf_token.encode() not in persisted

    stored = repository.get_patient_session(grant.principal.session_id)
    assert stored is not None
    assert stored.case_id == case.id
    assert stored.token_hash == auth.patient_token_hash(access_token)
    assert stored.csrf_hash == auth.patient_csrf_hash(csrf_token)
    assert len(stored.token_hash) == 64
    assert len(stored.csrf_hash or "") == 64


def test_hmac_domains_separate_patient_doctor_access_and_csrf(
    auth: AuthService,
) -> None:
    token = "same-opaque-value-" + "x" * 32
    digests = {
        auth.patient_token_hash(token),
        auth.patient_csrf_hash(token),
        auth.doctor_token_hash(token),
        auth.doctor_csrf_hash(token),
    }

    assert len(digests) == 4
    assert all(re.fullmatch(r"[0-9a-f]{64}", digest) for digest in digests)


def test_anonymous_create_replay_requires_entropy_and_issues_fresh_session(
    auth: AuthService,
    repository: Repository,
) -> None:
    case, first = issue_patient(
        auth,
        repository,
        channel="mini",
        replay_credential=REPLAY_CREDENTIAL,
    )
    second = auth.issue_patient_session(
        case.id,
        channel="mini",
        replay_credential=REPLAY_CREDENTIAL,
    )

    assert raw(first.access_token) != raw(second.access_token)
    assert first.principal.session_id != second.principal.session_id
    assert first.principal.case_id == second.principal.case_id == case.id
    with repository.connect() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM patient_sessions WHERE case_id = ?",
            (case.id,),
        ).fetchone()[0] == 2
        stored_values = " ".join(
            str(value)
            for row in connection.execute(
                "SELECT * FROM patient_sessions WHERE case_id = ?",
                (case.id,),
            )
            for value in row
        )
    assert raw(first.access_token) not in stored_values
    assert raw(second.access_token) not in stored_values

    with pytest.raises(AuthError, match="IDEMPOTENCY_KEY_REQUIRED"):
        auth.issue_patient_session(
            case.id,
            channel="mini",
            replay_credential="too-short",
        )


def test_unrelated_high_entropy_key_cannot_mint_session_for_known_case(
    auth: AuthService,
    repository: Repository,
) -> None:
    case, issued = issue_patient(
        auth,
        repository,
        channel="mini",
        replay_credential=REPLAY_CREDENTIAL,
    )
    auth.logout_patient(issued.principal)
    repository.purge_sessions(as_of=auth._now())
    unrelated = "Unrelated_9KmR4xT1wP7sV2cF8gH5bN0jL6qD3zY"

    with pytest.raises(AuthError, match="RESOURCE_NOT_FOUND"):
        auth.issue_patient_session(
            case.id,
            channel="mini",
            replay_credential=unrelated,
        )

    with repository.connect() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM patient_sessions WHERE case_id = ?",
            (case.id,),
        ).fetchone()[0] == 0


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("actor", "doctor"),
        ("operation", "submit"),
        ("resource_id", "different"),
        ("idempotency_key", "Different_5QrT8mV2xL9cF4gH7bN1jK6sP3wD0zY"),
        ("payload_hash", "0" * 64),
        ("response_type", "job"),
        ("response_ref", "00000000-0000-4000-8000-000000000000"),
        ("expires_at", "2026-07-12T07:59:59+00:00"),
    ],
)
def test_replay_binding_fields_and_expiry_fail_without_case_enumeration(
    auth: AuthService,
    repository: Repository,
    column: str,
    value: str,
) -> None:
    case, issued = issue_patient(
        auth,
        repository,
        channel="web",
        replay_credential=REPLAY_CREDENTIAL,
    )
    auth.logout_patient(issued.principal)
    repository.purge_sessions(as_of=auth._now())
    with repository.transaction() as connection:
        connection.execute(
            f"UPDATE idempotency_records SET {column} = ? WHERE response_ref = ?",
            (value, case.id),
        )

    with pytest.raises(AuthError, match="RESOURCE_NOT_FOUND"):
        auth.issue_patient_session(
            case.id,
            channel="web",
            replay_credential=REPLAY_CREDENTIAL,
        )


def test_replay_source_cannot_cross_web_and_mini_channels(
    auth: AuthService,
    repository: Repository,
) -> None:
    case, issued = issue_patient(
        auth,
        repository,
        channel="web",
        replay_credential=REPLAY_CREDENTIAL,
    )
    auth.logout_patient(issued.principal)

    with pytest.raises(AuthError, match="RESOURCE_NOT_FOUND"):
        auth.issue_patient_session(
            case.id,
            channel="mini",
            replay_credential=REPLAY_CREDENTIAL,
        )


def test_web_patient_mutation_requires_cookie_header_hash_and_exact_origin(
    auth: AuthService,
    repository: Repository,
) -> None:
    case, grant = issue_patient(auth, repository, channel="web")
    access_token = raw(grant.access_token)
    assert grant.csrf_token is not None
    csrf_token = raw(grant.csrf_token)

    read_principal = auth.authenticate_patient(cookie_token=access_token)
    mutation_principal = auth.authenticate_patient(
        cookie_token=access_token,
        mutation=True,
        csrf_header=csrf_token,
        csrf_cookie=csrf_token,
        origin=ALLOWED_ORIGIN,
    )
    assert read_principal.case_id == mutation_principal.case_id == case.id

    invalid_inputs = (
        {"csrf_header": None, "csrf_cookie": csrf_token, "origin": ALLOWED_ORIGIN},
        {"csrf_header": csrf_token, "csrf_cookie": None, "origin": ALLOWED_ORIGIN},
        {"csrf_header": "wrong", "csrf_cookie": csrf_token, "origin": ALLOWED_ORIGIN},
        {
            "csrf_header": csrf_token,
            "csrf_cookie": csrf_token,
            "origin": f"{ALLOWED_ORIGIN}/",
        },
        {"csrf_header": csrf_token, "csrf_cookie": csrf_token, "origin": None},
    )
    for inputs in invalid_inputs:
        with pytest.raises(AuthError, match="CSRF_VALIDATION_FAILED"):
            auth.authenticate_patient(
                cookie_token=access_token,
                mutation=True,
                **inputs,
            )


def test_validate_csrf_is_pure_and_uses_constant_time_digest_match(
    auth: AuthService,
) -> None:
    token = "csrf-value-" + "c" * 32
    expected = auth.patient_csrf_hash(token)

    assert validate_csrf(
        header_token=token,
        cookie_token=token,
        origin=ALLOWED_ORIGIN,
        allowed_origins=(ALLOWED_ORIGIN,),
        stored_hash=expected,
        digest_token=auth.patient_csrf_hash,
    ) is None
    with pytest.raises(AuthError, match="CSRF_VALIDATION_FAILED"):
        validate_csrf(
            header_token=token,
            cookie_token=token,
            origin="https://evil.example",
            allowed_origins=(ALLOWED_ORIGIN,),
            stored_hash=expected,
            digest_token=auth.patient_csrf_hash,
        )


def test_mini_bearer_skips_csrf_but_channel_and_credential_ambiguity_fail_closed(
    auth: AuthService,
    repository: Repository,
) -> None:
    case, mini = issue_patient(auth, repository, channel="mini")
    mini_token = raw(mini.access_token)
    assert mini.csrf_token is None
    assert auth.authenticate_patient(
        bearer_token=mini_token,
        mutation=True,
    ).case_id == case.id

    with pytest.raises(AuthError, match="AUTHENTICATION_FAILED"):
        auth.authenticate_patient(cookie_token=mini_token)
    with pytest.raises(AuthError, match="AUTHENTICATION_FAILED"):
        auth.authenticate_patient(
            cookie_token=mini_token,
            bearer_token=mini_token,
        )

    _, web = issue_patient(auth, repository, channel="web")
    with pytest.raises(AuthError, match="AUTHENTICATION_FAILED"):
        auth.authenticate_patient(bearer_token=raw(web.access_token))


def test_patient_scope_and_patient_doctor_roles_are_not_interchangeable(
    auth: AuthService,
    repository: Repository,
) -> None:
    first_case, patient = issue_patient(auth, repository, channel="mini")
    second_case = repository.create_case(source="mini")
    patient_principal = auth.authenticate_patient(
        bearer_token=raw(patient.access_token)
    )
    assert isinstance(patient_principal, PatientPrincipal)
    assert authorize_patient_case(patient_principal, first_case.id) is None
    with pytest.raises(AuthError, match="RESOURCE_NOT_FOUND"):
        authorize_patient_case(patient_principal, second_case.id)
    for malformed in ("not-a-uuid", "病例", chr(0xD800)):
        with pytest.raises(AuthError, match="RESOURCE_NOT_FOUND"):
            authorize_patient_case(patient_principal, malformed)

    doctor = auth.login_doctor(
        DOCTOR_ACCESS_CODE,
        channel="mini",
        rate_limit_key="role-check",
    )
    doctor_principal = auth.authenticate_doctor(
        bearer_token=raw(doctor.access_token),
        mutation=True,
    )
    assert isinstance(doctor_principal, DoctorPrincipal)
    assert doctor_principal.doctor_id == "doctor-primary"
    assert doctor_principal.display_name == "接诊医生"

    with pytest.raises(AuthError, match="AUTHENTICATION_FAILED"):
        auth.authenticate_doctor(bearer_token=raw(patient.access_token))
    with pytest.raises(AuthError, match="AUTHENTICATION_FAILED"):
        auth.authenticate_patient(bearer_token=raw(doctor.access_token))


def test_last_seen_expiry_revocation_logout_and_purge(
    auth: AuthService,
    repository: Repository,
    clock: MutableClock,
) -> None:
    _, active = issue_patient(auth, repository, channel="mini")
    clock.advance(minutes=5)
    principal = auth.authenticate_patient(bearer_token=raw(active.access_token))
    stored = repository.get_patient_session(principal.session_id)
    assert stored is not None and stored.last_seen_at == clock.current

    auth.logout_patient(principal)
    with pytest.raises(AuthError, match="AUTHENTICATION_FAILED"):
        auth.authenticate_patient(bearer_token=raw(active.access_token))

    _, expiring = issue_patient(auth, repository, channel="mini")
    clock.advance(minutes=31)
    with pytest.raises(AuthError, match="AUTHENTICATION_FAILED"):
        auth.authenticate_patient(bearer_token=raw(expiring.access_token))

    assert repository.purge_sessions(as_of=clock.current) >= 2
    assert repository.get_patient_session(expiring.principal.session_id) is None


@pytest.mark.parametrize("role", ["patient", "doctor"])
def test_authentication_samples_clock_after_transaction_lock(
    auth: AuthService,
    repository: Repository,
    clock: MutableClock,
    monkeypatch: pytest.MonkeyPatch,
    role: str,
) -> None:
    if role == "patient":
        _, grant = issue_patient(auth, repository, channel="mini")
        authenticate = lambda: auth.authenticate_patient(
            bearer_token=raw(grant.access_token)
        )
        table = "patient_sessions"
    else:
        grant = auth.login_doctor(
            DOCTOR_ACCESS_CODE,
            channel="mini",
            rate_limit_key="doctor-auth-race",
        )
        authenticate = lambda: auth.authenticate_doctor(
            bearer_token=raw(grant.access_token)
        )
        table = "doctor_sessions"
    clock.advance(seconds=1)
    install_interleaving_touch(
        monkeypatch,
        repository,
        clock,
        table=table,
        session_id=grant.principal.session_id,
    )

    principal = authenticate()

    assert principal.session_id == grant.principal.session_id


@pytest.mark.parametrize("role", ["patient", "doctor"])
def test_logout_samples_clock_after_transaction_lock_and_cannot_fail_open(
    auth: AuthService,
    repository: Repository,
    clock: MutableClock,
    monkeypatch: pytest.MonkeyPatch,
    role: str,
) -> None:
    if role == "patient":
        _, grant = issue_patient(auth, repository, channel="mini")
        principal = auth.authenticate_patient(
            bearer_token=raw(grant.access_token)
        )
        logout = lambda: auth.logout_patient(principal)
        load = lambda: repository.get_patient_session(principal.session_id)
        table = "patient_sessions"
    else:
        grant = auth.login_doctor(
            DOCTOR_ACCESS_CODE,
            channel="mini",
            rate_limit_key="doctor-logout-race",
        )
        principal = auth.authenticate_doctor(
            bearer_token=raw(grant.access_token)
        )
        logout = lambda: auth.logout_doctor(principal)
        load = lambda: repository.get_doctor_session(principal.session_id)
        table = "doctor_sessions"
    clock.advance(seconds=1)
    install_interleaving_touch(
        monkeypatch,
        repository,
        clock,
        table=table,
        session_id=principal.session_id,
    )

    logout()

    record = load()
    assert record is not None
    assert record.revoked_at == clock.current
    assert record.last_seen_at <= record.revoked_at


@pytest.mark.parametrize("role", ["patient", "doctor"])
def test_clock_rollback_preserves_live_auth_and_cannot_make_logout_fail_open(
    auth: AuthService,
    repository: Repository,
    clock: MutableClock,
    role: str,
) -> None:
    if role == "patient":
        _, grant = issue_patient(auth, repository, channel="mini")
        authenticate = lambda: auth.authenticate_patient(
            bearer_token=raw(grant.access_token)
        )
        logout = auth.logout_patient
        load = lambda: repository.get_patient_session(grant.principal.session_id)
    else:
        grant = auth.login_doctor(
            DOCTOR_ACCESS_CODE,
            channel="mini",
            rate_limit_key="doctor-clock-rollback",
        )
        authenticate = lambda: auth.authenticate_doctor(
            bearer_token=raw(grant.access_token)
        )
        logout = auth.logout_doctor
        load = lambda: repository.get_doctor_session(grant.principal.session_id)
    clock.advance(minutes=5)
    principal = authenticate()
    before = load()
    assert before is not None and before.last_seen_at == clock.current
    clock.advance(seconds=-1)

    principal = authenticate()
    after_auth = load()
    assert after_auth is not None
    assert after_auth.last_seen_at == before.last_seen_at

    logout(principal)
    revoked = load()
    assert revoked is not None
    assert revoked.revoked_at == revoked.last_seen_at == before.last_seen_at


def test_doctor_logout_revokes_session(
    auth: AuthService,
) -> None:
    grant = auth.login_doctor(
        DOCTOR_ACCESS_CODE,
        channel="web",
        rate_limit_key="doctor-logout",
    )
    assert grant.csrf_token is not None
    principal = auth.authenticate_doctor(cookie_token=raw(grant.access_token))

    auth.logout_doctor(principal)

    with pytest.raises(AuthError, match="AUTHENTICATION_FAILED"):
        auth.authenticate_doctor(cookie_token=raw(grant.access_token))


def test_web_doctor_mutation_requires_its_own_csrf_domain(
    auth: AuthService,
) -> None:
    grant = auth.login_doctor(
        DOCTOR_ACCESS_CODE,
        channel="web",
        rate_limit_key="doctor-csrf",
    )
    assert grant.csrf_token is not None
    csrf_token = raw(grant.csrf_token)
    principal = auth.authenticate_doctor(
        cookie_token=raw(grant.access_token),
        mutation=True,
        csrf_header=csrf_token,
        csrf_cookie=csrf_token,
        origin=ALLOWED_ORIGIN,
    )
    assert principal.doctor_id == "doctor-primary"

    patient_domain_hash = auth.patient_csrf_hash(csrf_token)
    with auth.repository.transaction() as connection:
        connection.execute(
            "UPDATE doctor_sessions SET csrf_hash = ? WHERE id = ?",
            (patient_domain_hash, principal.session_id),
        )
    with pytest.raises(AuthError, match="CSRF_VALIDATION_FAILED"):
        auth.authenticate_doctor(
            cookie_token=raw(grant.access_token),
            mutation=True,
            csrf_header=csrf_token,
            csrf_cookie=csrf_token,
            origin=ALLOWED_ORIGIN,
        )


def test_access_code_comparison_uses_constant_time_fixed_size_digests(
    repository: Repository,
    clock: MutableClock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    comparisons: list[tuple[object, object]] = []
    real_compare = hmac.compare_digest

    def recording_compare(left: object, right: object) -> bool:
        comparisons.append((left, right))
        return real_compare(left, right)  # type: ignore[arg-type]

    monkeypatch.setattr(auth_module.hmac, "compare_digest", recording_compare)
    service = AuthService(
        repository,
        session_secret=SESSION_SECRET,
        patient_session_ttl=timedelta(minutes=30),
        doctor_session_ttl=timedelta(minutes=15),
        doctor_id="doctor-primary",
        doctor_display_name="接诊医生",
        doctor_access_code=SecretStr(DOCTOR_ACCESS_CODE),
        allowed_origins=(ALLOWED_ORIGIN,),
        login_rate_limiter=LoginRateLimiter(
            max_attempts=5,
            window=timedelta(minutes=1),
            max_entries=10,
            clock=clock,
        ),
        clock=clock,
    )

    with pytest.raises(AuthError, match="AUTHENTICATION_FAILED"):
        service.login_doctor(
            "wrong-code-with-different-length",
            channel="mini",
            rate_limit_key="constant-time",
        )

    assert any(
        isinstance(left, bytes)
        and isinstance(right, bytes)
        and len(left) == len(right) == 32
        for left, right in comparisons
    )


def test_unknown_well_formed_session_uses_fixed_size_digest_comparison(
    auth: AuthService,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    comparisons: list[tuple[object, object]] = []
    real_compare = hmac.compare_digest

    def recording_compare(left: object, right: object) -> bool:
        comparisons.append((left, right))
        return real_compare(left, right)  # type: ignore[arg-type]

    monkeypatch.setattr(auth_module.hmac, "compare_digest", recording_compare)

    with pytest.raises(AuthError, match="AUTHENTICATION_FAILED"):
        auth.authenticate_patient(bearer_token="A" * 43)

    assert any(
        isinstance(left, str)
        and isinstance(right, str)
        and len(left) == len(right) == 64
        for left, right in comparisons
    )


def test_login_rate_limiter_is_bounded_resets_and_expires(
    auth: AuthService,
    limiter: LoginRateLimiter,
    clock: MutableClock,
) -> None:
    for attempt in ("wrong-1", "wrong-2"):
        with pytest.raises(AuthError, match="AUTHENTICATION_FAILED"):
            auth.login_doctor(
                attempt,
                channel="mini",
                rate_limit_key="limited-client",
            )
    with pytest.raises(AuthError, match="RATE_LIMITED") as limited:
        auth.login_doctor(
            DOCTOR_ACCESS_CODE,
            channel="mini",
            rate_limit_key="limited-client",
        )
    assert limited.value.retry_after_seconds is not None

    clock.advance(minutes=2)
    grant = auth.login_doctor(
        DOCTOR_ACCESS_CODE,
        channel="mini",
        rate_limit_key="limited-client",
    )
    assert raw(grant.access_token)
    assert limiter.attempts_for("limited-client") == 0

    for index in range(10):
        with pytest.raises(AuthError):
            auth.login_doctor(
                "wrong",
                channel="mini",
                rate_limit_key=f"client-{index}",
            )
    assert limiter.entry_count <= limiter.max_entries == 3


def test_rate_limit_key_churn_cannot_evict_a_live_blocked_bucket(
    repository: Repository,
    clock: MutableClock,
) -> None:
    limiter = LoginRateLimiter(
        max_attempts=2,
        window=timedelta(minutes=5),
        max_entries=2,
        clock=clock,
    )
    service = AuthService(
        repository,
        session_secret=SESSION_SECRET,
        patient_session_ttl=timedelta(minutes=30),
        doctor_session_ttl=timedelta(minutes=15),
        doctor_id="doctor-primary",
        doctor_display_name="接诊医生",
        doctor_access_code=SecretStr(DOCTOR_ACCESS_CODE),
        allowed_origins=(ALLOWED_ORIGIN,),
        login_rate_limiter=limiter,
        clock=clock,
    )
    for wrong in ("wrong-one", "wrong-two"):
        with pytest.raises(AuthError, match="AUTHENTICATION_FAILED"):
            service.login_doctor(
                wrong,
                channel="mini",
                rate_limit_key="victim-client",
            )
    with pytest.raises(AuthError):
        service.login_doctor(
            "wrong",
            channel="mini",
            rate_limit_key="churn-one",
        )
    with pytest.raises(AuthError, match="RATE_LIMITED"):
        service.login_doctor(
            "wrong",
            channel="mini",
            rate_limit_key="churn-two",
        )

    with pytest.raises(AuthError, match="RATE_LIMITED"):
        service.login_doctor(
            DOCTOR_ACCESS_CODE,
            channel="mini",
            rate_limit_key="victim-client",
        )
    assert limiter.attempts_for("victim-client") == 2
    assert limiter.entry_count == limiter.max_entries == 2


def test_capacity_retry_after_waits_until_a_whole_bucket_can_expire(
    clock: MutableClock,
) -> None:
    limiter = LoginRateLimiter(
        max_attempts=2,
        window=timedelta(minutes=1),
        max_entries=1,
        clock=clock,
    )
    limiter.check("existing-client")
    clock.advance(seconds=30)
    limiter.check("existing-client")

    with pytest.raises(AuthError, match="RATE_LIMITED") as limited:
        limiter.check("new-client")

    assert limited.value.retry_after_seconds == 60


def test_authentication_errors_reprs_and_logs_never_contain_secrets(
    auth: AuthService,
    repository: Repository,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _, grant = issue_patient(auth, repository, channel="mini")
    access_token = raw(grant.access_token)
    caplog.clear()

    with pytest.raises(AuthError) as exc_info:
        auth.authenticate_doctor(bearer_token=access_token)

    captured = " ".join(record.getMessage() for record in caplog.records)
    rendered = f"{exc_info.value!s} {exc_info.value!r} {grant!r} {auth!r}"
    assert access_token not in captured
    assert access_token not in rendered
    assert DOCTOR_ACCESS_CODE not in captured
    assert DOCTOR_ACCESS_CODE not in rendered
    assert str(exc_info.value) == "AUTHENTICATION_FAILED"


def test_missing_or_malformed_credentials_share_fixed_errors(
    auth: AuthService,
    repository: Repository,
) -> None:
    with pytest.raises(AuthError, match="AUTHENTICATION_REQUIRED"):
        auth.authenticate_patient()
    with pytest.raises(AuthError, match="AUTHENTICATION_FAILED"):
        auth.authenticate_patient(bearer_token="malformed")
    with pytest.raises(AuthError, match="AUTHENTICATION_REQUIRED"):
        auth.authenticate_doctor()
    case = repository.create_case(source="web")
    with pytest.raises(AuthError, match="AUTHENTICATION_FAILED"):
        auth.issue_patient_session(
            case.id,
            channel=[],  # type: ignore[arg-type]
            replay_credential=REPLAY_CREDENTIAL,
        )
    with pytest.raises(AuthError, match="AUTHENTICATION_FAILED"):
        auth.login_doctor(
            [],  # type: ignore[arg-type]
            channel="mini",
            rate_limit_key="malformed-code",
        )


def test_every_access_and_csrf_credential_uses_token_urlsafe_32(
    auth: AuthService,
    repository: Repository,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[int] = []

    def deterministic_token_urlsafe(size: int) -> str:
        calls.append(size)
        return f"T{len(calls):02d}" + "A" * 40

    monkeypatch.setattr(
        auth_module.secrets,
        "token_urlsafe",
        deterministic_token_urlsafe,
    )

    _, patient = issue_patient(auth, repository, channel="web")
    doctor = auth.login_doctor(
        DOCTOR_ACCESS_CODE,
        channel="web",
        rate_limit_key="token-generator-spy",
    )

    assert calls == [32, 32, 32, 32]
    assert patient.csrf_token is not None
    assert doctor.csrf_token is not None
    assert len(raw(patient.access_token)) == 43
    assert len(raw(patient.csrf_token)) == 43
    assert len(raw(doctor.access_token)) == 43
    assert len(raw(doctor.csrf_token)) == 43


def test_hmac_known_answer_depends_on_secret_and_exact_domain() -> None:
    token = "opaque-test-token"
    first = OpaqueTokenHasher(SecretStr("k" * 64))
    second = OpaqueTokenHasher(SecretStr("z" * 64))

    digest = first.digest("patient/access", token)

    assert digest == "dd6a502fe7bf8fa1fde40a1c82811f61162e683fdcd2408412e754a2803811b3"
    assert second.digest("patient/access", token) != digest
    assert first.digest("doctor/access", token) != digest


@pytest.mark.parametrize("role", ["patient", "doctor"])
def test_valid_but_unequal_csrf_values_use_compare_digest_for_both_roles(
    auth: AuthService,
    repository: Repository,
    monkeypatch: pytest.MonkeyPatch,
    role: str,
) -> None:
    if role == "patient":
        _, grant = issue_patient(auth, repository, channel="web")
        authenticate = lambda header, cookie: auth.authenticate_patient(
            cookie_token=raw(grant.access_token),
            mutation=True,
            csrf_header=header,
            csrf_cookie=cookie,
            origin=ALLOWED_ORIGIN,
        )
    else:
        grant = auth.login_doctor(
            DOCTOR_ACCESS_CODE,
            channel="web",
            rate_limit_key="doctor-unequal-csrf",
        )
        authenticate = lambda header, cookie: auth.authenticate_doctor(
            cookie_token=raw(grant.access_token),
            mutation=True,
            csrf_header=header,
            csrf_cookie=cookie,
            origin=ALLOWED_ORIGIN,
        )
    assert grant.csrf_token is not None
    csrf_token = raw(grant.csrf_token)
    other_token = ("A" if csrf_token[0] != "A" else "B") + csrf_token[1:]
    comparisons: list[tuple[object, object]] = []
    real_compare = hmac.compare_digest

    def recording_compare(left: object, right: object) -> bool:
        comparisons.append((left, right))
        return real_compare(left, right)  # type: ignore[arg-type]

    monkeypatch.setattr(auth_module.hmac, "compare_digest", recording_compare)

    with pytest.raises(AuthError, match="CSRF_VALIDATION_FAILED"):
        authenticate(csrf_token, other_token)

    assert (csrf_token, other_token) in comparisons
    assert any(
        isinstance(left, str)
        and isinstance(right, str)
        and len(left) == len(right) == 64
        for left, right in comparisons
    )


def test_debug_full_auth_flow_never_logs_secrets_in_message_or_args(
    auth: AuthService,
    repository: Repository,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    caplog.clear()
    _, patient = issue_patient(auth, repository, channel="web")
    assert patient.csrf_token is not None
    patient_access = raw(patient.access_token)
    patient_csrf = raw(patient.csrf_token)
    patient_principal = auth.authenticate_patient(
        cookie_token=patient_access,
        mutation=True,
        csrf_header=patient_csrf,
        csrf_cookie=patient_csrf,
        origin=ALLOWED_ORIGIN,
    )
    auth.logout_patient(patient_principal)
    doctor = auth.login_doctor(
        DOCTOR_ACCESS_CODE,
        channel="mini",
        rate_limit_key="debug-log-flow",
    )
    doctor_access = raw(doctor.access_token)
    doctor_principal = auth.authenticate_doctor(
        bearer_token=doctor_access,
        mutation=True,
    )
    auth.logout_doctor(doctor_principal)

    secrets_to_hide = (
        patient_access,
        patient_csrf,
        doctor_access,
        DOCTOR_ACCESS_CODE,
        REPLAY_CREDENTIAL,
        SESSION_SECRET.get_secret_value(),
    )
    rendered_records = "\n".join(
        f"{record.name} {record.getMessage()} args={record.args!r}"
        for record in caplog.records
    )
    assert all(secret not in rendered_records for secret in secrets_to_hide)


def test_expired_doctor_auth_does_not_touch_last_seen_and_purge_removes_it(
    auth: AuthService,
    repository: Repository,
    clock: MutableClock,
) -> None:
    grant = auth.login_doctor(
        DOCTOR_ACCESS_CODE,
        channel="mini",
        rate_limit_key="expired-doctor",
    )
    before = repository.get_doctor_session(grant.principal.session_id)
    assert before is not None
    clock.advance(minutes=16)

    with pytest.raises(AuthError, match="AUTHENTICATION_FAILED"):
        auth.authenticate_doctor(bearer_token=raw(grant.access_token))

    after = repository.get_doctor_session(grant.principal.session_id)
    assert after is not None
    assert after.last_seen_at == before.last_seen_at
    assert repository.purge_sessions(as_of=clock.current) == 1
    assert repository.get_doctor_session(grant.principal.session_id) is None
