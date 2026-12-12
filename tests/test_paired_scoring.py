"""Synthetic-only tests for offline scoring and independently bound text reviews."""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from dgsi.paired_scoring import score_predictions
from dgsi.skill_delivery import DeliveryError, digest


def key(rid, mechanism, status, **gaps):
    return {
        "request_id": rid, "input_sha256": digest({"fixture_id": rid}),
        "mechanism": mechanism, "group_id": "group-" + mechanism,
        "target": {"status": status, "explanation": "PRIVATE_REFERENCE", **gaps},
    }


def review(row, judgment="CORRECT"):
    return {"request_id": row["request_id"], "answer_sha256": digest(row["answer"]),
            "judgment": judgment}


def write(path, rows):
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
                    encoding="utf-8-sig")


class PairedScoringTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.predictions = Path(tmp.name) / "PRIVATE_PREDICTIONS.jsonl"
        self.reviews = Path(tmp.name) / "PRIVATE_REVIEWS.jsonl"
        self.keys = [
            key("H1", "heater", "SUPPORTED"),
            key("H2", "heater", "NOT_SUPPORTED"),
            key("S1", "solar", "UNRESOLVED"),
            key("S2", "solar", "SUPPORTED"),
            key("S3", "solar", "NOT_SUPPORTED"),
            key("D1", "downlink", "NOT_SUPPORTED", plan_gap_mbps=3.2, request_gap_mbps=0),
            key("D2", "downlink", "UNRESOLVED", plan_gap_mbps=3.2, request_gap_mbps=None),
            key("D3", "downlink", "UNRESOLVED", plan_gap_mbps=None, request_gap_mbps=None),
        ]
        self.rows = [
            {"request_id": k["request_id"], "input_sha256": k["input_sha256"],
             "answer": dict(k["target"], explanation="PRIVATE_RESPONSE")}
            for k in self.keys
        ]

    def score(self, rows=None, reviews=None):
        write(self.predictions, self.rows if rows is None else rows)
        if reviews is not None:
            write(self.reviews, reviews)
        return score_predictions(self.keys, self.predictions,
                                 self.reviews if reviews is not None else None)[:2]

    def test_reordered_complete_batch_returns_key_order_and_separate_metrics(self):
        before = deepcopy(self.keys)
        report, details = self.score(reversed(self.rows))
        self.assertEqual(self.keys, before)
        self.assertEqual([r["request_id"] for r in details], [k["request_id"] for k in self.keys])
        self.assertEqual([r["answer_sha256"] for r in details], [digest(r["answer"]) for r in self.rows])
        self.assertEqual(report["request_count"], 8)
        self.assertEqual(report["code_correct_count"], 8)
        self.assertEqual(report["group_correct_count"], 3)
        self.assertEqual(report["transition_pair_count"], 6)
        self.assertEqual(report["correct_transition_pair_count"], 6)
        self.assertEqual(report["both_gaps_correct_count"], 3)
        self.assertEqual(report["reviewed_count"], 0)
        self.assertEqual(report["by_mechanism"]["downlink"]["transition_pair_count"], 2)
        self.assertIsNone(report["by_mechanism"]["heater"]["both_gaps_accuracy"])
        self.assertIsNone(details[0]["request_gap_correct"])
        self.assertFalse(report["training_authorized"])
        self.assertFalse(report["gold_eligible"])
        self.assertFalse(report["improvement_claim_allowed"])
        self.assertNotIn("PRIVATE", str((report, details)))
        self.assertNotIn("group-heater", str(report))
        self.assertNotIn(self.keys[0]["input_sha256"], str(report))

    def test_shadow_zero_wrong_code_does_not_automatically_grade_explanation(self):
        shadow = self.rows[2]
        shadow["answer"] = {"status": "NOT_SUPPORTED", "explanation": "地影期间 0 W，无法评估光照发电能力。"}
        report, details = self.score()
        self.assertEqual(report["wrong_code_count"], 1)
        self.assertEqual(report["invalid_code_count"], 0)
        self.assertEqual(report["format_error_count"], 0)
        self.assertEqual(report["code_accuracy"], 7 / 8)
        self.assertEqual(report["group_accuracy"], 2 / 3)
        self.assertEqual(report["transition_pair_accuracy"], 4 / 6)
        self.assertIsNone(details[2]["explanation_judgment"])
        self.assertFalse(details[2]["code_correct"])
        self.assertEqual(report["code_wrong_explanation_correct_count"], 0)
        rated, results = self.score(reviews=[review(shadow), review(self.rows[1], "INCORRECT"),
                                             review(self.rows[0], "UNCERTAIN")])
        self.assertEqual(rated["reviewed_count"], 3)
        self.assertEqual(rated["explanation_judgment_counts"],
                         {"CORRECT": 1, "INCORRECT": 1, "UNCERTAIN": 1})
        self.assertEqual(rated["code_wrong_explanation_correct_count"], 1)
        self.assertTrue(results[2]["code_wrong_explanation_correct"])
        self.assertEqual(rated["code_accuracy"], report["code_accuracy"])
        self.assertEqual(rated["transition_pair_accuracy"], report["transition_pair_accuracy"])
        self.assertFalse(rated["reviewer_identity_verified"])

    def test_flipped_direction_and_constant_outputs_do_not_earn_transition_credit(self):
        self.rows[0]["answer"]["status"] = "NOT_SUPPORTED"
        self.rows[1]["answer"]["status"] = "SUPPORTED"
        for row in self.rows[2:5]:
            row["answer"]["status"] = "UNRESOLVED"
        report, details = self.score()
        self.assertEqual(report["changed_transition_pair_count"], 3)
        self.assertEqual(report["correct_transition_pair_count"], 2)
        self.assertEqual(report["group_correct_count"], 1)
        self.assertFalse(details[2]["group_correct"])
        self.assertTrue(details[2]["code_correct"])
        self.assertTrue(details[5]["group_correct"])

    def test_no_distinct_target_pair_has_no_transition_percentage(self):
        self.keys = self.keys[-2:]
        report, _ = self.score(self.rows[-2:])
        self.assertEqual(report["transition_pair_count"], 0)
        self.assertIsNone(report["transition_pair_accuracy"])
        self.assertEqual(report["group_accuracy"], 1)

    def test_gaps_score_independently_with_explicit_null_distinct_from_zero(self):
        self.rows[5]["answer"].update(plan_gap_mbps=3.2000000001, request_gap_mbps=None)
        self.rows[6]["answer"].update(plan_gap_mbps=3.2, request_gap_mbps=0)
        self.rows[7]["answer"].update(plan_gap_mbps=0)
        report, details = self.score()
        self.assertEqual(report["downlink_count"], 3)
        self.assertEqual(report["plan_gap_correct_count"], 2)
        self.assertEqual(report["request_gap_correct_count"], 1)
        self.assertEqual(report["both_gaps_correct_count"], 0)
        self.assertEqual(report["code_accuracy"], 1)
        self.assertEqual(report["group_accuracy"], 1)
        self.assertEqual(report["structured_group_accuracy"], 2 / 3)
        self.assertEqual(report["structured_accuracy"], 5 / 8)
        self.assertTrue(details[6]["plan_gap_correct"])
        self.assertFalse(details[6]["request_gap_correct"])
        self.assertEqual(report["format_error_count"], 0)

    def test_missing_expected_null_and_non_numeric_gaps_are_errors(self):
        for value in (False, True, "0", [], {}, 10**500):
            with self.subTest(value_type=type(value)):
                rows = deepcopy(self.rows)
                rows[5]["answer"]["request_gap_mbps"] = value
                del rows[6]["answer"]["request_gap_mbps"]
                report, details = self.score(rows)
                self.assertEqual(report["format_error_count"], 2)
                self.assertEqual(report["request_gap_accuracy"], 1 / 3)
                self.assertIn("REQUEST_GAP_MBPS_INVALID", details[5]["format_errors"])
                self.assertIn("REQUEST_GAP_MBPS_MISSING", details[6]["format_errors"])
                self.assertEqual(report["group_accuracy"], 1)
                self.assertEqual(report["structured_group_accuracy"], 2 / 3)
                self.assertEqual(report["structured_accuracy"], 6 / 8)
                self.assertTrue(details[6]["plan_gap_correct"])

    def test_negative_gap_requires_correct_sign_and_remains_independent_of_status(self):
        self.keys[5]["target"].update(plan_gap_mbps=-3.2, request_gap_mbps=-1)
        self.rows[5]["answer"].update(request_gap_mbps=-1.0)
        report, details = self.score()
        self.assertFalse(details[5]["plan_gap_correct"])
        self.assertTrue(details[5]["request_gap_correct"])
        self.assertEqual(report["format_error_count"], 0)
        self.assertEqual(report["both_gaps_correct_count"], 2)

    def test_malformed_answers_count_in_denominators_without_echoing_fields(self):
        self.rows[0]["answer"] = None
        self.rows[1]["answer"] = []
        self.rows[2]["answer"].update(status="PRIVATE_CODE")
        self.rows[3]["answer"].update(explanation="   ")
        self.rows[4]["answer"].update(plan_gap_mbps=None, PRIVATE_EXCESS=None)
        self.rows[5]["answer"] = {}
        report, details = self.score()
        self.assertEqual(report["request_count"], 8)
        self.assertEqual(report["invalid_code_count"], 4)
        self.assertEqual(report["wrong_code_count"], 0)
        self.assertEqual(report["code_accuracy"], 4 / 8)
        self.assertEqual(report["format_error_count"], 6)
        self.assertEqual(report["both_gaps_accuracy"], 2 / 3)
        self.assertIsNone(details[2]["predicted_status"])
        self.assertIn("ANSWER_EXTRA_FIELDS", details[4]["format_errors"])
        self.assertNotIn("PRIVATE", str((report, details)))

    def test_prediction_identity_and_envelope_errors_block_entire_batch(self):
        cases = [
            (self.rows[:-1], "BATCH_INCOMPLETE"),
            (self.rows + self.rows[:1], "DUPLICATE_REQUEST"),
            ([dict(self.rows[0], request_id="PRIVATE_ID")], "UNKNOWN_REQUEST"),
            ([dict(self.rows[0], request_id=[])], "UNKNOWN_REQUEST"),
            ([dict(self.rows[0], input_sha256="0" * 64)], "INPUT_MISMATCH"),
            ([dict(self.rows[0], target={})], "FIELDS_INVALID"),
            ([{"request_id": "H1", "input_sha256": self.keys[0]["input_sha256"]}], "FIELDS_INVALID"),
        ]
        for rows, code in cases:
            with self.subTest(code=code), self.assertRaisesRegex(DeliveryError, code) as err:
                self.score(rows)
            self.assertNotIn("PRIVATE", str(err.exception))

    def test_invalid_json_and_unreadable_input_never_echo_path_or_payload(self):
        for raw, code in [
            (b'{"PRIVATE":{"x":1,"x":2}}', "DUPLICATE_JSON_KEY"),
            (b'{"PRIVATE":NaN}', "NONFINITE_JSON"),
            (b'{"PRIVATE":Infinity}', "NONFINITE_JSON"),
            (b'{"PRIVATE":1e999}', "INVALID_JSON"),
            (b"\n", "INVALID_JSON"), (b"\xff", "INPUT_UNREADABLE"),
        ]:
            self.predictions.write_bytes(raw)
            with self.subTest(code=code), self.assertRaisesRegex(DeliveryError, code) as err:
                score_predictions(self.keys, self.predictions)
            self.assertNotIn("PRIVATE", str(err.exception))
        self.predictions.unlink()
        with self.assertRaisesRegex(DeliveryError, "^PREDICTION_INPUT_UNREADABLE$"):
            score_predictions(self.keys, self.predictions)

    def test_partial_review_must_be_bound_to_the_exact_answer(self):
        grade = review(self.rows[0])
        for reviews, code in [
            ([grade, grade], "DUPLICATE_REQUEST"),
            ([dict(grade, request_id="PRIVATE_ID")], "UNKNOWN_REQUEST"),
            ([dict(grade, judgment="PRIVATE_JUDGMENT")], "JUDGMENT_INVALID"),
            ([dict(grade, reviewer="PRIVATE_PERSON")], "FIELDS_INVALID"),
            ([dict(grade, answer_sha256="0" * 64)], "ANSWER_MISMATCH"),
        ]:
            with self.subTest(code=code), self.assertRaisesRegex(DeliveryError, code):
                self.score(reviews=reviews)
        self.rows[0]["answer"]["explanation"] += " edited"
        with self.assertRaisesRegex(DeliveryError, "ANSWER_MISMATCH"):
            self.score(reviews=[grade])
        self.rows[0]["answer"]["explanation"] = ""
        with self.assertRaisesRegex(DeliveryError, "REVIEW_EXPLANATION_MISSING"):
            self.score(reviews=[review(self.rows[0])])

    def test_malformed_reference_batch_cannot_be_scored(self):
        first, second = self.keys[:2]
        for keys, code in [
            ([], "KEYS_EMPTY_OR_INVALID"),
            ([first], "GROUP_INCOMPLETE"),
            ([first, first], "DUPLICATE_REQUEST"),
            ([first, dict(second, mechanism="solar")], "GROUP_MECHANISM_MISMATCH"),
            ([dict(first, input_sha256="bad"), second], "FIELDS_INVALID"),
            ([dict(first, target=dict(first["target"], status="UNKNOWN")), second], "TARGET_INVALID"),
            ([dict(first, target=dict(first["target"], plan_gap_mbps=3.2)), second], "TARGET_INVALID"),
            ([dict(self.keys[5], target=dict(self.keys[5]["target"], plan_gap_mbps=float("inf"))),
              self.keys[6]], "TARGET_INVALID"),
        ]:
            with self.subTest(code=code), self.assertRaisesRegex(DeliveryError, code):
                score_predictions(keys, self.predictions)


if __name__ == "__main__":
    unittest.main()
