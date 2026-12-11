"""Synthetic counterfactuals and read-only REV1 structure regression for P5-C16."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import unittest

from dgsi.l1_model_visible_source_holdout import (
    audit_l1_model_visible_source_holdout,
    build_source_coverage_report,
)
from dgsi.l1_model_projection_audit import L1ProjectionAuditError
from dgsi.l1_source_document_holdout import L1DocumentHoldoutError

ROOT = Path(__file__).resolve().parents[1]


def fixtures():
    collection = json.loads(
        (ROOT / "examples/l1_literature_synthetic_task_packets_c2_coverage_candidate_2026-11-18_r1.json")
        .read_text(encoding="utf-8")
    )
    cards = json.loads(
        (ROOT / "examples/l0_public_literature_fact_cards_2026-11-15.json")
        .read_text(encoding="utf-8")
    )["cards"]
    return collection, cards


def find_task(collection, suffix):
    return next(p for p in collection["packets"] if p["task_id"].endswith(suffix))


def demo_fixtures(bundle="closeout_20261119"):
    directory = ROOT / "evaluation" / bundle / "fixtures"
    collection = json.loads((directory / "l1_collection.json").read_text(encoding="utf-8"))
    cards = json.loads((directory / "l0_source_facts.json").read_text(encoding="utf-8"))["cards"]
    return collection, cards


class VisibleHoldoutTests(unittest.TestCase):
    def test_rev1_history_connects_fuse_and_cassini_documents(self):
        collection, cards = fixtures()
        result = audit_l1_model_visible_source_holdout(collection, cards)
        self.assertEqual(result["task_count"], 21)
        self.assertEqual(result["primary_document_count"], 7)
        self.assertEqual(result["primary_document_cluster_count"], 7)
        self.assertEqual(result["model_visible_document_cluster_count"], 6)
        self.assertEqual(result["history_exposed_public_source_ids"], ["NASA-LLIS-1416"])
        cluster = next(
            c for c in result["model_visible_holdout_clusters"]
            if "L1-FUSE-RWA-HISTORY-REUSE-SYNTH-012" in c["task_ids"]
        )
        self.assertIn("L1-CASSINI-RWA-DRAG-SYNTH-008", cluster["task_ids"])
        self.assertIn("NASA-LLIS-1416", cluster["visible_source_ids"])
        self.assertIn("FUSE-SPIE-2002-RWA", cluster["visible_source_ids"])
        self.assertFalse(result["historical_asof_certified"])
        self.assertFalse(result["training_authorized"])

    def test_same_history_case_stays_in_single_group(self):
        collection, cards = fixtures()
        result = audit_l1_model_visible_source_holdout(collection, cards)
        cluster = next(c for c in result["model_visible_holdout_clusters"]
                       if "L1-TROPICS-PATHFINDER-CROSSSHORT-SYNTH-003" in c["task_ids"])
        self.assertIn("L1-TROPICS-PATHFINDER-EVIDENCE-SUFFICIENCY-SYNTH-013", cluster["task_ids"])

    def test_fuse_training_and_cassini_test_conflict(self):
        collection, cards = fixtures()
        plan = {p["task_id"]: "train" for p in collection["packets"]}
        plan["L1-CASSINI-RWA-DRAG-SYNTH-008"] = "test"
        with self.assertRaisesRegex(L1DocumentHoldoutError, "CROSS_SPLIT_EXPOSURE"):
            audit_l1_model_visible_source_holdout(collection, cards, hypothetical_splits=plan)

    def test_hypothetical_safe_assignment_is_never_authorized(self):
        collection, cards = fixtures()
        plan = {p["task_id"]: "train" for p in collection["packets"]}
        outcome = audit_l1_model_visible_source_holdout(collection, cards, hypothetical_splits=plan)
        self.assertEqual(outcome["decision"], "HYPOTHETICAL_VISIBLE_SOURCE_SAFE")
        self.assertFalse(outcome["official_splits_assigned"])
        self.assertFalse(outcome["training_authorized"])

    def test_without_fuse_history_or_cassini_evidence_original_seven_groups_return(self):
        collection, cards = fixtures()
        collection = copy.deepcopy(collection)
        fuse = find_task(collection, "-012")
        fuse["history_context"]["items"] = []
        fuse["history_context"]["retrieval_status"] = "NO_HIT"
        fuse["case"]["input"]["historical_cases"] = []
        fuse["case"]["input"]["knowledge_evidence"] = [
            e for e in fuse["case"]["input"]["knowledge_evidence"]
            if e["source_id"] != "NASA-LLIS-1416"
        ]
        outcome = audit_l1_model_visible_source_holdout(collection, cards)
        self.assertEqual(outcome["model_visible_document_cluster_count"], 7)

    def test_unknown_public_evidence_fails_closed(self):
        collection, cards = fixtures()
        collection = copy.deepcopy(collection)
        find_task(collection, "-012")["case"]["input"]["knowledge_evidence"][1]["source_id"] = "UNKNOWN-DOC"
        with self.assertRaisesRegex(L1DocumentHoldoutError, "UNRESOLVED_PUBLIC_DOCUMENT"):
            audit_l1_model_visible_source_holdout(collection, cards)

    def test_unknown_history_source_does_not_guess_document(self):
        collection, cards = fixtures()
        collection = copy.deepcopy(collection)
        find_task(collection, "-012")["history_context"]["items"][0]["source_refs"] = ["UNKNOWN-REAL-DOCUMENT"]
        with self.assertRaisesRegex(L1DocumentHoldoutError, "HISTORY_SOURCE_UNRESOLVED"):
            audit_l1_model_visible_source_holdout(collection, cards)

    def test_history_case_prompt_cannot_silently_disagree_with_manifest(self):
        collection, cards = fixtures()
        collection = copy.deepcopy(collection)
        find_task(collection, "-012")["case"]["input"]["historical_cases"] = []
        with self.assertRaisesRegex(L1DocumentHoldoutError, "HISTORY_PROMPT_MISMATCH"):
            audit_l1_model_visible_source_holdout(collection, cards)

    def test_shared_explicit_synthetic_history_ref_also_connects_groups(self):
        collection, cards = fixtures()
        collection = copy.deepcopy(collection)
        target = find_task(collection, "-001")
        donor = find_task(collection, "-003")
        target["history_context"]["items"] = copy.deepcopy(donor["history_context"]["items"])
        target["case"]["input"]["historical_cases"] = copy.deepcopy(donor["case"]["input"]["historical_cases"])
        result = audit_l1_model_visible_source_holdout(collection, cards)
        self.assertEqual(result["model_visible_document_cluster_count"], 5)

    def test_missing_historical_source_metadata_fails_closed(self):
        collection, cards = fixtures()
        collection = copy.deepcopy(collection)
        find_task(collection, "-012")["history_context"]["items"][0]["source_refs"] = []
        with self.assertRaisesRegex(L1DocumentHoldoutError, "HISTORY_SOURCE_MISSING"):
            audit_l1_model_visible_source_holdout(collection, cards)


class SourceCoverageTests(unittest.TestCase):
    def test_shared_nonprimary_document_blocks_cross_split_even_via_history(self):
        collection, cards = demo_fixtures()
        fuse = find_task(collection, "-012")
        other = find_task(collection, "-001")
        # Cassini has no primary task here. FUSE sees it via history alone,
        # while another task sees the same document via a knowledge passage.
        passage = fuse["case"]["input"]["knowledge_evidence"].pop()
        other["case"]["input"]["knowledge_evidence"].append(passage)
        plan = {p["task_id"]: "train" for p in collection["packets"]}
        plan[other["task_id"]] = "test"
        for _ in range(2):
            with self.assertRaisesRegex(L1DocumentHoldoutError, "CROSS_SPLIT_EXPOSURE"):
                audit_l1_model_visible_source_holdout(collection, cards, hypothetical_splits=plan)
            collection["packets"].reverse()

    def test_knowledge_only_and_transitive_document_exposure(self):
        collection, cards = demo_fixtures()
        # The same knowledge-only source links 001 and 016. A different
        # publication links 016 to 019. 012 is outside this component.
        first, middle, last = [find_task(collection, s) for s in ("-001", "-016", "-019")]
        unrelated = find_task(collection, "-012")
        passage = unrelated["case"]["input"]["knowledge_evidence"][1]
        collection["packets"].remove(unrelated)
        collection["packet_count"] -= 1
        for task in (first, middle):
            task["case"]["input"]["knowledge_evidence"].append(copy.deepcopy(passage))
        middle["case"]["input"]["knowledge_evidence"].append(
            copy.deepcopy(last["case"]["input"]["knowledge_evidence"][0])
        )
        report = build_source_coverage_report(collection, cards)
        self.assertEqual(report["primary_document_count"], 3)
        self.assertEqual(report["model_visible_document_count"], 4)
        self.assertEqual(report["model_visible_document_cluster_count"], 1)
        self.assertEqual(report["clusters"][0]["task_count"], 3)
        self.assertEqual(sum(report["clusters"][0]["remaining_task_type_counts"].values()), 0)
        plan = {p["task_id"]: "train" for p in collection["packets"]}
        plan[first["task_id"]] = "validation"
        with self.assertRaisesRegex(L1DocumentHoldoutError, "CROSS_SPLIT_EXPOSURE"):
            audit_l1_model_visible_source_holdout(collection, cards, hypothetical_splits=plan)

    def test_rev1_reproduces_source_disjoint_coverage_gaps(self):
        collection, cards = fixtures()
        report = build_source_coverage_report(collection, cards)
        self.assertEqual(report["task_count"], 21)
        self.assertEqual(report["event_family_count"], 9)
        self.assertEqual(report["primary_document_count"], 7)
        self.assertEqual(report["primary_document_cluster_count"], 7)
        self.assertEqual(report["model_visible_document_count"], 7)
        self.assertEqual(report["model_visible_document_cluster_count"], 6)
        self.assertEqual(report["task_type_counts"], {
            "diagnostic_synthesis": 11, "historical_case_reuse": 1,
            "conflict_reconciliation": 2, "evidence_sufficiency": 5,
            "next_step_recommendation": 1, "handover_summary": 1,
        })
        self.assertEqual(report["source_cluster_counts_by_task_type"], {
            "diagnostic_synthesis": 6, "historical_case_reuse": 1,
            "conflict_reconciliation": 2, "evidence_sufficiency": 4,
            "next_step_recommendation": 1, "handover_summary": 1,
        })
        self.assertEqual(report["uncovered_task_types"], [])
        self.assertEqual(report["single_cluster_task_types"], [
            "historical_case_reuse", "next_step_recommendation", "handover_summary",
        ])
        self.assertEqual(
            {c["cluster_id"]: c["lost_task_types"] for c in report["clusters"] if c["lost_task_types"]},
            {"C01": ["historical_case_reuse", "next_step_recommendation"], "C02": ["handover_summary"]},
        )
        self.assertEqual([c["task_count"] for c in report["clusters"]], [5, 3, 6, 4, 1, 2])
        for cluster in report["clusters"]:
            self.assertEqual(cluster["lost_task_types"], cluster["missing_task_types_after_holdout"])
            for task, total in report["task_type_counts"].items():
                self.assertEqual(
                    cluster["task_type_counts"][task] + cluster["remaining_task_type_counts"][task],
                    total,
                )

    def test_demo_missing_tasks_are_distinct_from_losses_and_report_is_stable(self):
        collection, cards = demo_fixtures()
        before = copy.deepcopy((collection, cards))
        report = build_source_coverage_report(collection, cards)
        self.assertEqual(before, (collection, cards))
        collection["packets"].reverse()
        cards.reverse()
        self.assertEqual(report, build_source_coverage_report(collection, cards))
        self.assertEqual(report["task_count"], 4)
        self.assertEqual(report["event_family_count"], 4)
        self.assertEqual(report["primary_document_count"], 4)
        self.assertEqual(report["model_visible_document_count"], 5)
        self.assertEqual(report["model_visible_document_cluster_count"], 4)
        absent = ["next_step_recommendation", "handover_summary"]
        self.assertEqual(report["uncovered_task_types"], absent)
        self.assertEqual(len(report["single_cluster_task_types"]), 4)
        for task in absent:
            self.assertEqual(report["task_type_counts"][task], 0)
            self.assertEqual(report["source_cluster_counts_by_task_type"][task], 0)
        for cluster in report["clusters"]:
            self.assertEqual(len(cluster["lost_task_types"]), 1)
            self.assertEqual(cluster["missing_task_types_after_holdout"], cluster["lost_task_types"] + absent)
        self.assertEqual(report["decision"], "DEV_ONLY_SOURCE_COVERAGE")
        self.assertTrue(report["not_for_sft"])
        self.assertFalse(report["official_splits_assigned"])
        self.assertFalse(report["gold_eligible"])
        self.assertFalse(report["training_authorized"])
        self.assertEqual(report["sft_records_emitted"], 0)
        raw = json.dumps(report, ensure_ascii=False)
        self.assertNotIn(collection["collection_id"], raw)
        for card in cards:
            self.assertNotIn(card["source_reference"]["source_id"], raw)
            self.assertNotIn(card["case_id"], raw)
        for packet in collection["packets"]:
            self.assertNotIn(packet["task_id"], raw)
            self.assertNotIn(packet["case"]["instruction"], raw)
            self.assertNotIn(packet["formal_target"]["report_text"], raw)

    def test_multiple_variants_do_not_increase_independent_task_support(self):
        collection, cards = demo_fixtures()
        variant = copy.deepcopy(find_task(collection, "-012"))
        variant["task_id"] += "-VARIANT"
        collection["packets"].append(variant)
        collection["packet_count"] += 1
        report = build_source_coverage_report(collection, cards)
        self.assertEqual(report["task_type_counts"]["historical_case_reuse"], 2)
        self.assertEqual(report["source_cluster_counts_by_task_type"]["historical_case_reuse"], 1)
        self.assertIn("historical_case_reuse", report["single_cluster_task_types"])
        self.assertEqual(report["event_family_count"], 4)
        self.assertEqual(report["model_visible_document_cluster_count"], 4)

    def test_strict_projection_precedes_coverage(self):
        for change in ("duplicate_task", "target_drift", "split", "real", "duplicate_card"):
            with self.subTest(change=change), self.assertRaises(L1ProjectionAuditError):
                collection, cards = demo_fixtures()
                packet = collection["packets"][0]
                if change == "duplicate_task":
                    collection["packets"].append(copy.deepcopy(packet))
                    collection["packet_count"] += 1
                elif change == "target_drift":
                    packet["formal_target"]["report_text"] += " altered"
                elif change == "split":
                    collection["split_assignments"] = [{"task_id": packet["task_id"], "split": "train"}]
                elif change == "real":
                    collection["track"] = "REAL_CASE_CANDIDATE"
                else:
                    cards.append(copy.deepcopy(cards[0]))
                build_source_coverage_report(collection, cards)


if __name__ == "__main__":
    unittest.main()
