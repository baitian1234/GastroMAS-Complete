"""Canonical, exact-match department taxonomy shared by backend consumers."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal, Mapping, Self, Sequence

from pydantic import BaseModel, ConfigDict, model_validator


DepartmentStatus = Literal["single", "ambiguous", "unmapped", "emergency"]


@dataclass(frozen=True, slots=True)
class DepartmentDefinition:
    """One canonical department and its explicitly approved full-value aliases."""

    code: str
    name: str
    aliases: tuple[str, ...]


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


_DEPARTMENT_DEFINITIONS = (
    DepartmentDefinition("pediatric_surgery", "小儿外科", ("小儿外科", "儿外科")),
    DepartmentDefinition("pediatrics", "小儿科", ("小儿科", "儿科")),
    DepartmentDefinition("child_health", "儿童保健科", ("儿童保健科",)),
    DepartmentDefinition("neonatology", "新生儿科", ("新生儿科",)),
    DepartmentDefinition("gynecology", "妇科", ("妇科",)),
    DepartmentDefinition(
        "gastroenterology",
        "消化内科",
        ("消化内科", "消化科", "消化专科"),
    ),
    DepartmentDefinition("general_surgery", "普通外科", ("普通外科", "普外科")),
    DepartmentDefinition("gastrointestinal_surgery", "胃肠外科", ("胃肠外科",)),
    DepartmentDefinition("hepatobiliary_surgery", "肝胆外科", ("肝胆外科",)),
    DepartmentDefinition("colorectal_surgery", "肛肠外科", ("肛肠外科", "结直肠外科")),
    DepartmentDefinition("emergency", "急诊科", ("急诊", "急诊科")),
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
