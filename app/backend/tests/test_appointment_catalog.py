from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from gastromas_api.appointment_catalog import (
    APPOINTMENT_DOCTOR_CATALOG,
    _PUBLIC_FOCUS_TERMS_BY_DEPARTMENT,
    SHANGHAI_TIMEZONE,
    AppointmentDoctorCatalogEntry,
    WeeklySlotRule,
    build_catalog_match,
    generate_daily_slots,
    normalize_focus_tags,
    select_visit_direction,
)
from gastromas_api.fujian_children_hospital_catalog import (
    FUJIAN_CHILDREN_HOSPITAL,
    PUBLIC_DEPARTMENTS,
)


NON_INITIAL_VISIT_DEPARTMENTS = {
    "护理部",
    "超声科",
    "检验科",
    "放射科",
    "放疗科",
    "药剂科",
}

def _at_shanghai(year: int, month: int, day: int, hour: int, minute: int) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=ZoneInfo(SHANGHAI_TIMEZONE))


def _time_test_doctor() -> AppointmentDoctorCatalogEntry:
    return AppointmentDoctorCatalogEntry(
        doctor_code="test-doctor",
        display_name="测试医生",
        title="主治医师",
        department_code="pediatrics",
        department_name="儿科",
        source_department_name="儿科",
        specialties=(),
        focus_tags=(),
        bio="公开主页暂未列出个人擅长",
        source_url="https://www.haodf.com/doctor/1.html",
        weekly_slot_rules=(
            WeeklySlotRule(weekday=1, local_start_times=("00:30", "09:00"), duration_minutes=20),
            WeeklySlotRule(weekday=7, local_start_times=("23:55",), duration_minutes=30),
        ),
    )


def test_public_snapshot_covers_complete_hospital_directory() -> None:
    assert FUJIAN_CHILDREN_HOSPITAL.name == "福建省儿童医院"
    assert FUJIAN_CHILDREN_HOSPITAL.source_url == (
        "https://www.haodf.com/hospital/6972159809/keshi/list.html"
    )
    assert len(PUBLIC_DEPARTMENTS) == 29
    assert sum(len(item.doctors) for item in PUBLIC_DEPARTMENTS) == 109
    assert len({item.name for item in PUBLIC_DEPARTMENTS}) == 29


def test_every_snapshot_link_uses_requested_hospital_or_individual_profile() -> None:
    assert all(
        department.source_url.startswith("https://www.haodf.com/hospital/6972159809/keshi/")
        for department in PUBLIC_DEPARTMENTS
    )
    assert all(
        doctor.profile_url == f"https://www.haodf.com/doctor/{doctor.public_id}.html"
        for department in PUBLIC_DEPARTMENTS
        for doctor in department.doctors
    )
    serialized = repr(PUBLIC_DEPARTMENTS)
    assert "/hospital/686/" not in serialized
    assert all(host not in serialized for host in ("youlai.cn", "fjdaily.com", "bohe.cn", "doc.39.net"))


def test_only_support_departments_are_not_initial_visit_bookable() -> None:
    assert {
        item.name for item in PUBLIC_DEPARTMENTS if not item.initial_visit_bookable
    } == NON_INITIAL_VISIT_DEPARTMENTS


def test_snapshot_codes_and_department_memberships_are_unique() -> None:
    assert len({item.code for item in PUBLIC_DEPARTMENTS}) == 29
    for department in PUBLIC_DEPARTMENTS:
        ids = [doctor.public_id for doctor in department.doctors]
        assert len(ids) == len(set(ids))


def test_runtime_catalog_is_derived_from_every_snapshot_membership() -> None:
    expected = {
        (department.code, doctor.public_id, doctor.name, doctor.title, doctor.profile_url)
        for department in PUBLIC_DEPARTMENTS
        for doctor in department.doctors
    }
    actual = {
        (
            entry.department_code,
            entry.doctor_code.rsplit("-", 1)[-1],
            entry.display_name,
            entry.title,
            entry.source_url,
        )
        for entry in APPOINTMENT_DOCTOR_CATALOG
    }

    assert len(APPOINTMENT_DOCTOR_CATALOG) == 109
    assert actual == expected


def test_missing_public_specialty_is_not_fabricated() -> None:
    missing = [
        entry
        for entry in APPOINTMENT_DOCTOR_CATALOG
        if entry.bio == "公开主页暂未列出个人擅长"
    ]
    assert missing
    assert all(entry.focus_tags == () for entry in missing)
    assert len({entry.doctor_code.rsplit("-", 1)[-1] for entry in missing}) == 30


def test_public_specialty_review_covers_every_doctor_profile() -> None:
    doctors = {
        doctor.public_id: doctor
        for department in PUBLIC_DEPARTMENTS
        for doctor in department.doctors
    }

    assert sum(doctor.specialty is not None for doctor in doctors.values()) == 78
    assert sum(doctor.specialty is None for doctor in doctors.values()) == 30
    assert doctors["9032860864"].specialty.startswith("中西医结合治疗儿科疾病")
    assert doctors["6964433401"].specialty.startswith("擅长胸腔镜微创治疗")
    assert doctors["6964496900"].specialty == (
        "高血压病，冠心病，心衰，心律失常等心脏病诊治。熟悉内科常见病的诊治。"
    )


def test_public_specialty_does_not_include_profile_introduction() -> None:
    doctors = {
        doctor.public_id: doctor
        for department in PUBLIC_DEPARTMENTS
        for doctor in department.doctors
    }

    assert doctors["6964392618"].specialty == (
        "擅长各种类型血管瘤、淋巴管瘤、动静脉畸形、动静脉瘘、K-T综合征、"
        "K-M综合征、血管肉瘤以及各类胎记、皮肤肿物的综合、全方位、优选方案诊治，"
        "治疗方法含血管瘤凝胶外用，各类口服药物治疗、激光治疗、各类硬化剂注射、"
        "血管介入栓塞及手术微创切除等综合治疗。"
    )


def test_every_catalog_membership_has_three_day_schedule_rules() -> None:
    assert all(
        {rule.weekday for rule in entry.weekly_slot_rules} == set(range(1, 8))
        for entry in APPOINTMENT_DOCTOR_CATALOG
    )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"weekday": 0, "local_start_times": ("08:00",), "duration_minutes": 20},
        {"weekday": 8, "local_start_times": ("08:00",), "duration_minutes": 20},
        {"weekday": 1, "local_start_times": ("8:00",), "duration_minutes": 20},
        {"weekday": 1, "local_start_times": (), "duration_minutes": 20},
        {"weekday": 1, "local_start_times": ("08:00",), "duration_minutes": 0},
    ],
)
def test_weekly_slot_rule_rejects_invalid_configuration(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        WeeklySlotRule(**kwargs)


def test_catalog_collections_must_be_immutable_tuples() -> None:
    with pytest.raises(ValueError, match="tuple"):
        WeeklySlotRule(weekday=1, local_start_times=["09:00"], duration_minutes=20)

    rule = WeeklySlotRule(weekday=1, local_start_times=("09:00",), duration_minutes=20)
    with pytest.raises(ValueError, match="tuple"):
        AppointmentDoctorCatalogEntry(
            doctor_code="mutable-test",
            display_name="测试医生",
            title="主治医师",
            department_code="pediatrics",
            department_name="儿科",
            source_department_name="儿科",
            specialties=[],
            focus_tags=(),
            bio="测试",
            source_url="https://www.haodf.com/doctor/1.html",
            weekly_slot_rules=(rule,),
        )


def test_overlapping_weekly_slots_are_rejected() -> None:
    with pytest.raises(ValueError, match="overlap"):
        AppointmentDoctorCatalogEntry(
            doctor_code="overlap-test",
            display_name="测试医生",
            title="主治医师",
            department_code="pediatrics",
            department_name="儿科",
            source_department_name="儿科",
            specialties=(),
            focus_tags=(),
            bio="测试",
            source_url="https://www.haodf.com/doctor/1.html",
            weekly_slot_rules=(
                WeeklySlotRule(weekday=1, local_start_times=("09:00", "09:10"), duration_minutes=20),
            ),
        )


def test_visit_direction_uses_first_nonempty_safe_value() -> None:
    assert select_visit_direction(["", "  ", "  急性阑尾炎（待排除）  ", "肠梗阻"]) == "急性阑尾炎（待排除）"
    assert select_visit_direction(["", "  "]) is None


def test_focus_aliases_require_complete_values() -> None:
    assert normalize_focus_tags([" 急性阑尾炎(待排除)。 "]) == ("腹腔镜阑尾切除术",)
    assert normalize_focus_tags(["建议排除急性阑尾炎"]) == ()


def test_matching_stays_in_formal_department_and_is_deterministic() -> None:
    now = _at_shanghai(2026, 8, 24, 0, 1)
    first = build_catalog_match("pediatrics", ["腹痛"], now=now)
    second = build_catalog_match("pediatrics", ["腹痛"], now=now)

    expected_names = [
        doctor.name
        for department in PUBLIC_DEPARTMENTS
        if department.code == "pediatrics"
        for doctor in department.doctors
    ]
    assert [doctor.display_name for doctor in first.doctors] == expected_names
    assert first == second
    assert {doctor.department_name for doctor in first.doctors} == {"儿科"}
    assert all(doctor.source_url.startswith("https://www.haodf.com/doctor/") for doctor in first.doctors)


def test_matching_uses_reviewed_specialty_without_borrowing_generic_action() -> None:
    now = _at_shanghai(2026, 8, 24, 0, 1)
    match = build_catalog_match(
        "pediatric_general_surgery",
        ["急性阑尾炎（待排除）"],
        action="不应参与匹配",
        now=now,
    )

    assert match.doctors[0].display_name == "陈杰"
    assert match.doctors[0].specialty_tags[0] == "腹腔镜阑尾切除术"
    assert match.doctors[0].match_reason == "公开擅长包含腹腔镜阑尾切除术"


def test_every_specialty_tag_is_verbatim_public_profile_text() -> None:
    assert all(
        tag in entry.bio
        for entry in APPOINTMENT_DOCTOR_CATALOG
        for tag in entry.specialties
    )


def test_every_configured_focus_term_matches_a_doctor_in_its_department() -> None:
    entries_by_department = {
        department_code: [
            entry
            for entry in APPOINTMENT_DOCTOR_CATALOG
            if entry.department_code == department_code
        ]
        for department_code in _PUBLIC_FOCUS_TERMS_BY_DEPARTMENT
    }

    assert all(
        any(term in entry.bio for entry in entries_by_department[department_code])
        for department_code, terms in _PUBLIC_FOCUS_TERMS_BY_DEPARTMENT.items()
        for term in terms
    )


@pytest.mark.parametrize(
    ("department_code", "direction", "expected_doctor"),
    [
        ("pediatrics", "炎症性肠病", "吴海霖"),
        ("developmental_behavioral_pediatrics", "语言发育迟缓", "金志娟"),
        ("otolaryngology", "腺样体肥大", "辛渊"),
        ("pediatric_ophthalmology", "近视", "方成"),
        ("thoracic_surgery", "漏斗胸", "黄晋熙"),
        ("cardiology", "心律失常", "陈志强"),
    ],
)
def test_cross_department_public_specialties_drive_deterministic_ranking(
    department_code: str,
    direction: str,
    expected_doctor: str,
) -> None:
    match = build_catalog_match(
        department_code,
        [direction],
        now=_at_shanghai(2026, 8, 24, 0, 1),
    )

    assert match.doctors[0].display_name == expected_doctor
    assert match.doctors[0].specialty_tags[0] == direction
    assert match.doctors[0].match_reason == f"公开擅长包含{direction}"


@pytest.mark.parametrize("department_code", ["emergency", "unknown", "", "gastroenterology"])
def test_unknown_or_non_directory_departments_never_borrow_doctors(department_code: str) -> None:
    assert build_catalog_match(department_code, ["腹痛"], now=_at_shanghai(2026, 8, 24, 0, 1)).doctors == ()


def test_three_day_window_uses_shanghai_calendar_days() -> None:
    now = _at_shanghai(2026, 8, 23, 23, 50)
    match = build_catalog_match("pediatric_general_surgery", [], now=now)
    local_dates = {
        slot.starts_at.astimezone(ZoneInfo(SHANGHAI_TIMEZONE)).date()
        for doctor in match.doctors
        for slot in doctor.slots
    }
    assert local_dates == {
        _at_shanghai(2026, 8, 24, 0, 0).date(),
        _at_shanghai(2026, 8, 25, 0, 0).date(),
    }


def test_exhausted_doctor_is_omitted_and_other_doctors_remain() -> None:
    now = _at_shanghai(2026, 8, 24, 0, 1)
    available = build_catalog_match("pediatric_general_surgery", [], now=now)
    first = available.doctors[0]
    occupied = {(first.doctor_code, slot.starts_at) for slot in first.slots}

    result = build_catalog_match(
        "pediatric_general_surgery", [], now=now, occupied_slots=occupied
    )
    assert first.doctor_code not in {doctor.doctor_code for doctor in result.doctors}
    assert result.doctors


def test_daily_slots_use_shanghai_time_and_reject_naive_now() -> None:
    doctor = _time_test_doctor()
    now_utc = datetime(2026, 8, 23, 15, 50, tzinfo=timezone.utc)
    slots = generate_daily_slots(doctor, now=now_utc)
    assert [slot.display_time for slot in slots] == ["23:55"]
    assert slots[0].starts_at == datetime(2026, 8, 23, 15, 55, tzinfo=timezone.utc)

    with pytest.raises(ValueError, match="timezone-aware"):
        generate_daily_slots(doctor, now=datetime(2026, 8, 24, 9, 0))
