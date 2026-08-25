from __future__ import annotations

import pytest
from pydantic import ValidationError

from gastromas_api.departments import ResolvedDepartment, resolve_department


@pytest.mark.parametrize(
    ("alias", "expected_code", "expected_name", "expected_status"),
    [
        ("小儿外科", "pediatric_surgery", "小儿外科", "single"),
        ("儿外科", "pediatric_surgery", "小儿外科", "single"),
        ("小儿科", "pediatrics", "小儿科", "single"),
        ("儿科", "pediatrics", "小儿科", "single"),
        ("儿童保健科", "child_health", "儿童保健科", "single"),
        ("新生儿科", "neonatology", "新生儿科", "single"),
        ("妇科", "gynecology", "妇科", "single"),
        ("产科", "obstetrics", "产科", "single"),
        ("生殖医学中心", "reproductive_medicine", "生殖中心", "single"),
        ("遗传与优生门诊", "genetic_counseling", "遗传与优生门诊", "single"),
        ("甲状腺乳腺外科", "thyroid_breast_surgery", "甲状腺、乳腺外科", "single"),
        ("整形外科", "plastic_surgery", "整形外科", "single"),
        ("产前诊断中心", "prenatal_diagnosis", "产前诊断中心", "single"),
        ("儿童肾脏病中心", "pediatric_nephrology", "儿童肾脏病中心", "single"),
        ("小儿耳鼻喉科", "pediatric_ent", "小儿耳鼻喉科", "single"),
        ("儿童心外科", "pediatric_cardiac_surgery", "儿童心外科", "single"),
        ("儿童胸外科", "pediatric_thoracic_surgery", "儿童胸外科", "single"),
        ("小儿骨科", "pediatric_orthopedics", "小儿骨科", "single"),
        ("泌尿外科", "urology", "泌尿外科", "single"),
        ("男科", "andrology", "男科", "single"),
        ("眼科", "ophthalmology", "眼科", "single"),
        ("口腔综合科", "stomatology", "口腔综合科", "single"),
        ("中医科", "traditional_chinese_medicine", "中医科", "single"),
        ("针灸科", "acupuncture", "针灸科", "single"),
        ("重症医学科", "critical_care", "重症医学科", "single"),
        ("消化内科", "gastroenterology", "消化内科", "single"),
        ("消化科", "gastroenterology", "消化内科", "single"),
        ("消化专科", "gastroenterology", "消化内科", "single"),
        ("普通外科", "general_surgery", "普通外科", "single"),
        ("普外科", "general_surgery", "普通外科", "single"),
        ("胃肠外科", "gastrointestinal_surgery", "胃肠外科", "single"),
        ("肝胆外科", "hepatobiliary_surgery", "肝胆外科", "single"),
        ("肛肠外科", "colorectal_surgery", "肛肠外科", "single"),
        ("结直肠外科", "colorectal_surgery", "肛肠外科", "single"),
        ("急诊", "emergency", "急诊科", "emergency"),
        ("急诊科", "emergency", "急诊科", "emergency"),
    ],
)
def test_resolve_department_maps_every_exact_alias(
    alias: str,
    expected_code: str,
    expected_name: str,
    expected_status: str,
) -> None:
    resolved = resolve_department([alias], urgency="routine")

    assert resolved.code == expected_code
    assert resolved.name == expected_name
    assert resolved.status == expected_status


@pytest.mark.parametrize(
    "alias",
    ["  消化内科  ", "消化内科。", "（消化内科）"],
)
def test_resolve_department_allows_only_documented_surface_normalization(
    alias: str,
) -> None:
    resolved = resolve_department([alias], urgency="routine")

    assert resolved.code == "gastroenterology"
    assert resolved.name == "消化内科"
    assert resolved.status == "single"


@pytest.mark.parametrize(
    "near_miss",
    ["胃肠", "儿童消化内科", "建议消化内科", "消化内科门诊"],
)
def test_resolve_department_rejects_unregistered_near_misses(
    near_miss: str,
) -> None:
    assert resolve_department([near_miss], urgency="routine").model_dump() == {
        "code": None,
        "name": None,
        "status": "unmapped",
    }


def test_resolve_department_treats_multiple_aliases_for_one_code_as_single() -> None:
    resolved = resolve_department(["消化内科", "消化科", "消化内科"])

    assert resolved.code == "gastroenterology"
    assert resolved.name == "消化内科"
    assert resolved.status == "single"


def test_resolve_department_marks_different_routine_codes_as_ambiguous() -> None:
    resolved = resolve_department(["小儿外科", "儿科"])

    assert resolved.code is None
    assert resolved.name is None
    assert resolved.status == "ambiguous"


def test_resolve_department_fails_closed_for_known_and_unknown_mixed_values() -> None:
    resolved = resolve_department(["小儿外科", "神经内科"])

    assert resolved.code is None
    assert resolved.name is None
    assert resolved.status == "ambiguous"


@pytest.mark.parametrize("departments", [[], [""], ["  "], ["未知科室"]])
def test_resolve_department_marks_empty_or_unknown_values_as_unmapped(
    departments: list[str],
) -> None:
    resolved = resolve_department(departments)

    assert resolved.code is None
    assert resolved.name is None
    assert resolved.status == "unmapped"


def test_resolve_department_prioritizes_exact_emergency_over_routine_ambiguity() -> None:
    resolved = resolve_department(
        ["小儿外科", "神经内科", "急诊", "儿科"]
    )

    assert resolved.code == "emergency"
    assert resolved.name == "急诊科"
    assert resolved.status == "emergency"


def test_resolve_department_authoritative_emergency_urgency_overrides_values() -> None:
    resolved = resolve_department(["消化内科"], urgency="emergency")

    assert resolved.code == "emergency"
    assert resolved.name == "急诊科"
    assert resolved.status == "emergency"


def test_resolve_department_priority_urgency_uses_normal_routine_resolution() -> None:
    resolved = resolve_department(["儿科"], urgency="priority")

    assert resolved.code == "pediatrics"
    assert resolved.name == "小儿科"
    assert resolved.status == "single"


def test_resolve_department_rejects_unknown_urgency_at_runtime() -> None:
    with pytest.raises(ValueError, match="unsupported urgency"):
        resolve_department(["儿科"], urgency="urgent")


@pytest.mark.parametrize(
    "payload",
    [
        {"code": None, "name": None, "status": "single"},
        {"code": "emergency", "name": "急诊科", "status": "single"},
        {"code": "pediatrics", "name": "儿科", "status": "single"},
        {"code": "pediatrics", "name": "小儿科", "status": "emergency"},
        {"code": "pediatrics", "name": "小儿科", "status": "ambiguous"},
        {"code": None, "name": "小儿科", "status": "unmapped"},
    ],
)
def test_resolved_department_rejects_inconsistent_field_combinations(
    payload: dict[str, str | None],
) -> None:
    with pytest.raises(ValidationError, match="inconsistent"):
        ResolvedDepartment.model_validate(payload)
