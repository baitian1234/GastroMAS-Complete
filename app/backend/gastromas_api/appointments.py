"""Secure patient appointment options and immutable booking workflow."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from .api_models import (
    AppointmentDepartmentView,
    AppointmentDoctorView,
    AppointmentOptionsView,
    AppointmentSlotView,
    AppointmentView,
)
from .appointment_catalog import (
    APPOINTMENT_DOCTOR_CATALOG,
    SHANGHAI_TIMEZONE,
    AppointmentDoctorCatalogEntry,
    MatchedAppointmentDoctor,
    build_catalog_match,
    generate_upcoming_slots,
)
from .assembler import ProjectionAssembler
from .auth import AuthError, PatientPrincipal
from .contracts import PatientCaseView
from .departments import DEPARTMENT_TAXONOMY, ResolvedDepartment
from .problems import ProblemException
from .projections import ProjectionError
from .repository import (
    PatientAppointmentRecord,
    Repository,
    RepositoryDataError,
    RepositoryStateError,
)
from .service import (
    IDEMPOTENCY_KEY_PATTERN,
    IDEMPOTENCY_TTL,
    _canonical_hash,
)


AppointmentCreateDisposition = Literal[
    "created", "replayed", "existing", "replayed_existing",
]
Clock = Callable[[], datetime]
_SHANGHAI = ZoneInfo(SHANGHAI_TIMEZONE)


@dataclass(frozen=True, slots=True)
class AppointmentCreationResult:
    appointment: AppointmentView
    disposition: AppointmentCreateDisposition

    @property
    def http_status(self) -> Literal[200, 201]:
        return 200 if self.disposition in {"existing", "replayed_existing"} else 201


class AppointmentService:
    """Read public slots and create one booking without changing assignment."""

    def __init__(
        self,
        repository: Repository,
        *,
        projection_assembler: ProjectionAssembler | None = None,
        clock: Clock | None = None,
    ) -> None:
        if not isinstance(repository, Repository):
            raise TypeError("repository must be a Repository")
        self.repository = repository
        self._projection_assembler = projection_assembler or ProjectionAssembler(
            repository,
            questionnaire_required=False,
        )
        if self._projection_assembler.repository is not repository:
            raise ValueError("projection_assembler must use the same repository")
        self._clock = clock or (lambda: datetime.now(UTC))

    def get_options(
        self,
        case_id: str,
        principal: PatientPrincipal,
    ) -> AppointmentOptionsView:
        account_id = self._formal_account_id(principal)
        now = self._now()
        try:
            with self.repository.read_snapshot() as connection:
                self._require_owned_case(
                    account_id, case_id, connection=connection,
                )
                appointment = self.repository.get_patient_appointment_by_case(
                    case_id, connection=connection,
                )
                if appointment is not None:
                    visit_direction = self._historical_visit_direction(
                        case_id, principal, connection=connection,
                    )
                    return self._historical_options(
                        appointment, visit_direction=visit_direction,
                    )
                patient_view = self._projection_assembler.build_patient_case_in_snapshot(
                    case_id,
                    principal,
                    connection=connection,
                )
                resolved = self._available_department(patient_view)
                occupied = self.repository.list_occupied_appointment_slots(
                    starts_at=self._local_day_start(now),
                    ends_at=self._local_day_end(now, days=3),
                    connection=connection,
                )
        except ProblemException:
            raise
        except AuthError:
            raise ProblemException("RESOURCE_NOT_FOUND") from None
        except ProjectionError:
            raise ProblemException("APPOINTMENT_NOT_AVAILABLE") from None
        except (RepositoryDataError, RepositoryStateError, sqlite3.Error):
            raise ProblemException("DATABASE_UNAVAILABLE") from None

        assert resolved.code is not None and resolved.name is not None
        match = build_catalog_match(
            resolved.code,
            list(patient_view.possible_directions),
            now=now,
            occupied_slots=occupied,
        )
        return AppointmentOptionsView(
            case_id=case_id,
            date=now.astimezone(_SHANGHAI).date(),
            department=AppointmentDepartmentView(
                code=resolved.code, name=resolved.name,
            ),
            visit_direction=match.visit_direction,
            doctors=[self._doctor_view(doctor) for doctor in match.doctors],
            appointment=None,
        )

    def create_appointment(
        self,
        case_id: str,
        principal: PatientPrincipal,
        *,
        doctor_code: str,
        starts_at: datetime,
        idempotency_key: str,
    ) -> AppointmentCreationResult:
        account_id = self._formal_account_id(principal)
        normalized_start = self._normalize_start(starts_at)
        if (
            not isinstance(doctor_code, str)
            or not doctor_code
            or len(doctor_code) > 200
        ):
            raise ProblemException("APPOINTMENT_SLOT_UNAVAILABLE")
        if (
            not isinstance(idempotency_key, str)
            or IDEMPOTENCY_KEY_PATTERN.fullmatch(idempotency_key) is None
        ):
            raise ProblemException("VALIDATION_ERROR")
        payload_hash = _canonical_hash(
            {
                "doctor_code": doctor_code,
                "starts_at": normalized_start.isoformat(),
            }
        )
        now = self._now()
        try:
            with self.repository.appointment_mutation() as connection:
                replay = self.repository.get_patient_appointment_idempotency(
                    patient_account_id=account_id,
                    case_id=case_id,
                    idempotency_key=idempotency_key,
                    as_of=now,
                    connection=connection,
                )
                if replay is not None and replay.payload_hash != payload_hash:
                    raise ProblemException("IDEMPOTENCY_CONFLICT")

                self._require_owned_case(
                    account_id, case_id, connection=connection,
                )
                if replay is not None:
                    appointment = self.repository.get_patient_appointment(
                        replay.appointment_id, connection=connection,
                    )
                    if (
                        appointment is None
                        or appointment.case_id != case_id
                        or appointment.patient_account_id != account_id
                    ):
                        raise ProblemException("INTERNAL_ERROR")
                    return AppointmentCreationResult(
                        appointment=self._appointment_view(appointment),
                        disposition=(
                            "replayed"
                            if replay.response_type == "patient_appointment_created"
                            else "replayed_existing"
                        ),
                    )

                existing = self.repository.get_patient_appointment_by_case(
                    case_id, connection=connection,
                )
                if existing is not None:
                    if self._same_intent(
                        existing,
                        doctor_code=doctor_code,
                        starts_at=normalized_start,
                    ):
                        self._store_idempotency(
                            account_id=account_id,
                            case_id=case_id,
                            idempotency_key=idempotency_key,
                            payload_hash=payload_hash,
                            appointment=existing,
                            response_type="patient_appointment_existing",
                            now=now,
                            connection=connection,
                        )
                        return AppointmentCreationResult(
                            appointment=self._appointment_view(existing),
                            disposition="existing",
                        )
                    raise ProblemException("APPOINTMENT_ALREADY_CONFIRMED")

                patient_view = self._projection_assembler.build_patient_case_in_snapshot(
                    case_id,
                    principal,
                    connection=connection,
                )
                resolved = self._available_department(patient_view)
                doctor, slot_end = self._validate_catalog_slot(
                    resolved,
                    doctor_code=doctor_code,
                    starts_at=normalized_start,
                    now=now,
                )
                inserted = self.repository.insert_patient_appointment(
                    case_id=case_id,
                    patient_account_id=account_id,
                    doctor_code=doctor.doctor_code,
                    doctor_name_snapshot=doctor.display_name,
                    department_code=doctor.department_code,
                    department_name_snapshot=doctor.department_name,
                    starts_at=normalized_start,
                    ends_at=slot_end,
                    created_at=now,
                    connection=connection,
                )
                if inserted.outcome == "slot_conflict":
                    raise ProblemException("APPOINTMENT_SLOT_UNAVAILABLE")
                if inserted.outcome == "case_conflict":
                    raise ProblemException("APPOINTMENT_ALREADY_CONFIRMED")
                if inserted.outcome == "same_intent":
                    self._store_idempotency(
                        account_id=account_id,
                        case_id=case_id,
                        idempotency_key=idempotency_key,
                        payload_hash=payload_hash,
                        appointment=inserted.appointment,
                        response_type="patient_appointment_existing",
                        now=now,
                        connection=connection,
                    )
                    return AppointmentCreationResult(
                        appointment=self._appointment_view(inserted.appointment),
                        disposition="existing",
                    )
                self._store_idempotency(
                    account_id=account_id,
                    case_id=case_id,
                    idempotency_key=idempotency_key,
                    payload_hash=payload_hash,
                    appointment=inserted.appointment,
                    response_type="patient_appointment_created",
                    now=now,
                    connection=connection,
                )
                return AppointmentCreationResult(
                    appointment=self._appointment_view(inserted.appointment),
                    disposition="created",
                )
        except ProblemException:
            raise
        except AuthError:
            raise ProblemException("RESOURCE_NOT_FOUND") from None
        except ProjectionError:
            raise ProblemException("APPOINTMENT_NOT_AVAILABLE") from None
        except (RepositoryDataError, RepositoryStateError, sqlite3.Error):
            raise ProblemException("DATABASE_UNAVAILABLE") from None

    @staticmethod
    def _formal_account_id(principal: PatientPrincipal) -> str:
        if not isinstance(principal, PatientPrincipal) or principal.account_id is None:
            raise ProblemException("AUTHENTICATION_FAILED")
        return principal.account_id

    def _require_owned_case(
        self,
        account_id: str,
        case_id: str,
        *,
        connection: sqlite3.Connection,
    ) -> None:
        if (
            not isinstance(case_id, str)
            or not self.repository.patient_owns_case(
                account_id, case_id, connection=connection,
            )
        ):
            raise ProblemException("RESOURCE_NOT_FOUND")

    @staticmethod
    def _available_department(
        patient_view: PatientCaseView,
    ) -> ResolvedDepartment:
        if (
            patient_view.analysis_status != "succeeded"
            or patient_view.urgency == "emergency"
            or patient_view.department_code in {None, "emergency"}
        ):
            raise ProblemException("APPOINTMENT_NOT_AVAILABLE")
        definition = DEPARTMENT_TAXONOMY.get(patient_view.department_code)
        if (
            definition is None
            or not definition.initial_visit_bookable
            or patient_view.department != definition.name
        ):
            raise ProblemException("APPOINTMENT_NOT_AVAILABLE")
        return ResolvedDepartment(
            code=definition.code,
            name=definition.name,
            status="single",
        )

    def _validate_catalog_slot(
        self,
        resolved: ResolvedDepartment,
        *,
        doctor_code: str,
        starts_at: datetime,
        now: datetime,
    ) -> tuple[AppointmentDoctorCatalogEntry, datetime]:
        doctor = next(
            (
                item
                for item in APPOINTMENT_DOCTOR_CATALOG
                if item.doctor_code == doctor_code
                and item.department_code == resolved.code
            ),
            None,
        )
        if doctor is None:
            raise ProblemException("APPOINTMENT_SLOT_UNAVAILABLE")
        slot = next(
            (
                item
                for item in generate_upcoming_slots(doctor, now=now, days=3)
                if item.starts_at == starts_at
            ),
            None,
        )
        if slot is None:
            raise ProblemException("APPOINTMENT_SLOT_UNAVAILABLE")
        return doctor, slot.ends_at

    def _historical_visit_direction(
        self,
        case_id: str,
        principal: PatientPrincipal,
        *,
        connection: sqlite3.Connection,
    ) -> str | None:
        try:
            patient_view = self._projection_assembler.build_patient_case_in_snapshot(
                case_id,
                principal,
                connection=connection,
            )
        except (AuthError, ProjectionError, RepositoryDataError):
            return None
        if patient_view.urgency == "emergency":
            return None
        return (
            patient_view.possible_directions[0]
            if patient_view.possible_directions
            else None
        )

    def _store_idempotency(
        self,
        *,
        account_id: str,
        case_id: str,
        idempotency_key: str,
        payload_hash: str,
        appointment: PatientAppointmentRecord,
        response_type: Literal[
            "patient_appointment_created",
            "patient_appointment_existing",
        ],
        now: datetime,
        connection: sqlite3.Connection,
    ) -> None:
        self.repository.store_patient_appointment_idempotency(
            patient_account_id=account_id,
            case_id=case_id,
            idempotency_key=idempotency_key,
            payload_hash=payload_hash,
            appointment_id=appointment.id,
            response_type=response_type,
            created_at=now,
            expires_at=now + IDEMPOTENCY_TTL,
            connection=connection,
        )

    @staticmethod
    def _doctor_view(doctor: MatchedAppointmentDoctor) -> AppointmentDoctorView:
        return AppointmentDoctorView(
            doctor_code=doctor.doctor_code,
            display_name=doctor.display_name,
            title=doctor.title,
            department_name=doctor.department_name,
            bio=doctor.bio,
            specialty_tags=list(doctor.specialty_tags),
            match_reason=doctor.match_reason,
            source_url=doctor.source_url,
            slots=[
                AppointmentSlotView(
                    starts_at=slot.starts_at,
                    ends_at=slot.ends_at,
                    display_time=slot.display_time,
                )
                for slot in doctor.slots
            ],
        )

    @staticmethod
    def _appointment_view(record: PatientAppointmentRecord) -> AppointmentView:
        return AppointmentView(
            id=record.id,
            case_id=record.case_id,
            doctor_code=record.doctor_code,
            doctor_name=record.doctor_name_snapshot,
            department_code=record.department_code,
            department_name=record.department_name_snapshot,
            starts_at=record.starts_at,
            ends_at=record.ends_at,
            created_at=record.created_at,
        )

    def _historical_options(
        self,
        record: PatientAppointmentRecord,
        *,
        visit_direction: str | None,
    ) -> AppointmentOptionsView:
        return AppointmentOptionsView(
            case_id=record.case_id,
            date=record.starts_at.astimezone(_SHANGHAI).date(),
            department=AppointmentDepartmentView(
                code=record.department_code,
                name=record.department_name_snapshot,
            ),
            visit_direction=visit_direction,
            doctors=[],
            appointment=self._appointment_view(record),
        )

    @staticmethod
    def _same_intent(
        record: PatientAppointmentRecord,
        *,
        doctor_code: str,
        starts_at: datetime,
    ) -> bool:
        return record.doctor_code == doctor_code and record.starts_at == starts_at

    @staticmethod
    def _normalize_start(value: datetime) -> datetime:
        if (
            not isinstance(value, datetime)
            or value.tzinfo is None
            or value.utcoffset() is None
        ):
            raise ProblemException("APPOINTMENT_SLOT_UNAVAILABLE")
        return value.astimezone(UTC)

    def _now(self) -> datetime:
        value = self._clock()
        if (
            not isinstance(value, datetime)
            or value.tzinfo is None
            or value.utcoffset() is None
        ):
            raise RuntimeError("appointment clock must return an aware datetime")
        return value.astimezone(UTC)

    @staticmethod
    def _local_day_start(now: datetime) -> datetime:
        local = now.astimezone(_SHANGHAI)
        return datetime.combine(local.date(), time.min, tzinfo=_SHANGHAI).astimezone(UTC)

    @classmethod
    def _local_day_end(cls, now: datetime, *, days: int = 1) -> datetime:
        return cls._local_day_start(now) + timedelta(days=days)
