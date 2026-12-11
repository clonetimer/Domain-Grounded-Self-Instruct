"""Synthetic development fixtures only. Tests never perform actual reviews."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from dgsi.candidate_intake import intake
from dgsi.diagnostic_context import DiagnosticContextValidationError, validate_generated_target
from dgsi.instruction_design import CRITERIA
from dgsi.skill_delivery import DeliveryError, digest, load_json, prepare, project_user
from dgsi.sota_construction_scorecard import DIMENSIONS

FIXTURES = ROOT / "evaluation/closeout_20261119/fixtures"
L1 = FIXTURES / "l1_collection.json"
L0 = FIXTURES / "l0_source_facts.json"


def read_rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def write_rows(path, rows):
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
                    encoding="utf-8")


def response(request):
    user = json.loads(request["messages"][1]["content"])
    log = user["input"]["diagnostic_logs"][0]["log_id"]
    return {
        "request_id": request["request_id"],
        "shared_input_sha256": request["shared_input_sha256"],
        "formal_target": {
            "disposition": "INSUFFICIENT_CONTEXT",
            "phenomenon_analysis": "SYNTHETIC_TEST_ONLY",
            "machine_result_interpretation": "排序分仅供参考。",
            "cause_localization": {"status": "UNRESOLVED", "candidates": [],
                                   "affected_components": [], "certainty": "UNRESOLVED",
                                   "mechanism_summary": "机理未明。"},
            "evidence_assessment": {"supporting_refs": [log], "contradicting_refs": [],
                                    "missing_information": ["缺少独立核验。"]},
            "historical_experience_relevance": [],
            "uncertainty": {"level": "HIGH", "reasons": ["尚无直接证据。"]},
            "disposal_status": "NOT_RECORDED", "disposal_measures": [],
            "follow_up_actions": [], "report_text": "仅供测试。",
        },
    }


def fake_reviews(items):
    for item in items:
        for token in ("TEST-A", "TEST-B"):
            yield {
                **{k: item[k] for k in ("trial_id", "shared_input_sha256", "target_sha256",
                                        "candidate_sha256")},
                "reviewer_token": token, "reviewer_kind": "GPT", "recommendation": "ACCEPT",
                "scores": dict.fromkeys(DIMENSIONS, 2), "critical_failures": [],
            }


class CandidateIntakeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "prepared"
            prepare(L1, L0, out)
            cls.requests = read_rows(out / "generation_requests.jsonl")
            cls.schema = load_json(out / "response.schema.json")
            cls.collection = load_json(L1)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "responses.jsonl"
        self.out = self.root / "intake"
        self.rows = [response(r) for r in self.requests]
        self.user = json.loads(self.requests[0]["messages"][1]["content"])

    def check_block(self, code, rows):
        write_rows(self.path, rows)
        with self.assertRaisesRegex(DeliveryError, code):
            intake(L1, L0, self.path, self.out)
        self.assertFalse(self.out.exists())

    def cli(self, *args):
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts/run_dgsi_skill.py"), *map(str, args),
             "--collection", str(L1), "--source-facts", str(L0), "--output", str(self.out)],
            cwd=self.root, capture_output=True, encoding="utf-8", timeout=60)
        self.assertEqual(result.stderr, "")
        return result.returncode, json.loads(result.stdout)

    def test_unordered_batch_rebuilt_from_visible_inputs_and_blinded(self):
        validator = Draft202012Validator(self.schema)
        for row in self.rows:
            validator.validate(row)
        write_rows(self.path, reversed(self.rows))
        code, report = self.cli("intake", "--responses", self.path)
        self.assertEqual(code, 0, report)
        self.assertEqual(report["candidate_count"], 4)
        self.assertEqual(report["blocked_history_items"], 1)
        self.assertFalse(report["training_authorized"])
        self.assertEqual(report["reviewed_preview_count"], 0)
        self.assertNotIn("SYNTHETIC_TEST_ONLY", str(report))
        self.assertFalse((self.out / "reviewed_preview_messages.jsonl").exists())
        items = read_rows(self.out / "review_inputs.jsonl")
        for req, answer, item in zip(self.requests, self.rows, items, strict=True):
            self.assertEqual(item["user"], json.loads(req["messages"][1]["content"]))
            self.assertEqual(item["instruction"], item["user"]["instruction"])
            self.assertEqual(item["formal_target"], answer["formal_target"])
            self.assertEqual(digest(item["formal_target"]), item["target_sha256"])
            self.assertTrue(item["not_for_sft"])
            for field in ("arm", "method_record", "internal_review", "packet_sha256", "task_id"):
                self.assertNotIn(field, item)
        with self.assertRaises(FileExistsError):
            intake(L1, L0, self.path, self.out)

    def test_coverage_cli_is_aggregate_only(self):
        code, result = self.cli("coverage")
        self.assertEqual(code, 0, result)
        self.assertEqual(result["model_visible_document_cluster_count"], 4)
        self.assertEqual(result, load_json(self.out / "source_coverage.json"))
        self.assertFalse(result["official_splits_assigned"])
        self.assertNotIn("SYNTHETIC-EVAL-CASE", str(result))

    def test_unknown_missing_duplicate_stale_and_extra_fields(self):
        self.check_block("BATCH_INCOMPLETE", self.rows[:-1])
        self.check_block("DUPLICATE_REQUEST", self.rows + self.rows[:1])
        for update, code in [
            ({"request_id": "private"}, "UNKNOWN_REQUEST"),
            ({"shared_input_sha256": "0" * 64}, "INPUT_MISMATCH"),
            ({"instruction": "override"}, "FIELDS_INVALID"),
            ({"method_record": {}}, "FIELDS_INVALID"),
            ({"training_authorized": True}, "FIELDS_INVALID"),
        ]:
            with self.subTest(code=code):
                self.check_block(code, [dict(self.rows[0], **update), *self.rows[1:]])

    def test_malformed_lines_and_duplicate_nested_keys_never_echo_payload(self):
        for text, error in [('{"sensitive":{"x":1,"x":2}}', "DUPLICATE_JSON_KEY"),
                            ('{"a":NaN}', "NONFINITE_JSON"), ('{"a":1e999}', "INVALID_JSON"),
                            ('', "INVALID_JSON")]:
            self.path.write_text(text + "\n", encoding="utf-8")
            with self.assertRaisesRegex(DeliveryError, "JSONL_LINE_1_" + error):
                intake(L1, L0, self.path, self.out)
        self.path.write_text('{"request_id":"sensitive","target":"text"}', encoding="utf-8")
        code, report = self.cli("intake", "--responses", self.path)
        self.assertEqual(code, 2)
        self.assertEqual(report["error_code"], "RESPONSE_LINE_1_FIELDS_INVALID")
        self.assertNotIn("sensitive", str(report))
        self.assertFalse(self.out.exists())

    def test_hidden_source_and_blocked_history_are_not_answers(self):
        packet = self.collection["packets"][1]
        hidden = packet["case"]["input"]["knowledge_evidence"][0]["evidence_id"]
        case_ref = packet["history_context"]["items"][0]["case_ref"]
        self.assertNotIn(case_ref, self.requests[1]["messages"][1]["content"])
        for ref in (hidden, case_ref):
            rows = copy.deepcopy(self.rows)
            rows[1]["formal_target"]["evidence_assessment"]["supporting_refs"] = [ref]
            self.check_block("REQUEST_2_UNRESOLVED_EXPECTED_EVIDENCE_REFERENCE", rows)
        self.rows[1]["formal_target"]["historical_experience_relevance"] = [
            {"case_ref": case_ref, "relevance": "不可用", "transfer_limitations": ["缺时间"]}]
        self.check_block("UNRESOLVED_HISTORICAL_EXPERIENCE_REFERENCE", self.rows)

    def test_time_attestation_is_not_an_open_prompt_channel(self):
        packet = copy.deepcopy(self.collection["packets"][1])
        hit = packet["history_context"]["items"][0]
        meta = hit["hit_metadata"]
        meta["verified_at"] = meta["available_at"]
        meta["time_provenance"] = {
            "status": "TRUSTED_SOURCE_TIME", "available_at_source_ref": "A",
            "verified_at_source_ref": "B", "hidden_answer": "do not transmit"}
        user, blocked = project_user(packet, 2)
        self.assertFalse(blocked)
        self.assertNotIn("do not transmit", str(user))
        target = self.rows[1]["formal_target"]
        target["evidence_assessment"]["supporting_refs"] = [hit["case_ref"]]
        with self.assertRaisesRegex(DiagnosticContextValidationError, "HISTORY_AS_CURRENT_EVIDENCE"):
            validate_generated_target(user, target)
        for ref in ("   ", {"answer": "private"}, True):
            meta["time_provenance"]["available_at_source_ref"] = ref
            user, blocked = project_user(packet, 2)
            self.assertEqual(blocked[0]["reason"], "MISSING_TRUSTED_TIME")
            self.assertNotIn(hit["case_ref"], str(user))
            self.assertFalse(user["input"]["historical_cases"])

    def test_target_structure_scope_and_disposal(self):
        target = self.rows[0]["formal_target"]
        finding = self.user["input"]["machine_diagnosis"]["findings"][0]["finding_id"]
        for change, error in [
            ({"internal_review": {}}, "JSON_SCHEMA_TARGET_ADDITIONALPROPERTIES"),
            ({"machine_result_interpretation": "  "}, "BLANK_REPORT_TEXT"),
            ({"disposal_status": "RECORDED"}, "DISPOSAL_CONTRACT_INVALID"),
            ({"disposal_status": "RECORDED", "disposal_measures": [
                {"measure": "test", "measure_type": "EXECUTED", "evidence_refs": [finding]}]},
             "EXECUTED_DISPOSAL_REQUIRES_LOG_REFERENCE"),
            ({"cause_localization": dict(target["cause_localization"], status="SUPPORTED",
                certainty="CONFIRMED", candidates=[{"component": "x", "fault_mode": "y",
                                                    "supporting_refs": [finding], "limitations": []}])},
             "UNSUPPORTED_CONFIRMED_CAUSE"),
        ]:
            with self.subTest(code=error):
                row = dict(self.rows[0], formal_target=dict(target, **change))
                self.check_block(error, [row, *self.rows[1:]])

    def test_specialized_tasks_and_duplicate_references(self):
        target = self.rows[0]["formal_target"]
        del target["report_text"]
        for task, error in [("handover_summary", "MISSING_HANDOVER_REPORT"),
                            ("next_step_recommendation", "MISSING_FOLLOW_UP_ACTIONS")]:
            with self.assertRaisesRegex(DiagnosticContextValidationError, error):
                validate_generated_target(dict(self.user, task_type=task), target)
        self.user["task_type"] = "historical_case_reuse"
        self.user["input"]["historical_cases"] = [{"case_ref": "H1"}]
        with self.assertRaisesRegex(DiagnosticContextValidationError, "INCOMPLETE_HISTORY"):
            validate_generated_target(self.user, target)
        target["historical_experience_relevance"] = [
            {"case_ref": "H1", "relevance": "仅作背景", "transfer_limitations": ["硬件待核"]}]
        validate_generated_target(self.user, target)
        target["evidence_assessment"]["supporting_refs"] *= 2
        with self.assertRaisesRegex(DiagnosticContextValidationError, "DUPLICATE_REPORT_CITATION"):
            validate_generated_target(self.user, target)

    def test_only_paired_current_gpt_accepts_get_development_previews(self):
        write_rows(self.path, self.rows)
        intake(L1, L0, self.path, self.out)
        items = read_rows(self.out / "review_inputs.jsonl")
        reviews = list(fake_reviews(items))
        path = self.root / "reviews.jsonl"
        reviews[0]["recommendation"] = "REVISE"
        reviews[2]["critical_failures"] = ["FABRICATED_DISPOSAL"]
        reviews[4]["scores"]["uncertainty"] = 0
        write_rows(path, reviews)
        out = self.root / "checked"
        result = intake(L1, L0, self.path, out, reviews_path=path)
        self.assertEqual(result["reviewed_preview_count"], 1)
        self.assertEqual(result["revision_required_count"], 3)
        self.assertEqual(result["admitted_sft_records"], 0)
        self.assertFalse(result["training_authorized"])
        preview, = read_rows(out / "reviewed_preview_messages.jsonl")
        self.assertTrue(preview["preview_only"])
        self.assertFalse(preview["export_authorized"])
        self.assertIsNone(preview["split"])
        self.assertEqual(preview["example_id"], items[-1]["trial_id"])
        self.assertNotIn("TEST-A", str(preview))
        self.rows[-1]["formal_target"]["report_text"] += "修改"
        write_rows(self.path, self.rows)
        with self.assertRaisesRegex(DeliveryError, "STALE_GPT_REVIEW"):
            intake(L1, L0, self.path, self.root / "stale", reviews_path=path)
        self.assertFalse((self.root / "stale").exists())

    def test_authoring_method_record_is_required_but_not_sent_to_review(self):
        for row in self.rows:
            row["method_record"] = {
                "recipe_id": "evolve", "recipe_version": "1",
                "input_sha256": row["shared_input_sha256"], "not_for_sft": True,
                "candidates": [{"candidate_id": "I1", "instruction": "说明证据适用范围。",
                                "operation": "bounded_scope", "scores": dict.fromkeys(CRITERIA, 2),
                                "grounding_ok": True, "scope_ok": True}],
                "selected_candidate_id": "I1",
            }
        write_rows(self.path, self.rows)
        intake(L1, L0, self.path, self.out, "evolve")
        items = read_rows(self.out / "review_inputs.jsonl")
        self.assertEqual(items[0]["instruction"], "说明证据适用范围。")
        self.assertNotIn("method_record", str(items))
        with self.assertRaisesRegex(DeliveryError, "RESPONSE_RECIPE_MISMATCH"):
            intake(L1, L0, self.path, self.root / "wrong", "select")
        self.rows[0]["method_record"]["selected_candidate_id"] = "I2"
        write_rows(self.path, self.rows)
        with self.assertRaisesRegex(DeliveryError, "INSTRUCTION_SELECTION_MISMATCH"):
            intake(L1, L0, self.path, self.root / "invalid", "evolve")


if __name__ == "__main__":
    unittest.main()
