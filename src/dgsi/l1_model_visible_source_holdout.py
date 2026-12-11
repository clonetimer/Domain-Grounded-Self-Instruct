"""Strict *model-visible* literature-source holdout audit for DGSI DEV_ONLY.

P5-C15 groups the documents behind current L0 facts. For an unseen-literature
evaluation, documents included as history or knowledge evidence also count as
exposed: a FUSE training prompt mentioning the Cassini source cannot coexist
with a Cassini holdout in an unseen-publication claim.

This is a read-only experimental feasibility audit, NOT a split allocator or
an as-of, provenance-rights, expert-approval or training-authorization gate.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from .l1_coverage_review import TASK_TYPES
from .l1_model_projection_audit import audit_l1_synthetic_collection_projection
from .l1_source_document_holdout import (
    L1DocumentHoldoutError,
    audit_l1_source_document_holdout,
)


def audit_l1_model_visible_source_holdout(
    collection: dict[str, Any],
    source_fact_cards: list[dict[str, Any]],
    *,
    hypothetical_splits: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Require no publicly sourced material visible in two hypothetical splits.

    Includes current L0 citations, model-visible knowledge evidence, history
    source references and reused history case IDs. Explicitly synthetic history
    references have no invented literature identity, but repeated identifiers
    must remain in the same split. No content is exposed in the audit report.
    """
    base = audit_l1_source_document_holdout(collection, source_fact_cards)
    packets = collection["packets"]
    cards = {card["case_id"]: card for card in source_fact_cards}
    doc_ids = {card["source_reference"]["source_id"] for card in source_fact_cards}
    task_ids = {p["task_id"] for p in packets}

    parent = {task_id: task_id for task_id in task_ids}

    def find(key: str) -> str:
        if parent[key] != key:
            parent[key] = find(parent[key])
        return parent[key]

    def join(first: str, second: str) -> None:
        a, b = find(first), find(second)
        if a != b:
            parent[max(a, b)] = min(a, b)

    first_exposure: dict[str, str] = {}
    task_source_ids: dict[str, set[str]] = defaultdict(set)
    seen_history_refs: dict[str, set[str]] = defaultdict(set)
    historical_public_documents: set[str] = set()

    for cluster in base["holdout_clusters"]:
        task_list = cluster["task_ids"]
        for task_id in task_list[1:]:
            join(task_list[0], task_id)

    def expose_document(task_id: str, source_id: Any, *, history: bool) -> None:
        if not isinstance(source_id, str) or not source_id.strip() or source_id not in doc_ids:
            raise L1DocumentHoldoutError("L1_VISIBLE_HOLDOUT_UNRESOLVED_PUBLIC_DOCUMENT")
        task_source_ids[task_id].add(source_id)
        if history:
            historical_public_documents.add(source_id)
        # A document can be shared exclusively through knowledge or history,
        # without any primary task in this collection.
        join(task_id, first_exposure.setdefault(source_id, task_id))

    for packet in packets:
        task_id = packet["task_id"]
        case = packet.get("case")
        if not isinstance(case, dict) or not isinstance(case.get("input"), dict):
            raise L1DocumentHoldoutError("L1_VISIBLE_HOLDOUT_INPUT_MISSING")
        inputs = case["input"]

        for fact_ref in packet["source_fact_refs"]:
            expose_document(task_id, cards[fact_ref]["source_reference"]["source_id"], history=False)

        evidence = inputs.get("knowledge_evidence", [])
        if not isinstance(evidence, list):
            raise L1DocumentHoldoutError("L1_VISIBLE_HOLDOUT_EVIDENCE_INVALID")
        for item in evidence:
            if not isinstance(item, dict):
                raise L1DocumentHoldoutError("L1_VISIBLE_HOLDOUT_EVIDENCE_INVALID")
            expose_document(task_id, item.get("source_id"), history=False)

        history = packet.get("history_context")
        items = history.get("items", []) if isinstance(history, dict) else None
        declared = inputs.get("historical_cases", [])
        if not isinstance(items, list) or not isinstance(declared, list):
            raise L1DocumentHoldoutError("L1_VISIBLE_HOLDOUT_HISTORY_INVALID")
        detail_refs = []
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get("case_ref"), str) or not item["case_ref"]:
                raise L1DocumentHoldoutError("L1_VISIBLE_HOLDOUT_HISTORY_INVALID")
            case_ref = item["case_ref"]
            detail_refs.append(case_ref)
            seen_history_refs["H:" + case_ref].add(task_id)
            refs = item.get("source_refs")
            if not isinstance(refs, list) or not refs:
                raise L1DocumentHoldoutError("L1_VISIBLE_HOLDOUT_HISTORY_SOURCE_MISSING")
            for ref in refs:
                if ref in cards:
                    expose_document(task_id, cards[ref]["source_reference"]["source_id"], history=True)
                elif isinstance(ref, str) and ref.startswith("SYNTHETIC-HISTORY-"):
                    # Synthetic references are not reinterpreted as genuine literature.
                    seen_history_refs["S:" + ref].add(task_id)
                else:
                    raise L1DocumentHoldoutError("L1_VISIBLE_HOLDOUT_HISTORY_SOURCE_UNRESOLVED")

        prompt_refs = [h.get("case_ref") if isinstance(h, dict) else None for h in declared]
        if len(prompt_refs) != len(set(prompt_refs)) or sorted(prompt_refs) != sorted(detail_refs):
            raise L1DocumentHoldoutError("L1_VISIBLE_HOLDOUT_HISTORY_PROMPT_MISMATCH")

    for matching in seen_history_refs.values():
        ordered = sorted(matching)
        for other in ordered[1:]:
            join(ordered[0], other)

    clusters: dict[str, set[str]] = defaultdict(set)
    for task_id in task_ids:
        clusters[find(task_id)].add(task_id)
    grouped = []
    for task_set in clusters.values():
        source_ids = set().union(*(task_source_ids[t] for t in task_set))
        grouped.append({"task_ids": sorted(task_set), "visible_source_ids": sorted(source_ids)})
    grouped.sort(key=lambda item: item["task_ids"])

    if hypothetical_splits is not None:
        if (
            not isinstance(hypothetical_splits, dict)
            or set(hypothetical_splits) != task_ids
        ):
            raise L1DocumentHoldoutError("L1_VISIBLE_HOLDOUT_PLAN_INCOMPLETE")
        if set(hypothetical_splits.values()) - {"train", "validation", "test"}:
            raise L1DocumentHoldoutError("L1_VISIBLE_HOLDOUT_SPLIT_INVALID")
        for group in grouped:
            if len({hypothetical_splits[tid] for tid in group["task_ids"]}) != 1:
                raise L1DocumentHoldoutError("L1_VISIBLE_HOLDOUT_CROSS_SPLIT_EXPOSURE")

    return {
        "decision": ("HYPOTHETICAL_VISIBLE_SOURCE_SAFE"
                     if hypothetical_splits is not None else "REVIEW_ONLY_NO_SPLITS"),
        "collection_id": base["collection_id"],
        "task_count": base["task_count"],
        "primary_document_count": base["source_document_count"],
        "primary_document_cluster_count": base["independent_source_document_cluster_count"],
        "model_visible_document_cluster_count": len(grouped),
        "history_exposed_public_source_ids": sorted(historical_public_documents),
        "model_visible_holdout_clusters": grouped,
        "hypothetical_plan_checked": hypothetical_splits is not None,
        "official_splits_assigned": False,
        "gold_eligible": False,
        "training_authorized": False,
        "expert_review_complete": False,
        "historical_asof_certified": False,
    }


def ordered_source_clusters(exposure: dict[str, Any]) -> list[dict[str, Any]]:
    """Use the same cohort-local C01... labels in coverage and dataset builds."""
    return sorted(exposure["model_visible_holdout_clusters"], key=lambda g: g["visible_source_ids"])


def build_source_coverage_report(
    collection: dict[str, Any],
    source_fact_cards: list[dict[str, Any]],
) -> dict[str, Any]:
    """Count task support in a validated, unsplit synthetic L1 cohort.

    Use the original L1 exposure surface, including sources that later
    generation steps may quarantine. Cluster labels are local to this cohort.
    Leaving one out is a coverage calculation only, never a split assignment.
    """
    projection = audit_l1_synthetic_collection_projection(
        collection, source_fact_cards=source_fact_cards
    )
    exposure = audit_l1_model_visible_source_holdout(collection, source_fact_cards)
    task_types = {p["task_id"]: p["case"]["task_type"] for p in collection["packets"]}
    totals = Counter(task_types.values())
    if set(totals) - set(TASK_TYPES):
        raise L1DocumentHoldoutError("L1_VISIBLE_HOLDOUT_UNKNOWN_TASK_TYPE")

    # Match the source ordering in the P5-C17 feasibility report without
    # returning publication IDs, case IDs, hashes, prompts or reference answers.
    groups = ordered_source_clusters(exposure)
    cluster_counts: Counter[str] = Counter()
    clusters = []
    for index, group in enumerate(groups, 1):
        counts = Counter(task_types[tid] for tid in group["task_ids"])
        cluster_counts.update(counts.keys())
        remaining = {t: totals[t] - counts[t] for t in TASK_TYPES}
        missing = [t for t in TASK_TYPES if not remaining[t]]
        clusters.append({
            "cluster_id": f"C{index:02d}",
            "task_count": len(group["task_ids"]),
            "task_type_counts": {t: counts[t] for t in TASK_TYPES},
            "remaining_task_type_counts": remaining,
            "missing_task_types_after_holdout": missing,
            "lost_task_types": [t for t in missing if totals[t]],
        })

    return {
        "schema_version": "dgsi-source-coverage.v1",
        "decision": "DEV_ONLY_SOURCE_COVERAGE",
        "track": projection["track"],
        "task_count": exposure["task_count"],
        "event_family_count": projection["event_family_count"],
        "primary_document_count": exposure["primary_document_count"],
        "primary_document_cluster_count": exposure["primary_document_cluster_count"],
        "model_visible_document_count": len({doc for g in groups for doc in g["visible_source_ids"]}),
        "model_visible_document_cluster_count": len(groups),
        "task_type_counts": {t: totals[t] for t in TASK_TYPES},
        "source_cluster_counts_by_task_type": {t: cluster_counts[t] for t in TASK_TYPES},
        "uncovered_task_types": [t for t in TASK_TYPES if not totals[t]],
        "single_cluster_task_types": [t for t in TASK_TYPES if cluster_counts[t] == 1],
        "clusters": clusters,
        "not_for_sft": True,
        "sft_records_emitted": 0,
        "official_splits_assigned": False,
        "gold_eligible": False,
        "training_authorized": False,
    }
