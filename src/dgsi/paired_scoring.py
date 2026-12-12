"""Offline, development-only scoring of a single frozen satellite scenario batch."""
from __future__ import annotations

from collections import Counter, defaultdict
from itertools import combinations
import math
from pathlib import Path
import re

from .paired_rules import HYPOTHESES, STATUS_POLICY
from .skill_delivery import DeliveryError, digest, parse_json


_STATUSES = tuple(STATUS_POLICY)
_MECHANISMS = tuple(HYPOTHESES)
_JUDGMENTS = ("CORRECT", "INCORRECT", "UNCERTAIN")
_GAPS = ("plan_gap_mbps", "request_gap_mbps")
_GAP_ABS_TOL = 1e-9
_MISSING = object()


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _gap_value(value: object) -> bool:
    if value is None:
        return True
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _gap_matches(expected: float | None, actual: object) -> bool:
    if expected is None or actual is None:
        return expected is actual
    return _gap_value(actual) and math.isclose(expected, actual, rel_tol=0, abs_tol=_GAP_ABS_TOL)


def _format_errors(answer: object, downlink: bool) -> list[str]:
    if not isinstance(answer, dict):
        return ["ANSWER_NOT_OBJECT"]
    checks = {"status": lambda x: x in _STATUSES, "explanation": _text}
    if downlink:
        checks.update(dict.fromkeys(_GAPS, _gap_value))
    errors = []
    for field, check in checks.items():
        if field not in answer:
            errors.append(field.upper() + "_MISSING")
        elif not check(answer[field]):
            errors.append(field.upper() + "_INVALID")
    if answer.keys() - checks.keys():
        errors.append("ANSWER_EXTRA_FIELDS")
    return errors


def _validate_keys(keys: list[dict]) -> dict[str, str]:
    """Reject invalid reference data before calculating any denominators."""
    if not isinstance(keys, list) or not keys:
        raise DeliveryError("PAIRED_KEYS_EMPTY_OR_INVALID")
    expected = {}
    mechanisms = {}
    sizes = Counter()
    for index, key in enumerate(keys, 1):
        prefix = f"PAIRED_KEY_{index}_"
        if (not isinstance(key, dict) or not _text(key.get("request_id"))
                or not _text(key.get("group_id")) or not _text(key.get("input_sha256"))
                or not re.fullmatch("[0-9a-f]{64}", key["input_sha256"])
                or key.get("mechanism") not in _MECHANISMS):
            raise DeliveryError(prefix + "FIELDS_INVALID")
        rid, group, mechanism = key["request_id"], key["group_id"], key["mechanism"]
        if rid in expected:
            raise DeliveryError(prefix + "DUPLICATE_REQUEST")
        if mechanisms.setdefault(group, mechanism) != mechanism:
            raise DeliveryError(prefix + "GROUP_MECHANISM_MISMATCH")
        if _format_errors(key.get("target"), mechanism == "downlink"):
            raise DeliveryError(prefix + "TARGET_INVALID")
        expected[rid] = key["input_sha256"]
        sizes[group] += 1
    if min(sizes.values()) < 2:
        raise DeliveryError("PAIRED_GROUP_INCOMPLETE")
    return expected


def _bound_rows(path: Path, expected: dict[str, str], *, reviews: bool = False) -> dict:
    """Require exactly one response per request. Reviews can cover a subset."""
    kind = "REVIEW" if reviews else "PREDICTION"
    checksum, field = ("answer_sha256", "judgment") if reviews else ("input_sha256", "answer")
    values = {}
    try:
        with path.open(encoding="utf-8-sig") as stream:
            for number, line in enumerate(stream, 1):
                prefix = f"{kind}_LINE_{number}_"
                try:
                    row = parse_json(line)
                except DeliveryError as exc:
                    raise DeliveryError(prefix + str(exc)) from None
                if not isinstance(row, dict) or set(row) != {"request_id", checksum, field}:
                    raise DeliveryError(prefix + "FIELDS_INVALID")
                rid = row["request_id"]
                if not isinstance(rid, str) or rid not in expected:
                    raise DeliveryError(prefix + "UNKNOWN_REQUEST")
                if rid in values:
                    raise DeliveryError(prefix + "DUPLICATE_REQUEST")
                if row[checksum] != expected[rid]:
                    raise DeliveryError(prefix + ("ANSWER_MISMATCH" if reviews else "INPUT_MISMATCH"))
                if reviews and row[field] not in _JUDGMENTS:
                    raise DeliveryError(prefix + "JUDGMENT_INVALID")
                values[rid] = row[field]
    except (OSError, UnicodeError):
        raise DeliveryError(kind + "_INPUT_UNREADABLE") from None
    if not reviews and len(values) != len(expected):
        raise DeliveryError("PREDICTION_BATCH_INCOMPLETE")
    return values


def _score_row(key: dict, raw: object, answer_sha256: str, judgment: str | None) -> dict:
    downlink = key["mechanism"] == "downlink"
    errors = _format_errors(raw, downlink)
    answer = raw if isinstance(raw, dict) else {}
    if judgment is not None and not _text(answer.get("explanation")):
        raise DeliveryError("REVIEW_EXPLANATION_MISSING")
    target = key["target"]
    status = answer.get("status")
    if status not in _STATUSES:
        status = None
    # A malformed field earns no credit on that dimension. Keep independently
    # observable metrics, e.g. a correct code and a missing numerical field.
    return {
        "request_id": key["request_id"], "input_sha256": key["input_sha256"],
        "group_id": key["group_id"], "mechanism": key["mechanism"],
        "answer_sha256": answer_sha256, "format_valid": not errors, "format_errors": errors,
        "expected_status": target["status"], "predicted_status": status,
        "code_correct": status == target["status"],
        "plan_gap_correct": (_gap_matches(target["plan_gap_mbps"], answer.get("plan_gap_mbps", _MISSING))
                             if downlink else None),
        "request_gap_correct": (_gap_matches(target["request_gap_mbps"], answer.get("request_gap_mbps", _MISSING))
                                if downlink else None),
        "explanation_judgment": judgment,
        "code_wrong_explanation_correct": (
            status is not None and status != target["status"] and judgment == "CORRECT"
        ),
        "not_for_sft": True,
    }


def _score_groups(rows: list[dict]) -> dict[str, dict]:
    """Annotate each member and count unordered pairs once per group."""
    groups = defaultdict(list)
    for row in rows:
        row["structured_correct"] = (
            row["format_valid"] and row["code_correct"]
            and (row["mechanism"] != "downlink"
                 or (row["plan_gap_correct"] and row["request_gap_correct"]))
        )
        groups[row["group_id"]].append(row)
    metrics = {}
    for group_id, group in groups.items():
        correct = all(row["code_correct"] for row in group)
        structured = all(row["structured_correct"] for row in group)
        for row in group:
            row["group_correct"] = correct
            row["structured_group_correct"] = structured
        # At most 3 x 4 cells, even for large groups. Each pair of cells
        # contributes the product of their sizes to the contrast count.
        cells = Counter((r["expected_status"], r["predicted_status"]) for r in group)
        transitions = changed = correct_transitions = 0
        for ((a, x), count_a), ((b, y), count_b) in combinations(cells.items(), 2):
            if a == b:
                continue
            pairs = count_a * count_b
            transitions += pairs
            if x is not None and y is not None and x != y:
                changed += pairs
            if a == x and b == y:
                correct_transitions += pairs
        metrics[group_id] = {"correct": correct, "structured": structured,
                             "transitions": transitions,
                             "changed": changed, "correct_transitions": correct_transitions}
    return metrics


def _metrics(rows: list[dict], group_metrics: dict[str, dict]) -> dict:
    groups = [group_metrics[g] for g in {r["group_id"] for r in rows}]
    group_correct = sum(g["correct"] for g in groups)
    structured_groups = sum(g["structured"] for g in groups)
    structured = sum(r["structured_correct"] for r in rows)
    transitions = sum(g["transitions"] for g in groups)
    changed = sum(g["changed"] for g in groups)
    correct_transitions = sum(g["correct_transitions"] for g in groups)
    n = len(rows)
    codes = sum(row["code_correct"] for row in rows)
    invalid = sum(row["predicted_status"] is None for row in rows)
    links = [row for row in rows if row["mechanism"] == "downlink"]
    plan = sum(row["plan_gap_correct"] for row in links)
    request = sum(row["request_gap_correct"] for row in links)
    both = sum(row["plan_gap_correct"] and row["request_gap_correct"] for row in links)
    judgments = Counter(row["explanation_judgment"] for row in rows)
    return {
        "request_count": n, "format_error_count": sum(not r["format_valid"] for r in rows),
        "invalid_code_count": invalid, "wrong_code_count": n - codes - invalid,
        "code_correct_count": codes, "code_accuracy": codes / n,
        "downlink_count": len(links), "plan_gap_correct_count": plan,
        "request_gap_correct_count": request, "both_gaps_correct_count": both,
        "plan_gap_accuracy": plan / len(links) if links else None,
        "request_gap_accuracy": request / len(links) if links else None,
        "both_gaps_accuracy": both / len(links) if links else None,
        "group_count": len(groups), "group_correct_count": group_correct,
        "group_accuracy": group_correct / len(groups),
        "structured_correct_count": structured, "structured_accuracy": structured / n,
        "structured_group_correct_count": structured_groups,
        "structured_group_accuracy": structured_groups / len(groups),
        "transition_pair_count": transitions, "changed_transition_pair_count": changed,
        "correct_transition_pair_count": correct_transitions,
        "transition_pair_accuracy": correct_transitions / transitions if transitions else None,
        "reviewed_count": n - judgments[None],
        "explanation_judgment_counts": {j: judgments[j] for j in _JUDGMENTS},
        "code_wrong_explanation_correct_count": sum(r["code_wrong_explanation_correct"] for r in rows),
    }


def score_predictions(keys: list[dict], predictions_path: Path,
                      reviews_path: Path | None = None) -> tuple[dict, list[dict], dict[str, str]]:
    """Score every frozen request in key order. No model call or text inference."""
    answers = _bound_rows(predictions_path, _validate_keys(keys))
    hashes = {rid: digest(answer) for rid, answer in answers.items()}
    reviews = _bound_rows(reviews_path, hashes, reviews=True) if reviews_path is not None else {}
    details, by_mechanism = [], defaultdict(list)
    for key in keys:
        rid = key["request_id"]
        row = _score_row(key, answers[rid], hashes[rid], reviews.get(rid))
        details.append(row)
        by_mechanism[key["mechanism"]].append(row)
    groups = _score_groups(details)
    report = {
        "schema_version": "dgsi-paired-scoring.v1", "decision": "PAIRED_SCORE_DEV_ONLY",
        **_metrics(details, groups),
        "by_mechanism": {k: _metrics(v, groups) for k, v in sorted(by_mechanism.items())},
        "gap_absolute_tolerance_mbps": _GAP_ABS_TOL,
        "reviewer_identity_verified": False, "improvement_claim_allowed": False,
        "training_authorized": False, "gold_eligible": False, "not_for_sft": True,
        "admitted_sft_records": 0, "official_splits_assigned": False,
        "limitations": [
            "判定码、差额和格式分别计分。代码不符不能单独证明物理知识错误。",
            "group_accuracy 和 transition_pair_accuracy 只考查状态码。结构评分另核对格式和适用差额。",
            "正文仅记录外部评阅结果。未评阅的正文不做正确性判断。",
            "同组题对共享场景，不能视为独立样本。开发批次评分不能证明微调收益。",
        ],
    }
    # Keep model prose separate from labels. Missing prose is a format error,
    # not something for which a reviewer may supply a substantive judgment.
    prose = {rid: a["explanation"] for rid, a in answers.items()
             if isinstance(a, dict) and _text(a.get("explanation"))}
    return report, details, prose
