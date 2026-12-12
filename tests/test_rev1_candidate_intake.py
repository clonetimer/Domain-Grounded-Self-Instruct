"""Input-bounded public development drafts, separate from the frozen REV1 labels."""
from pathlib import Path
import json
import tempfile
import unittest

from dgsi.candidate_intake import intake
from dgsi.dataset_builder import build_dataset
from dgsi.skill_delivery import load_json

ROOT = Path(__file__).resolve().parents[1]
COLLECTION = ROOT / "examples/l1_literature_synthetic_task_packets_c2_coverage_candidate_2026-11-18_r1.json"
FACTS = ROOT / "examples/l0_public_literature_fact_cards_c2_content_corrected_2026-11-18.json"
DRAFTS = ROOT / "evaluation/diagnostic_intake_dev/responses.jsonl"


class Rev1CandidateIntakeTests(unittest.TestCase):
    def test_rev1_card_is_reproducible_without_fabricating_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "rev1"
            report = build_dataset(COLLECTION, FACTS, out, responses_path=DRAFTS)
            self.assertEqual(report["candidate_count"], 21)
            self.assertEqual(report["unique_input_count"], 19)
            self.assertEqual(report["event_family_count"], 9)
            self.assertEqual(report["source_cluster_count"], 6)
            self.assertEqual(report["pending_review_count"], 21)
            self.assertEqual(report["blocked_history_items"], 3)
            self.assertEqual(report["distinct_blocked_history_refs"], 2)
            self.assertEqual(report["admitted_sft_records"], 0)
            self.assertFalse(report["training_authorized"])
            self.assertEqual((out / "dataset_card.md").read_text(encoding="utf-8"),
                             (DRAFTS.parent / "DATASET_CARD.md").read_text(encoding="utf-8"))
            plan = load_json(out / "coordinator/acquisition_plan.json")
            self.assertEqual([(g["task_type"], g["cluster_gap"]) for g in plan["priorities"]],
                             [("historical_case_reuse", 2), ("next_step_recommendation", 1),
                              ("handover_summary", 1)])
            rows = [json.loads(line) for line in
                    (out / "coordinator/candidate_index.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(rows[2]["evidence_group"], rows[12]["evidence_group"])
            self.assertEqual(rows[7]["evidence_group"], rows[13]["evidence_group"])
            self.assertIn("CHECK_TRANSFER_LIMITS", rows[11]["review_checks"])
            self.assertEqual(rows[11]["visible_history_count"], 0)
            self.assertEqual(rows[11]["blocked_history_count"], 1)

    def test_all_six_tasks_and_current_event_scope_without_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "intake"
            report = intake(COLLECTION, FACTS, DRAFTS, output)
            self.assertEqual(report, load_json(output / "status.json"))
            self.assertEqual(report["decision"], "PENDING_GPT_ADVISORY_REVIEW")
            self.assertEqual(report["candidate_count"], 21)
            self.assertEqual(len(report["task_counts"]), 6)
            self.assertEqual(report["blocked_history_items"], 3)
            self.assertEqual(report["reviewed_preview_count"], 0)
            self.assertEqual(report["admitted_sft_records"], 0)
            self.assertFalse(report["training_authorized"])
            self.assertFalse(report["official_splits_assigned"])
            self.assertFalse(report["gold_eligible"])
            rows = [json.loads(line) for line in
                    (output / "review_inputs.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len({row["candidate_sha256"] for row in rows}), 21)
            targets = {int(row["user"]["case_id"].split("-")[-1]): row["formal_target"]
                       for row in rows}
            # Prior treatment of a different problem is part of the timeline only.
            self.assertIn("LOG-91", targets[9]["phenomenon_analysis"])
            self.assertEqual(targets[9]["disposal_status"], "NOT_RECORDED")
            self.assertFalse(targets[9]["disposal_measures"])
            self.assertEqual({i for i, t in targets.items() if t["disposal_status"] == "RECORDED"},
                             {4, 6, 12, 20})
            for i in (3, 12, 13):
                self.assertEqual(targets[i]["historical_experience_relevance"], [])
            for label in ("任务状态", "当前研判", "证据边界", "后续工作", "处置状态"):
                self.assertIn(f"【{label}】", targets[15]["report_text"])
            self.assertEqual(targets[16]["evidence_assessment"]["contradicting_refs"], ["LOG-162"])
            self.assertEqual(targets[17]["evidence_assessment"]["contradicting_refs"], ["LOG-171"])
            self.assertEqual(targets[21]["cause_localization"]["certainty"], "UNRESOLVED")
