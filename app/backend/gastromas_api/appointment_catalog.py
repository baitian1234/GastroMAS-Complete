"""Read-only Fujian Children's Hospital catalog and three-day matching."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from types import MappingProxyType
from typing import Iterable, Mapping, Sequence
from zoneinfo import ZoneInfo

from .fujian_children_hospital_catalog import PUBLIC_DEPARTMENTS, PublicDoctor


SHANGHAI_TIMEZONE = "Asia/Shanghai"
_SHANGHAI = ZoneInfo(SHANGHAI_TIMEZONE)
_LOCAL_TIME_PATTERN = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")


@dataclass(frozen=True, slots=True)
class WeeklySlotRule:
    weekday: int
    local_start_times: tuple[str, ...]
    duration_minutes: int

    def __post_init__(self) -> None:
        if not isinstance(self.local_start_times, tuple):
            raise ValueError("local_start_times must be a tuple")
        if not 1 <= self.weekday <= 7:
            raise ValueError("weekday must use ISO 8601 values 1 through 7")
        if not self.local_start_times:
            raise ValueError("slot rule requires at least one local start time")
        if self.duration_minutes <= 0:
            raise ValueError("slot duration must be positive")
        if self.duration_minutes > 7 * 24 * 60:
            raise ValueError("slot duration cannot exceed one week")
        if any(not isinstance(value, str) or not value for value in self.local_start_times):
            raise ValueError("local start times must be non-empty strings")
        if any(_LOCAL_TIME_PATTERN.fullmatch(value) is None for value in self.local_start_times):
            raise ValueError("local start time must be HH:MM")
        if len(set(self.local_start_times)) != len(self.local_start_times):
            raise ValueError("local start times must be unique")


def _validate_weekly_slot_rules(rules: tuple[WeeklySlotRule, ...]) -> None:
    week_minutes = 7 * 24 * 60
    intervals: list[tuple[int, int]] = []
    for rule in rules:
        for local_start in rule.local_start_times:
            hour, minute = (int(part) for part in local_start.split(":"))
            starts_at = (rule.weekday - 1) * 24 * 60 + hour * 60 + minute
            intervals.append((starts_at, starts_at + rule.duration_minutes))

    for index, (first_start, first_end) in enumerate(intervals):
        for second_start, second_end in intervals[index + 1 :]:
            for weekly_shift in (-week_minutes, 0, week_minutes):
                shifted_start = second_start + weekly_shift
                shifted_end = second_end + weekly_shift
                if max(first_start, shifted_start) < min(first_end, shifted_end):
                    raise ValueError("weekly appointment slots must not overlap")


@dataclass(frozen=True, slots=True)
class AppointmentDoctorCatalogEntry:
    doctor_code: str
    display_name: str
    title: str
    department_code: str
    department_name: str
    source_department_name: str
    specialties: tuple[str, ...]
    focus_tags: tuple[str, ...]
    bio: str
    source_url: str
    weekly_slot_rules: tuple[WeeklySlotRule, ...]

    def __post_init__(self) -> None:
        tuple_fields = (self.specialties, self.focus_tags, self.weekly_slot_rules)
        if any(not isinstance(value, tuple) for value in tuple_fields):
            raise ValueError("catalog collection fields must be tuples")
        if any(
            not isinstance(value, str) or not value.strip()
            for values in (self.specialties, self.focus_tags)
            for value in values
        ):
            raise ValueError("catalog specialties and focus tags must be non-empty strings")
        text_values = (
            self.doctor_code,
            self.display_name,
            self.title,
            self.department_code,
            self.department_name,
            self.source_department_name,
            self.bio,
            self.source_url,
        )
        if any(not value.strip() for value in text_values):
            raise ValueError("catalog text fields must be non-empty")
        if self.department_name != self.source_department_name:
            raise ValueError("catalog department must retain its formal source name")
        if not self.weekly_slot_rules:
            raise ValueError("catalog doctors require weekly slot rules")
        if any(not isinstance(rule, WeeklySlotRule) for rule in self.weekly_slot_rules):
            raise ValueError("weekly_slot_rules must contain WeeklySlotRule values")
        _validate_weekly_slot_rules(self.weekly_slot_rules)


@dataclass(frozen=True, slots=True)
class AppointmentSlot:
    starts_at: datetime
    ends_at: datetime
    display_time: str


@dataclass(frozen=True, slots=True)
class MatchedAppointmentDoctor:
    doctor_code: str
    display_name: str
    title: str
    department_name: str
    bio: str
    specialty_tags: tuple[str, ...]
    match_reason: str
    source_url: str
    slots: tuple[AppointmentSlot, ...]


@dataclass(frozen=True, slots=True)
class CatalogMatch:
    department_code: str
    visit_direction: str | None
    doctors: tuple[MatchedAppointmentDoctor, ...]


def _daily_rules(local_start_times: tuple[str, ...]) -> tuple[WeeklySlotRule, ...]:
    return tuple(
        WeeklySlotRule(weekday=weekday, local_start_times=local_start_times, duration_minutes=20)
        for weekday in range(1, 8)
    )


_SLOT_PATTERNS = (
    ("08:30", "10:10", "14:20"),
    ("08:50", "11:00", "15:30"),
    ("09:10", "10:40", "16:10"),
    ("09:30", "13:50", "16:30"),
)

# Terms copied verbatim from the three reviewed public specialty descriptions.
_PUBLIC_FOCUS_TERMS = (
    "先天性巨结肠",
    "胆道闭锁",
    "腹腔镜阑尾切除术",
    "肛门闭锁",
    "新生儿外科",
    "小儿腹部外科疾病",
    "各类消化道畸形",
    "小儿鞘膜积液",
    "腹股沟斜疝",
    "隐睾",
    "儿童遗尿症",
)


def _public_focus_tags(doctor: PublicDoctor) -> tuple[str, ...]:
    if doctor.specialty is None:
        return ()
    return tuple(term for term in _PUBLIC_FOCUS_TERMS if term in doctor.specialty)


def _build_catalog() -> tuple[AppointmentDoctorCatalogEntry, ...]:
    entries: list[AppointmentDoctorCatalogEntry] = []
    for department in PUBLIC_DEPARTMENTS:
        for index, doctor in enumerate(department.doctors):
            tags = _public_focus_tags(doctor)
            entries.append(
                AppointmentDoctorCatalogEntry(
                    doctor_code=(
                        f"fjec-{department.code.replace('_', '-')}-{doctor.public_id}"
                    ),
                    display_name=doctor.name,
                    title=doctor.title,
                    department_code=department.code,
                    department_name=department.name,
                    source_department_name=department.name,
                    specialties=tags,
                    focus_tags=tags,
                    bio=(doctor.specialty if doctor.specialty is not None else "公开资料暂未列出个人擅长"),
                    source_url=doctor.profile_url,
                    weekly_slot_rules=_daily_rules(_SLOT_PATTERNS[index % len(_SLOT_PATTERNS)]),
                )
            )
    return tuple(entries)


APPOINTMENT_DOCTOR_CATALOG = _build_catalog()

_CATALOG_BY_DEPARTMENT: Mapping[str, tuple[AppointmentDoctorCatalogEntry, ...]] = MappingProxyType(
    {
        department.code: tuple(
            entry for entry in APPOINTMENT_DOCTOR_CATALOG if entry.department_code == department.code
        )
        for department in PUBLIC_DEPARTMENTS
    }
)

_FOCUS_ALIAS_OVERRIDES: Mapping[str, str] = MappingProxyType(
    {"急性阑尾炎(待排除)": "腹腔镜阑尾切除术", "阑尾炎": "腹腔镜阑尾切除术"}
)
_FOCUS_ALIASES: Mapping[str, str] = MappingProxyType(
    {
        **{tag: tag for doctor in APPOINTMENT_DOCTOR_CATALOG for tag in doctor.focus_tags},
        **_FOCUS_ALIAS_OVERRIDES,
    }
)


def _normalize_surface(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).strip()
    return normalized.rstrip("。.!！,，;；:：").strip()


def select_visit_direction(possible_directions: Sequence[str]) -> str | None:
    """Return the first non-empty patient-safe direction without inference."""

    for direction in possible_directions:
        stripped = direction.strip()
        if stripped:
            return stripped
    return None


def normalize_focus_tags(directions: Iterable[str]) -> tuple[str, ...]:
    """Map complete reviewed direction labels to public catalog focus tags."""

    normalized: list[str] = []
    for direction in directions:
        tag = _FOCUS_ALIASES.get(_normalize_surface(direction))
        if tag is not None and tag not in normalized:
            normalized.append(tag)
    return tuple(normalized)


def generate_daily_slots(
    doctor: AppointmentDoctorCatalogEntry,
    *,
    now: datetime,
    occupied_slots: set[tuple[str, datetime]] | frozenset[tuple[str, datetime]] = frozenset(),
) -> tuple[AppointmentSlot, ...]:
    return generate_upcoming_slots(doctor, now=now, days=1, occupied_slots=occupied_slots)


def generate_upcoming_slots(
    doctor: AppointmentDoctorCatalogEntry,
    *,
    now: datetime,
    days: int = 3,
    occupied_slots: set[tuple[str, datetime]] | frozenset[tuple[str, datetime]] = frozenset(),
) -> tuple[AppointmentSlot, ...]:
    """Generate remaining slots across consecutive Shanghai calendar days."""

    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 14:
        raise ValueError("days must be an integer between 1 and 14")
    local_now = now.astimezone(_SHANGHAI)
    slots: list[AppointmentSlot] = []
    for day_offset in range(days):
        local_date = local_now.date() + timedelta(days=day_offset)
        for rule in doctor.weekly_slot_rules:
            if rule.weekday != local_date.isoweekday():
                continue
            for local_start in rule.local_start_times:
                hour, minute = (int(part) for part in local_start.split(":"))
                starts_local = datetime.combine(local_date, time(hour=hour, minute=minute), tzinfo=_SHANGHAI)
                if starts_local <= local_now:
                    continue
                starts_at = starts_local.astimezone(UTC)
                if (doctor.doctor_code, starts_at) in occupied_slots:
                    continue
                slots.append(
                    AppointmentSlot(
                        starts_at=starts_at,
                        ends_at=(starts_local + timedelta(minutes=rule.duration_minutes)).astimezone(UTC),
                        display_time=local_start,
                    )
                )
    return tuple(sorted(slots, key=lambda slot: slot.starts_at))


def _display_tags(entry: AppointmentDoctorCatalogEntry, matched_tags: tuple[str, ...]) -> tuple[str, ...]:
    ordered = [tag for tag in matched_tags if tag in entry.focus_tags]
    ordered.extend(tag for tag in entry.specialties if tag not in ordered)
    return tuple(ordered[:3])


def build_catalog_match(
    department_code: str,
    possible_directions: Sequence[str],
    *,
    now: datetime,
    occupied_slots: set[tuple[str, datetime]] | frozenset[tuple[str, datetime]] = frozenset(),
    action: str | None = None,
) -> CatalogMatch:
    """Rank same-department doctors and attach three-day demo schedules."""

    del action
    visit_direction = select_visit_direction(possible_directions)
    normalized_tags = normalize_focus_tags(possible_directions)
    ranked: list[tuple[int, int, MatchedAppointmentDoctor]] = []
    for index, entry in enumerate(_CATALOG_BY_DEPARTMENT.get(department_code, ())):
        slots = generate_upcoming_slots(entry, now=now, days=3, occupied_slots=occupied_slots)
        if not slots:
            continue
        matched = tuple(tag for tag in normalized_tags if tag in entry.focus_tags)
        reason = (
            f"公开擅长包含{'、'.join(matched)}"
            if matched
            else f"收录于福建省儿童医院{entry.department_name}公开医生名单"
        )
        ranked.append(
            (
                -len(matched),
                index,
                MatchedAppointmentDoctor(
                    doctor_code=entry.doctor_code,
                    display_name=entry.display_name,
                    title=entry.title,
                    department_name=entry.department_name,
                    bio=entry.bio,
                    specialty_tags=_display_tags(entry, matched),
                    match_reason=reason,
                    source_url=entry.source_url,
                    slots=slots,
                ),
            )
        )
    ranked.sort(key=lambda item: (item[0], item[1]))
    return CatalogMatch(
        department_code=department_code,
        visit_direction=visit_direction,
        doctors=tuple(item[2] for item in ranked),
    )
