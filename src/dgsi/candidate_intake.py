"""Offline intake of fresh synthetic responses. No model calls or SFT admission."""
from __future__ import annotations

from collections import Counter
import copy
import json
from pathlib import Path
from typing import Iterator

from .diagnostic_context import DiagnosticContextValidationError, validate_generated_target
from .instruction_design import resolve_instruction_design
from .skill_delivery import (
    DeliveryError, candidate_digest, digest, generation_inputs, parse_json, save_delivery,
    summarize_ai_reviews,
)
from .sota_construction_scorecard import CRITICAL, DIMENSIONS


def _records(path: Path) -> Iterator[dict]:
    with path.open(encoding="utf-8-sig") as stream:
        for number, line in enumerate(stream, 1):
            try:
                row = parse_json(line)
                if not isinstance(row, dict):
                    raise DeliveryError("EXPECTED_OBJECT")
            except DeliveryError as exc:
                raise DeliveryError(f"JSONL_LINE_{number}_{exc}") from None
            yield row


def _responses(path: Path, requests: list[dict], recipe_id: str) -> dict[str, dict]:
    expected = {r["request_id"]: r["shared_input_sha256"] for r in requests}
    keys = {"request_id", "shared_input_sha256", "formal_target"}
    if recipe_id != "baseline":
        keys.add("method_record")
    rows = {}
    for number, row in enumerate(_records(path), 1):
        prefix = f"RESPONSE_LINE_{number}_"
        if set(row) != keys:
            raise DeliveryError(prefix + "FIELDS_INVALID")
        key = row["request_id"]
        if not isinstance(key, str) or key not in expected:
            raise DeliveryError(prefix + "UNKNOWN_REQUEST")
        if key in rows:
            raise DeliveryError(prefix + "DUPLICATE_REQUEST")
        if row["shared_input_sha256"] != expected[key]:
            raise DeliveryError(prefix + "INPUT_MISMATCH")
        rows[key] = row
    if len(rows) != len(expected):
        raise DeliveryError("RESPONSE_BATCH_INCOMPLETE")
    return rows


def _trial(request: dict, binding: dict, user: dict, response: dict, recipe_id: str) -> dict:
    instruction = user["instruction"]
    if recipe_id != "baseline":
        record = response["method_record"]
        if not isinstance(record, dict) or record.get("recipe_id") != recipe_id:
            raise DeliveryError("RESPONSE_RECIPE_MISMATCH")
        instruction = resolve_instruction_design(user, record)
    target = response["formal_target"]
    try:
        validate_generated_target(user, target)
    except DiagnosticContextValidationError as exc:
        code = str(exc)
        if not code.isupper() or not code.replace("_", "").isalnum():
            code = "DISPOSAL_CONTRACT_INVALID"
        raise DeliveryError(code) from None
    # Freeze even non-visible source changes and method records for re-review.
    # The reviewer sees opaque digests, never the source/reference manifest.
    row = {
        "trial_id": "DEV-" + digest(binding),
        "comparison_unit_id": request["request_id"],
        "shared_input_sha256": request["shared_input_sha256"],
        "arm": recipe_id,
        "instruction": instruction,
        "formal_target": target,
        "target_sha256": digest(target),
    }
    row["candidate_sha256"] = candidate_digest(row)
    return row


def _preview(item: dict) -> dict:
    user = dict(item["user"], instruction=item["instruction"])
    return {
        "example_id": item["trial_id"],
        "preview_only": True, "not_for_sft": True, "split": None,
        "export_authorized": False, "training_authorized": False,
        "gpt_review_decision": "AI_CONSENSUS_ACCEPT_DEV_ONLY",
        "messages": [
            {"role": "system", "content": item["system"]},
            {"role": "user", "content": json.dumps(user, ensure_ascii=False)},
            {"role": "assistant", "content": json.dumps(item["formal_target"], ensure_ascii=False)},
        ],
    }


def intake(collection_path: Path, facts_path: Path, responses_path: Path,
           output: Path, recipe_id: str = "baseline", reviews_path: Path | None = None) -> dict:
    """Reproject the entire cohort, then validate the batch before writing files."""
    prepared = generation_inputs(collection_path, facts_path, recipe_id)
    files = intake_batch(prepared, responses_path, recipe_id, reviews_path)
    save_delivery(output, files)
    return files["status.json"]


def intake_batch(prepared: dict, responses_path: Path, recipe_id: str,
                 reviews_path: Path | None = None) -> dict:
    """Validate all returns and optional reviews against a prepared snapshot."""
    requests = prepared["generation_requests.jsonl"]
    bindings = copy.deepcopy(prepared["coordinator/bindings.json"])
    manifest = prepared["coordinator/human_review_manifest.json"]
    responses = _responses(responses_path, requests, recipe_id)
    trials, items = [], []
    task_counts, dispositions = Counter(), Counter()
    for index, (req, binding) in enumerate(zip(requests, bindings["bindings"], strict=True), 1):
        user = json.loads(req["messages"][1]["content"])
        response = responses[req["request_id"]]
        binding.update({
            "collection_projection_sha256": manifest["collection_projection_sha256"],
            "request_sha256": digest(req),
            "recipe_sha256": digest(prepared.get("authoring_recipe.json")),
            "method_record_sha256": digest(response.get("method_record")),
        })
        try:
            trial = _trial(req, binding, user, response, recipe_id)
        except DeliveryError as exc:
            raise DeliveryError(f"REQUEST_{index}_{exc}") from None
        trials.append(trial)
        binding.update({k: trial[k] for k in ("trial_id", "target_sha256", "candidate_sha256")})
        items.append({
            "not_for_sft": True, "system": req["messages"][0]["content"], "user": user,
            **{k: trial[k] for k in ("trial_id", "shared_input_sha256", "target_sha256",
                                     "candidate_sha256", "instruction", "formal_target")},
        })
        task_counts[user["task_type"]] += 1
        dispositions[trial["formal_target"]["disposition"]] += 1

    report = {
        "schema_version": "dgsi-candidate-intake.v1",
        "decision": "PENDING_GPT_ADVISORY_REVIEW", "candidate_count": len(items),
        "task_counts": dict(sorted(task_counts.items())),
        "disposition_counts": dict(sorted(dispositions.items())),
        "blocked_history_items": prepared["status.json"]["blocked_history_items"],
        "reviewed_preview_count": 0, "human_expert_review_count": 0,
        "admitted_sft_records": 0, "gold_eligible": False, "training_authorized": False,
        "official_splits_assigned": False, "not_for_sft": True,
    }
    files = {
        "review_inputs.jsonl": items,
        "review_contract.json": {
            "reviewer_kind": "GPT", "not_for_sft": True,
            "instructions": [
                "每案独立核对 user、实际 instruction 和 formal_target。仅依据该案可见内容。",
                "检查分数语义、观测与推断、故障源与受影响对象、历史迁移限制、反证和证据缺口。",
                "核对已执行处置是否属于当前事件。不得把其他事件的行动或拟议检查当作本次处置。",
                "逐维给分。0 表示重大错误或缺失，1 表示部分满足，2 表示证据充分且范围准确。",
                "完整可用选 ACCEPT，需修订选 REVISE，严重错误选 REJECT。对照下列代码标记重大问题。",
                "每案返回一条 JSONL 记录，复制 copy_fields 中四项，不提供人类身份或训练许可声明。",
            ],
            "copy_fields": ["trial_id", "shared_input_sha256", "target_sha256", "candidate_sha256"],
            "reviewer_token": "Distinct nonempty session token per reviewer",
            "scores": dict.fromkeys(DIMENSIONS, "integer 0, 1 or 2"),
            "critical_failures": {"allowed_codes": list(CRITICAL), "format": "array"},
            "recommendation": ["ACCEPT", "REVISE", "REJECT"],
        },
        "coordinator/bindings.json": bindings,
        "status.json": report,
    }
    if reviews_path is not None:
        reviews = list(_records(reviews_path))
        summary = summarize_ai_reviews(trials, reviews)
        accepted = {r["trial_id"] for r in summary["trials"]
                    if r["decision"] == "AI_CONSENSUS_ACCEPT_DEV_ONLY"}
        files["coordinator/gpt_review_report.json"] = summary
        files["reviewed_preview_messages.jsonl"] = [
            _preview(item) for item in items if item["trial_id"] in accepted
        ]
        report.update(decision="GPT_ADVISORY_REVIEWED_DEV_ONLY",
                      reviewed_preview_count=len(accepted),
                      revision_required_count=len(items) - len(accepted),
                      reviewer_disagreement_count=summary["disagreement_count"])
    return files
