"""Canonical, exact-match department taxonomy shared by backend consumers."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal, Mapping, Self, Sequence

from pydantic import BaseModel, ConfigDict, model_validator

from .fujian_children_hospital_catalog import PUBLIC_DEPARTMENTS


DepartmentStatus = Literal["single", "ambiguous", "unmapped", "emergency"]


@dataclass(frozen=True, slots=True)
class DepartmentDefinition:
    """One canonical department and its explicitly approved full-value aliases."""

    code: str
    name: str
    aliases: tuple[str, ...]
    initial_visit_bookable: bool


class ResolvedDepartment(BaseModel):
    """Unambiguous output of exact department resolution."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: str | None
    name: str | None
    status: DepartmentStatus

    @model_validator(mode="after")
    def validate_consistency(self) -> Self:
        if self.status == "emergency":
            valid = self.code == "emergency" and self.name == "急诊科"
        elif self.status == "single":
            definition = DEPARTMENT_TAXONOMY.get(self.code or "")
            valid = (
                definition is not None
                and definition.code != "emergency"
                and self.name == definition.name
            )
        else:
            valid = self.code is None and self.name is None
        if not valid:
            raise ValueError("resolved department fields are inconsistent")
        return self


_COMPATIBILITY_ALIASES = {
    "pediatric_general_surgery": ("小儿外科", "儿外科"),
    "pediatrics": ("小儿科",),
}


_DEPARTMENT_DEFINITIONS = tuple(
    DepartmentDefinition(
        code=department.code,
        name=department.name,
        aliases=(
            department.name,
            *_COMPATIBILITY_ALIASES.get(department.code, ()),
        ),
        initial_visit_bookable=department.initial_visit_bookable,
    )
    for department in PUBLIC_DEPARTMENTS
) + (
    DepartmentDefinition(
        code="emergency",
        name="急诊科",
        aliases=("急诊", "急诊科"),
        initial_visit_bookable=False,
    ),
)


def _normalize_department_value(value: str) -> str:
    """Normalize only presentation-level wrappers around a complete value."""

    normalized = unicodedata.normalize("NFKC", value).strip()
    paired_wrappers = {("(", ")"), ("[", "]"), ("{", "}")}
    while len(normalized) >= 2 and (normalized[0], normalized[-1]) in paired_wrappers:
        normalized = normalized[1:-1].strip()
    return normalized.rstrip("。.!！,，;；:：").strip()


def _build_alias_index() -> Mapping[str, DepartmentDefinition]:
    index: dict[str, DepartmentDefinition] = {}
    for definition in _DEPARTMENT_DEFINITIONS:
        for alias in definition.aliases:
            normalized = _normalize_department_value(alias)
            if normalized in index:
                raise RuntimeError(f"duplicate canonical department alias: {alias}")
            index[normalized] = definition
    return MappingProxyType(index)


DEPARTMENT_TAXONOMY: Mapping[str, DepartmentDefinition] = MappingProxyType(
    {definition.code: definition for definition in _DEPARTMENT_DEFINITIONS}
)
DEPARTMENT_ALIAS_INDEX: Mapping[str, DepartmentDefinition] = _build_alias_index()


def resolve_department(
    departments: Sequence[str],
    urgency: Literal["routine", "priority", "emergency"] = "routine",
) -> ResolvedDepartment:
    """Resolve explicit complete department values without semantic guessing."""

    if urgency not in {"routine", "priority", "emergency"}:
        raise ValueError(f"unsupported urgency: {urgency}")
    if urgency == "emergency":
        return ResolvedDepartment(
            code="emergency", name="急诊科", status="emergency"
        )

    matches: dict[str, DepartmentDefinition] = {}
    has_unknown_nonempty_value = False
    for value in departments:
        if not isinstance(value, str):
            has_unknown_nonempty_value = True
            continue
        normalized = _normalize_department_value(value)
        if not normalized:
            continue
        definition = DEPARTMENT_ALIAS_INDEX.get(normalized)
        if definition is None:
            has_unknown_nonempty_value = True
            continue
        matches[definition.code] = definition

    emergency = matches.get("emergency")
    if emergency is not None:
        return ResolvedDepartment(
            code=emergency.code,
            name=emergency.name,
            status="emergency",
        )

    if len(matches) == 1 and not has_unknown_nonempty_value:
        definition = next(iter(matches.values()))
        return ResolvedDepartment(
            code=definition.code,
            name=definition.name,
            status="single",
        )
    if matches and (len(matches) > 1 or has_unknown_nonempty_value):
        return ResolvedDepartment(code=None, name=None, status="ambiguous")
    return ResolvedDepartment(code=None, name=None, status="unmapped")
