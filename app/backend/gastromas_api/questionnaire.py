"""Single versioned authority for patient questionnaire codes and labels."""

from __future__ import annotations

from types import MappingProxyType
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


QuestionKind = Literal["text", "integer", "single", "multi", "duration"]
ANSWER_SCHEMA_VERSION = "gastromas-questionnaire-v1"


class QuestionnaireOption(BaseModel):
    """One stable answer code with display-only Chinese metadata."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    label: str = Field(min_length=1, max_length=80)
    clinical_label: str | None = Field(default=None, min_length=1, max_length=80)
    exclusive: bool = False
    emergency: bool = False

    @model_validator(mode="after")
    def validate_option_safety_metadata(self) -> "QuestionnaireOption":
        if self.exclusive and self.emergency:
            raise ValueError("an option cannot be both exclusive and emergency")
        return self


class QuestionnaireItem(BaseModel):
    """Immutable server-side questionnaire definition."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    title: str = Field(min_length=1, max_length=120)
    label: str = Field(min_length=1, max_length=80)
    type: QuestionKind
    required: bool
    options: tuple[QuestionnaireOption, ...] = ()
    placeholder: str | None = Field(default=None, max_length=160)
    aliases: tuple[str, ...] = ()

    @model_validator(mode="after")
    def validate_options(self) -> "QuestionnaireItem":
        codes = [option.code for option in self.options]
        if len(codes) != len(set(codes)):
            raise ValueError("question option codes must be unique")
        needs_options = self.type in {"single", "multi", "duration"}
        if needs_options != bool(self.options):
            raise ValueError("question option metadata does not match its type")
        if self.type != "multi" and any(option.exclusive for option in self.options):
            raise ValueError("exclusive metadata is only valid for multi-select")
        return self


def _option(
    code: str,
    label: str,
    *,
    clinical_label: str | None = None,
    exclusive: bool = False,
    emergency: bool = False,
) -> QuestionnaireOption:
    return QuestionnaireOption(
        code=code,
        label=label,
        clinical_label=clinical_label,
        exclusive=exclusive,
        emergency=emergency,
    )


QUESTIONNAIRE: tuple[QuestionnaireItem, ...] = (
    QuestionnaireItem(
        id="age",
        title="请填写您的年龄",
        label="年龄",
        type="integer",
        required=False,
        placeholder="请输入周岁年龄",
    ),
    QuestionnaireItem(
        id="sex",
        title="请选择性别",
        label="性别",
        type="single",
        required=False,
        options=(
            _option("male", "男"),
            _option("female", "女"),
            _option("unknown", "未知"),
        ),
    ),
    QuestionnaireItem(
        id="chief_complaint",
        title="请描述您现在最主要的不适",
        label="主要不适",
        type="text",
        required=True,
        placeholder="例如：饭后上腹胀满、反酸",
        aliases=("chief-complaint",),
    ),
    QuestionnaireItem(
        id="duration",
        title="这种不适持续了多久",
        label="持续时间",
        type="duration",
        required=True,
        options=(
            _option("today", "今日起病"),
            _option("d1_3", "1–3天"),
            _option("d4_7", "4–7天"),
            _option("w1_plus", "1周以上"),
            _option("m1_plus", "1个月以上"),
            _option("unknown", "不确定"),
        ),
    ),
    QuestionnaireItem(
        id="red_flags",
        title="目前是否出现以下危险信号",
        label="危险信号",
        type="multi",
        required=True,
        options=(
            _option("none", "以上均无", clinical_label="无", exclusive=True),
            _option("hematemesis", "呕血", emergency=True),
            _option("massive_hematochezia", "大量便血", emergency=True),
            _option("syncope", "晕厥", emergency=True),
            _option("severe_dyspnea", "明显呼吸困难", emergency=True),
            _option("severe_chest_pain", "明显胸痛", emergency=True),
            _option("altered_consciousness", "意识改变", emergency=True),
            _option("unable_to_stand", "无法站立", emergency=True),
        ),
        aliases=("red-flags",),
    ),
    QuestionnaireItem(
        id="medical_history",
        title="请补充与本次不适相关的既往史",
        label="既往史",
        type="text",
        required=False,
        placeholder="如无特殊情况可留空",
        aliases=("medical-history",),
    ),
    QuestionnaireItem(
        id="medication",
        title="是否有长期用药",
        label="长期用药",
        type="single",
        required=True,
        options=(
            _option("long_term", "有长期用药"),
            _option("none", "无长期用药"),
            _option("unsure", "不确定"),
        ),
    ),
    QuestionnaireItem(
        id="medication_details",
        title="请补充长期用药情况",
        label="用药补充",
        type="text",
        required=False,
        placeholder="可填药物名称、剂量和用法",
    ),
    QuestionnaireItem(
        id="additional_information",
        title="还有什么需要补充的信息",
        label="补充描述",
        type="text",
        required=False,
        placeholder="例如诱因、缓解因素或相关检查",
        aliases=("additional-information",),
    ),
)


QUESTION_BY_ID = MappingProxyType({item.id: item for item in QUESTIONNAIRE})
QUESTION_ALIASES = MappingProxyType(
    {
        alias: item.id
        for item in QUESTIONNAIRE
        for alias in item.aliases
    }
)
QUESTION_LABELS = MappingProxyType({item.id: item.label for item in QUESTIONNAIRE})
CORE_QUESTIONS = frozenset(item.id for item in QUESTIONNAIRE if item.required)


def option_labels(question_id: str) -> dict[str, str]:
    """Return a copy of the code-to-label map for one option question."""

    item = QUESTION_BY_ID[question_id]
    return {option.code: option.label for option in item.options}


def clinical_option_labels(question_id: str) -> dict[str, str]:
    """Return safe labels used to render the submitted clinical summary."""

    item = QUESTION_BY_ID[question_id]
    return {
        option.code: option.clinical_label or option.label
        for option in item.options
    }


DURATION_TEXT = MappingProxyType(clinical_option_labels("duration"))
RED_FLAG_TEXT = MappingProxyType(clinical_option_labels("red_flags"))
MEDICATION_TEXT = MappingProxyType(clinical_option_labels("medication"))
SEX_TEXT = MappingProxyType(clinical_option_labels("sex"))
