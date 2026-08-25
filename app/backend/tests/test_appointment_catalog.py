from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from gastromas_api.appointment_catalog import (
    APPOINTMENT_DOCTOR_CATALOG,
    SHANGHAI_TIMEZONE,
    AppointmentDoctorCatalogEntry,
    WeeklySlotRule,
    build_catalog_match,
    generate_daily_slots,
    normalize_focus_tags,
    select_visit_direction,
)


PEDIATRIC_SURGERY_SOURCE = (
    "https://www.haodf.com/hospital/686/keshi/14253/tuijian.html?type=keshi"
)
PEDIATRICS_SOURCE = (
    "https://www.haodf.com/hospital/686/keshi/14248/tuijian.html?type=keshi"
)
CHILD_HEALTH_SOURCE = (
    "https://www.haodf.com/hospital/686/keshi/13436/tuijian.html?type=keshi"
)
NEONATOLOGY_SOURCE = "https://www.haodf.com/hospital/686/keshi/13434.html"
GYNECOLOGY_SOURCE = (
    "https://www.haodf.com/hospital/686/keshi/13713/tuijian.html?type=keshi"
)


EXPECTED_PUBLIC_METADATA = {
    "pediatric_surgery": [
        (
            "刘明坤",
            "副主任医师",
            "小儿外科",
            "小儿普外、肝胆与肝肠疾病、新生儿外科、微创及围手术期营养",
            PEDIATRIC_SURGERY_SOURCE,
        ),
        (
            "林宇",
            "副主任医师",
            "小儿外科",
            "小儿胃肠外科、新生儿外科、胎儿外科、先天性胃肠道疾病",
            PEDIATRIC_SURGERY_SOURCE,
        ),
        (
            "黄文华",
            "主治医师",
            "小儿外科",
            "阑尾炎、肠套叠、肠梗阻、先天性巨结肠及常见小儿外科疾病",
            PEDIATRIC_SURGERY_SOURCE,
        ),
        (
            "沈勇",
            "主治医师",
            "小儿外科",
            "常见小儿外科、腹痛、便秘、便血、腹泻及先天性消化道疾病",
            PEDIATRIC_SURGERY_SOURCE,
        ),
    ],
    "pediatrics": [
        (
            "叶红",
            "副主任医师",
            "小儿科",
            "小儿消化系统疾病、胃炎、腹泻",
            PEDIATRICS_SOURCE,
        ),
        (
            "林海",
            "主任医师",
            "小儿科",
            "儿童危重病识别、心血管及儿科疑难病，包括迁延性腹泻与营养不良",
            PEDIATRICS_SOURCE,
        ),
        (
            "王世彪",
            "主任医师、副教授",
            "小儿科",
            "小儿呼吸道疾病、肺炎与哮喘",
            PEDIATRICS_SOURCE,
        ),
        (
            "钱亨强",
            "主任医师、副教授",
            "小儿科",
            "小儿肾脏、泌尿系统感染、浮肿与遗尿",
            PEDIATRICS_SOURCE,
        ),
    ],
    "child_health": [
        (
            "刘秀梅",
            "副主任医师、副教授",
            "儿童保健科",
            "儿童营养性疾病、体格发育、喂养困难及发育行为问题",
            CHILD_HEALTH_SOURCE,
        ),
        (
            "陈曦",
            "主任医师",
            "儿童保健科",
            "营养喂养、营养不良、肥胖与生长发育",
            CHILD_HEALTH_SOURCE,
        ),
        (
            "肖子如",
            "副主任医师",
            "儿童保健科",
            "婴幼儿营养性疾病、生长发育异常筛查及儿科常见病",
            CHILD_HEALTH_SOURCE,
        ),
        (
            "连大华",
            "副主任医师",
            "儿童保健科",
            "儿童保健、儿童营养及营养性疑难病症",
            CHILD_HEALTH_SOURCE,
        ),
    ],
    "neonatology": [
        (
            "徐颖",
            "副主任医师",
            "新生儿科",
            "新生儿黄疸、牛奶蛋白过敏、胃食管反流、腹泻、肠炎、血便及营养保健",
            NEONATOLOGY_SOURCE,
        ),
        (
            "王建云",
            "主任医师",
            "新生儿科",
            "儿科常见病、新生儿黄疸、感染及新生儿脑病",
            NEONATOLOGY_SOURCE,
        ),
        (
            "陈涵强",
            "主任医师、教授",
            "新生儿科",
            "新生儿复杂疑难病、危重症、感染和呼吸衰竭",
            NEONATOLOGY_SOURCE,
        ),
        (
            "杨长仪",
            "主任医师、副教授",
            "新生儿科",
            "新生儿呼吸衰竭、早产儿与低出生体重儿并发症、感染",
            NEONATOLOGY_SOURCE,
        ),
    ],
    "gynecology": [
        (
            "姚宝钗",
            "主任医师、教授",
            "妇科",
            "子宫内膜异位症、子宫肌瘤、卵巢肿瘤及不孕症",
            GYNECOLOGY_SOURCE,
        ),
        (
            "谢熙",
            "主任医师",
            "妇科",
            "妇科微创、良性肿瘤、子宫内膜异位症及不孕不育",
            GYNECOLOGY_SOURCE,
        ),
        (
            "张白雪",
            "主任医师",
            "妇科",
            "妇科常见病、疑难病及难治性子宫内膜异位症",
            GYNECOLOGY_SOURCE,
        ),
        (
            "郑祥钦",
            "主任医师",
            "妇科",
            "妇科肿瘤、子宫内膜异位症、生殖道出血、炎症及盆底疾病",
            GYNECOLOGY_SOURCE,
        ),
    ],
}

EXPECTED_CONFIGURED_DEPARTMENTS = {
    "pediatric_surgery",
    "pediatrics",
    "child_health",
    "neonatology",
    "gynecology",
    "obstetrics",
    "reproductive_medicine",
    "genetic_counseling",
    "thyroid_breast_surgery",
    "plastic_surgery",
    "prenatal_diagnosis",
    "pediatric_nephrology",
    "pediatric_ent",
    "pediatric_cardiac_surgery",
    "pediatric_thoracic_surgery",
    "pediatric_orthopedics",
    "urology",
    "andrology",
    "ophthalmology",
    "stomatology",
    "traditional_chinese_medicine",
    "acupuncture",
}

EXPECTED_INCREMENTAL_DOCTORS = {
    "obstetrics": {"卢芳", "刘兆董", "刘青闽", "陈水仙"},
    "reproductive_medicine": {"郑备红", "徐慧灵", "廖秀花", "姜雯雯"},
    "genetic_counseling": {"何淑琼", "林娜", "何德钦", "李丽英"},
    "thyroid_breast_surgery": {"黄晓曦", "刘瑞磊", "陈壮威"},
    "plastic_surgery": {"陈敏建", "陈平"},
    "prenatal_diagnosis": {"薛会丽", "郭丹华", "江夏丽"},
    "pediatric_nephrology": {"赵锋"},
    "pediatric_ent": {"潘旭烽"},
    "pediatric_cardiac_surgery": {"洪俊杰"},
    "pediatric_thoracic_surgery": {"黄晋熙"},
    "pediatric_orthopedics": {"陈辉", "王剑峰"},
    "urology": {"许隆耀"},
    "andrology": {"康跃凡", "李长模"},
    "ophthalmology": {"陈金国", "周月惠"},
    "stomatology": {"何辉", "蔡泓贝"},
    "traditional_chinese_medicine": {"许金榜"},
    "acupuncture": {"杨娟", "游秀密", "邱展业"},
}


def _catalog_by_department() -> dict[str, list[AppointmentDoctorCatalogEntry]]:
    grouped: dict[str, list[AppointmentDoctorCatalogEntry]] = {}
    for entry in APPOINTMENT_DOCTOR_CATALOG:
        grouped.setdefault(entry.department_code, []).append(entry)
    return grouped


def _at_shanghai(year: int, month: int, day: int, hour: int, minute: int) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=ZoneInfo(SHANGHAI_TIMEZONE))


def _doctor_for_time_tests() -> AppointmentDoctorCatalogEntry:
    return AppointmentDoctorCatalogEntry(
        doctor_code="test-doctor",
        display_name="测试医生",
        title="主治医师",
        department_code="pediatrics",
        department_name="小儿科",
        source_department_name="小儿科",
        specialties=("儿科常见病", "腹泻", "营养不良"),
        focus_tags=("儿科常见病", "腹泻", "营养不良"),
        bio="儿科常见病、腹泻与营养不良",
        source_url=PEDIATRICS_SOURCE,
        weekly_slot_rules=(
            WeeklySlotRule(weekday=1, local_start_times=("00:30", "09:00"), duration_minutes=20),
            WeeklySlotRule(weekday=7, local_start_times=("23:55",), duration_minutes=30),
        ),
    )


def test_catalog_contains_exact_approved_public_metadata() -> None:
    grouped = _catalog_by_department()

    actual = {
        code: [
            (
                doctor.display_name,
                doctor.title,
                doctor.source_department_name,
                doctor.bio,
                doctor.source_url,
            )
            for doctor in doctors
        ]
        for code, doctors in grouped.items()
    }

    assert {code: actual[code] for code in EXPECTED_PUBLIC_METADATA} == EXPECTED_PUBLIC_METADATA


def test_catalog_contains_final_same_hospital_department_scope() -> None:
    grouped = _catalog_by_department()

    assert set(grouped) == EXPECTED_CONFIGURED_DEPARTMENTS
    assert {
        code: {doctor.display_name for doctor in grouped[code]}
        for code in EXPECTED_INCREMENTAL_DOCTORS
    } == EXPECTED_INCREMENTAL_DOCTORS
    assert all(
        "haodf.com/hospital/686" in doctor.source_url
        or "youlai.cn/yyk/hospindex/746" in doctor.source_url
        or "fjdaily.com" in doctor.source_url
        or "bohe.cn/hospital/879" in doctor.source_url
        or "doc.39.net" in doctor.source_url
        for doctor in APPOINTMENT_DOCTOR_CATALOG
    )


def test_catalog_integrity_and_formal_department_names() -> None:
    grouped = _catalog_by_department()

    assert set(grouped) == EXPECTED_CONFIGURED_DEPARTMENTS
    assert all(entries for entries in grouped.values())
    doctor_codes = [entry.doctor_code for entry in APPOINTMENT_DOCTOR_CATALOG]
    assert len(doctor_codes) == len(set(doctor_codes))
    assert all(code.startswith("fjfy-") for code in doctor_codes)
    assert all(entry.source_url.startswith("https://") for entry in APPOINTMENT_DOCTOR_CATALOG)
    assert all(entry.department_name == entry.source_department_name for entry in APPOINTMENT_DOCTOR_CATALOG)
    assert len({entry.department_name for entry in APPOINTMENT_DOCTOR_CATALOG}) == 22


def test_every_department_has_a_scheduled_doctor_on_every_iso_weekday() -> None:
    grouped = _catalog_by_department()

    coverage = {
        code: {
            rule.weekday
            for doctor in doctors
            for rule in doctor.weekly_slot_rules
        }
        for code, doctors in grouped.items()
    }

    assert coverage == {code: set(range(1, 8)) for code in EXPECTED_CONFIGURED_DEPARTMENTS}
    assert all(
        1 <= rule.weekday <= 7
        and rule.duration_minutes > 0
        and rule.local_start_times
        for doctor in APPOINTMENT_DOCTOR_CATALOG
        for rule in doctor.weekly_slot_rules
    )


@pytest.mark.parametrize(
    "rule",
    [
        WeeklySlotRule(weekday=1, local_start_times=("08:00",), duration_minutes=20),
        WeeklySlotRule(weekday=7, local_start_times=("23:59",), duration_minutes=1),
    ],
)
def test_weekly_slot_rule_accepts_iso_weekdays_and_valid_local_times(
    rule: WeeklySlotRule,
) -> None:
    assert rule.local_start_times


@pytest.mark.parametrize(
    "kwargs",
    [
        {"weekday": 0, "local_start_times": ("08:00",), "duration_minutes": 20},
        {"weekday": 8, "local_start_times": ("08:00",), "duration_minutes": 20},
        {"weekday": 1, "local_start_times": ("8:00",), "duration_minutes": 20},
        {"weekday": 1, "local_start_times": ("24:00",), "duration_minutes": 20},
        {"weekday": 1, "local_start_times": ("09:60",), "duration_minutes": 20},
        {"weekday": 1, "local_start_times": (), "duration_minutes": 20},
        {"weekday": 1, "local_start_times": ("08:00",), "duration_minutes": 0},
    ],
)
def test_weekly_slot_rule_rejects_invalid_configuration(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        WeeklySlotRule(**kwargs)


def test_weekly_slot_rule_and_catalog_require_deeply_immutable_tuples() -> None:
    with pytest.raises(ValueError, match="tuple"):
        WeeklySlotRule(weekday=1, local_start_times=["09:00"], duration_minutes=20)

    valid_rule = WeeklySlotRule(
        weekday=1,
        local_start_times=("09:00",),
        duration_minutes=20,
    )
    with pytest.raises(ValueError, match="tuple"):
        AppointmentDoctorCatalogEntry(
            doctor_code="mutable-test",
            display_name="测试医生",
            title="主治医师",
            department_code="pediatrics",
            department_name="小儿科",
            source_department_name="小儿科",
            specialties=["腹泻", "营养不良"],
            focus_tags=("腹泻", "营养不良"),
            bio="测试",
            source_url=PEDIATRICS_SOURCE,
            weekly_slot_rules=(valid_rule,),
        )


@pytest.mark.parametrize(
    ("specialties", "focus_tags"),
    [
        ((["腹泻"], "营养不良"), ("腹泻", "营养不良")),
        (("腹泻", "营养不良"), (["腹泻"], "营养不良")),
        (("", "营养不良"), ("腹泻", "营养不良")),
    ],
)
def test_catalog_rejects_mutable_or_empty_nested_tag_values(
    specialties: tuple[object, ...],
    focus_tags: tuple[object, ...],
) -> None:
    with pytest.raises(ValueError, match="strings"):
        AppointmentDoctorCatalogEntry(
            doctor_code="nested-mutable-test",
            display_name="测试医生",
            title="主治医师",
            department_code="pediatrics",
            department_name="小儿科",
            source_department_name="小儿科",
            specialties=specialties,
            focus_tags=focus_tags,
            bio="测试",
            source_url=PEDIATRICS_SOURCE,
            weekly_slot_rules=(
                WeeklySlotRule(
                    weekday=1,
                    local_start_times=("09:00",),
                    duration_minutes=20,
                ),
            ),
        )


def test_slot_rule_rejects_non_string_start_time_and_overlong_recurrence() -> None:
    with pytest.raises(ValueError, match="strings"):
        WeeklySlotRule(
            weekday=1,
            local_start_times=(900,),
            duration_minutes=20,
        )

    with pytest.raises(ValueError, match="one week"):
        WeeklySlotRule(
            weekday=1,
            local_start_times=("09:00",),
            duration_minutes=7 * 24 * 60 + 1,
        )


@pytest.mark.parametrize(
    "rules",
    [
        (
            WeeklySlotRule(
                weekday=1,
                local_start_times=("09:00", "09:10"),
                duration_minutes=20,
            ),
        ),
        (
            WeeklySlotRule(
                weekday=1,
                local_start_times=("09:00",),
                duration_minutes=20,
            ),
            WeeklySlotRule(
                weekday=1,
                local_start_times=("09:00",),
                duration_minutes=30,
            ),
        ),
        (
            WeeklySlotRule(
                weekday=7,
                local_start_times=("23:55",),
                duration_minutes=30,
            ),
            WeeklySlotRule(
                weekday=1,
                local_start_times=("00:10",),
                duration_minutes=20,
            ),
        ),
    ],
)
def test_catalog_entry_rejects_duplicate_or_overlapping_weekly_slots(
    rules: tuple[WeeklySlotRule, ...],
) -> None:
    with pytest.raises(ValueError, match="overlap"):
        AppointmentDoctorCatalogEntry(
            doctor_code="overlap-test",
            display_name="测试医生",
            title="主治医师",
            department_code="pediatrics",
            department_name="小儿科",
            source_department_name="小儿科",
            specialties=("腹泻", "营养不良"),
            focus_tags=("腹泻", "营养不良"),
            bio="测试",
            source_url=PEDIATRICS_SOURCE,
            weekly_slot_rules=rules,
        )


def test_visit_direction_is_first_nonempty_safe_direction() -> None:
    assert select_visit_direction(["", "  ", "  急性阑尾炎（待排除）  ", "肠梗阻"]) == (
        "急性阑尾炎（待排除）"
    )
    assert select_visit_direction(["", "  "]) is None


def test_focus_aliases_require_complete_values_after_limited_normalization() -> None:
    assert normalize_focus_tags([" 急性阑尾炎(待排除)。 ", "肠梗阻"]) == (
        "阑尾炎",
        "肠梗阻",
    )
    assert normalize_focus_tags(["建议排除急性阑尾炎", "可能肠梗阻"]) == ()


def test_every_catalog_focus_tag_has_an_exact_identity_mapping() -> None:
    all_focus_tags = {
        tag
        for doctor in APPOINTMENT_DOCTOR_CATALOG
        for tag in doctor.focus_tags
    }

    assert set(normalize_focus_tags(sorted(all_focus_tags))) == all_focus_tags


@pytest.mark.parametrize(
    ("department_code", "direction", "expected_first"),
    [
        ("pediatric_surgery", "小儿胃肠外科", "林宇"),
        ("pediatrics", "肺炎", "王世彪"),
        ("child_health", "生长发育", "陈曦"),
        ("neonatology", "呼吸衰竭", "陈涵强"),
        ("gynecology", "妇科肿瘤", "郑祥钦"),
    ],
)
def test_exact_catalog_focus_tags_rank_representative_doctors_across_five_groups(
    department_code: str,
    direction: str,
    expected_first: str,
) -> None:
    matched = build_catalog_match(
        department_code,
        [direction],
        now=_at_shanghai(2026, 8, 24, 0, 1),
    )

    assert matched.doctors[0].display_name == expected_first


def test_matching_uses_all_directions_but_not_generic_action() -> None:
    now = _at_shanghai(2026, 8, 24, 0, 1)  # Monday

    result = build_catalog_match(
        "pediatric_surgery",
        ["腹痛", "急性阑尾炎（待排除）", "肠梗阻"],
        action="新生儿外科",
        now=now,
    )

    assert result.visit_direction == "腹痛"
    assert [doctor.display_name for doctor in result.doctors][0] == "黄文华"
    assert result.doctors[0].specialty_tags[:2] == ("阑尾炎", "肠梗阻")

    action_only = build_catalog_match(
        "pediatric_surgery",
        ["未登记医学方向"],
        action="阑尾炎、肠套叠、肠梗阻",
        now=now,
    )
    assert [doctor.display_name for doctor in action_only.doctors] == [
        "刘明坤",
        "林宇",
        "黄文华",
        "沈勇",
    ]


def test_matching_is_same_department_only_and_deterministic() -> None:
    now = _at_shanghai(2026, 8, 24, 0, 1)  # Monday

    matched = build_catalog_match(
        "pediatrics",
        ["肺炎", "哮喘"],
        now=now,
    )

    assert [doctor.display_name for doctor in matched.doctors][0] == "王世彪"
    assert {doctor.department_name for doctor in matched.doctors} == {"小儿科"}
    assert not ({doctor.display_name for doctor in matched.doctors} - {"叶红", "林海", "王世彪", "钱亨强"})

    zero_overlap = build_catalog_match("pediatrics", ["未登记方向"], now=now)
    assert [doctor.display_name for doctor in zero_overlap.doctors] == [
        "叶红",
        "林海",
        "王世彪",
        "钱亨强",
    ]
    assert zero_overlap.doctors[0].match_reason == "可接诊小儿科常见疾病"


def test_matching_exposes_two_or_three_tags_and_no_percentage_reason() -> None:
    result = build_catalog_match(
        "pediatric_surgery",
        ["急性阑尾炎（待排除）"],
        now=_at_shanghai(2026, 8, 26, 0, 1),  # Wednesday, Huang Wenhua
    )

    assert result.doctors
    assert all(2 <= len(doctor.specialty_tags) <= 3 for doctor in result.doctors)
    assert all("%" not in doctor.match_reason and "％" not in doctor.match_reason for doctor in result.doctors)
    assert result.doctors[0].display_name == "黄文华"
    assert result.doctors[0].specialty_tags[0] == "阑尾炎"
    assert result.doctors[0].match_reason == "擅长阑尾炎相关诊疗"


@pytest.mark.parametrize(
    "department_code",
    [
        "gastroenterology",
        "general_surgery",
        "gastrointestinal_surgery",
        "hepatobiliary_surgery",
        "colorectal_surgery",
        "emergency",
        "unknown",
        "",
    ],
)
def test_departments_without_catalog_never_borrow_doctors(
    department_code: str,
) -> None:
    result = build_catalog_match(
        department_code,
        ["腹痛", "腹泻", "阑尾炎"],
        now=_at_shanghai(2026, 8, 24, 0, 1),
    )

    assert result.doctors == ()


def test_generate_daily_slots_uses_shanghai_sunday_rule_before_utc_midnight() -> None:
    doctor = _doctor_for_time_tests()
    now_utc = datetime(2026, 8, 23, 15, 50, tzinfo=timezone.utc)  # Sunday 23:50 Shanghai

    slots = generate_daily_slots(doctor, now=now_utc)

    assert [(slot.display_time, slot.starts_at, slot.ends_at) for slot in slots] == [
        (
            "23:55",
            datetime(2026, 8, 23, 15, 55, tzinfo=timezone.utc),
            datetime(2026, 8, 23, 16, 25, tzinfo=timezone.utc),
        )
    ]


def test_generate_daily_slots_switches_to_monday_using_shanghai_local_date() -> None:
    doctor = _doctor_for_time_tests()
    now_utc = datetime(2026, 8, 23, 16, 5, tzinfo=timezone.utc)  # Monday 00:05 Shanghai

    slots = generate_daily_slots(doctor, now=now_utc)

    assert [slot.display_time for slot in slots] == ["00:30", "09:00"]
    assert slots[0].starts_at == datetime(2026, 8, 23, 16, 30, tzinfo=timezone.utc)
    assert slots[0].starts_at.tzinfo is timezone.utc
    assert slots[0].ends_at.tzinfo is timezone.utc


def test_generate_daily_slots_filters_past_and_occupied_instants() -> None:
    doctor = _doctor_for_time_tests()
    now = _at_shanghai(2026, 8, 24, 0, 30)
    occupied = {("test-doctor", datetime(2026, 8, 24, 1, 0, tzinfo=timezone.utc))}

    slots = generate_daily_slots(doctor, now=now, occupied_slots=occupied)

    assert slots == ()


def test_build_match_omits_doctor_card_when_all_of_its_slots_are_exhausted() -> None:
    now = _at_shanghai(2026, 8, 24, 0, 1)
    available = build_catalog_match("pediatric_surgery", [], now=now)
    assert [doctor.display_name for doctor in available.doctors] == [
        "刘明坤",
        "林宇",
        "黄文华",
        "沈勇",
    ]
    first_doctor_occupied = {
        (available.doctors[0].doctor_code, slot.starts_at)
        for slot in available.doctors[0].slots
    }

    first_doctor_exhausted = build_catalog_match(
        "pediatric_surgery",
        [],
        now=now,
        occupied_slots=first_doctor_occupied,
    )
    assert [doctor.display_name for doctor in first_doctor_exhausted.doctors] == [
        "林宇",
        "黄文华",
        "沈勇",
    ]

    all_occupied = {
        (doctor.doctor_code, slot.starts_at)
        for doctor in available.doctors
        for slot in doctor.slots
    }
    all_exhausted = build_catalog_match(
        "pediatric_surgery",
        [],
        now=now,
        occupied_slots=all_occupied,
    )

    assert all_exhausted.doctors == ()


def test_slot_generation_rejects_naive_now() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        generate_daily_slots(
            _doctor_for_time_tests(),
            now=datetime(2026, 8, 24, 9, 0),
        )
