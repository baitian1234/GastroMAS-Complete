"""Read-only public appointment catalog and deterministic same-day matching."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from types import MappingProxyType
from typing import Iterable, Mapping, Sequence
from zoneinfo import ZoneInfo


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
        if any(
            not isinstance(value, str) or not value
            for value in self.local_start_times
        ):
            raise ValueError("local start times must be non-empty strings")
        if any(
            _LOCAL_TIME_PATTERN.fullmatch(value) is None
            for value in self.local_start_times
        ):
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
        tuple_fields = (
            self.specialties,
            self.focus_tags,
            self.weekly_slot_rules,
        )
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
        if len(self.specialties) < 2 or not self.focus_tags:
            raise ValueError("catalog doctors require public specialties and focus tags")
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


def _daily_rules(
    local_start_times: tuple[str, ...],
    *,
    duration_minutes: int = 20,
) -> tuple[WeeklySlotRule, ...]:
    return tuple(
        WeeklySlotRule(
            weekday=weekday,
            local_start_times=local_start_times,
            duration_minutes=duration_minutes,
        )
        for weekday in range(1, 8)
    )


_PEDSURG_SOURCE = (
    "https://www.haodf.com/hospital/686/keshi/14253/tuijian.html?type=keshi"
)
_PEDIATRICS_SOURCE = (
    "https://www.haodf.com/hospital/686/keshi/14248/tuijian.html?type=keshi"
)
_CHILD_HEALTH_SOURCE = (
    "https://www.haodf.com/hospital/686/keshi/13436/tuijian.html?type=keshi"
)
_NEONATOLOGY_SOURCE = "https://www.haodf.com/hospital/686/keshi/13434.html"
_GYNECOLOGY_SOURCE = (
    "https://www.haodf.com/hospital/686/keshi/13713/tuijian.html?type=keshi"
)


def _entry(
    doctor_code: str,
    display_name: str,
    title: str,
    department_code: str,
    department_name: str,
    bio: str,
    source_url: str,
    specialties: tuple[str, ...],
    focus_tags: tuple[str, ...],
    local_start_times: tuple[str, ...],
) -> AppointmentDoctorCatalogEntry:
    return AppointmentDoctorCatalogEntry(
        doctor_code=doctor_code,
        display_name=display_name,
        title=title,
        department_code=department_code,
        department_name=department_name,
        source_department_name=department_name,
        specialties=specialties,
        focus_tags=focus_tags,
        bio=bio,
        source_url=source_url,
        weekly_slot_rules=_daily_rules(local_start_times),
    )


APPOINTMENT_DOCTOR_CATALOG = (
    _entry(
        "fjfy-pedsurg-liu-mingkun", "刘明坤", "副主任医师",
        "pediatric_surgery", "小儿外科",
        "小儿普外、肝胆与肝肠疾病、新生儿外科、微创及围手术期营养",
        _PEDSURG_SOURCE,
        ("小儿普外", "肝胆疾病", "新生儿外科"),
        ("小儿普外", "肝胆疾病", "新生儿外科", "围手术期营养"),
        ("08:30", "10:10", "14:20"),
    ),
    _entry(
        "fjfy-pedsurg-lin-yu", "林宇", "副主任医师",
        "pediatric_surgery", "小儿外科",
        "小儿胃肠外科、新生儿外科、胎儿外科、先天性胃肠道疾病",
        _PEDSURG_SOURCE,
        ("小儿胃肠外科", "新生儿外科", "先天性胃肠道疾病"),
        ("小儿胃肠外科", "新生儿外科", "胎儿外科", "先天性胃肠道疾病"),
        ("08:50", "11:00", "15:30"),
    ),
    _entry(
        "fjfy-pedsurg-huang-wenhua", "黄文华", "主治医师",
        "pediatric_surgery", "小儿外科",
        "阑尾炎、肠套叠、肠梗阻、先天性巨结肠及常见小儿外科疾病",
        _PEDSURG_SOURCE,
        ("阑尾炎", "肠套叠", "肠梗阻"),
        ("阑尾炎", "肠套叠", "肠梗阻", "先天性巨结肠"),
        ("09:20", "13:50", "16:10"),
    ),
    _entry(
        "fjfy-pedsurg-shen-yong", "沈勇", "主治医师",
        "pediatric_surgery", "小儿外科",
        "常见小儿外科、腹痛、便秘、便血、腹泻及先天性消化道疾病",
        _PEDSURG_SOURCE,
        ("常见小儿外科", "腹痛", "便秘"),
        ("常见小儿外科", "腹痛", "便秘", "便血", "腹泻", "先天性消化道疾病"),
        ("09:10", "14:40", "16:30"),
    ),
    _entry(
        "fjfy-pediatrics-ye-hong", "叶红", "副主任医师",
        "pediatrics", "小儿科", "小儿消化系统疾病、胃炎、腹泻",
        _PEDIATRICS_SOURCE,
        ("小儿消化系统疾病", "胃炎", "腹泻"),
        ("小儿消化系统疾病", "胃炎", "腹泻"),
        ("08:20", "10:20", "14:00"),
    ),
    _entry(
        "fjfy-pediatrics-lin-hai", "林海", "主任医师",
        "pediatrics", "小儿科",
        "儿童危重病识别、心血管及儿科疑难病，包括迁延性腹泻与营养不良",
        _PEDIATRICS_SOURCE,
        ("儿童危重病识别", "儿科疑难病", "营养不良"),
        ("儿童危重病识别", "心血管疾病", "儿科疑难病", "迁延性腹泻", "营养不良"),
        ("08:40", "11:10", "15:00"),
    ),
    _entry(
        "fjfy-pediatrics-wang-shibiao", "王世彪", "主任医师、副教授",
        "pediatrics", "小儿科", "小儿呼吸道疾病、肺炎与哮喘",
        _PEDIATRICS_SOURCE,
        ("小儿呼吸道疾病", "肺炎", "哮喘"),
        ("小儿呼吸道疾病", "肺炎", "哮喘"),
        ("09:00", "13:40", "16:00"),
    ),
    _entry(
        "fjfy-pediatrics-qian-hengqiang", "钱亨强", "主任医师、副教授",
        "pediatrics", "小儿科", "小儿肾脏、泌尿系统感染、浮肿与遗尿",
        _PEDIATRICS_SOURCE,
        ("小儿肾脏", "泌尿系统感染", "遗尿"),
        ("小儿肾脏", "泌尿系统感染", "浮肿", "遗尿"),
        ("09:30", "14:20", "16:20"),
    ),
    _entry(
        "fjfy-childhealth-liu-xiumei", "刘秀梅", "副主任医师、副教授",
        "child_health", "儿童保健科",
        "儿童营养性疾病、体格发育、喂养困难及发育行为问题",
        _CHILD_HEALTH_SOURCE,
        ("儿童营养性疾病", "体格发育", "喂养困难"),
        ("儿童营养性疾病", "体格发育", "喂养困难", "发育行为问题"),
        ("08:30", "10:30", "14:30"),
    ),
    _entry(
        "fjfy-childhealth-chen-xi", "陈曦", "主任医师",
        "child_health", "儿童保健科", "营养喂养、营养不良、肥胖与生长发育",
        _CHILD_HEALTH_SOURCE,
        ("营养喂养", "营养不良", "生长发育"),
        ("营养喂养", "营养不良", "肥胖", "生长发育"),
        ("08:50", "11:20", "15:10"),
    ),
    _entry(
        "fjfy-childhealth-xiao-ziru", "肖子如", "副主任医师",
        "child_health", "儿童保健科",
        "婴幼儿营养性疾病、生长发育异常筛查及儿科常见病",
        _CHILD_HEALTH_SOURCE,
        ("婴幼儿营养性疾病", "生长发育异常筛查", "儿科常见病"),
        ("婴幼儿营养性疾病", "生长发育异常筛查", "儿科常见病"),
        ("09:10", "13:50", "16:10"),
    ),
    _entry(
        "fjfy-childhealth-lian-dahua", "连大华", "副主任医师",
        "child_health", "儿童保健科", "儿童保健、儿童营养及营养性疑难病症",
        _CHILD_HEALTH_SOURCE,
        ("儿童保健", "儿童营养", "营养性疑难病症"),
        ("儿童保健", "儿童营养", "营养性疑难病症"),
        ("09:40", "14:10", "16:30"),
    ),
    _entry(
        "fjfy-neonatology-xu-ying", "徐颖", "副主任医师",
        "neonatology", "新生儿科",
        "新生儿黄疸、牛奶蛋白过敏、胃食管反流、腹泻、肠炎、血便及营养保健",
        _NEONATOLOGY_SOURCE,
        ("新生儿黄疸", "牛奶蛋白过敏", "胃食管反流"),
        ("新生儿黄疸", "牛奶蛋白过敏", "胃食管反流", "腹泻", "肠炎", "血便", "营养保健"),
        ("08:20", "10:40", "14:40"),
    ),
    _entry(
        "fjfy-neonatology-wang-jianyun", "王建云", "主任医师",
        "neonatology", "新生儿科", "儿科常见病、新生儿黄疸、感染及新生儿脑病",
        _NEONATOLOGY_SOURCE,
        ("新生儿黄疸", "感染", "新生儿脑病"),
        ("儿科常见病", "新生儿黄疸", "感染", "新生儿脑病"),
        ("08:50", "11:00", "15:00"),
    ),
    _entry(
        "fjfy-neonatology-chen-hanqiang", "陈涵强", "主任医师、教授",
        "neonatology", "新生儿科", "新生儿复杂疑难病、危重症、感染和呼吸衰竭",
        _NEONATOLOGY_SOURCE,
        ("新生儿复杂疑难病", "危重症", "呼吸衰竭"),
        ("新生儿复杂疑难病", "危重症", "感染", "呼吸衰竭"),
        ("09:20", "13:40", "16:00"),
    ),
    _entry(
        "fjfy-neonatology-yang-changyi", "杨长仪", "主任医师、副教授",
        "neonatology", "新生儿科",
        "新生儿呼吸衰竭、早产儿与低出生体重儿并发症、感染",
        _NEONATOLOGY_SOURCE,
        ("新生儿呼吸衰竭", "早产儿", "感染"),
        ("新生儿呼吸衰竭", "早产儿", "低出生体重儿并发症", "感染"),
        ("09:40", "14:20", "16:20"),
    ),
    _entry(
        "fjfy-gynecology-yao-baochai", "姚宝钗", "主任医师、教授",
        "gynecology", "妇科", "子宫内膜异位症、子宫肌瘤、卵巢肿瘤及不孕症",
        _GYNECOLOGY_SOURCE,
        ("子宫内膜异位症", "子宫肌瘤", "卵巢肿瘤"),
        ("子宫内膜异位症", "子宫肌瘤", "卵巢肿瘤", "不孕症"),
        ("08:30", "10:30", "14:30"),
    ),
    _entry(
        "fjfy-gynecology-xie-xi", "谢熙", "主任医师",
        "gynecology", "妇科", "妇科微创、良性肿瘤、子宫内膜异位症及不孕不育",
        _GYNECOLOGY_SOURCE,
        ("妇科微创", "良性肿瘤", "子宫内膜异位症"),
        ("妇科微创", "良性肿瘤", "子宫内膜异位症", "不孕不育"),
        ("08:50", "11:10", "15:10"),
    ),
    _entry(
        "fjfy-gynecology-zhang-baixue", "张白雪", "主任医师",
        "gynecology", "妇科", "妇科常见病、疑难病及难治性子宫内膜异位症",
        _GYNECOLOGY_SOURCE,
        ("妇科常见病", "疑难病", "子宫内膜异位症"),
        ("妇科常见病", "疑难病", "子宫内膜异位症"),
        ("09:10", "13:50", "16:10"),
    ),
    _entry(
        "fjfy-gynecology-zheng-xiangqin", "郑祥钦", "主任医师",
        "gynecology", "妇科", "妇科肿瘤、子宫内膜异位症、生殖道出血、炎症及盆底疾病",
        _GYNECOLOGY_SOURCE,
        ("妇科肿瘤", "生殖道出血", "盆底疾病"),
        ("妇科肿瘤", "子宫内膜异位症", "生殖道出血", "炎症", "盆底疾病"),
        ("09:30", "14:10", "16:30"),
    ),
)


_CATALOG_BY_DEPARTMENT: Mapping[str, tuple[AppointmentDoctorCatalogEntry, ...]] = (
    MappingProxyType(
        {
            code: tuple(
                entry
                for entry in APPOINTMENT_DOCTOR_CATALOG
                if entry.department_code == code
            )
            for code in dict.fromkeys(
                entry.department_code for entry in APPOINTMENT_DOCTOR_CATALOG
            )
        }
    )
)


_FOCUS_ALIAS_OVERRIDES: Mapping[str, str] = MappingProxyType(
    {"急性阑尾炎(待排除)": "阑尾炎"}
)
_FOCUS_ALIASES: Mapping[str, str] = MappingProxyType(
    {
        **{
            tag: tag
            for doctor in APPOINTMENT_DOCTOR_CATALOG
            for tag in doctor.focus_tags
        },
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
    """Map complete approved direction labels to catalog focus tags."""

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
    """Generate today's remaining slots from ISO weekday rules in Shanghai time."""

    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    local_now = now.astimezone(_SHANGHAI)
    local_date = local_now.date()
    slots: list[AppointmentSlot] = []
    for rule in doctor.weekly_slot_rules:
        if rule.weekday != local_date.isoweekday():
            continue
        for local_start in rule.local_start_times:
            hour, minute = (int(part) for part in local_start.split(":"))
            starts_local = datetime.combine(
                local_date,
                time(hour=hour, minute=minute),
                tzinfo=_SHANGHAI,
            )
            if starts_local <= local_now:
                continue
            starts_at = starts_local.astimezone(UTC)
            if (doctor.doctor_code, starts_at) in occupied_slots:
                continue
            slots.append(
                AppointmentSlot(
                    starts_at=starts_at,
                    ends_at=(
                        starts_local + timedelta(minutes=rule.duration_minutes)
                    ).astimezone(UTC),
                    display_time=local_start,
                )
            )
    return tuple(sorted(slots, key=lambda slot: slot.starts_at))


def _display_tags(
    entry: AppointmentDoctorCatalogEntry,
    matched_tags: tuple[str, ...],
) -> tuple[str, ...]:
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
    """Rank only same-department doctors and attach their remaining slots."""

    del action  # Generic safety action is intentionally excluded from medical matching.
    visit_direction = select_visit_direction(possible_directions)
    normalized_tags = normalize_focus_tags(possible_directions)
    ranked: list[tuple[int, int, MatchedAppointmentDoctor]] = []
    for index, entry in enumerate(_CATALOG_BY_DEPARTMENT.get(department_code, ())):
        slots = generate_daily_slots(
            entry,
            now=now,
            occupied_slots=occupied_slots,
        )
        if not slots:
            continue
        matched = tuple(tag for tag in normalized_tags if tag in entry.focus_tags)
        display_tags = _display_tags(entry, matched)
        reason = (
            f"擅长{'、'.join(matched)}相关诊疗"
            if matched
            else f"可接诊{entry.department_name}常见疾病"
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
                    specialty_tags=display_tags,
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
