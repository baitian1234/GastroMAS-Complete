from __future__ import annotations

import importlib
import http.client
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = PROJECT_ROOT / "experiments" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import run_experiment  # noqa: E402
import sample_review_cases  # noqa: E402


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


class Experiment6ReviewPipelineTest(unittest.TestCase):
    def test_stratified_sample_honors_target_even_when_categories_exceed_target(self) -> None:
        candidates = [
            {
                "case_id": f"case_{i}",
                "_category": f"cat_{i}",
                "_gold": {"diagnoses": [f"dx_{i}"]},
                "_text_len": 200,
            }
            for i in range(6)
        ]

        picked = sample_review_cases.stratified_sample(candidates, target=3, seed=7)

        self.assertEqual(len(picked), 3)
        self.assertEqual(len({row["_category"] for row in picked}), 3)

    def test_build_case_text_redacts_identifier_fragments(self) -> None:
        text = sample_review_cases.build_case_text(
            {
                "case_id": "case_private",
                "主诉": "腹痛2天。",
                # All identifiers in this fixture are deliberately synthetic.
                "现病史": "患儿腹痛伴恶心，出生记录写作测试甲之子 R900001。",
                "个人史": "姓名：张三 科室：示例病房 床号：1 病案号：E900002 住院号：R900003 任院号：R900004 病架号：E900005",
                "专科/体格检查": "腹软，无反跳痛。既往病历R900006，另有旧号E/R 900007。",
                "辅助检查_其他": "腹部超声提示肠系膜淋巴结可见。",
            }
        )

        self.assertNotIn("张三", text)
        self.assertNotIn("E900002", text)
        self.assertNotIn("R900003", text)
        self.assertNotIn("R900004", text)
        self.assertNotIn("E900005", text)
        self.assertNotIn("R900006", text)
        self.assertNotIn("E/R 900007", text)
        self.assertNotIn("测试甲", text)
        self.assertNotIn("R900001", text)
        self.assertIn("[已脱敏]", text)

    def test_render_review_cards_redacts_adjacent_and_slash_hospital_ids(self) -> None:
        render_review_cards = importlib.import_module("render_review_cards")

        rendered = render_review_cards.redact("既往病历R900006，复核号E/R 900007，另见患儿E900002入院。")

        self.assertNotIn("R900006", rendered)
        self.assertNotIn("E/R 900007", rendered)
        self.assertNotIn("E900002", rendered)
        self.assertGreaterEqual(rendered.count("[已脱敏]"), 3)

    def test_sample_script_redacts_section_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            input_path = tmp_path / "wide_cases.jsonl"
            out_dir = tmp_path / "out"
            write_jsonl(
                input_path,
                [
                    {
                        "case_id": "case_private",
                        "主诉": "腹痛2天。",
                        # Synthetic hospital/name/identifier values exercise the redactor.
                        "现病史": "患儿系G2P2孕39周顺产于示例医院（测试甲之子 R900001），出生体重正常。随后腹痛伴恶心。" * 8,
                        "既往史": "无特殊。",
                        "个人史": "姓名：张三 病案号：E900002 住院号：R900003",
                        "专科/体格检查": "腹软。",
                        "辅助检查_其他": "暂无。",
                        "Gold诊断_修复": "肠炎",
                    }
                ],
            )

            completed = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "sample_review_cases.py"),
                    "--input",
                    str(input_path),
                    "--out-dir",
                    str(out_dir),
                    "--target",
                    "1",
                    "--min-text-len",
                    "10",
                ],
                text=True,
                capture_output=True,
                check=False,
            )

            self.assertEqual(completed.returncode, 0, completed.stderr)
            row = json.loads((out_dir / "review_cases.jsonl").read_text(encoding="utf-8").splitlines()[0])
            serialized = json.dumps(row, ensure_ascii=False)
            self.assertNotIn("测试甲", serialized)
            self.assertNotIn("R900001", serialized)
            self.assertNotIn("E900002", serialized)
            self.assertNotIn("R900003", serialized)

    def test_sample_script_honors_min_text_len_argument_for_full_runs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            input_path = tmp_path / "wide_cases.jsonl"
            out_dir = tmp_path / "out"
            write_jsonl(
                input_path,
                [
                    {
                        "case_id": "case_short",
                        "主诉": "腹痛。",
                        "现病史": "腹痛半天。",
                        "Gold诊断_修复": "肠炎",
                    }
                ],
            )

            completed = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "sample_review_cases.py"),
                    "--input",
                    str(input_path),
                    "--out-dir",
                    str(out_dir),
                    "--target",
                    "1",
                    "--min-text-len",
                    "0",
                ],
                text=True,
                capture_output=True,
                check=False,
            )

            self.assertEqual(completed.returncode, 0, completed.stderr)
            rows = (out_dir / "review_cases.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(rows), 1)

    def test_sample_script_does_not_export_reference_diagnosis_in_cases(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            input_path = tmp_path / "wide_cases.jsonl"
            out_dir = tmp_path / "out"
            write_jsonl(
                input_path,
                [
                    {
                        "case_id": "case_answer",
                        "主诉": "腹痛20小时。",
                        "现病史": "患儿腹痛伴呕吐，门诊拟“急性化脓性阑尾炎”收入院。" * 4,
                        "既往史": "无特殊。",
                        "专科/体格检查": "右下腹压痛。",
                        "辅助检查_其他": "暂无。",
                        "初步诊断": "急性化脓性阑尾炎",
                        "最终诊断/Gold诊断": "急性化脓性阑尾炎",
                        "Gold诊断_修复": "急性化脓性阑尾炎",
                    }
                ],
            )

            completed = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPTS_DIR / "sample_review_cases.py"),
                    "--input",
                    str(input_path),
                    "--out-dir",
                    str(out_dir),
                    "--target",
                    "1",
                    "--min-text-len",
                    "10",
                ],
                text=True,
                capture_output=True,
                check=False,
            )

            self.assertEqual(completed.returncode, 0, completed.stderr)
            case_row = json.loads((out_dir / "review_cases.jsonl").read_text(encoding="utf-8").splitlines()[0])
            gold_row = json.loads((out_dir / "review_gold.jsonl").read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(gold_row["diagnoses"], ["急性化脓性阑尾炎"])
            self.assertNotIn("doctor_diagnosis", case_row.get("sections", {}))
            self.assertNotIn("急性化脓性阑尾炎", json.dumps(case_row, ensure_ascii=False))
            self.assertIn("[入院诊断已隐藏]", case_row["case_text"])

    def test_default_kg_dir_targets_final_merged_graph_location(self) -> None:
        self.assertEqual(run_experiment.DEFAULT_KG_DIR.name, "local_pediatric_merged")
        self.assertEqual(run_experiment.DEFAULT_KG_DIR.parent.name, "kg")

    def test_run_llm_only_preserves_raw_response_text(self) -> None:
        class FakeClient:
            model = "fake-model"

            def chat_json_with_raw(self, *, system_prompt: str, user_payload: dict) -> run_experiment.ChatJsonResult:
                return run_experiment.ChatJsonResult(
                    parsed={
                        "diagnoses": ["急性阑尾炎"],
                        "differential_diagnoses": ["肠炎"],
                        "recommended_exams": ["腹部超声"],
                        "management": ["外科评估"],
                        "triage_departments": ["儿外科"],
                        "reasoning": "腹痛伴阑尾超声异常，首先考虑急性阑尾炎。",
                    },
                    raw_content='{"diagnoses":["急性阑尾炎"],"reasoning":"腹痛伴阑尾超声异常"}',
                )

        result = run_experiment.run_llm_only(
            {"case_id": "case_1", "case_text": "腹痛，阑尾增粗。"},
            FakeClient(),
            "llm_only_fake",
        )

        raw_outputs = result["prediction"]["kimi_raw_outputs"]
        self.assertEqual(raw_outputs["llm_only"]["reasoning"], "腹痛伴阑尾超声异常，首先考虑急性阑尾炎。")
        self.assertTrue(raw_outputs["llm_only_raw_response"].startswith("{"))

    def test_deepseek_v4_flash_payload_uses_thinking_high_and_large_max_tokens(self) -> None:
        captured: dict[str, dict] = {}

        class CaptureClient(run_experiment.OpenAICompatibleClient):
            def _post_json(self, url: str, payload: dict) -> dict:
                captured["url"] = {"value": url}
                captured["payload"] = payload
                return {
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {
                                "reasoning_content": "先判断腹痛证据，再收敛到诊断。",
                                "content": '{"diagnoses":["肠炎"]}',
                            },
                        }
                    ],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 12, "total_tokens": 22},
                }

        client = CaptureClient(
            api_key="test-key",
            base_url="https://api.deepseek.com",
            model="deepseek-v4-flash",
            max_tokens=32768,
            wire_api="chat_completions",
            thinking="enabled",
            reasoning_effort="high",
        )

        result = client.chat_json_with_raw(system_prompt="只输出 JSON", user_payload={"case_id": "case_1"})

        self.assertEqual(captured["url"]["value"], "https://api.deepseek.com/chat/completions")
        payload = captured["payload"]
        self.assertEqual(payload["model"], "deepseek-v4-flash")
        self.assertEqual(payload["max_tokens"], 32768)
        self.assertEqual(payload["thinking"], {"type": "enabled"})
        self.assertEqual(payload["reasoning_effort"], "high")
        self.assertEqual(result.raw_content, '{"diagnoses":["肠炎"]}')
        self.assertEqual(result.reasoning_content, "先判断腹痛证据，再收敛到诊断。")
        self.assertEqual(result.finish_reason, "stop")
        self.assertEqual(result.usage["total_tokens"], 22)

    def test_openai_compatible_client_retries_transient_connection_failures(self) -> None:
        attempts = {"count": 0}

        class FlakyClient(run_experiment.OpenAICompatibleClient):
            def _post_json(self, url: str, payload: dict) -> dict:
                attempts["count"] += 1
                if attempts["count"] < 3:
                    raise RuntimeError("deepseek-v4-flash API request failed: <urlopen error [Errno 54] Connection reset by peer>")
                return {"choices": [{"message": {"content": '{"diagnoses":["肠炎"]}'}}]}

        client = FlakyClient(
            api_key="test-key",
            base_url="https://api.deepseek.com",
            model="deepseek-v4-flash",
            max_retries=3,
            retry_base_seconds=0,
        )

        result = client.chat_json_with_raw(system_prompt="只输出 JSON", user_payload={"case_id": "case_retry"})

        self.assertEqual(attempts["count"], 3)
        self.assertEqual(result.parsed["diagnoses"], ["肠炎"])

    def test_openai_compatible_client_retries_incomplete_read_failures(self) -> None:
        attempts = {"count": 0}

        class FlakyClient(run_experiment.OpenAICompatibleClient):
            def _post_json(self, url: str, payload: dict) -> dict:
                attempts["count"] += 1
                if attempts["count"] < 2:
                    raise http.client.IncompleteRead(b'{"choices":')
                return {"choices": [{"message": {"content": '{"diagnoses":["肠炎"]}'}}]}

        client = FlakyClient(
            api_key="test-key",
            base_url="https://api.deepseek.com",
            model="deepseek-v4-flash",
            max_retries=2,
            retry_base_seconds=0,
        )

        result = client.chat_json_with_raw(system_prompt="只输出 JSON", user_payload={"case_id": "case_retry"})

        self.assertEqual(attempts["count"], 2)
        self.assertEqual(result.parsed["diagnoses"], ["肠炎"])

    def test_parse_json_object_repairs_invalid_backslash_escapes(self) -> None:
        parsed = run_experiment.parse_json_object('{"diagnoses":["肠炎"],"reason":"建议行B超\\CT检查"}')

        self.assertEqual(parsed["diagnoses"], ["肠炎"])
        self.assertEqual(parsed["reason"], "建议行B超\\CT检查")

    def test_run_llm_only_preserves_reasoning_content_for_review_audit(self) -> None:
        class FakeClient:
            model = "fake-model"

            def chat_json_with_raw(self, *, system_prompt: str, user_payload: dict) -> run_experiment.ChatJsonResult:
                return run_experiment.ChatJsonResult(
                    parsed={
                        "diagnoses": ["肠炎"],
                        "differential_diagnoses": [],
                        "recommended_exams": ["血常规"],
                        "management": ["补液观察"],
                        "triage_departments": ["消化内科"],
                        "reasoning": "腹痛腹泻支持肠炎。",
                    },
                    raw_content='{"diagnoses":["肠炎"],"reasoning":"腹痛腹泻支持肠炎"}',
                    reasoning_content="病例先出现腹痛腹泻，缺少腹膜刺激征，因此先考虑肠炎。",
                    finish_reason="stop",
                    usage={"total_tokens": 88},
                )

        result = run_experiment.run_llm_only(
            {"case_id": "case_2", "case_text": "腹痛腹泻，无反跳痛。"},
            FakeClient(),
            "llm_only_fake",
        )

        raw_outputs = result["prediction"]["kimi_raw_outputs"]
        self.assertEqual(raw_outputs["llm_only_reasoning_content"], "病例先出现腹痛腹泻，缺少腹膜刺激征，因此先考虑肠炎。")
        self.assertEqual(raw_outputs["llm_only_finish_reason"], "stop")
        self.assertEqual(raw_outputs["llm_only_usage"], {"total_tokens": 88})

    def test_run_pending_predictions_flushes_batches_and_logs_progress(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            prediction_path = tmp_path / "predictions.jsonl"
            progress_log_path = tmp_path / "progress.log"
            cases = [{"case_id": f"case_{i}", "case_text": "腹痛"} for i in range(3)]
            calls: list[tuple[str, str]] = []

            def runner(case: dict, method: str) -> dict:
                calls.append((case["case_id"], method))
                return {
                    "case_id": case["case_id"],
                    "method": method,
                    "prediction": {"diagnoses": [case["case_id"]]},
                    "agent_outputs": {},
                    "kg_result": {},
                    "retrieved": {},
                }

            predictions = run_experiment.run_pending_predictions(
                cases=cases,
                methods=["llm_only_fake"],
                prediction_path=prediction_path,
                progress_log_path=progress_log_path,
                concurrency=2,
                flush_every=2,
                runner=runner,
            )

            saved_rows = [json.loads(line) for line in prediction_path.read_text(encoding="utf-8").splitlines()]
            progress_log = progress_log_path.read_text(encoding="utf-8")
            self.assertEqual(len(predictions), 3)
            self.assertEqual(len(saved_rows), 3)
            self.assertEqual(len(calls), 3)
            self.assertIn("planned=3", progress_log)
            self.assertIn("completed=3/3", progress_log)
            self.assertIn("flush rows=", progress_log)

    def test_write_jsonl_preserves_existing_file_when_rewrite_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "predictions.jsonl"
            write_jsonl(path, [{"case_id": "old"}])
            original_content = path.read_text(encoding="utf-8")

            with self.assertRaises(TypeError):
                run_experiment.write_jsonl(path, [{"case_id": "new"}, {"bad": object()}])

            self.assertEqual(path.read_text(encoding="utf-8"), original_content)

    def test_run_pending_predictions_preserves_successes_after_one_parallel_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            prediction_path = tmp_path / "predictions.jsonl"
            progress_log_path = tmp_path / "progress.log"
            cases = [
                {"case_id": "case_fail", "case_text": "腹痛"},
                {"case_id": "case_ok_1", "case_text": "腹痛"},
                {"case_id": "case_ok_2", "case_text": "腹痛"},
            ]

            def runner(case: dict, method: str) -> dict:
                if case["case_id"] == "case_fail":
                    time.sleep(0.01)
                    raise RuntimeError("boom")
                time.sleep(0.05)
                return {
                    "case_id": case["case_id"],
                    "method": method,
                    "prediction": {"diagnoses": [case["case_id"]]},
                    "agent_outputs": {},
                    "kg_result": {},
                    "retrieved": {},
                }

            with self.assertRaises(RuntimeError):
                run_experiment.run_pending_predictions(
                    cases=cases,
                    methods=["llm_only_fake"],
                    prediction_path=prediction_path,
                    progress_log_path=progress_log_path,
                    concurrency=3,
                    flush_every=10,
                    runner=runner,
                )

            saved_rows = [json.loads(line) for line in prediction_path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual({row["case_id"] for row in saved_rows}, {"case_ok_1", "case_ok_2"})
            self.assertIn("error", progress_log_path.read_text(encoding="utf-8"))

    def test_agent_prompts_do_not_include_internal_audit_fields(self) -> None:
        captured_payloads: list[dict] = []

        class FakeClient:
            model = "fake-model"

            def chat_json_with_raw(self, *, system_prompt: str, user_payload: dict) -> run_experiment.ChatJsonResult:
                captured_payloads.append(user_payload)
                if "Evidence Agent" in system_prompt:
                    parsed = {"evidence_nodes": [{"name": "腹痛", "type": "Symptom"}], "missing_key_evidence": []}
                elif "Mechanism Agent" in system_prompt:
                    parsed = {"mechanisms": [{"name": "急腹症风险"}], "uncertainties": []}
                elif "Diagnosis Agent" in system_prompt:
                    parsed = {
                        "diagnoses": ["肠炎"],
                        "differential_diagnoses": [],
                        "recommended_exams": [],
                        "management": [],
                        "triage_departments": [],
                        "reasoning_paths": [],
                    }
                else:
                    parsed = {
                        "flags": [],
                        "missing_info": [],
                        "actions": {},
                        "can_conclude": True,
                    }
                return run_experiment.ChatJsonResult(
                    parsed=parsed,
                    raw_content=json.dumps(parsed, ensure_ascii=False),
                    reasoning_content="internal reasoning should not become next prompt",
                    finish_reason="stop",
                    usage={"total_tokens": 1},
                )

        original_retrieve = run_experiment.retrieve
        try:
            run_experiment.retrieve = lambda case_text, lancedb_dir, top_k: {}
            graph = run_experiment.Graph(nodes={}, edges=[], alias_index={}, outgoing={})
            run_experiment.run_llm_agents(
                {"case_id": "case_1", "case_text": "腹痛。"},
                graph,
                Path("/tmp/no_lancedb"),
                FakeClient(),
                "fake_agents",
            )
        finally:
            run_experiment.retrieve = original_retrieve

        self.assertEqual(len(captured_payloads), 4)
        downstream_payloads = captured_payloads[1:]
        serialized = json.dumps(downstream_payloads, ensure_ascii=False)
        self.assertNotIn("_raw_response", serialized)
        self.assertNotIn("_reasoning_content", serialized)
        self.assertNotIn("_finish_reason", serialized)
        self.assertNotIn("_usage", serialized)

    def test_kimi_prediction_keeps_raw_response_out_of_main_critic(self) -> None:
        pred = run_experiment.prediction_from_kimi_outputs(
            evidence_output={"evidence_nodes": [], "_raw_response": '{"evidence_nodes":[]}'},
            mechanism_output={"mechanisms": [], "_raw_response": '{"mechanisms":[]}'},
            diagnosis_output={"diagnoses": ["肠炎"], "_raw_response": '{"diagnoses":["肠炎"]}'},
            critic_output={
                "flags": [],
                "missing_info": [],
                "can_conclude": True,
                "_raw_response": '{"flags":[]}',
            },
            kg_result={"evidence_hits": [], "decisions": []},
        )

        self.assertNotIn("_raw_response", pred["critic"])
        self.assertEqual(pred["kimi_raw_outputs"]["critic_agent_raw_response"], '{"flags":[]}')

    def test_render_review_cards_creates_blinded_cards_and_answer_key(self) -> None:
        render_review_cards = importlib.import_module("render_review_cards")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cases_path = tmp_path / "cases.jsonl"
            gold_path = tmp_path / "gold.jsonl"
            predictions_path = tmp_path / "predictions.jsonl"
            out_dir = tmp_path / "cards"

            write_jsonl(
                cases_path,
                [
                    {
                        "case_id": "case_1",
                        "case_text": "主诉：腹痛。现病史：腹痛伴恶心，超声提示阑尾增粗。",
                        "patient_profile": {"age": 8, "sex": "男"},
                        "sections": {"chief_complaint": "腹痛"},
                    }
                ],
            )
            write_jsonl(gold_path, [{"case_id": "case_1", "diagnoses": ["急性阑尾炎"]}])
            write_jsonl(
                predictions_path,
                [
                    {
                        "case_id": "case_1",
                        "method": "llm_only_fake",
                        "prediction": {
                            "diagnoses": ["急性阑尾炎"],
                            "differential_diagnoses": ["肠炎"],
                            "recommended_exams": ["腹部超声"],
                            "management": ["外科评估"],
                            "triage_departments": ["儿外科"],
                            "mechanisms": [],
                            "critic": {"flags": [], "missing_info": []},
                            "kimi_raw_outputs": {
                                "llm_only": {"reasoning": "腹痛伴阑尾异常，考虑急性阑尾炎。"},
                                "llm_only_raw_response": '{"reasoning":"腹痛伴阑尾异常"}',
                            },
                        },
                        "agent_outputs": {
                            "baseline": "llm_only_no_kg_no_rag",
                            "llm_provider_method": "llm_only_fake",
                        },
                    },
                    {
                        "case_id": "case_1",
                        "method": "gastro_fake",
                        "prediction": {
                            "diagnoses": ["急性阑尾炎"],
                            "differential_diagnoses": ["肠系膜淋巴结炎"],
                            "recommended_exams": ["腹部超声", "血常规"],
                            "management": ["外科评估"],
                            "triage_departments": ["儿外科"],
                            "mechanisms": ["急腹症风险"],
                            "critic": {
                                "flags": [{"type": "reasoning_gap", "message": "需补充查体"}],
                                "missing_info": ["反跳痛或肌紧张"],
                            },
                            "kimi_raw_outputs": {
                                "evidence_agent": {
                                    "evidence_nodes": [
                                        {
                                            "name": "腹痛",
                                            "type": "Symptom",
                                            "polarity": "positive",
                                            "source_span": "腹痛伴恶心",
                                            "confidence": 0.9,
                                        }
                                    ],
                                    "missing_key_evidence": [],
                                },
                                "mechanism_agent": {
                                    "mechanisms": [
                                        {
                                            "name": "急腹症风险",
                                            "supporting_evidence": ["腹痛"],
                                            "conflicting_evidence": [],
                                            "reason": "症状和超声支持。",
                                        }
                                    ],
                                    "uncertainties": [],
                                },
                                "diagnosis_agent": {
                                    "reasoning_paths": [
                                        {
                                            "evidence": ["腹痛", "阑尾增粗"],
                                            "mechanism": "急腹症风险",
                                            "decision": "急性阑尾炎",
                                            "confidence": 0.82,
                                        }
                                    ]
                                },
                            },
                        },
                        "agent_outputs": {},
                    },
                ],
            )

            render_review_cards.render_review_cards(
                cases_path=cases_path,
                gold_path=gold_path,
                predictions_path=predictions_path,
                methods=["llm_only_fake", "gastro_fake"],
                out_dir=out_dir,
                seed=11,
            )

            review_cards = (out_dir / "review_cards.md").read_text(encoding="utf-8")
            answer_key = (out_dir / "review_answer_key.csv").read_text(encoding="utf-8")

            self.assertIn("方法 A", review_cards)
            self.assertIn("方法 B", review_cards)
            self.assertNotIn("llm_only_fake", review_cards)
            self.assertNotIn("gastro_fake", review_cards)
            self.assertIn("证据链", review_cards)
            self.assertIn("机制解释", review_cards)
            self.assertIn("推理链", review_cards)
            self.assertNotIn("最终参考诊断", review_cards)
            self.assertIn("case_id,slot,method,gold_diagnoses", answer_key)
            self.assertIn("case_1", answer_key)
            self.assertIn("急性阑尾炎", answer_key)


if __name__ == "__main__":
    unittest.main()
