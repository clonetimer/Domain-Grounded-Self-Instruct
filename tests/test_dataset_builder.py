"""Portable regression tests with synthetic fixtures, no real reviews or training."""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))
from dgsi.dataset_builder import HISTORY, _index, _plan, build_dataset
from dgsi.skill_delivery import DeliveryError, load_json
from test_candidate_intake import L0, L1, fake_reviews, read_rows, response, write_rows


class DatasetBuildTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.questions = Path(tmp.name) / "questions"
        cls.status = build_dataset(L1, L0, cls.questions)
        cls.requests = read_rows(cls.questions / "generator/generation_requests.jsonl")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "out"
        self.responses = self.root / "answers.jsonl"
        write_rows(self.responses, [response(r) for r in reversed(self.requests)])

    def check_manifest(self, folder):
        receipt = folder / "coordinator/batch_manifest.json"
        hashes = load_json(receipt)["sha256"]
        self.assertEqual(hashes, {
            p.relative_to(folder).as_posix(): sha256(p.read_bytes()).hexdigest()
            for p in folder.rglob("*") if p.is_file() and p != receipt
        })

    def test_generator_separation_and_stable_hashes(self):
        self.check_manifest(self.questions)
        generator = self.questions / "generator"
        self.assertEqual({p.name for p in generator.iterdir()},
                         {"generation_requests.jsonl", "response.schema.json", "authoring.md"})
        self.assertEqual(self.status["candidate_count"], 0)
        self.assertEqual(self.status["request_count"], 4)
        self.assertFalse((self.questions / "reviewer").exists())
        self.assertNotIn("formal_target", str(self.requests))
        self.assertNotIn("HIST-CASSINI", str(self.requests))
        self.assertNotIn("internal_review", str(self.requests))
        self.assertNotIn("SYNTHETIC-EVAL-CASE", (self.questions / "dataset_card.md").read_text(encoding="utf-8"))
        with self.assertRaises(FileExistsError):
            build_dataset(L1, L0, self.questions)
        self.check_manifest(self.questions)

    def test_portable_cli_recipe_and_target(self):
        result = subprocess.run([
            sys.executable, str(ROOT / "scripts/run_dgsi_skill.py"), "build", "--collection", str(L1),
            "--source-facts", str(L0), "--output", str(self.out), "--recipe", "select",
            "--min-clusters", "3"], capture_output=True, encoding="utf-8", cwd=self.root, timeout=90)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout), load_json(self.out / "status.json"))
        self.assertEqual(read_rows(self.out / "generator/generation_requests.jsonl"), self.requests)
        self.assertEqual(load_json(self.out / "generator/authoring_recipe.json")["recipe_id"], "select")
        plan = load_json(self.out / "coordinator/acquisition_plan.json")
        self.assertEqual(plan["tasks"][HISTORY]["cluster_gap"], 3)
        self.assertEqual(plan["tasks"]["diagnostic_synthesis"]["cluster_gap"], 2)
        self.assertEqual(plan["tasks"]["handover_summary"]["requests"], 0)
        self.check_manifest(self.out)

    def test_history_visibility_compatibility_and_context_counts_are_distinct(self):
        rows = read_rows(self.questions / "coordinator/candidate_index.jsonl")
        plan = _plan(rows, 2)
        self.assertEqual(plan["tasks"][HISTORY]["source_clusters"], 1)
        self.assertEqual(plan["tasks"][HISTORY]["planning_clusters"], 0)
        self.assertEqual(plan["history_tasks_with_visible_cases"], 0)
        self.assertEqual(plan["subsystem_task_counts"]["EPS"]["diagnostic_synthesis"], 1)
        self.assertEqual(plan["subsystem_task_counts"]["ADCS"]["diagnostic_synthesis"], 1)
        history = next(r for r in rows if r["task_type"] == HISTORY)
        history["visible_history_count"] = 1
        self.assertEqual(_plan(rows, 2)["tasks"][HISTORY]["cluster_gap"], 1)
        self.assertEqual(_plan(rows, 2)["history_tasks_with_compatible_cases"], 0)
        history["compatible_history_count"] = 1
        self.assertEqual(_plan(rows, 2)["history_tasks_with_compatible_cases"], 1)

    def test_shared_evidence_gives_no_extra_independent_source(self):
        req = deepcopy(self.requests[0])
        user = json.loads(req["messages"][1]["content"])
        user["case_id"] = "renumbered"
        user["instruction"] = "modified"
        req["messages"][1]["content"] = json.dumps(user)
        bindings = [{"task_id": "a"}, {"task_id": "b"}]
        clusters = {"a": "C01", "b": "C01"}
        with self.assertRaisesRegex(DeliveryError, "DUPLICATE_TASK_INPUT"):
            _index([self.requests[0], req], bindings, clusters)
        user["task_type"] = "handover_summary"
        req["messages"][1]["content"] = json.dumps(user)
        rows = _index([self.requests[0], req], bindings, clusters)
        self.assertEqual(rows[0]["evidence_group"], rows[1]["evidence_group"])
        with self.assertRaisesRegex(DeliveryError, "SHARED_INPUT_ACROSS_CLUSTERS"):
            _index([self.requests[0], req], bindings, dict(clusters, b="C02"))

    def test_reviewer_separation_revisions_and_stale_reviews(self):
        report = build_dataset(L1, L0, self.out, responses_path=self.responses)
        self.assertEqual(report["pending_review_count"], 4)
        self.assertEqual(report["reviewed_preview_count"], 0)
        self.assertFalse((self.out / "generator").exists())
        self.assertFalse(list(self.out.rglob("*preview*")))
        self.assertEqual({p.name for p in (self.out / "reviewer").iterdir()},
                         {"review_inputs.jsonl", "review_contract.json"})
        items = read_rows(self.out / "reviewer/review_inputs.jsonl")
        self.assertNotIn("cluster", str(items))
        self.assertNotIn("review_checks", str(items))
        self.assertNotIn("formal_target", (self.out / "coordinator/candidate_index.jsonl").read_text(encoding="utf-8"))
        reviews = list(fake_reviews(items))
        reviews[0]["recommendation"] = "REVISE"
        path = self.root / "reviews.jsonl"
        write_rows(path, reviews)
        checked = self.root / "checked"
        result = build_dataset(L1, L0, checked, responses_path=self.responses, reviews_path=path)
        self.assertEqual((result["reviewed_preview_count"], result["revision_required_count"],
                          result["pending_review_count"]), (3, 1, 0))
        index = read_rows(checked / "coordinator/candidate_index.jsonl")
        self.assertIn("CHECK_REVIEW_DISAGREEMENT", index[0]["review_checks"])
        self.assertEqual([r["candidate_sha256"] for r in index], [r["candidate_sha256"] for r in items])
        previews = read_rows(checked / "coordinator/reviewed_preview_messages.jsonl")
        self.assertEqual([r["example_id"] for r in previews], [i["trial_id"] for i in items[1:]])
        for r in previews:
            self.assertFalse(r["training_authorized"] or r["export_authorized"])
            self.assertIsNone(r["split"])
        self.check_manifest(checked)
        reviews[0]["candidate_sha256"] = "0" * 64
        write_rows(path, reviews)
        with self.assertRaisesRegex(DeliveryError, "STALE_GPT_REVIEW"):
            build_dataset(L1, L0, self.root / "bad", responses_path=self.responses, reviews_path=path)
        self.assertFalse((self.root / "bad").exists())

    def test_invalid_batches_never_create_output(self):
        for kwargs, error in [
            ({"min_clusters": 0}, "MIN_CLUSTERS"),
            ({"reviews_path": self.responses}, "REVIEWS_REQUIRE_RESPONSES"),
            ({"responses_path": self.responses, "recipe_id": "select"}, "FIELDS_INVALID"),
        ]:
            with self.assertRaisesRegex(DeliveryError, error):
                build_dataset(L1, L0, self.out, **kwargs)
            self.assertFalse(self.out.exists())
        self.responses.write_text("", encoding="utf-8")
        with self.assertRaisesRegex(DeliveryError, "BATCH_INCOMPLETE"):
            build_dataset(L1, L0, self.out, responses_path=self.responses)
        self.assertFalse(self.out.exists())
