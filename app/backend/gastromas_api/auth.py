"""Opaque patient/doctor session authentication independent of HTTP routing."""

from __future__ import annotations

import hashlib
import hmac
import math
import re
import secrets
import sqlite3
import unicodedata
from collections import OrderedDict, deque
from collections.abc import Callable, Collection
from datetime import UTC, datetime, timedelta
from threading import RLock
from typing import Literal, Self, TypeAlias
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

from .repository import (
    AccountSessionRecord,
    DoctorSessionRecord,
    PatientSessionRecord,
    Repository,
    RepositoryDataError,
    RepositoryStateError,
    SessionChannel,
)


DigestPurpose: TypeAlias = Literal[
    "patient/access",
    "patient/csrf",
    "doctor/access",
    "doctor/csrf",
    "doctor/access-code",
    "doctor/registration-code",
]

_TOKEN_BYTES = 32
_SESSION_SECRET_MIN_BYTES = 32
_MAX_CREDENTIAL_BYTES = 4_096
_MAX_SESSION_TTL = timedelta(days=31)
_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{32,512}\Z")
_REPLAY_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{31,127}\Z")
_DIGEST_PATTERN = re.compile(r"[0-9a-f]{64}\Z")
_RATE_LIMIT_KEY_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:@-]{0,199}\Z")
_HMAC_PREFIX = b"gastromas-session-auth-v1"
_USERNAME_PATTERN = re.compile(r"[a-z][a-z0-9_.-]{2,63}\Z")
_PASSWORD_SALT_BYTES = 16
_PASSWORD_DUMMY_HASH = "scrypt$16384$8$1$" + "00" * 16 + "$" + "00" * 32


class AuthError(RuntimeError):
    """Stable auth failure containing only a fixed code and optional delay."""

    def __init__(
        self,
        code: str,
        *,
        retry_after_seconds: int | None = None,
    ) -> None:
        self.code = code
        self.retry_after_seconds = retry_after_seconds
        super().__init__(code)


class _StrictAuthModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        frozen=True,
        revalidate_instances="always",
    )


def _canonical_uuid4(value: str) -> str:
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as error:
        raise ValueError("identifier must be a canonical UUIDv4") from error
    if parsed.version != 4 or str(parsed) != value:
        raise ValueError("identifier must be a canonical UUIDv4")
    return value


def _aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    return value.astimezone(UTC)


class PatientPrincipal(_StrictAuthModel):
    role: Literal["patient"] = "patient"
    session_id: str
    case_id: str | None = None
    account_id: str | None = None
    channel: SessionChannel
    expires_at: datetime

    _validate_ids = field_validator("session_id")(_canonical_uuid4)
    _validate_optional_ids = field_validator("case_id", "account_id")(
        lambda value: None if value is None else _canonical_uuid4(value)
    )
    _validate_expiry = field_validator("expires_at")(_aware_utc)

    @model_validator(mode="after")
    def has_exactly_one_scope(self) -> Self:
        if (self.case_id is None) == (self.account_id is None):
            raise ValueError("patient principal scope is invalid")
        return self


class DoctorPrincipal(_StrictAuthModel):
    role: Literal["doctor"] = "doctor"
    session_id: str
    doctor_id: str = Field(min_length=1, max_length=200)
    display_name: str = Field(min_length=1, max_length=120)
    channel: SessionChannel
    expires_at: datetime

    _validate_session_id = field_validator("session_id")(_canonical_uuid4)
    _validate_expiry = field_validator("expires_at")(_aware_utc)


class PatientSessionGrant(_StrictAuthModel):
    """One-time raw patient material; SecretStr keeps repr/JSON redacted."""

    principal: PatientPrincipal
    access_token: SecretStr
    csrf_token: SecretStr | None

    @model_validator(mode="after")
    def validate_channel_material(self) -> Self:
        if (self.principal.channel == "web") != (self.csrf_token is not None):
            raise ValueError("session grant does not match its channel")
        return self


class DoctorSessionGrant(_StrictAuthModel):
    """One-time raw doctor material; routes choose cookie or bearer delivery."""

    principal: DoctorPrincipal
    access_token: SecretStr
    csrf_token: SecretStr | None

    @model_validator(mode="after")
    def validate_channel_material(self) -> Self:
        if (self.principal.channel == "web") != (self.csrf_token is not None):
            raise ValueError("session grant does not match its channel")
        return self


def _read_secret(value: SecretStr | str) -> str:
    if isinstance(value, SecretStr):
        return value.get_secret_value()
    if type(value) is str:
        return value
    raise ValueError("secret material must be text")


def normalize_username(value: str) -> str:
    if type(value) is not str:
        raise AuthError("ACCOUNT_INPUT_INVALID")
    normalized = unicodedata.normalize("NFKC", value).strip().lower()
    if _USERNAME_PATTERN.fullmatch(normalized) is None:
        raise AuthError("ACCOUNT_INPUT_INVALID")
    return normalized


def _validate_password(value: str) -> str:
    if type(value) is not str or not 10 <= len(value) <= 128:
        raise AuthError("PASSWORD_POLICY_FAILED")
    if not any(character.isalpha() for character in value) or not any(
        character.isdigit() for character in value
    ):
        raise AuthError("PASSWORD_POLICY_FAILED")
    return value


def hash_password(password: str) -> str:
    password = _validate_password(password)
    salt = secrets.token_bytes(_PASSWORD_SALT_BYTES)
    derived = hashlib.scrypt(
        password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32,
    )
    return f"scrypt$16384$8$1${salt.hex()}${derived.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    candidate = password if type(password) is str else ""
    stored = encoded if type(encoded) is str else _PASSWORD_DUMMY_HASH
    try:
        algorithm, n, r, p, salt_hex, digest_hex = stored.split("$")
        if algorithm != "scrypt":
            raise ValueError
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
        if len(salt) != _PASSWORD_SALT_BYTES or len(expected) != 32:
            raise ValueError
        actual = hashlib.scrypt(
            candidate.encode("utf-8"), salt=salt, n=int(n), r=int(r), p=int(p), dklen=32,
        )
    except (TypeError, ValueError, OverflowError):
        actual = b"\x00" * 32
        expected = b"\x01" * 32
    return hmac.compare_digest(actual, expected)


class OpaqueTokenHasher:
    """Domain-separated HMAC-SHA256 without retaining printable secret text."""

    __slots__ = ("_key",)

    def __init__(self, secret: SecretStr | str) -> None:
        raw = _read_secret(secret).encode("utf-8")
        if len(raw) < _SESSION_SECRET_MIN_BYTES:
            raw = b""
            raise ValueError("session secret is too short")
        self._key = raw
        raw = b""

    def digest_bytes(self, purpose: DigestPurpose, value: str) -> bytes:
        if type(value) is not str:
            raise ValueError("credential must be text")
        encoded = value.encode("utf-8")
        if len(encoded) > _MAX_CREDENTIAL_BYTES:
            encoded = b""
            raise ValueError("credential is too long")
        domain = purpose.encode("ascii")
        return hmac.new(
            self._key,
            _HMAC_PREFIX + b"\x00" + domain + b"\x00" + encoded,
            hashlib.sha256,
        ).digest()

    def digest(self, purpose: DigestPurpose, value: str) -> str:
        return self.digest_bytes(purpose, value).hex()

    def __repr__(self) -> str:
        return "OpaqueTokenHasher(<redacted>)"


class LoginRateLimiter:
    """Thread-safe bounded sliding-window limiter for doctor login attempts."""

    def __init__(
        self,
        *,
        max_attempts: int,
        window: timedelta,
        max_entries: int,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if type(max_attempts) is not int or not 1 <= max_attempts <= 1_000:
            raise ValueError("max_attempts is out of range")
        if type(max_entries) is not int or not 1 <= max_entries <= 100_000:
            raise ValueError("max_entries is out of range")
        if not timedelta(seconds=1) <= window <= timedelta(days=1):
            raise ValueError("rate-limit window is out of range")
        self.max_attempts = max_attempts
        self.window = window
        self.max_entries = max_entries
        self._clock = clock or (lambda: datetime.now(UTC))
        self._entries: OrderedDict[str, deque[datetime]] = OrderedDict()
        self._lock = RLock()

    def check(self, key: str, *, now: datetime | None = None) -> None:
        if type(key) is not str or _RATE_LIMIT_KEY_PATTERN.fullmatch(key) is None:
            raise AuthError("RATE_LIMITED", retry_after_seconds=1)
        instant = _aware_utc(self._clock() if now is None else now)
        with self._lock:
            self._expire(instant)
            bucket = self._entries.get(key)
            if bucket is not None and len(bucket) >= self.max_attempts:
                retry_at = bucket[0] + self.window
                delay = max(1, math.ceil((retry_at - instant).total_seconds()))
                raise AuthError("RATE_LIMITED", retry_after_seconds=delay)
            if bucket is None:
                if len(self._entries) >= self.max_entries:
                    retry_at = min(
                        attempts[-1] + self.window
                        for attempts in self._entries.values()
                    )
                    delay = max(
                        1,
                        math.ceil((retry_at - instant).total_seconds()),
                    )
                    raise AuthError("RATE_LIMITED", retry_after_seconds=delay)
                bucket = deque()
                self._entries[key] = bucket
            bucket.append(instant)
            self._entries.move_to_end(key)

    def reset(self, key: str) -> None:
        with self._lock:
            self._entries.pop(key, None)

    def attempts_for(self, key: str, *, now: datetime | None = None) -> int:
        instant = _aware_utc(self._clock() if now is None else now)
        with self._lock:
            self._expire(instant)
            return len(self._entries.get(key, ()))

    @property
    def entry_count(self) -> int:
        with self._lock:
            return len(self._entries)

    def _expire(self, now: datetime) -> None:
        cutoff = now - self.window
        empty: list[str] = []
        for key, bucket in self._entries.items():
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if not bucket:
                empty.append(key)
        for key in empty:
            self._entries.pop(key, None)

    def __repr__(self) -> str:
        return (
            "LoginRateLimiter("
            f"max_attempts={self.max_attempts}, max_entries={self.max_entries})"
        )


def validate_anonymous_replay_credential(value: str) -> None:
    """Require a caller-held high-entropy-shaped idempotency credential."""

    if type(value) is not str or _REPLAY_PATTERN.fullmatch(value) is None:
        raise AuthError("IDEMPOTENCY_KEY_REQUIRED")


def authorize_patient_case(principal: PatientPrincipal, case_id: str) -> None:
    """Fail with the same 404 code for malformed, missing, or foreign case ids."""

    if not isinstance(principal, PatientPrincipal) or type(case_id) is not str:
        raise AuthError("RESOURCE_NOT_FOUND")
    valid_identifier = True
    try:
        candidate = _canonical_uuid4(case_id)
    except ValueError:
        candidate = "00000000-0000-4000-8000-000000000000"
        valid_identifier = False
    identifier_matches = hmac.compare_digest(
        principal.case_id.encode("utf-8"),
        candidate.encode("ascii"),
    )
    if not (valid_identifier and identifier_matches):
        raise AuthError("RESOURCE_NOT_FOUND")


def validate_csrf(
    *,
    header_token: str | None,
    cookie_token: str | None,
    origin: str | None,
    allowed_origins: Collection[str],
    stored_hash: str | None,
    digest_token: Callable[[str], str],
) -> None:
    """Pure double-submit plus stored-digest and exact-Origin validation."""

    valid_shape = (
        type(header_token) is str
        and type(cookie_token) is str
        and _TOKEN_PATTERN.fullmatch(header_token) is not None
        and _TOKEN_PATTERN.fullmatch(cookie_token) is not None
        and type(origin) is str
        and type(stored_hash) is str
        and _DIGEST_PATTERN.fullmatch(stored_hash) is not None
    )
    if not valid_shape:
        raise AuthError("CSRF_VALIDATION_FAILED")
    assert header_token is not None
    assert cookie_token is not None
    assert origin is not None
    assert stored_hash is not None
    tokens_match = hmac.compare_digest(header_token, cookie_token)
    origin_matches = origin in allowed_origins
    try:
        actual_hash = digest_token(header_token)
    except (TypeError, ValueError):
        actual_hash = "0" * 64
    digest_matches = hmac.compare_digest(actual_hash, stored_hash)
    if not (tokens_match and digest_matches and origin_matches):
        raise AuthError("CSRF_VALIDATION_FAILED")


class AuthService:
    """Issues, authenticates and revokes opaque role-specific sessions."""

    def __init__(
        self,
        repository: Repository,
        *,
        session_secret: SecretStr | str,
        patient_session_ttl: timedelta,
        doctor_session_ttl: timedelta,
        doctor_id: str,
        doctor_display_name: str,
        doctor_access_code: SecretStr | str,
        allowed_origins: Collection[str],
        doctor_registration_code: SecretStr | str | None = None,
        login_rate_limiter: LoginRateLimiter | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.repository = repository
        self._hasher = OpaqueTokenHasher(session_secret)
        self._patient_ttl = self._validate_ttl(patient_session_ttl)
        self._doctor_ttl = self._validate_ttl(doctor_session_ttl)
        if type(doctor_id) is not str or not 1 <= len(doctor_id.strip()) <= 200:
            raise ValueError("doctor id is invalid")
        if (
            type(doctor_display_name) is not str
            or not 1 <= len(doctor_display_name.strip()) <= 120
        ):
            raise ValueError("doctor display name is invalid")
        self._doctor_id = doctor_id.strip()
        self._doctor_display_name = doctor_display_name.strip()
        access_code = _read_secret(doctor_access_code)
        if not 1 <= len(access_code.encode("utf-8")) <= 512:
            access_code = ""
            raise ValueError("doctor access code is invalid")
        self._doctor_access_code_digest = self._hasher.digest_bytes(
            "doctor/access-code",
            access_code,
        )
        access_code = ""
        self._doctor_registration_code_digest: bytes | None = None
        if doctor_registration_code is not None:
            registration_code = _read_secret(doctor_registration_code)
            if not 8 <= len(registration_code.encode("utf-8")) <= 512:
                registration_code = ""
                raise ValueError("doctor registration code is invalid")
            self._doctor_registration_code_digest = self._hasher.digest_bytes(
                "doctor/registration-code", registration_code,
            )
            registration_code = ""
        origins = tuple(allowed_origins)
        if not origins or any(
            type(origin) is not str
            or not origin
            or len(origin) > 512
            or origin == "*"
            for origin in origins
        ):
            raise ValueError("allowed origins are invalid")
        self._allowed_origins = origins
        self._clock = clock or (lambda: datetime.now(UTC))
        self.login_rate_limiter = login_rate_limiter or LoginRateLimiter(
            max_attempts=5,
            window=timedelta(minutes=5),
            max_entries=10_000,
            clock=self._clock,
        )

    @staticmethod
    def _validate_ttl(value: timedelta) -> timedelta:
        if not timedelta(seconds=1) <= value <= _MAX_SESSION_TTL:
            raise ValueError("session TTL is out of range")
        return value

    def _now(self) -> datetime:
        return _aware_utc(self._clock())

    def patient_token_hash(self, token: str) -> str:
        return self._hasher.digest("patient/access", token)

    def patient_csrf_hash(self, token: str) -> str:
        return self._hasher.digest("patient/csrf", token)

    def doctor_token_hash(self, token: str) -> str:
        return self._hasher.digest("doctor/access", token)

    def doctor_csrf_hash(self, token: str) -> str:
        return self._hasher.digest("doctor/csrf", token)

    def issue_patient_session(
        self,
        case_id: str,
        *,
        channel: SessionChannel,
        replay_credential: str,
    ) -> PatientSessionGrant:
        validate_anonymous_replay_credential(replay_credential)
        channel = self._validate_channel(channel)
        try:
            with self.repository.transaction() as connection:
                now = self._now()
                case = self.repository.get_case(case_id, connection=connection)
                replay_matches = self.repository.anonymous_create_replay_matches(
                    case_id=case_id,
                    idempotency_key=replay_credential,
                    source=channel,
                    as_of=now,
                    connection=connection,
                )
                if case is None or case.source != channel or not replay_matches:
                    raise AuthError("RESOURCE_NOT_FOUND")
                access_token = secrets.token_urlsafe(_TOKEN_BYTES)
                csrf_token = (
                    secrets.token_urlsafe(_TOKEN_BYTES)
                    if channel == "web"
                    else None
                )
                record = self.repository.create_patient_session(
                    case_id=case.id,
                    token_hash=self.patient_token_hash(access_token),
                    csrf_hash=(
                        self.patient_csrf_hash(csrf_token)
                        if csrf_token is not None
                        else None
                    ),
                    channel=channel,
                    expires_at=now + self._patient_ttl,
                    created_at=now,
                    connection=connection,
                )
        except AuthError:
            raise
        except (
            RepositoryDataError,
            RepositoryStateError,
            sqlite3.Error,
            TypeError,
            ValueError,
        ) as error:
            raise AuthError("AUTHENTICATION_FAILED") from None
        return PatientSessionGrant(
            principal=self._patient_principal(record),
            access_token=SecretStr(access_token),
            csrf_token=None if csrf_token is None else SecretStr(csrf_token),
        )

    def register_patient(
        self,
        *,
        username: str,
        password: str,
        display_name: str,
        phone: str,
        birth_date: str | None,
        sex: str,
        emergency_contact_name: str | None,
        emergency_contact_phone: str | None,
        channel: SessionChannel,
    ) -> PatientSessionGrant:
        normalized = normalize_username(username)
        password_hash = hash_password(password)
        try:
            with self.repository.transaction() as connection:
                account, _profile = self.repository.create_patient_account(
                    username=username.strip(), username_normalized=normalized,
                    password_hash=password_hash, display_name=display_name.strip(),
                    phone=phone.strip(), birth_date=birth_date, sex=sex,  # type: ignore[arg-type]
                    emergency_contact_name=emergency_contact_name,
                    emergency_contact_phone=emergency_contact_phone,
                    connection=connection,
                )
                return self._issue_account_session(
                    account.id, "patient", channel=channel, connection=connection,
                )  # type: ignore[return-value]
        except sqlite3.IntegrityError:
            raise AuthError("ACCOUNT_ALREADY_EXISTS") from None
        except AuthError:
            raise
        except (RepositoryDataError, RepositoryStateError, ValueError):
            raise AuthError("ACCOUNT_INPUT_INVALID") from None

    def register_doctor(
        self,
        *,
        username: str,
        password: str,
        display_name: str,
        phone: str,
        license_number: str,
        department_code: str,
        title: str,
        specialties: tuple[str, ...],
        bio: str,
        registration_code: str,
        channel: SessionChannel,
    ) -> DoctorSessionGrant:
        if self._doctor_registration_code_digest is None:
            raise AuthError("DOCTOR_REGISTRATION_DISABLED")
        try:
            candidate = self._hasher.digest_bytes(
                "doctor/registration-code", registration_code,
            )
        except ValueError:
            candidate = b"\x00" * 32
        if not hmac.compare_digest(candidate, self._doctor_registration_code_digest):
            raise AuthError("DOCTOR_INVITE_INVALID")
        normalized = normalize_username(username)
        password_hash = hash_password(password)
        try:
            with self.repository.transaction() as connection:
                account, _profile = self.repository.create_doctor_account(
                    username=username.strip(), username_normalized=normalized,
                    password_hash=password_hash, display_name=display_name.strip(),
                    phone=phone.strip(), license_number=license_number.strip(),
                    department_code=department_code, title=title.strip(),
                    specialties=specialties, bio=bio.strip(),
                    verification_status="pending", accepting_cases=False,
                    max_active_cases=8, connection=connection,
                )
                return self._issue_account_session(
                    account.id, "doctor", channel=channel, connection=connection,
                )  # type: ignore[return-value]
        except sqlite3.IntegrityError:
            raise AuthError("ACCOUNT_ALREADY_EXISTS") from None
        except AuthError:
            raise
        except (RepositoryDataError, RepositoryStateError, ValueError):
            raise AuthError("ACCOUNT_INPUT_INVALID") from None

    def login_account(
        self,
        *,
        username: str,
        password: str,
        expected_role: Literal["patient", "doctor"],
        channel: SessionChannel,
        rate_limit_key: str,
    ) -> PatientSessionGrant | DoctorSessionGrant:
        now = self._now()
        self.login_rate_limiter.check(rate_limit_key, now=now)
        try:
            normalized = normalize_username(username)
        except AuthError:
            normalized = "invalid"
        try:
            with self.repository.transaction() as connection:
                account = self.repository.find_account_by_username(
                    normalized, connection=connection,
                )
                encoded = _PASSWORD_DUMMY_HASH if account is None else account.password_hash
                matched = verify_password(password, encoded)
                valid = (
                    account is not None and matched
                    and account.role == expected_role
                    and account.status == "active"
                    and (account.locked_until is None or account.locked_until <= now)
                )
                if not valid:
                    raise AuthError("AUTHENTICATION_FAILED")
                grant = self._issue_account_session(
                    account.id, expected_role, channel=channel, connection=connection,
                )
        except AuthError:
            raise
        except (RepositoryDataError, RepositoryStateError, sqlite3.Error, ValueError):
            raise AuthError("AUTHENTICATION_FAILED") from None
        self.login_rate_limiter.reset(rate_limit_key)
        return grant

    def change_password(
        self,
        *,
        account_id: str,
        current_password: str,
        new_password: str,
    ) -> None:
        new_hash = hash_password(new_password)
        try:
            with self.repository.transaction() as connection:
                account = self.repository.get_account(account_id, connection=connection)
                encoded = _PASSWORD_DUMMY_HASH if account is None else account.password_hash
                if account is None or not verify_password(current_password, encoded):
                    raise AuthError("AUTHENTICATION_FAILED")
                self.repository.update_account_password(
                    account_id, password_hash=new_hash, connection=connection,
                )
        except AuthError:
            raise
        except (RepositoryDataError, RepositoryStateError, sqlite3.Error, ValueError):
            raise AuthError("AUTHENTICATION_FAILED") from None

    def _issue_account_session(
        self,
        account_id: str,
        role: Literal["patient", "doctor"],
        *,
        channel: SessionChannel,
        connection: sqlite3.Connection,
    ) -> PatientSessionGrant | DoctorSessionGrant:
        channel = self._validate_channel(channel)
        now = self._now()
        access_token = secrets.token_urlsafe(_TOKEN_BYTES)
        csrf_token = secrets.token_urlsafe(_TOKEN_BYTES) if channel == "web" else None
        token_hash = (
            self.patient_token_hash(access_token)
            if role == "patient" else self.doctor_token_hash(access_token)
        )
        csrf_hash = None
        if csrf_token is not None:
            csrf_hash = (
                self.patient_csrf_hash(csrf_token)
                if role == "patient" else self.doctor_csrf_hash(csrf_token)
            )
        record = self.repository.create_account_session(
            account_id=account_id, role=role, token_hash=token_hash,
            csrf_hash=csrf_hash, channel=channel,
            expires_at=now + (self._patient_ttl if role == "patient" else self._doctor_ttl),
            created_at=now, connection=connection,
        )
        if role == "patient":
            principal = self._account_patient_principal(record)
            return PatientSessionGrant(
                principal=principal, access_token=SecretStr(access_token),
                csrf_token=None if csrf_token is None else SecretStr(csrf_token),
            )
        profile = self.repository.get_doctor_profile(account_id, connection=connection)
        if profile is None:
            raise AuthError("AUTHENTICATION_FAILED")
        principal = self._account_doctor_principal(record, profile.display_name)
        return DoctorSessionGrant(
            principal=principal, access_token=SecretStr(access_token),
            csrf_token=None if csrf_token is None else SecretStr(csrf_token),
        )

    def login_doctor(
        self,
        access_code: SecretStr | str,
        *,
        channel: SessionChannel,
        rate_limit_key: str,
    ) -> DoctorSessionGrant:
        attempt_time = self._now()
        self.login_rate_limiter.check(rate_limit_key, now=attempt_time)
        try:
            provided = _read_secret(access_code)
            valid_shape = 1 <= len(provided.encode("utf-8")) <= 512
        except ValueError:
            provided = "invalid"
            valid_shape = False
        comparison_value = provided if valid_shape else "invalid"
        try:
            candidate = self._hasher.digest_bytes(
                "doctor/access-code",
                comparison_value,
            )
        except ValueError:
            candidate = b"\x00" * 32
        matched = hmac.compare_digest(
            candidate,
            self._doctor_access_code_digest,
        )
        provided = ""
        comparison_value = ""
        if not (valid_shape and matched):
            raise AuthError("AUTHENTICATION_FAILED")
        channel = self._validate_channel(channel)
        access_token = secrets.token_urlsafe(_TOKEN_BYTES)
        csrf_token = (
            secrets.token_urlsafe(_TOKEN_BYTES) if channel == "web" else None
        )
        try:
            with self.repository.transaction() as connection:
                session_time = self._now()
                record = self.repository.create_doctor_session(
                    doctor_id=self._doctor_id,
                    display_name=self._doctor_display_name,
                    token_hash=self.doctor_token_hash(access_token),
                    csrf_hash=(
                        self.doctor_csrf_hash(csrf_token)
                        if csrf_token is not None
                        else None
                    ),
                    channel=channel,
                    expires_at=session_time + self._doctor_ttl,
                    created_at=session_time,
                    connection=connection,
                )
        except (
            RepositoryDataError,
            RepositoryStateError,
            sqlite3.Error,
            TypeError,
            ValueError,
        ):
            raise AuthError("AUTHENTICATION_FAILED") from None
        self.login_rate_limiter.reset(rate_limit_key)
        return DoctorSessionGrant(
            principal=self._doctor_principal(record),
            access_token=SecretStr(access_token),
            csrf_token=None if csrf_token is None else SecretStr(csrf_token),
        )

    def authenticate_patient(
        self,
        *,
        cookie_token: str | None = None,
        bearer_token: str | None = None,
        mutation: bool = False,
        csrf_header: str | None = None,
        csrf_cookie: str | None = None,
        origin: str | None = None,
    ) -> PatientPrincipal:
        token, channel = self._select_credential(cookie_token, bearer_token)
        if _TOKEN_PATTERN.fullmatch(token) is None:
            raise AuthError("AUTHENTICATION_FAILED")
        digest = self.patient_token_hash(token)
        try:
            with self.repository.transaction() as connection:
                now = self._now()
                account_record = self.repository.find_account_session_by_token_hash(
                    digest, connection=connection,
                )
                if account_record is not None:
                    if not self._account_session_is_valid(
                        account_record, digest=digest, role="patient",
                        channel=channel, now=now,
                    ):
                        raise AuthError("AUTHENTICATION_FAILED")
                    if mutation and channel == "web":
                        validate_csrf(
                            header_token=csrf_header, cookie_token=csrf_cookie,
                            origin=origin, allowed_origins=self._allowed_origins,
                            stored_hash=account_record.csrf_hash,
                            digest_token=self.patient_csrf_hash,
                        )
                    account_touched = self.repository.touch_account_session(
                        account_record.id, seen_at=now, connection=connection,
                    )
                    if account_touched is None:
                        raise AuthError("AUTHENTICATION_FAILED")
                    return self._account_patient_principal(account_touched)
                record = self.repository.find_patient_session_by_token_hash(
                    digest,
                    connection=connection,
                )
                if not self._patient_session_is_valid(
                    record,
                    digest=digest,
                    channel=channel,
                    now=now,
                ):
                    raise AuthError("AUTHENTICATION_FAILED")
                assert record is not None
                if mutation and channel == "web":
                    validate_csrf(
                        header_token=csrf_header,
                        cookie_token=csrf_cookie,
                        origin=origin,
                        allowed_origins=self._allowed_origins,
                        stored_hash=record.csrf_hash,
                        digest_token=self.patient_csrf_hash,
                    )
                touched = self.repository.touch_patient_session(
                    record.id,
                    seen_at=now,
                    connection=connection,
                )
                if touched is None:
                    raise AuthError("AUTHENTICATION_FAILED")
        except AuthError:
            raise
        except (RepositoryDataError, RepositoryStateError, sqlite3.Error):
            raise AuthError("AUTHENTICATION_FAILED") from None
        return self._patient_principal(touched)

    def authenticate_doctor(
        self,
        *,
        cookie_token: str | None = None,
        bearer_token: str | None = None,
        mutation: bool = False,
        csrf_header: str | None = None,
        csrf_cookie: str | None = None,
        origin: str | None = None,
    ) -> DoctorPrincipal:
        token, channel = self._select_credential(cookie_token, bearer_token)
        if _TOKEN_PATTERN.fullmatch(token) is None:
            raise AuthError("AUTHENTICATION_FAILED")
        digest = self.doctor_token_hash(token)
        try:
            with self.repository.transaction() as connection:
                now = self._now()
                account_record = self.repository.find_account_session_by_token_hash(
                    digest, connection=connection,
                )
                if account_record is not None:
                    if not self._account_session_is_valid(
                        account_record, digest=digest, role="doctor",
                        channel=channel, now=now,
                    ):
                        raise AuthError("AUTHENTICATION_FAILED")
                    account = self.repository.get_account(
                        account_record.account_id, connection=connection,
                    )
                    profile = self.repository.get_doctor_profile(
                        account_record.account_id, connection=connection,
                    )
                    if account is None or account.status != "active" or profile is None:
                        raise AuthError("AUTHENTICATION_FAILED")
                    if mutation and channel == "web":
                        validate_csrf(
                            header_token=csrf_header, cookie_token=csrf_cookie,
                            origin=origin, allowed_origins=self._allowed_origins,
                            stored_hash=account_record.csrf_hash,
                            digest_token=self.doctor_csrf_hash,
                        )
                    account_touched = self.repository.touch_account_session(
                        account_record.id, seen_at=now, connection=connection,
                    )
                    if account_touched is None:
                        raise AuthError("AUTHENTICATION_FAILED")
                    return self._account_doctor_principal(
                        account_touched, profile.display_name,
                    )
                record = self.repository.find_doctor_session_by_token_hash(
                    digest,
                    connection=connection,
                )
                if not self._doctor_session_is_valid(
                    record,
                    digest=digest,
                    channel=channel,
                    now=now,
                ):
                    raise AuthError("AUTHENTICATION_FAILED")
                assert record is not None
                if mutation and channel == "web":
                    validate_csrf(
                        header_token=csrf_header,
                        cookie_token=csrf_cookie,
                        origin=origin,
                        allowed_origins=self._allowed_origins,
                        stored_hash=record.csrf_hash,
                        digest_token=self.doctor_csrf_hash,
                    )
                touched = self.repository.touch_doctor_session(
                    record.id,
                    seen_at=now,
                    connection=connection,
                )
                if touched is None:
                    raise AuthError("AUTHENTICATION_FAILED")
        except AuthError:
            raise
        except (RepositoryDataError, RepositoryStateError, sqlite3.Error):
            raise AuthError("AUTHENTICATION_FAILED") from None
        return self._doctor_principal(touched)

    def logout_patient(self, principal: PatientPrincipal) -> None:
        if not isinstance(principal, PatientPrincipal):
            raise AuthError("AUTHENTICATION_FAILED")
        try:
            with self.repository.transaction() as connection:
                if principal.account_id is not None:
                    record = self.repository.revoke_account_session(
                        principal.session_id, revoked_at=self._now(), connection=connection,
                    )
                else:
                    record = self.repository.revoke_patient_session(
                        principal.session_id, revoked_at=self._now(), connection=connection,
                    )
        except (RepositoryDataError, RepositoryStateError, sqlite3.Error):
            raise AuthError("AUTHENTICATION_FAILED") from None
        if record is None:
            raise AuthError("AUTHENTICATION_FAILED")

    def logout_doctor(self, principal: DoctorPrincipal) -> None:
        if not isinstance(principal, DoctorPrincipal):
            raise AuthError("AUTHENTICATION_FAILED")
        try:
            with self.repository.transaction() as connection:
                account_session = self.repository.get_account_session(
                    principal.session_id, connection=connection,
                )
                if account_session is not None:
                    record = self.repository.revoke_account_session(
                        principal.session_id, revoked_at=self._now(), connection=connection,
                    )
                else:
                    record = self.repository.revoke_doctor_session(
                        principal.session_id, revoked_at=self._now(), connection=connection,
                    )
        except (RepositoryDataError, RepositoryStateError, sqlite3.Error):
            raise AuthError("AUTHENTICATION_FAILED") from None
        if record is None:
            raise AuthError("AUTHENTICATION_FAILED")

    @staticmethod
    def _validate_channel(channel: object) -> SessionChannel:
        if type(channel) is not str or channel not in ("web", "mini"):
            raise AuthError("AUTHENTICATION_FAILED")
        return channel  # type: ignore[return-value]

    @staticmethod
    def _select_credential(
        cookie_token: str | None,
        bearer_token: str | None,
    ) -> tuple[str, SessionChannel]:
        if cookie_token is not None and bearer_token is not None:
            raise AuthError("AUTHENTICATION_FAILED")
        if cookie_token is None and bearer_token is None:
            raise AuthError("AUTHENTICATION_REQUIRED")
        if cookie_token is not None:
            if type(cookie_token) is not str:
                raise AuthError("AUTHENTICATION_FAILED")
            return cookie_token, "web"
        if type(bearer_token) is not str:
            raise AuthError("AUTHENTICATION_FAILED")
        return bearer_token, "mini"

    @staticmethod
    def _patient_session_is_valid(
        record: PatientSessionRecord | None,
        *,
        digest: str,
        channel: SessionChannel,
        now: datetime,
    ) -> bool:
        stored_digest = "0" * 64 if record is None else record.token_hash
        digest_matches = hmac.compare_digest(stored_digest, digest)
        return (
            record is not None
            and digest_matches
            and record.channel == channel
            and record.revoked_at is None
            and record.expires_at > now
        )

    @staticmethod
    def _doctor_session_is_valid(
        record: DoctorSessionRecord | None,
        *,
        digest: str,
        channel: SessionChannel,
        now: datetime,
    ) -> bool:
        stored_digest = "0" * 64 if record is None else record.token_hash
        digest_matches = hmac.compare_digest(stored_digest, digest)
        return (
            record is not None
            and digest_matches
            and record.channel == channel
            and record.revoked_at is None
            and record.expires_at > now
        )

    @staticmethod
    def _account_session_is_valid(
        record: AccountSessionRecord | None,
        *,
        digest: str,
        role: Literal["patient", "doctor"],
        channel: SessionChannel,
        now: datetime,
    ) -> bool:
        stored_digest = "0" * 64 if record is None else record.token_hash
        return (
            record is not None
            and hmac.compare_digest(stored_digest, digest)
            and record.role == role
            and record.channel == channel
            and record.revoked_at is None
            and record.expires_at > now
        )

    @staticmethod
    def _patient_principal(record: PatientSessionRecord) -> PatientPrincipal:
        return PatientPrincipal(
            session_id=record.id,
            case_id=record.case_id,
            channel=record.channel,
            expires_at=record.expires_at,
        )

    @staticmethod
    def _doctor_principal(record: DoctorSessionRecord) -> DoctorPrincipal:
        return DoctorPrincipal(
            session_id=record.id,
            doctor_id=record.doctor_id,
            display_name=record.display_name,
            channel=record.channel,
            expires_at=record.expires_at,
        )

    @staticmethod
    def _account_patient_principal(record: AccountSessionRecord) -> PatientPrincipal:
        return PatientPrincipal(
            session_id=record.id, account_id=record.account_id,
            channel=record.channel, expires_at=record.expires_at,
        )

    @staticmethod
    def _account_doctor_principal(
        record: AccountSessionRecord,
        display_name: str,
    ) -> DoctorPrincipal:
        return DoctorPrincipal(
            session_id=record.id, doctor_id=record.account_id,
            display_name=display_name, channel=record.channel,
            expires_at=record.expires_at,
        )

    def __repr__(self) -> str:
        return "AuthService(<redacted>)"
