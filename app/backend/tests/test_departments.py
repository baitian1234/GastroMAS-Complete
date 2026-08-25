from __future__ import annotations

import pytest
from pydantic import ValidationError

from gastromas_api.departments import (
    DEPARTMENT_TAXONOMY,
    ResolvedDepartment,
    resolve_department,
)
from gastromas_api.fujian_children_hospital_catalog import PUBLIC_DEPARTMENTS


def test_taxonomy_matches_all_public_departments_plus_emergency() -> None:
    assert {
        (definition.code, definition.name, definition.initial_visit_bookable)
        for definition in DEPARTMENT_TAXONOMY.values()
        if definition.code != "emergency"
    } == {
        (department.code, department.name, department.initial_visit_bookable)
        for department in PUBLIC_DEPARTMENTS
    }


@pytest.mark.parametrize(
    ("department_code", "department_name"),
    [(item.code, item.name) for item in PUBLIC_DEPARTMENTS],
)
def test_resolve_department_maps_every_formal_public_name(
    department_code: str,
    department_name: str,
) -> None:
    resolved = resolve_department([department_name])

    assert resolved.model_dump() == {
        "code": department_code,
        "name": department_name,
        "status": "single",
    }


@pytest.mark.parametrize(
    ("alias", "expected_code", "expected_name"),
    [
        ("小儿外科", "pediatric_general_surgery", "小儿普外科"),
        ("儿外科", "pediatric_general_surgery", "小儿普外科"),
        ("小儿科", "pediatrics", "儿科"),
    ],
)
def test_resolve_department_keeps_only_approved_compatibility_aliases(
    alias: str,
    expected_code: str,
    expected_name: str,
) -> None:
    resolved = resolve_department([alias])

    assert resolved.code == expected_code
    assert resolved.name == expected_name
    assert resolved.status == "single"


@pytest.mark.parametrize("value", ["  儿科  ", "儿科。", "（儿科）"])
def test_resolve_department_allows_presentation_normalization(value: str) -> None:
    assert resolve_department([value]).name == "儿科"


@pytest.mark.parametrize(
    "old_or_near_miss",
    ["消化内科", "胃肠外科", "建议儿科", "儿科门诊", "未知科室"],
)
def test_resolve_department_rejects_non_directory_or_near_miss_names(
    old_or_near_miss: str,
) -> None:
    assert resolve_department([old_or_near_miss]).model_dump() == {
        "code": None,
        "name": None,
        "status": "unmapped",
    }


def test_multiple_aliases_for_one_department_are_single() -> None:
    resolved = resolve_department(["小儿普外科", "小儿外科", "儿外科"])
    assert resolved.code == "pediatric_general_surgery"
    assert resolved.status == "single"


def test_different_departments_or_known_unknown_mix_are_ambiguous() -> None:
    assert resolve_department(["儿科", "神经内科"]).status == "ambiguous"
    assert resolve_department(["儿科", "伪造科室"]).status == "ambiguous"


@pytest.mark.parametrize("departments", [[], [""], ["  "], ["未知科室"]])
def test_empty_or_unknown_departments_are_unmapped(departments: list[str]) -> None:
    assert resolve_department(departments).status == "unmapped"


def test_emergency_overrides_routine_values_and_urgency() -> None:
    assert resolve_department(["儿科", "急诊"]).status == "emergency"
    assert resolve_department(["儿科"], urgency="emergency").model_dump() == {
        "code": "emergency",
        "name": "急诊科",
        "status": "emergency",
    }


def test_priority_uses_normal_routine_resolution() -> None:
    assert resolve_department(["儿科"], urgency="priority").status == "single"


def test_unknown_urgency_is_rejected() -> None:
    with pytest.raises(ValueError, match="unsupported urgency"):
        resolve_department(["儿科"], urgency="urgent")


@pytest.mark.parametrize(
    "payload",
    [
        {"code": None, "name": None, "status": "single"},
        {"code": "emergency", "name": "急诊科", "status": "single"},
        {"code": "pediatrics", "name": "小儿科", "status": "single"},
        {"code": "pediatrics", "name": "儿科", "status": "emergency"},
        {"code": "pediatrics", "name": "儿科", "status": "ambiguous"},
        {"code": None, "name": "儿科", "status": "unmapped"},
    ],
)
def test_resolved_department_rejects_inconsistent_combinations(
    payload: dict[str, str | None],
) -> None:
    with pytest.raises(ValidationError, match="inconsistent"):
        ResolvedDepartment.model_validate(payload)
