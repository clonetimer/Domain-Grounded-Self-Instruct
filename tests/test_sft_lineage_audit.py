"""Adversarial incident/split lineage tests; all examples are synthetic."""
import copy
import hashlib
import json
import unittest
from pathlib import Path

from dgsi.sft_lineage import SftLineageAuditError, audit_sft_lineage

ROOT = Path(__file__).resolve().parents[1]
BASE = json.loads((ROOT / "examples/diagnostic_context_sft_illustrative.json").read_text(encoding="utf-8"))


def make_case(tag, split):
    example = copy.deepcopy(BASE)
    example["example_id"] = "SYNTH-SFT-" + tag
    example["case_ref"] = "SYNTH-CASE-" + tag
    example["source_group"] = "SYNTH-EPISODE-" + tag
    example["split"] = split
    # Keep every SYNTHETIC test variant within the reviewed JSON envelope;
    # a free-form suffix is now correctly rejected by direct SFT validation.
    user = example["messages"][1]["content"]
    start = user.index("{")
    packet = json.loads(user[start:])
    packet["case_id"] = example["case_ref"]
    # Identity variations belong to source context, never to the reviewed
    # instruction channel. This is test-only synthetic operational context.
    packet["input"]["operational_context"]["recent_operations"].append(
        "SYNTHETIC case variant " + tag
    )
    example["messages"][1]["content"] = user[:start] + json.dumps(packet, ensure_ascii=False)
    example["provenance"]["diagnosis_result_refs"] = ["synthetic://diagnosis/" + tag]
    example["provenance"]["source_artifact_hashes"] = [
        hashlib.sha256(("synthetic-artifact:" + tag).encode()).hexdigest()
    ]
    return example


def copy_input(source, destination):
    """Retain destination identifiers while reserializing identical evidence."""
    user = source["messages"][1]["content"]
    start = user.index("{")
    packet = json.loads(user[start:])
    packet.update(case_id=destination["case_ref"], task_type=destination["task_type"])
    destination["messages"][1]["content"] = user[:start] + json.dumps(
        packet, sort_keys=True, ensure_ascii=True, indent=2
    )


def cite_history(example, ref):
    # Update both the input and target references so the record remains valid.
    for message in example["messages"][1:]:
        message["content"] = message["content"].replace("HIST-ADCS-017", ref)


class SftLineageTests(unittest.TestCase):
    def assert_rejected(self, examples, code):
        with self.assertRaisesRegex(SftLineageAuditError, code):
            audit_sft_lineage(examples)

    def test_disjoint_episode_families_pass_structural_only(self):
        report = audit_sft_lineage([make_case("one", "train"), make_case("two", "test")])
        self.assertEqual(report["decision"], "PASS_STRUCTURAL_ONLY")
        self.assertEqual(report["split_counts"]["train"], 1)
        self.assertEqual(report["split_counts"]["test"], 1)
        self.assertEqual(report["synthetic_or_illustrative_count"], 2)
        self.assertFalse(report["gold_eligible"])
        self.assertTrue(report["expert_event_family_review_required"])
        self.assertNotIn("case_ref", report)

    def test_source_group_leak(self):
        a, b = make_case("one", "train"), make_case("two", "test")
        b["source_group"] = a["source_group"]
        self.assert_rejected([a, b], "CROSS_SPLIT_SOURCE_GROUP")

    def test_case_ref_leak_with_different_episode_labels(self):
        a, b = make_case("one", "train"), make_case("two", "validation")
        b["case_ref"] = a["case_ref"]
        user = b["messages"][1]["content"]
        start = user.index("{")
        packet = json.loads(user[start:])
        packet["case_id"] = b["case_ref"]
        b["messages"][1]["content"] = user[:start] + json.dumps(packet, ensure_ascii=False)
        self.assert_rejected([a, b], "CROSS_SPLIT_CASE_REF")

    def test_same_upstream_run_with_renamed_case_is_rejected(self):
        a, b = make_case("one", "train"), make_case("two", "test")
        b["provenance"]["diagnosis_result_refs"] = a["provenance"]["diagnosis_result_refs"]
        self.assert_rejected([a, b], "CROSS_SPLIT_DIAGNOSIS_RESULT_REF")

    def test_source_artifact_duplicate_cross_split_is_rejected(self):
        a, b = make_case("one", "train"), make_case("two", "test")
        b["provenance"]["source_artifact_hashes"] = a["provenance"]["source_artifact_hashes"]
        self.assert_rejected([a, b], "CROSS_SPLIT_SOURCE_ARTIFACT_HASH")

    def test_same_prompt_across_splits_cannot_evade_case_reference_gate(self):
        a, b = make_case("one", "train"), make_case("two", "test")
        b["messages"][1]["content"] = a["messages"][1]["content"]
        # Same full prompt implies the same embedded case_id. If metadata
        # advertises a different case, the new direct-SFT identity gate
        # rejects it before any split fingerprint can be accepted.
        from dgsi.diagnostic_context import DiagnosticContextValidationError
        with self.assertRaisesRegex(
            DiagnosticContextValidationError, "^SFT_PROMPT_CASE_REFERENCE_MISMATCH$"
        ):
            audit_sft_lineage([a, b])

    def test_inconsistent_targets_for_identical_prompt_rejected(self):
        a, b = make_case("one", "train"), make_case("two", "train")
        b["messages"][1]["content"] = a["messages"][1]["content"]
        b["case_ref"] = a["case_ref"]
        target = json.loads(b["messages"][2]["content"])
        target["phenomenon_analysis"] += " [SYNTHETIC contradictory expert draft]"
        b["messages"][2]["content"] = json.dumps(target, ensure_ascii=False)
        self.assert_rejected([a, b], "CONFLICTING_TARGETS_FOR_IDENTICAL_PROMPT")

    def test_duplicate_content_different_example_ids_rejected(self):
        a, b = make_case("one", "train"), make_case("two", "train")
        b["messages"][1]["content"] = a["messages"][1]["content"]
        b["case_ref"] = a["case_ref"]
        self.assert_rejected([a, b], "DUPLICATE_IDENTICAL_SFT_EXAMPLE")

    def test_json_formatting_cannot_hide_duplicates_or_create_target_conflicts(self):
        a, b = make_case("one", "train"), make_case("two", "train")
        b["case_ref"] = a["case_ref"]
        b["source_group"] = a["source_group"]
        copy_input(a, b)
        target = json.loads(a["messages"][2]["content"])
        b["messages"][2]["content"] = json.dumps(target, sort_keys=True, indent=2)
        self.assert_rejected([a, b], "DUPLICATE_IDENTICAL_SFT_EXAMPLE")
        target["phenomenon_analysis"] += " [SYNTHETIC change]"
        b["messages"][2]["content"] = json.dumps(target, sort_keys=True)
        self.assert_rejected([a, b], "CONFLICTING_TARGETS_FOR_IDENTICAL_PROMPT")

    def test_context_text_spacing_is_preserved_during_json_normalization(self):
        a, b = make_case("one", "train"), make_case("two", "train")
        b["case_ref"] = a["case_ref"]
        b["source_group"] = a["source_group"]
        b["messages"][1]["content"] = a["messages"][1]["content"].replace(
            "SYNTHETIC case variant", "SYNTHETIC  case variant"
        )
        self.assertEqual(audit_sft_lineage([a, b])["example_count"], 2)

    def test_renamed_inputs_cannot_cross_splits_even_with_a_new_task(self):
        a, b = make_case("one", "train"), make_case("two", "test")
        for task in (a["task_type"], "handover_summary"):
            with self.subTest(task=task):
                b["task_type"] = task
                copy_input(a, b)
                self.assert_rejected([a, b], "CROSS_SPLIT_USER_PROMPT")

    def test_same_split_same_evidence_permits_different_tasks(self):
        a, b = make_case("one", "train"), make_case("two", "train")
        b["case_ref"] = a["case_ref"]
        b["source_group"] = a["source_group"]
        b["task_type"] = "handover_summary"
        copy_input(a, b)
        self.assertEqual(audit_sft_lineage([a, b])["example_count"], 2)

    def test_history_cannot_expose_a_case_or_episode_in_another_split(self):
        for key, code in (("case_ref", "CROSS_SPLIT_HISTORY_CASE_REFERENCE"),
                          ("source_group", "CROSS_SPLIT_HISTORY_EPISODE_REFERENCE")):
            with self.subTest(key=key):
                a, b = make_case("one", "train"), make_case("two", "test")
                cite_history(a, b[key])
                self.assert_rejected([a, b], code)
                self.assert_rejected([b, a], code)

    def test_self_history_rejected_by_case_or_episode(self):
        for key in ("case_ref", "source_group"):
            with self.subTest(key=key):
                a = make_case("one", "validation")
                cite_history(a, a[key])
                self.assert_rejected([a], "SELF_REFERENTIAL_HISTORICAL_CASE")

    def test_same_episode_variant_cannot_serve_as_prior_case(self):
        a, b = make_case("one", "train"), make_case("two", "train")
        b["source_group"] = a["source_group"]
        cite_history(a, b["case_ref"])
        self.assert_rejected([a, b], "SELF_REFERENTIAL_HISTORICAL_CASE")

    def test_same_case_cannot_claim_two_incident_families(self):
        a, b = make_case("one", "train"), make_case("two", "train")
        b["messages"][1]["content"] = b["messages"][1]["content"].replace(
            b["case_ref"], a["case_ref"]
        )
        b["case_ref"] = a["case_ref"]
        self.assert_rejected([a, b], "CASE_INCIDENT_FAMILY_CHANGED")

    def test_shared_external_history_only_requests_review_without_exposing_ids(self):
        a, b = make_case("one", "train"), make_case("two", "validation")
        report = audit_sft_lineage([a, b])
        self.assertEqual(report["decision"], "PASS_STRUCTURAL_ONLY")
        self.assertEqual(report["history_reference_decision"], "MANUAL_HISTORY_REFERENCE_REVIEW")
        self.assertEqual(report["history_reference_count"], 2)
        self.assertEqual(report["shared_history_reference_across_split_count"], 1)
        self.assertEqual(report["distinct_history_reference_count"], 1)
        self.assertTrue(report["history_asof_and_identity_review_required"])
        self.assertFalse(report["training_authorized"])
        self.assertNotIn("HIST-ADCS-017", str(report))
        self.assertNotIn(a["case_ref"], str(report))

    def test_same_split_reference_to_known_case_still_needs_asof_review(self):
        a, b = make_case("one", "train"), make_case("two", "train")
        cite_history(a, b["case_ref"])
        report = audit_sft_lineage([a, b])
        self.assertEqual(report["history_reference_decision"], "PASS_STRUCTURAL_ONLY")
        self.assertEqual(report["shared_history_reference_across_split_count"], 0)
        self.assertTrue(report["history_asof_and_identity_review_required"])

    def test_duplicate_example_id_even_with_different_prompt_rejected(self):
        a, b = make_case("one", "train"), make_case("two", "train")
        b["example_id"] = a["example_id"]
        self.assert_rejected([a, b], "DUPLICATE_EXAMPLE_ID")

    def test_multiple_tasks_for_same_case_stay_together(self):
        a, b = make_case("one", "train"), make_case("two", "train")
        b["case_ref"] = a["case_ref"]
        b["source_group"] = a["source_group"]
        b["task_type"] = "handover_summary"
        user = b["messages"][1]["content"]
        start = user.index("{")
        packet = json.loads(user[start:])
        packet["case_id"] = b["case_ref"]
        packet["task_type"] = b["task_type"]
        b["messages"][1]["content"] = user[:start] + json.dumps(packet, ensure_ascii=False)
        report = audit_sft_lineage([a, b])
        self.assertEqual(report["example_count"], 2)

    def test_synthetic_never_expert_approved(self):
        a = make_case("one", "train")
        a["review"]["status"] = "APPROVED"
        a["review"]["reviewer_id"] = "fake-reviewer"
        a["review"]["reviewed_at"] = "2026-11-15T03:00:00+09:00"
        self.assert_rejected([a], "SYNTHETIC_FIXTURE_CANNOT_BE_EXPERT_APPROVED")

    def test_missing_hash_remains_visible_but_not_gold(self):
        a = make_case("one", "train")
        a["provenance"]["source_artifact_hashes"] = []
        report = audit_sft_lineage([a])
        self.assertEqual(report["missing_source_hash_count"], 1)
        self.assertFalse(report["gold_eligible"])


if __name__ == "__main__":
    unittest.main()
