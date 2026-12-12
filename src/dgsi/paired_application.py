"""Construct and score paired application exercises outside the formal L1/SFT track."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
import json
import unicodedata

from .paired_rules import HYPOTHESES, STATUS_POLICY, decide, scenario_text
from .paired_scoring import score_predictions
from .skill_delivery import DeliveryError, digest, load_json, parse_json, save_delivery

PUBLIC_DEV = Path(__file__).resolve().parents[2] / "resources/paired_application_dev.json"
PROTOCOL = "dgsi-paired-application.v1"
TASKS = {
    "judge": "说明判断所依据的关键观测及结论边界。",
    "compare": "区分当前证据支持的解释与尚不能确认的解释。",
    "missing": "指出影响判断的缺项。条件已满足时说明可以判断到哪一步。",
    "calculate": "列出两种差额，说明哪一种能用于判断该命题及其适用条件。",
}
SYSTEM = (
    "你是卫星诊断二次研判助手。根据上游提供的合成工况与观测摘要，仅判断题目指定的命题。"
    "先核对工作机会、观测有效性和参考适用性，再判断比较结果。\n"
    + "\n".join(f"{code} 表示{meaning}" for code, meaning in STATUS_POLICY.items())
    + "\n只返回一个 JSON 对象。status 填上述代码之一，explanation 填简明中文解释。"
)
SAFETY = {"training_authorized": False, "official_splits_assigned": False,
          "admitted_sft_records": 0, "gold_eligible": False, "not_for_sft": True}


@dataclass
class _Exposure:
    groups: set[str] = field(default_factory=set)
    families: set[str] = field(default_factory=set)
    sources: set[str] = field(default_factory=set)
    observations: set[tuple] = field(default_factory=set)
    fixed_contexts: set[tuple] = field(default_factory=set)

    def assert_disjoint(self, other: _Exposure) -> None:
        for attr in ("groups", "families", "sources", "observations", "fixed_contexts"):
            if getattr(self, attr) & getattr(other, attr):
                raise DeliveryError("PAIRED_OVERLAP_" + attr.upper())


def _identity(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DeliveryError("PAIRED_ID_INVALID")
    return unicodedata.normalize("NFKC", value).strip().casefold()


def _messages(mechanism: str, obs: dict, task: str) -> list[dict]:
    text = "本窗待检验的命题为“" + HYPOTHESES[mechanism] + "”\n"
    text += scenario_text(mechanism, obs) + "\n" + TASKS[task]
    if mechanism == "downlink":
        text += (" 除 status 和 explanation 外，必须给出 plan_gap_mbps 和 request_gap_mbps。"
                 "可计算时填数值，不能计算时填 JSON null，不省略字段。")
    else:
        text += " 只填写 status 和 explanation。"
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": text}]


def _compile(catalog: dict, purpose: str) -> tuple[list[dict], list[dict], _Exposure]:
    if (not isinstance(catalog, dict) or set(catalog) != {"schema_version", "purpose", "groups"}
            or catalog["schema_version"] != "dgsi-paired-scenarios.v1"
            or catalog["purpose"] != purpose
            or not isinstance(catalog["groups"], list) or not catalog["groups"]):
        raise DeliveryError("PAIRED_CATALOG_INVALID")
    exposure = _Exposure()
    pairs = []
    for g in catalog["groups"]:
        if not isinstance(g, dict) or set(g) != {
            "group_id", "event_family", "source_cluster", "mechanism", "task", "fixed", "vary", "values"
        }:
            raise DeliveryError("PAIRED_GROUP_FIELDS")
        gid = _identity(g["group_id"])
        mechanism, task = g["mechanism"], g["task"]
        fixed, vary, values = g["fixed"], g["vary"], g["values"]
        if (gid in exposure.groups or not isinstance(task, str) or task not in TASKS
                or (task == "calculate" and mechanism != "downlink")
                or not isinstance(fixed, dict) or not isinstance(vary, str) or vary in fixed
                or not isinstance(values, list) or len(values) < 2):
            raise DeliveryError("PAIRED_GROUP_INVALID")
        exposure.groups.add(gid)
        exposure.families.add(_identity(g["event_family"]))
        exposure.sources.add(_identity(g["source_cluster"]))
        codes = set()
        for value in values:
            # All fields except the declared observation are shared by construction.
            obs = {**fixed, vary: value}
            target = decide(mechanism, obs)
            codes.add(target["status"])
            # Validated flat observations compare equal for 0, 0.0 and -0.0.
            fingerprint = (mechanism, tuple(sorted(obs.items())))
            if fingerprint in exposure.observations:
                raise DeliveryError("PAIRED_DUPLICATE_OBSERVATION")
            exposure.observations.add(fingerprint)
            messages = _messages(mechanism, obs, task)
            sha = digest(messages)
            request = {"request_id": sha[:24], "input_sha256": sha, "messages": messages}
            key = {"request_id": request["request_id"], "input_sha256": sha,
                   "group_id": g["group_id"], "mechanism": mechanism, "target": target}
            pairs.append((request, key))
        # Changing the plan alone is an intentional invariance control.
        if len(codes) < 2 and not (mechanism == "downlink" and vary == "plan_mbps"):
            raise DeliveryError("PAIRED_NO_DECISION_CONTRAST")
        context = (mechanism, vary, tuple(sorted(fixed.items())))
        if context in exposure.fixed_contexts:
            raise DeliveryError("PAIRED_SPLIT_GROUP")
        exposure.fixed_contexts.add(context)

    # No position, group, source, mechanism tag or answer is sent with a request.
    pairs.sort(key=lambda pair: pair[0]["request_id"])
    questions, keys = zip(*pairs)
    return list(questions), list(keys), exposure


def _assemble(dev_path: Path, holdout_path: Path | None) -> tuple[list, list, dict]:
    development = load_json(dev_path)
    holdout = load_json(holdout_path) if holdout_path is not None else None
    if holdout_path is not None and holdout is None:
        raise DeliveryError("PAIRED_CATALOG_INVALID")
    questions, keys, exposure = _compile(development, "development")
    if holdout is not None:
        questions, keys, held = _compile(holdout, "holdout")
        exposure.assert_disjoint(held)
        # A custom development catalog cannot make the published examples unseen.
        if dev_path != PUBLIC_DEV:
            _compile(load_json(PUBLIC_DEV), "development")[2].assert_disjoint(held)
        exposure = held
    freeze = {
        "protocol": PROTOCOL, "status_policy": STATUS_POLICY,
        "purpose": "holdout" if holdout is not None else "development",
        "development_sha256": digest(development),
        "holdout_sha256": digest(holdout) if holdout is not None else None,
        "requests_sha256": digest(questions), "reference_sha256": digest(keys),
        "request_count": len(keys), "group_count": len(exposure.groups),
        "source_cluster_count": len(exposure.sources), "event_family_count": len(exposure.families),
        "by_mechanism": dict(Counter(k["mechanism"] for k in keys)), **SAFETY,
    }
    return questions, keys, freeze


def build_pairs(output: Path, development: Path = PUBLIC_DEV,
                holdout: Path | None = None) -> dict:
    """Produce one role per batch. The holdout branch never emits labeled examples."""
    questions, keys, freeze = _assemble(development, holdout)
    status = {
        "decision": "PAIRED_HOLDOUT_QUESTIONS_ONLY" if holdout is not None else "PAIRED_DEV_PREVIEW",
        "freeze_sha256": digest(freeze),
        **{k: freeze[k] for k in ("purpose", "request_count", "group_count", "by_mechanism")},
        **SAFETY,
    }
    files = {"questions/requests.jsonl": questions, "coordinator/freeze.json": freeze,
             "status.json": status}
    if holdout is None:
        files["development/candidates.jsonl"] = [
            {"request_id": q["request_id"], "group_id": key["group_id"],
             "preview_only": True, "split": None, "export_authorized": False, **SAFETY,
             "messages": [*q["messages"], {"role": "assistant",
                          "content": json.dumps(key["target"], ensure_ascii=False)}]}
            for q, key in zip(questions, keys, strict=True)
        ]
    save_delivery(output, files)
    return status


def _review_queue(questions: list[dict], scores: list[dict], prose: dict[str, str]) -> list[dict]:
    """Project only the question and explanation, without the structured verdicts."""
    return [{"request_id": q["request_id"], "answer_sha256": score["answer_sha256"],
             "question": q["messages"][1]["content"], "explanation": prose[q["request_id"]]}
            for q, score in zip(questions, scores, strict=True) if q["request_id"] in prose]


def score_pairs(batch: Path, predictions: Path, output: Path, *,
                development: Path = PUBLIC_DEV, holdout: Path | None = None,
                reviews: Path | None = None, baseline: Path | None = None) -> dict:
    """Rebuild the frozen questions and key from the original private catalogs."""
    questions, keys, freeze = _assemble(development, holdout)
    with (batch / "questions/requests.jsonl").open(encoding="utf-8-sig") as stream:
        actual = [parse_json(line) for line in stream]
    status = load_json(batch / "status.json")
    if (not isinstance(status, dict)
            or digest(load_json(batch / "coordinator/freeze.json")) != digest(freeze)
            or digest(actual) != freeze["requests_sha256"]
            or status.get("freeze_sha256") != digest(freeze)):
        raise DeliveryError("PAIRED_FREEZE_MISMATCH")

    report, rows, prose = score_predictions(keys, predictions, reviews)
    report.update(purpose=freeze["purpose"], freeze_sha256=digest(freeze))
    files = {"status.json": report, "coordinator/item_scores.jsonl": rows,
             "review/explanations.jsonl": _review_queue(questions, rows, prose)}
    if baseline is not None:
        if holdout is None:
            raise DeliveryError("PAIRED_BASELINE_REQUIRES_HOLDOUT")
        before, old_rows, old_prose = score_predictions(keys, baseline)
        files["review/baseline_explanations.jsonl"] = _review_queue(questions, old_rows, old_prose)
        files["coordinator/baseline_scores.jsonl"] = old_rows
        files["coordinator/baseline_summary.json"] = before
        changes = {}
        for metric in ("code_accuracy", "group_accuracy", "transition_pair_accuracy",
                       "structured_accuracy", "structured_group_accuracy",
                       "plan_gap_accuracy", "request_gap_accuracy", "both_gaps_accuracy"):
            a, b = before[metric], report[metric]
            changes[metric] = None if a is None or b is None else b - a
        report["comparison"] = {
            "decision": "DESCRIPTIVE_ONLY", "delta_vs_baseline": changes,
            "wrong_to_right": sum(not a["code_correct"] and b["code_correct"]
                                  for a, b in zip(old_rows, rows, strict=True)),
            "right_to_wrong": sum(a["code_correct"] and not b["code_correct"]
                                  for a, b in zip(old_rows, rows, strict=True)),
        }
    save_delivery(output, files)
    return report
