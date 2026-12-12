"""End-to-end checks using public examples and disposable test fixtures only."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dgsi.paired_application import PUBLIC_DEV, build_pairs, score_pairs
from dgsi.paired_rules import STATUS_POLICY
from dgsi.skill_delivery import DeliveryError, digest, load_json


def read_rows(path):
    return [json.loads(s) for s in path.read_text(encoding="utf-8").splitlines()]


def write_rows(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return path


def fixture():
    group = load_json(PUBLIC_DEV)["groups"][0]
    group.update(group_id="fixture", event_family="fixture-event", source_cluster="fixture-source",
                 values=[0, 4])
    group["fixed"]["elapsed_s"] = 123
    return dict(schema_version="dgsi-paired-scenarios.v1", purpose="holdout", groups=[group])


class PairedApplicationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.batch = self.root / "batch"
        self.requests = self.batch / "questions/requests.jsonl"
        self.output = self.root / "scores"

    def catalog(self, obj, name="catalog.json"):
        path = self.root / name
        path.write_text(json.dumps(obj), encoding="utf-8")
        return path

    def test_preview_is_separate_and_uses_one_status_policy(self):
        report = build_pairs(self.batch)
        self.assertEqual((report["group_count"], report["request_count"]), (12, 29))
        self.assertEqual(report["by_mechanism"], {"heater": 7, "solar": 10, "downlink": 12})
        questions = read_rows(self.requests)
        candidates = read_rows(self.batch / "development/candidates.jsonl")
        self.assertEqual(len({q["request_id"] for q in questions}), 29)
        heaters = set()
        for q, candidate in zip(questions, candidates, strict=True):
            self.assertEqual(set(q), {"request_id", "input_sha256", "messages"})
            self.assertEqual(q["input_sha256"], digest(q["messages"]))
            self.assertEqual([m["role"] for m in q["messages"]], ["system", "user"])
            for code, meaning in STATUS_POLICY.items():
                self.assertIn(code + " 表示" + meaning, q["messages"][0]["content"])
            self.assertEqual(q["messages"], candidate["messages"][:-1])
            self.assertEqual(candidate["messages"][-1]["role"], "assistant")
            self.assertTrue(candidate["preview_only"] and candidate["not_for_sft"])
            self.assertFalse(candidate["training_authorized"] or candidate["export_authorized"])
            self.assertIsNone(candidate["split"])
            if candidate["group_id"] == "H1":
                heaters.add(json.loads(candidate["messages"][-1]["content"])["status"])
        self.assertEqual(heaters, set(STATUS_POLICY))
        with self.assertRaises(FileExistsError):
            build_pairs(self.batch)
        self.assertEqual(questions, read_rows(self.requests))

    def test_two_disputed_answers_are_diagnosed_separately(self):
        build_pairs(self.batch)
        predictions, reviews = [], []
        for item in read_rows(self.batch / "development/candidates.jsonl"):
            question = item["messages"][1]["content"]
            answer = json.loads(item["messages"][-1]["content"])
            rid = item["request_id"]
            if item["group_id"] == "S1" and "地影" in question:
                self.assertEqual(answer["status"], "UNRESOLVED")
                answer.update(status="NOT_SUPPORTED", explanation="没有日照条件，不能判断效率。")
                reviews.append(dict(request_id=rid, answer_sha256=digest(answer), judgment="CORRECT"))
            if item["group_id"] == "D1" and "3.2" in question:
                self.assertEqual(answer["status"], "UNRESOLVED")
                self.assertEqual(answer["plan_gap_mbps"], 3.2)
                self.assertIsNone(answer["request_gap_mbps"])
                answer["request_gap_mbps"] = 3.2
            predictions.append(dict(request_id=rid, input_sha256=digest(item["messages"][:-1]),
                                    answer=answer))
        path = write_rows(self.root / "pred.jsonl", reversed(predictions))
        result = score_pairs(self.batch, path, self.output,
                             reviews=write_rows(self.root / "reviews.jsonl", reviews))
        queue = read_rows(self.output / "review/explanations.jsonl")
        self.assertEqual(len(queue), 29)
        for entry in queue:
            self.assertEqual(set(entry), {"request_id", "answer_sha256", "question", "explanation"})
        self.assertIn(reviews[0]["answer_sha256"], {entry["answer_sha256"] for entry in queue})
        self.assertEqual(result["code_correct_count"], 28)
        self.assertEqual(result["code_wrong_explanation_correct_count"], 1)
        self.assertEqual(result["group_correct_count"], 11)
        self.assertEqual(result["structured_group_correct_count"], 10)
        self.assertEqual(result["structured_correct_count"], 27)
        self.assertEqual(result["transition_pair_count"], 21)
        self.assertEqual(result["correct_transition_pair_count"], 20)
        self.assertEqual(result["plan_gap_correct_count"], 12)
        self.assertEqual(result["request_gap_correct_count"], 11)
        with self.assertRaisesRegex(DeliveryError, "BASELINE_REQUIRES_HOLDOUT"):
            score_pairs(self.batch, path, self.root / "bad", baseline=path)

    def test_holdout_is_question_only_and_baseline_is_bound(self):
        catalog = self.catalog(fixture())
        build_pairs(self.batch, holdout=catalog)
        self.assertEqual({p.relative_to(self.batch).as_posix()
                          for p in self.batch.rglob("*") if p.is_file()},
                         {"questions/requests.jsonl", "coordinator/freeze.json", "status.json"})
        self.assertNotIn("fixture", self.requests.read_text(encoding="utf-8"))
        rows = []
        for q in read_rows(self.requests):
            self.assertEqual([m["role"] for m in q.pop("messages")], ["system", "user"])
            rows.append(dict(**q, answer=dict(status="UNRESOLVED", explanation="测试占位")))
        before = write_rows(self.root / "before.jsonl", rows)
        for row in rows:
            row["answer"]["status"] = "SUPPORTED"
        after = write_rows(self.root / "after.jsonl", rows)
        result = score_pairs(self.batch, after, self.output, holdout=catalog, baseline=before)
        self.assertEqual(result["comparison"]["wrong_to_right"], 1)
        self.assertEqual(result["comparison"]["delta_vs_baseline"]["code_accuracy"], .5)
        self.assertIsNone(result["comparison"]["delta_vs_baseline"]["plan_gap_accuracy"])
        self.assertFalse(result["improvement_claim_allowed"])

    def test_split_guards_cover_renames_and_numeric_aliases(self):
        for field, value, reason in [
            ("group_id", " Ｈ１ ", "GROUPS"), ("event_family", "synth-h-01", "FAMILIES"),
            ("source_cluster", "dev-heater", "SOURCES"),
        ]:
            obj = fixture()
            obj["groups"][0][field] = value
            with self.subTest(field), self.assertRaisesRegex(DeliveryError, "OVERLAP_" + reason):
                build_pairs(self.batch, holdout=self.catalog(obj))
        obj = fixture()
        group = obj["groups"][0]
        group["fixed"]["elapsed_s"] = 90.0
        for values, reason in [([0.0, 7], "OBSERVATIONS"), ([0.1, 7], "FIXED_CONTEXTS")]:
            group["values"] = values
            with self.subTest(values), self.assertRaisesRegex(DeliveryError, "OVERLAP_" + reason):
                build_pairs(self.batch, holdout=self.catalog(obj))
        dev = load_json(PUBLIC_DEV)
        dev["groups"] = dev["groups"][-1:]
        with self.assertRaisesRegex(DeliveryError, "OVERLAP_FIXED_CONTEXTS"):
            build_pairs(self.batch, development=self.catalog(dev, "custom.json"), holdout=self.catalog(obj))
        self.assertFalse(self.batch.exists())

    def test_no_label_injection_and_no_trivial_or_split_groups(self):
        for changes, reason in [
            ({"target": "SUPPORTED"}, "GROUP_FIELDS"), ({"vary": "elapsed_s"}, "GROUP_INVALID"),
            ({"values": [4, 4.0]}, "DUPLICATE_OBSERVATION"), ({"values": [4, 5]}, "NO_DECISION"),
            ({"values": [4]}, "GROUP_INVALID"),
        ]:
            obj = fixture()
            obj["groups"][0].update(changes)
            with self.subTest(changes), self.assertRaisesRegex(DeliveryError, reason):
                build_pairs(self.batch, holdout=self.catalog(obj))
        obj = fixture()
        obj["groups"].append(dict(obj["groups"][0], group_id="b", values=[0.1, 8]))
        with self.assertRaisesRegex(DeliveryError, "SPLIT_GROUP"):
            build_pairs(self.batch, holdout=self.catalog(obj))
        for invalid in [None, load_json(PUBLIC_DEV)]:
            with self.assertRaisesRegex(DeliveryError, "CATALOG_INVALID"):
                build_pairs(self.batch, holdout=self.catalog(invalid))

    def test_modified_batch_or_source_is_rejected_before_scoring(self):
        catalog = self.catalog(fixture())
        build_pairs(self.batch, holdout=catalog)
        changed = fixture()
        changed["groups"][0]["event_family"] += "-edited"
        for path in [None, self.catalog(changed, "changed.json")]:
            with self.assertRaisesRegex(DeliveryError, "FREEZE_MISMATCH"):
                score_pairs(self.batch, self.root / "absent", self.output, holdout=path)
        write_rows(self.requests, reversed(read_rows(self.requests)))
        with self.assertRaisesRegex(DeliveryError, "FREEZE_MISMATCH"):
            score_pairs(self.batch, self.root / "absent", self.output, holdout=catalog)
        self.assertFalse(self.output.exists())

    def test_cli_uses_packaged_paths_from_other_working_directory(self):
        def run(*args):
            proc = subprocess.run([sys.executable, str(ROOT / "scripts/run_dgsi_skill.py"), *args],
                                  cwd=self.root, capture_output=True, text=True, encoding="utf-8",
                                  env={**os.environ, "PYTHONPATH": "", "PYTHONUTF8": "1"})
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            return json.loads(proc.stdout)
        run("paired-build", "--output", self.batch)
        predictions = [{**q, "answer": "无结构回答"} for q in read_rows(self.requests)]
        for row in predictions:
            del row["messages"]
        result = run("paired-score", "--batch", self.batch, "--output", self.output,
                     "--predictions", write_rows(self.root / "p.jsonl", predictions))
        self.assertEqual(read_rows(self.output / "review/explanations.jsonl"), [])
        self.assertEqual(result["format_error_count"], 29)
        self.assertEqual(result["code_accuracy"], 0)


if __name__ == "__main__":
    unittest.main()
