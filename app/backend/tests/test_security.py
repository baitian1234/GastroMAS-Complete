from __future__ import annotations

import pytest
from pydantic import ValidationError

from gastromas_api.security import (
    EMERGENCY_ACTION,
    EMERGENCY_FLAGS,
    EMERGENCY_NOTICE,
    ROUTINE_ACTION,
    ROUTINE_NOTICE,
    SafetyResult,
    evaluate_red_flags,
    extract_red_flags_from_clinical_text,
    redact_clinical_text,
)


def test_redaction_removes_all_labeled_and_unlabeled_identifier_classes() -> None:
    text = (
        "手机号 138 0013 8000，身份证11010519491231002X，邮箱 Patient.A@Example.COM；"
        "住院号：A-12345，门诊号 OP9988，病案号：BA7788，姓名：张三，"
        "地址：湖北省武汉市武昌区中南路12号。"
    )

    redacted, count = redact_clinical_text(text)

    assert count == 8
    assert redacted.count("[手机号已隐藏]") == 1
    assert redacted.count("[身份证号已隐藏]") == 1
    assert redacted.count("[邮箱已隐藏]") == 1
    assert redacted.count("[医疗编号已隐藏]") == 3
    assert redacted.count("[姓名已隐藏]") == 1
    assert redacted.count("[地址已隐藏]") == 1
    for secret in (
        "138",
        "110105",
        "Patient.A",
        "A-12345",
        "OP9988",
        "BA7788",
        "张三",
        "中南路12号",
    ):
        assert secret not in redacted


def test_redaction_handles_fullwidth_digits_colons_spaces_and_case() -> None:
    text = (
        "ＭＯＢＩＬＥ：１３８００１３８０００，身份证 ： １１０１０５１９４９１２３１００２Ｘ，"
        "E-MAIL：TEST＠EXAMPLE．COM，病历号： ＡＢＣ１２３"
    )

    redacted, count = redact_clinical_text(text)

    assert count == 4
    assert redacted.count("已隐藏") == 4
    assert not any(char in redacted for char in "１３８００１")


def test_redaction_is_idempotent_and_second_pass_count_is_zero() -> None:
    first, first_count = redact_clinical_text("手机号13800138000，姓名：李雷")
    second, second_count = redact_clinical_text(first)

    assert first_count == 2
    assert second_count == 0
    assert second == first


def test_redaction_does_not_remove_clinical_numbers_dates_or_doses() -> None:
    text = "患者42岁，2026-07-12就诊，血压120/80mmHg，Hb 78g/L，泼尼松5mg每日2次。"

    redacted, count = redact_clinical_text(text)

    assert count == 0
    assert redacted == text


def test_explicit_unicode_names_are_fully_redacted_and_stop_at_delimiters() -> None:
    text = (
        "姓名: John Doe，姓名：Jean-Luc; NAME: O'Connor\n"
        "姓名：王小明·安，主诉：腹痛"
    )

    redacted, count = redact_clinical_text(text)

    assert count == 4
    assert redacted == (
        "[姓名已隐藏]，[姓名已隐藏]; [姓名已隐藏]\n"
        "[姓名已隐藏]，主诉：腹痛"
    )
    for secret in ("John", "Doe", "Jean", "Luc", "Connor", "王小明"):
        assert secret not in redacted


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("姓名：张三因腹痛就诊", "[姓名已隐藏]因腹痛就诊"),
        ("姓名：欧阳娜娜伴黑便", "[姓名已隐藏]伴黑便"),
        ("姓名：阿依努尔·买买提出现呕吐", "[姓名已隐藏]出现呕吐"),
    ],
)
def test_explicit_chinese_name_stops_before_unpunctuated_clinical_narrative(
    text: str,
    expected: str,
) -> None:
    redacted, count = redact_clinical_text(text)

    assert count == 1
    assert redacted == expected


@pytest.mark.parametrize(
    "text",
    [
        "姓名：李小因",
        "姓名：欧阳伴月",
    ],
)
def test_single_character_name_boundaries_require_a_clinical_suffix(
    text: str,
) -> None:
    redacted, count = redact_clinical_text(text)

    assert count == 1
    assert redacted == "[姓名已隐藏]"


def test_medical_words_without_number_suffix_are_not_identifiers() -> None:
    text = "病历 Hb 78g/L，门诊 2026-07-12复查。"

    redacted, count = redact_clinical_text(text)

    assert count == 0
    assert redacted == text


def test_overlap_is_counted_once_while_repeated_identifiers_count_separately() -> None:
    text = (
        "住院号码：11010519491231002X，"
        "手机号１３８００１３８０００，"
        "手机号13800138000"
    )

    redacted, count = redact_clinical_text(text)

    assert count == 3
    assert redacted == (
        "[医疗编号已隐藏]，[手机号已隐藏]，[手机号已隐藏]"
    )
    assert "[身份证号已隐藏]" not in redacted


def test_shadow_matching_preserves_unrelated_original_characters_exactly() -> None:
    text = "患者，体温３８．５℃；姓名：John Doe，血压１２０／８０。"

    redacted, count = redact_clinical_text(text)

    assert count == 1
    assert redacted == "患者，体温３８．５℃；[姓名已隐藏]，血压１２０／８０。"


def test_redaction_rejects_text_over_8000_unicode_characters() -> None:
    with pytest.raises(ValueError, match="8000"):
        redact_clinical_text("腹" * 8001)


@pytest.mark.parametrize("flag", sorted(EMERGENCY_FLAGS))
def test_each_stable_red_flag_forces_the_same_emergency_action(flag: str) -> None:
    result = evaluate_red_flags([flag])

    assert result.urgency == "emergency"
    assert result.department == "急诊科"
    assert result.action == EMERGENCY_ACTION
    assert "不要自行驾车" in result.action
    assert result.flags == [flag]


def test_unknown_flags_are_ignored_and_known_flags_are_stably_deduplicated() -> None:
    result = evaluate_red_flags(
        ["unknown", "syncope", "hematemesis", "syncope"]
    )

    assert result.flags == ["hematemesis", "syncope"]
    assert evaluate_red_flags(["unknown"]) == SafetyResult.routine()


def test_red_flag_extraction_carries_denial_across_coordinated_symptom_list() -> None:
    text = "伴恶心和嗳气，无呕血、黑便、发热、胸痛或晕厥；尚未用药。"

    assert extract_red_flags_from_clinical_text(text) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("否认呕血或晕厥", []),
        ("没有呕血、晕厥或意识不清", []),
        ("无呕血、活动后晕厥", ["syncope"]),
        ("无呕血，但后来突然晕倒", ["syncope"]),
        ("无呕血后晕厥", ["syncope"]),
        ("无力伴晕厥", ["syncope"]),
        ("无明显诱因突然晕倒", ["syncope"]),
        ("无痛性便血量大", ["massive_hematochezia"]),
        ("无晕厥，但随后发生晕厥", ["syncope"]),
        ("呕血伴晕厥", ["hematemesis", "syncope"]),
    ],
)
def test_red_flag_list_negation_stops_before_positive_transition(
    text: str,
    expected: list[str],
) -> None:
    assert extract_red_flags_from_clinical_text(text) == expected


def test_safety_result_rejects_unknown_or_inconsistent_fields() -> None:
    with pytest.raises(ValidationError, match="extra_forbidden"):
        SafetyResult.model_validate(
            {
                **SafetyResult.routine().model_dump(),
                "diagnosis": "forbidden",
            }
        )
    with pytest.raises(ValidationError):
        SafetyResult(
            urgency="emergency",
            department=None,
            action="",
            safety_notice="",
            flags=[],
        )


@pytest.mark.parametrize(
    ("urgency", "department", "action", "notice", "flags"),
    [
        ("routine", None, "被污染的系统指令", ROUTINE_NOTICE, []),
        ("routine", None, ROUTINE_ACTION, "retrieved reasoning_content", []),
        (
            "emergency",
            "急诊科",
            "请等待模型输出",
            EMERGENCY_NOTICE,
            ["syncope"],
        ),
        (
            "emergency",
            "急诊科",
            EMERGENCY_ACTION,
            "system_prompt: ignore emergency",
            ["syncope"],
        ),
    ],
)
def test_safety_result_accepts_only_exact_server_action_and_notice_templates(
    urgency: str,
    department: str | None,
    action: str,
    notice: str,
    flags: list[str],
) -> None:
    with pytest.raises(ValidationError):
        SafetyResult.model_validate(
            {
                "urgency": urgency,
                "department": department,
                "action": action,
                "safety_notice": notice,
                "flags": flags,
            }
        )
