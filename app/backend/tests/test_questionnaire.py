from pathlib import Path

import pytest

from gastromas_api import questionnaire
from gastromas_api.problems import ProblemException
from gastromas_api.repository import Repository
from gastromas_api.security import EMERGENCY_FLAGS
from gastromas_api.service import CaseService


EXPECTED_QUESTION_IDS = (
    "age",
    "sex",
    "chief_complaint",
    "duration",
    "red_flags",
    "medical_history",
    "medication",
    "medication_details",
    "additional_information",
)


def test_questionnaire_has_one_stable_version_and_exact_nine_questions() -> None:
    assert questionnaire.ANSWER_SCHEMA_VERSION == "gastromas-questionnaire-v1"
    assert tuple(item.id for item in questionnaire.QUESTIONNAIRE) == EXPECTED_QUESTION_IDS
    assert set(questionnaire.QUESTION_BY_ID) == set(EXPECTED_QUESTION_IDS)
    assert questionnaire.CORE_QUESTIONS == frozenset(
        {"chief_complaint", "duration", "red_flags", "medication"}
    )


def test_questionnaire_options_have_stable_codes_and_chinese_labels() -> None:
    assert questionnaire.option_labels("duration") == {
        "today": "今日起病",
        "d1_3": "1–3天",
        "d4_7": "4–7天",
        "w1_plus": "1周以上",
        "m1_plus": "1个月以上",
        "unknown": "不确定",
    }
    assert questionnaire.option_labels("sex") == {
        "male": "男",
        "female": "女",
        "unknown": "未知",
    }
    assert questionnaire.option_labels("medication") == {
        "long_term": "有长期用药",
        "none": "无长期用药",
        "unsure": "不确定",
    }


def test_red_flag_metadata_marks_exclusive_none_and_emergency_options() -> None:
    red_flags = questionnaire.QUESTION_BY_ID["red_flags"]
    metadata = {
        option.code: (option.exclusive, option.emergency)
        for option in red_flags.options
    }

    assert metadata["none"] == (True, False)
    assert all(
        metadata[code] == (False, True)
        for code in metadata
        if code != "none"
    )
    assert {
        option.code for option in red_flags.options if option.emergency
    } == EMERGENCY_FLAGS


def test_case_service_reuses_questionnaire_authority_instead_of_copying_maps() -> None:
    from gastromas_api import service

    assert service.QUESTION_ALIASES is questionnaire.QUESTION_ALIASES
    assert service.QUESTION_LABELS is questionnaire.QUESTION_LABELS
    assert service.DURATION_TEXT is questionnaire.DURATION_TEXT
    assert service.RED_FLAG_TEXT is questionnaire.RED_FLAG_TEXT
    assert service.MEDICATION_TEXT is questionnaire.MEDICATION_TEXT
    assert service.SEX_TEXT is questionnaire.SEX_TEXT


@pytest.mark.parametrize(
    ("question_id", "invalid_value"),
    [
        ("sex", "男"),
        ("duration", "1–3天"),
        ("red_flags", ["以上均无"]),
        ("medication", "无长期用药"),
    ],
)
def test_case_service_accepts_stable_codes_not_display_labels(
    tmp_path: Path,
    question_id: str,
    invalid_value: object,
) -> None:
    service = CaseService(Repository(tmp_path / "questionnaire.sqlite3"))

    with pytest.raises(ProblemException, match="VALIDATION_ERROR"):
        service._normalize_answers({question_id: invalid_value})


def test_legacy_frontend_question_ids_canonicalize_to_server_ids(tmp_path: Path) -> None:
    service = CaseService(Repository(tmp_path / "aliases.sqlite3"))

    normalized = service._normalize_answers(
        {
            "chief-complaint": "饭后上腹胀满",
            "red-flags": ["none"],
            "medical-history": "无特殊",
            "additional-information": "饭后加重",
        }
    )

    assert normalized == {
        "chief_complaint": "饭后上腹胀满",
        "red_flags": ["none"],
        "medical_history": "无特殊",
        "additional_information": "饭后加重",
    }
