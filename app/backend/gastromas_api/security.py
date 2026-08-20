"""Defensive clinical-text redaction and deterministic emergency gating."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal, Self, TypeAlias

from pydantic import BaseModel, ConfigDict, Field, model_validator


RedFlag: TypeAlias = Literal[
    "hematemesis",
    "massive_hematochezia",
    "syncope",
    "severe_dyspnea",
    "severe_chest_pain",
    "altered_consciousness",
    "unable_to_stand",
]
RED_FLAG_ORDER: tuple[RedFlag, ...] = (
    "hematemesis",
    "massive_hematochezia",
    "syncope",
    "severe_dyspnea",
    "severe_chest_pain",
    "altered_consciousness",
    "unable_to_stand",
)
EMERGENCY_FLAGS = frozenset(RED_FLAG_ORDER)
EMERGENCY_ACTION = "请立即联系120急救或前往最近急诊，不要自行驾车。"
EMERGENCY_NOTICE = "危险信号优先于智能分析；请立即按急诊建议行动。"
ROUTINE_ACTION = "请继续完成导诊，并根据症状变化及时联系医疗机构。"
ROUTINE_NOTICE = "本导诊不能替代医生面诊；症状加重时请及时就医。"
QUEUE_COMPLAINT_MAX_LENGTH = 300
_REDACTION_PLACEHOLDER = re.compile(r"\[[^\]\r\n]{1,30}\]")

_RED_FLAG_TEXT_PATTERNS: tuple[
    tuple[RedFlag, tuple[re.Pattern[str], ...]], ...
] = (
    (
        "hematemesis",
        (
            re.compile(r"呕血|吐血"),
            re.compile(r"呕吐(?:物)?[^，。！？；\n]{0,6}(?:鲜血|咖啡样)"),
        ),
    ),
    (
        "massive_hematochezia",
        (
            re.compile(r"大量(?:鲜红)?(?:便血|血便|鲜血便)"),
            re.compile(r"(?:便血|血便)[^，。！？；\n]{0,4}(?:很多|不止|量大)"),
            re.compile(r"大便(?:几乎|全)?是血"),
        ),
    ),
    ("syncope", (re.compile(r"晕厥|昏厥|突然晕倒"),)),
    (
        "severe_dyspnea",
        (re.compile(r"呼吸困难|喘不上气|严重憋气|无法呼吸"),),
    ),
    (
        "severe_chest_pain",
        (re.compile(r"剧烈胸痛|胸痛难忍|严重胸痛"),),
    ),
    (
        "altered_consciousness",
        (re.compile(r"意识不清|神志不清|意识模糊|昏迷"),),
    ),
    (
        "unable_to_stand",
        (re.compile(r"无法站立|不能站立|站不起来"),),
    ),
)
_NEGATION_CLAUSE_BOUNDARY = re.compile(r"[，。！？；,!?;\n]|但(?:是)?|然而|可是")
_NEGATION_PREFIX = re.compile(
    r"(?:无|未|没有|否认|不伴|并无|从未)"
    r"(?:明显|明确|任何|相关)?"
    r"(?:曾经|近期|目前|再|再次)?"
    r"(?:有|出现|发生(?:过)?|伴有)?$"
)
_NEGATED_LIST_CONNECTOR = re.compile(r"^(?:[、/]|和|与|及|或|以及|并且)")
_POSITIVE_TRANSITION = re.compile(
    r"后|随后|后来|继而|却|出现|发生|发作|突发|突然|转而|改为|变为"
)

_MEDICAL_NUMBER = re.compile(
    r"(?i)(?:住院|门诊|病案|病历)\s*(?:号码|编号|号)\s*:?\s*"
    r"[A-Z0-9](?:[A-Z0-9 -]{1,30}[A-Z0-9])?"
)
_EXPLICIT_NAME_LABEL = re.compile(
    r"(?i)(?:患者\s*)?(?:姓名|name)\s*:\s*"
)
_CHINESE_NAME_SHAPE = re.compile(
    r"[\u3400-\u9fff]{2,6}(?:·[\u3400-\u9fff]{1,6})?"
)
_CHINESE_MULTI_CHARACTER_BOUNDARIES = (
    "主诉",
    "就诊",
    "出现",
    "自诉",
    "来诊",
    "来院",
    "发现",
    "反复",
    "突发",
    "持续",
    "腹痛",
    "黑便",
    "便血",
    "呕血",
    "呕吐",
    "恶心",
    "腹泻",
    "发热",
)
_CHINESE_SINGLE_CHARACTER_BOUNDARIES = ("因", "诉", "伴")
_CHINESE_CLINICAL_SUFFIXES = (
    "主诉",
    "就诊",
    "出现",
    "腹痛",
    "黑便",
    "便血",
    "呕血",
    "呕吐",
    "恶心",
    "腹泻",
    "发热",
    "腹胀",
    "黄疸",
    "胸痛",
    "头晕",
    "疼痛",
    "不适",
    "昨日",
    "今日",
    "近日",
    "近",
    "反复",
    "持续",
    "突发",
    "间断",
    "进行性",
    "餐后",
    "夜间",
    "有",
    "无",
)
_NEXT_FIELD_LABEL = re.compile(
    r"(?i)(?:"
    r"姓名|name|主诉|chief\s*complaint|手机(?:号|号码)?|mobile|phone|"
    r"身份证(?:号|号码)?|id(?:entity)?(?:\s*(?:card|number|no\.?))?|"
    r"邮箱|e-?mail|地址|住址|address|性别|sex|年龄|age|"
    r"住院(?:号|号码|编号)|门诊(?:号|号码|编号)|"
    r"病案(?:号|号码|编号)|病历(?:号|号码|编号)"
    r")\s*:"
)
_EXPLICIT_ADDRESS = re.compile(
    r"(?i)(?:现住址|家庭住址|联系地址|住址|地址|address)\s*:\s*"
    r"[^,，;；。\n]{4,120}"
)
_EMAIL = re.compile(
    r"(?i)(?<![A-Z0-9._%+\-])"
    r"[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,}"
    r"(?![A-Z0-9._%+\-])"
)
_IDENTITY_CARD = re.compile(
    r"(?<![0-9A-Z])(?:"
    r"(?:\d[\s-]*){17}[0-9Xx]"
    r"|(?:\d[\s-]*){14}\d"
    r")(?![0-9A-Z])"
)
_MOBILE = re.compile(
    r"(?<!\d)(?:\+?86[\s-]*)?1[3-9](?:[\s-]*\d){9}(?!\d)"
)
_EXPLICIT_EMAIL = re.compile(
    r"(?i)(?:邮箱|e-?mail)\s*:?\s*"
    r"[A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,}"
    r"(?![A-Z0-9._%+\-])"
)
_EXPLICIT_IDENTITY_CARD = re.compile(
    r"(?i)(?:身份证(?:号码|号)?|identity\s*(?:card|number|no\.?)|id\s*(?:number|no\.?))"
    r"\s*:?\s*(?:(?:\d[\s-]*){17}[0-9Xx]|(?:\d[\s-]*){14}\d)"
    r"(?![0-9A-Z])"
)
_EXPLICIT_MOBILE = re.compile(
    r"(?i)(?:手机(?:号码|号)?|移动电话|联系电话|mobile|phone)"
    r"\s*:?\s*(?:\+?86[\s-]*)?1[3-9](?:[\s-]*\d){9}(?!\d)"
)
_FULLWIDTH_TRANSLATION = {
    **{
        codepoint: codepoint - 0xFEE0
        for start, end in ((0xFF10, 0xFF19), (0xFF21, 0xFF3A), (0xFF41, 0xFF5A))
        for codepoint in range(start, end + 1)
    },
    ord("＠"): ord("@"),
    ord("．"): ord("."),
    ord("："): ord(":"),
    ord("－"): ord("-"),
    ord("＋"): ord("+"),
    ord("／"): ord("/"),
    0x3000: ord(" "),
}
_REDACTION_RULES: tuple[tuple[re.Pattern[str], str, int], ...] = (
    (_MEDICAL_NUMBER, "[医疗编号已隐藏]", 0),
    (_EXPLICIT_ADDRESS, "[地址已隐藏]", 2),
    (_EXPLICIT_EMAIL, "[邮箱已隐藏]", 3),
    (_EMAIL, "[邮箱已隐藏]", 3),
    (_EXPLICIT_IDENTITY_CARD, "[身份证号已隐藏]", 4),
    (_IDENTITY_CARD, "[身份证号已隐藏]", 4),
    (_EXPLICIT_MOBILE, "[手机号已隐藏]", 5),
    (_MOBILE, "[手机号已隐藏]", 5),
)


@dataclass(frozen=True, slots=True)
class _RedactionCandidate:
    start: int
    end: int
    placeholder: str
    priority: int


class SafetyResult(BaseModel):
    """Strict deterministic result produced before any model invocation."""

    model_config = ConfigDict(extra="forbid", strict=True)

    urgency: Literal["routine", "emergency"]
    department: str | None
    action: str = Field(min_length=1, max_length=300)
    safety_notice: str = Field(min_length=1, max_length=300)
    flags: list[RedFlag] = Field(default_factory=list, max_length=len(RED_FLAG_ORDER))

    @model_validator(mode="after")
    def validate_consistency(self) -> Self:
        if self.urgency == "emergency":
            if (
                self.department != "急诊科"
                or self.action != EMERGENCY_ACTION
                or self.safety_notice != EMERGENCY_NOTICE
                or not self.flags
            ):
                raise ValueError("emergency safety result is inconsistent")
        elif (
            self.department is not None
            or self.action != ROUTINE_ACTION
            or self.safety_notice != ROUTINE_NOTICE
            or self.flags
        ):
            raise ValueError("routine safety result is inconsistent")
        return self

    @classmethod
    def routine(cls) -> Self:
        return cls(
            urgency="routine",
            department=None,
            action=ROUTINE_ACTION,
            safety_notice=ROUTINE_NOTICE,
            flags=[],
        )


def redact_clinical_text(text: str) -> tuple[str, int]:
    """Replace direct identifiers with stable placeholders and an exact count."""

    if not isinstance(text, str):
        raise TypeError("clinical text must be a string")
    if len(text) > 8000:
        raise ValueError("clinical text exceeds 8000 Unicode characters")
    shadow = text.translate(_FULLWIDTH_TRANSLATION)
    candidates = _redaction_candidates(shadow)
    selected = _select_non_overlapping(candidates)
    redacted = text
    for candidate in reversed(selected):
        redacted = (
            redacted[: candidate.start]
            + candidate.placeholder
            + redacted[candidate.end :]
        )
    return redacted, len(selected)


def safe_queue_complaint(value: str) -> str:
    """Redact a complete complaint before producing bounded queue text."""

    redacted, _ = redact_clinical_text(value)
    if len(redacted) <= QUEUE_COMPLAINT_MAX_LENGTH:
        return redacted
    for match in _REDACTION_PLACEHOLDER.finditer(redacted):
        if match.start() < QUEUE_COMPLAINT_MAX_LENGTH < match.end():
            prefix_length = QUEUE_COMPLAINT_MAX_LENGTH - len(match.group())
            return redacted[:prefix_length] + match.group()
    return redacted[:QUEUE_COMPLAINT_MAX_LENGTH]


def _redaction_candidates(shadow: str) -> list[_RedactionCandidate]:
    candidates: list[_RedactionCandidate] = []
    for pattern, placeholder, priority in _REDACTION_RULES:
        candidates.extend(
            _RedactionCandidate(
                start=match.start(),
                end=match.end(),
                placeholder=placeholder,
                priority=priority,
            )
            for match in pattern.finditer(shadow)
        )
    candidates.extend(_explicit_name_candidates(shadow))
    return candidates


def _explicit_name_candidates(shadow: str) -> list[_RedactionCandidate]:
    candidates: list[_RedactionCandidate] = []
    for label in _EXPLICIT_NAME_LABEL.finditer(shadow):
        value_start = label.end()
        hard_end = len(shadow)
        next_field = _NEXT_FIELD_LABEL.search(shadow, value_start)
        if next_field is not None:
            hard_end = next_field.start()
        for index in range(value_start, hard_end):
            if shadow[index] in ",，;；\r\n":
                hard_end = index
                break

        if value_start < hard_end and _is_chinese_name_character(
            shadow[value_start]
        ):
            value_end = _chinese_name_end(shadow, value_start, hard_end)
            if value_end is None:
                continue
        else:
            value_end = value_start
            while value_end < hard_end:
                character = shadow[value_end]
                if (
                    character.isalpha()
                    or character.isspace()
                    or character in "·.-'’"
                ):
                    value_end += 1
                    continue
                break
            while value_end > value_start and shadow[value_end - 1].isspace():
                value_end -= 1
        value = shadow[value_start:value_end]
        if len(value) > 80 or sum(character.isalpha() for character in value) < 2:
            continue
        candidates.append(
            _RedactionCandidate(
                start=label.start(),
                end=value_end,
                placeholder="[姓名已隐藏]",
                priority=1,
            )
        )
    return candidates


def _is_chinese_name_character(character: str) -> bool:
    return "\u3400" <= character <= "\u9fff"


def _chinese_name_end(
    shadow: str,
    value_start: int,
    hard_end: int,
) -> int | None:
    trimmed_end = hard_end
    while trimmed_end > value_start and shadow[trimmed_end - 1].isspace():
        trimmed_end -= 1
    value = shadow[value_start:trimmed_end]

    for offset in range(2, len(value)):
        if not _is_chinese_clinical_boundary(value, offset):
            continue
        if _CHINESE_NAME_SHAPE.fullmatch(value[:offset]) is not None:
            return value_start + offset

    if _CHINESE_NAME_SHAPE.fullmatch(value) is not None:
        return trimmed_end
    return None


def _is_chinese_clinical_boundary(value: str, offset: int) -> bool:
    if any(
        value.startswith(boundary, offset)
        for boundary in _CHINESE_MULTI_CHARACTER_BOUNDARIES
    ):
        return True
    for boundary in _CHINESE_SINGLE_CHARACTER_BOUNDARIES:
        if not value.startswith(boundary, offset):
            continue
        suffix = value[offset + len(boundary) :]
        return bool(suffix) and any(
            suffix.startswith(clinical_form)
            for clinical_form in _CHINESE_CLINICAL_SUFFIXES
        )
    return False


def _select_non_overlapping(
    candidates: list[_RedactionCandidate],
) -> list[_RedactionCandidate]:
    ordered = sorted(
        candidates,
        key=lambda candidate: (
            candidate.start,
            -(candidate.end - candidate.start),
            candidate.priority,
        ),
    )
    selected: list[_RedactionCandidate] = []
    last_end = -1
    for candidate in ordered:
        if candidate.start < last_end:
            continue
        selected.append(candidate)
        last_end = candidate.end
    return selected


def evaluate_red_flags(values: Iterable[str]) -> SafetyResult:
    """Evaluate only stable coded flags; unknown values never change urgency."""

    supplied = {value for value in values if isinstance(value, str)}
    active = [flag for flag in RED_FLAG_ORDER if flag in supplied]
    if not active:
        return SafetyResult.routine()
    return SafetyResult(
        urgency="emergency",
        department="急诊科",
        action=EMERGENCY_ACTION,
        safety_notice=EMERGENCY_NOTICE,
        flags=active,
    )


def extract_red_flags_from_clinical_text(text: str) -> list[RedFlag]:
    """Conservatively map explicit, non-negated EMR phrases to stable flags.

    This deterministic safety gate is deliberately narrower than diagnosis. It
    recognizes only high-signal emergency phrases and never asks an LLM to infer
    urgency. Unknown or ambiguous language remains routine rather than being
    promoted through an opaque heuristic.
    """

    if not isinstance(text, str):
        raise TypeError("clinical text must be a string")
    if len(text) > 8_000:
        raise ValueError("clinical text exceeds 8000 Unicode characters")
    normalized = re.sub(r"\s+", "", text.translate(_FULLWIDTH_TRANSLATION))
    active: set[RedFlag] = set()
    for flag, patterns in _RED_FLAG_TEXT_PATTERNS:
        for pattern in patterns:
            if any(
                not _red_flag_match_is_negated(normalized, match.start())
                for match in pattern.finditer(normalized)
            ):
                active.add(flag)
                break
    return [flag for flag in RED_FLAG_ORDER if flag in active]


def _red_flag_match_is_negated(text: str, start: int) -> bool:
    prefix = text[max(0, start - 16) : start]
    clause = _NEGATION_CLAUSE_BOUNDARY.split(prefix)[-1]
    if _NEGATION_PREFIX.search(clause) is not None:
        return True

    # Carry an explicit denial across a short coordinated symptom list, e.g.
    # ``无呕血、黑便、发热、胸痛或晕厥``.  We require the first denied item to
    # be another high-signal red-flag phrase and a list connector to avoid
    # interpreting unrelated phrases such as ``无明显诱因突然晕倒`` as a denial.
    # An affirmative transition terminates the inherited scope.
    for _, patterns in _RED_FLAG_TEXT_PATTERNS:
        for pattern in patterns:
            for earlier in pattern.finditer(clause):
                before = clause[: earlier.start()]
                after = clause[earlier.end() :]
                if (
                    _NEGATION_PREFIX.search(before) is not None
                    and _NEGATED_LIST_CONNECTOR.match(after) is not None
                    and _POSITIVE_TRANSITION.search(after) is None
                ):
                    return True
    return False
