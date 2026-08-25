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

# Short tags copied verbatim from the reviewed public specialty descriptions.
_PUBLIC_FOCUS_TERMS_BY_DEPARTMENT: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "pediatric_general_surgery": (
            "先天性巨结肠", "胆道闭锁", "腹腔镜阑尾切除术", "阑尾炎",
            "肛门闭锁", "腹股沟斜疝", "小儿疝气", "鞘膜积液", "包茎",
            "隐睾", "肠套叠", "肠梗阻", "便秘", "腹痛", "血管瘤",
            "淋巴管瘤", "肾积水", "尿道下裂", "漏斗胸", "肺囊腺瘤",
            "新生儿外科", "小儿肿瘤",
        ),
        "pediatrics": (
            "炎症性肠病", "幽门螺杆菌感染", "消化性溃疡", "胃食管反流",
            "牛奶蛋白过敏", "功能性胃肠病", "喂养困难", "儿童营养",
            "免疫缺陷病", "湿疹", "肺炎", "呼吸道感染", "乳糖不耐受",
            "胆汁淤积症", "肝功能异常", "儿童支气管镜检查",
        ),
        "developmental_behavioral_pediatrics": (
            "语言发育迟缓", "注意缺陷多动障碍", "孤独症谱系障碍", "抽动症",
            "多动症", "生长迟缓", "睡眠问题", "喂养困难",
        ),
        "heart_center": (
            "先天性心脏病", "心律失常", "室间隔缺损", "房间隔缺损",
            "肺动脉吊带", "气管狭窄", "房室传导阻滞",
        ),
        "pediatric_urology": (
            "尿频", "遗尿", "神经源性膀胱", "肾结石", "肾积水", "尿道下裂",
            "隐睾", "鞘膜积液", "腹股沟斜疝", "包茎", "尿路感染",
        ),
        "neurosurgery": (
            "颅脑外伤", "脑积水", "蛛网膜囊肿", "脊柱裂", "狭颅症",
            "脑肿瘤", "脑出血", "脊髓栓系",
        ),
        "dermatology": (
            "湿疹", "特应性皮炎", "荨麻疹", "婴儿血管瘤", "血管瘤",
            "鲜红斑痣", "咖啡斑", "瘢痕疙瘩",
        ),
        "nephrology_rheumatology_immunology": (
            "肾病综合征", "血尿", "狼疮性肾炎", "系统性红斑狼疮", "蛋白尿",
            "紫癜性肾炎", "过敏性紫癜", "IgA肾病", "泌尿道感染",
        ),
        "orthopedics": (
            "髋关节发育不良", "多指", "并指", "儿童骨折", "马蹄内翻足",
            "斜颈", "骨关节感染",
        ),
        "rehabilitation": (
            "生长发育迟缓", "孤独症", "注意力缺陷多动障碍", "抽动症",
            "语言发育迟缓", "脊柱侧弯", "斜颈", "脑瘫",
        ),
        "neonatal_surgery": (
            "新生儿外科", "先天性巨结肠", "肠闭锁", "膈疝", "腹裂",
            "腹泻", "过敏性疾病",
        ),
        "plastic_burn_surgery": (
            "烧伤", "创面修复", "瘢痕疙瘩", "漏斗胸", "鸡胸", "纵隔肿瘤",
        ),
        "neurology": (
            "癫痫", "热性惊厥", "抽动障碍", "注意缺陷多动障碍",
            "发育迟缓", "智力障碍", "自身免疫性脑炎", "中枢神经系统脱髓鞘病",
        ),
        "pediatric_pulmonology": (
            "反复咳嗽", "喘息", "肺炎", "肺功能下降", "气管镜取异物",
        ),
        "endocrinology_genetics_metabolism": (
            "儿童糖尿病", "性早熟", "矮小症", "甲状腺疾病", "生长发育评估",
        ),
        "allergy_immunology": (
            "支气管哮喘", "慢性咳嗽", "反复喘息", "过敏性鼻炎", "食物过敏",
            "特应性皮炎", "荨麻疹",
        ),
        "otolaryngology": (
            "腺样体肥大", "扁桃体肥大", "分泌性中耳炎", "鼻炎", "中耳炎",
            "鼻窦炎", "听力障碍", "口呼吸", "鼾症", "喉软化",
        ),
        "ultrasound": ("髋关节疾病",),
        "pediatric_ophthalmology": (
            "近视", "远视", "散光", "斜视", "弱视", "早产儿视网膜病变",
            "泪道阻塞", "倒睫",
        ),
        "stomatology": (
            "牙齿疼痛", "牙外伤", "龋病", "牙髓病", "根尖周病", "地包天",
            "舌系带过短", "牙周疾病", "牙齿不齐",
        ),
        "traditional_chinese_medicine": (
            "过敏性鼻炎", "消化不良", "慢性腹泻", "便秘", "抽动症",
            "慢性咳嗽", "性早熟", "遗尿",
        ),
        "radiology": ("妇儿影像诊断",),
        "thoracic_surgery": (
            "肺囊腺瘤", "隔离肺", "漏斗胸", "鸡胸", "手汗症", "纵隔肿瘤",
        ),
        "cardiology": ("高血压病", "冠心病", "心衰", "心律失常"),
    }
)


def _public_focus_tags(department_code: str, doctor: PublicDoctor) -> tuple[str, ...]:
    if doctor.specialty is None:
        return ()
    return tuple(
        term
        for term in _PUBLIC_FOCUS_TERMS_BY_DEPARTMENT.get(department_code, ())
        if term in doctor.specialty
    )


def _build_catalog() -> tuple[AppointmentDoctorCatalogEntry, ...]:
    entries: list[AppointmentDoctorCatalogEntry] = []
    for department in PUBLIC_DEPARTMENTS:
        for index, doctor in enumerate(department.doctors):
            tags = _public_focus_tags(department.code, doctor)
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
                    bio=(
                        doctor.specialty
                        if doctor.specialty is not None
                        else "公开主页暂未列出个人擅长"
                    ),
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
    {"急性阑尾炎(待排除)": "腹腔镜阑尾切除术"}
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
