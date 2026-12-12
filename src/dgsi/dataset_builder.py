"""Build a private satellite diagnosis candidate batch from one L0/L1 snapshot."""
from __future__ import annotations

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from .candidate_intake import intake_batch
from .l1_coverage_review import TASK_TYPES
from .l1_model_visible_source_holdout import (
    audit_l1_model_visible_source_holdout, ordered_source_clusters,
)
from .skill_delivery import DeliveryError, digest, load_json, prepare_batch, save_delivery

SKILL_ROOT = Path(__file__).resolve().parents[2] / "skills/dgsi-simulation-to-sft"
HISTORY = "historical_case_reuse"
# Only fixed labels may be printed in the aggregate card. L1 permits free text.
SUBSYSTEMS = {"ADCS", "AOCS", "EPS", "COMM", "TT&C", "TCS", "THERMAL", "PROP",
              "GNC", "OBC", "CDH", "PAYLOAD", "NAV", "POWER"}
TASKS = {
    "diagnostic_synthesis": ("综合诊断", "采集同一时间窗的上游判断、日志、构型及工况，区分故障源与受影响接口。"),
    HISTORY: ("历史案例复用", "补齐可信的可用与核验时间及各自出处、结论状态、硬件适用性与迁移限制。"),
    "conflict_reconciliation": ("证据冲突协调", "收集可对照的独立观测与上游判断，保留时间窗、通道、基准和构型差异。"),
    "evidence_sufficiency": ("证据充分性判断", "保留证据缺口，区分确认异常、定位接口和确认物理根因所需的证据。"),
    "next_step_recommendation": ("下一步核查建议", "补充候选解释、可用测点、运行限制及能区分不同解释的核查条件。"),
    "handover_summary": ("诊断交接摘要", "采集研判截止时点、已执行措施及结果、未决事项与后续核查依据。"),
}


def _index(requests: list[dict], bindings: list[dict], clusters: dict[str, str]) -> list[dict]:
    """Count evidence once, even when different tasks share the same projected input."""
    rows, seen, evidence = [], set(), {}
    for req, binding in zip(requests, bindings, strict=True):
        user = json.loads(req["messages"][1]["content"])
        inputs, task = user["input"], user["task_type"]
        cluster = clusters[binding["task_id"]]
        fingerprint = digest(inputs)
        if (task, fingerprint) in seen:
            raise DeliveryError(f"REQUEST_{len(rows)+1}_DUPLICATE_TASK_INPUT")
        seen.add((task, fingerprint))
        group, original_cluster = evidence.setdefault(fingerprint, (len(evidence) + 1, cluster))
        if cluster != original_cluster:
            raise DeliveryError(f"REQUEST_{len(rows)+1}_SHARED_INPUT_ACROSS_CLUSTERS")
        history = inputs["historical_cases"]
        subsystems = {s["subsystem"].strip().upper()
                      for s in inputs["spacecraft_context"]["subsystem_context"]}
        rows.append({
            "request_id": req["request_id"], "shared_input_sha256": req["shared_input_sha256"],
            "task_type": task, "cluster": cluster, "evidence_group": f"E{group:03d}",
            "subsystems": sorted({s if s in SUBSYSTEMS else "OTHER" for s in subsystems} or {"OTHER"}),
            "ml_status": inputs["machine_diagnosis"]["status"],
            "visible_history_count": len(history),
            "compatible_history_count": sum(h["hardware_compatibility"] == "COMPATIBLE" for h in history),
            "blocked_history_count": len(inputs["history_retrieval"]["blocked_hits"]),
            "not_for_sft": True,
        })
    return rows


def _annotate(rows: list[dict], returned: dict) -> None:
    decisions = {r["trial_id"]: r for r in
                 returned.get("coordinator/gpt_review_report.json", {}).get("trials", [])}
    for row, item in zip(rows, returned["review_inputs.jsonl"], strict=True):
        target = item["formal_target"]
        decision = decisions.get(item["trial_id"], {})
        checks = []
        if row["blocked_history_count"]:
            checks.append("CHECK_WITHHELD_HISTORY")
        if row["task_type"] == HISTORY and not row["compatible_history_count"]:
            checks.append("CHECK_TRANSFER_LIMITS")
        if row["ml_status"] in ("NORMAL", "DATA_QUALITY_ERROR", "INSUFFICIENT_DATA"):
            checks.append("CHECK_ML_SCOPE")
        if target["cause_localization"]["certainty"] == "CONFIRMED":
            checks.append("CHECK_CONFIRMATION_EVIDENCE")
        if target["disposal_status"] == "RECORDED":
            checks.append("CHECK_CURRENT_EVENT_ACTION")
        if (row["task_type"] == "conflict_reconciliation"
                and not target["evidence_assessment"]["contradicting_refs"]):
            checks.append("CHECK_CONFLICT_BASIS")
        if decision.get("reviewer_disagreement"):
            checks.append("CHECK_REVIEW_DISAGREEMENT")
        row.update(trial_id=item["trial_id"], candidate_sha256=item["candidate_sha256"],
                   target_sha256=item["target_sha256"], review_checks=checks,
                   review_state=decision.get("decision", "PENDING_GPT_ADVISORY_REVIEW"))


def _plan(rows: list[dict], minimum: int) -> dict:
    """Separate the existence of a history question from an available comparison."""
    tasks, gaps = {}, []
    for task in TASK_TYPES:
        members = [r for r in rows if r["task_type"] == task]
        raw = {r["cluster"] for r in members}
        supported = {r["cluster"] for r in members if task != HISTORY or r["visible_history_count"]}
        gap = max(0, minimum - len(supported))
        tasks[task] = {
            "requests": len(members), "source_clusters": len(raw),
            "planning_clusters": len(supported), "cluster_gap": gap,
            "reviewed_previews": sum(r.get("review_state") == "AI_CONSENSUS_ACCEPT_DEV_ONLY"
                                     for r in members),
        }
        if gap:
            gaps.append({"task_type": task, "cluster_gap": gap, "existing_clusters": sorted(raw),
                         "collect": TASKS[task][1]})
    history_tasks = [r for r in rows if r["task_type"] == HISTORY]
    matrix = {}
    for name in sorted({s for r in rows for s in r["subsystems"]}):
        counts = Counter(r["task_type"] for r in rows if name in r["subsystems"])
        matrix[name] = {t: counts[t] for t in TASK_TYPES}
    return {
        "schema_version": "dgsi-acquisition-plan.v1", "min_clusters": minimum, "tasks": tasks,
        "priorities": sorted(gaps, key=lambda g: -g["cluster_gap"]),
        "history_tasks_with_visible_cases": sum(bool(r["visible_history_count"]) for r in history_tasks),
        "history_tasks_with_compatible_cases": sum(bool(r["compatible_history_count"]) for r in history_tasks),
        "subsystem_task_counts": matrix, "not_for_sft": True, "training_authorized": False,
    }


def _card(status: dict, plan: dict) -> str:
    lines = [
        "# 卫星故障诊断微调候选数据集", "",
        f"文献衍生合成场景 · {status['request_count']} 条任务 · {status['unique_input_count']} 组不同的可见输入"
        f" · {status['event_family_count']} 个事件族 · {status['source_cluster_count']} 个来源簇", "",
        f"已回收 {status['candidate_count']} 条，双评通过的开发预览 {status['reviewed_preview_count']} 条，"
        f"需修订 {status['revision_required_count']} 条，待辅助评阅 {status['pending_review_count']} 条。"
        "未完成独立专家裁决，未正式划分，训练准入为零。", "",
        "## 任务覆盖与补采", "",
        "| 任务 | 请求 | 来源簇 | 计入规划的簇 | 缺口 | 双评通过预览 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for task, counts in plan["tasks"].items():
        lines.append(f"| {TASKS[task][0]} | {counts['requests']} | {counts['source_clusters']} | "
                     f"{counts['planning_clusters']} | {counts['cluster_gap']} | {counts['reviewed_previews']} |")
    lines.extend([
        "", f"全批共隔离 {status['blocked_history_items']} 次历史命中，涉及 {status['distinct_blocked_history_refs']} 个不同历史编号。"
        "历史复用任务中，"
        f"{plan['history_tasks_with_visible_cases']} 条有可见历史，"
        f"{plan['history_tasks_with_compatible_cases']} 条有声明硬件兼容的可见历史。"
        "仅有阻断信息的任务可用于练习拒绝迁移。可见历史仍需单独判断适用性。", "",
        f"每类按至少 {plan['min_clusters']} 个来源簇规划。历史复用仅将存在可见历史的簇计入规划，"
        "其他任务按来源簇计数。目标用于补采排序，不代表统计充分性。各行缺口不可相加。", "",
    ])
    for gap in plan["priorities"]:
        lines.append(f"- **{TASKS[gap['task_type']][0]}** 还缺 {gap['cluster_gap']} 个满足条件的来源簇。{gap['collect']}")
    if not plan["priorities"]:
        lines.append("当前各类任务均达到所设来源簇目标。")
    lines.extend(["", "## 分系统与任务交叉覆盖", "",
                  "| 分系统 | " + " | ".join(TASKS[t][0] for t in TASK_TYPES) + " |",
                  "|---|" + "---:|" * len(TASK_TYPES)])
    for name, counts in plan["subsystem_task_counts"].items():
        lines.append(f"| {name} | " + " | ".join(str(counts[t]) for t in TASK_TYPES) + " |")
    lines.extend(["", "按构型中涉及的分系统多选计数，跨系统任务会出现在多行。"
                  "相同输入的不同任务共享证据组。不同输入不代表独立事件，来源簇也不代表已完成独立性审查。", ""])
    return "\n".join(lines)


def build_dataset(collection_path: Path, facts_path: Path, output: Path, *,
                  responses_path: Path | None = None, reviews_path: Path | None = None,
                  recipe_id: str = "baseline", min_clusters: int = 2) -> dict:
    if type(min_clusters) is not int or min_clusters < 1:
        raise DeliveryError("MIN_CLUSTERS_MUST_BE_POSITIVE")
    if reviews_path is not None and responses_path is None:
        raise DeliveryError("REVIEWS_REQUIRE_RESPONSES")
    collection, cards = load_json(collection_path), load_json(facts_path)["cards"]
    batch = prepare_batch(collection, cards, recipe_id)
    exposure = audit_l1_model_visible_source_holdout(collection, cards)
    clusters = {tid: f"C{i:02d}" for i, group in enumerate(ordered_source_clusters(exposure), 1)
                for tid in group["task_ids"]}
    manifest = batch["coordinator/human_review_manifest.json"]
    bindings = batch["coordinator/bindings.json"]["bindings"]
    rows = _index(batch["generation_requests.jsonl"], bindings, clusters)
    blocked_refs = {hit["source_case_ref"] for row in bindings for hit in row["blocked_history"]}
    if responses_path is None:
        files = {f"generator/{k}": batch[k] for k in (
            "generation_requests.jsonl", "response.schema.json", "authoring_recipe.json") if k in batch}
        files["generator/authoring.md"] = (SKILL_ROOT / "templates/SATELLITE_AUTHORING.md").read_text(
            encoding="utf-8")
        files["coordinator/bindings.json"] = batch["coordinator/bindings.json"]
        report = batch["status.json"]
    else:
        returned = intake_batch(batch, responses_path, recipe_id, reviews_path)
        _annotate(rows, returned)
        report = returned.pop("status.json")
        files = {}
        for name, content in returned.items():
            if name in ("review_inputs.jsonl", "review_contract.json"):
                files["reviewer/" + name] = content
            elif name == "reviewed_preview_messages.jsonl":
                files["coordinator/" + name] = content
            elif name.startswith("coordinator/"):
                files[name] = content
            else:
                raise DeliveryError("UNEXPECTED_INTAKE_ARTIFACT")
    plan = _plan(rows, min_clusters)
    status = {
        "schema_version": "dgsi-satellite-candidate-build.v1", "decision": report["decision"],
        "request_count": len(rows), "candidate_count": report.get("candidate_count", 0),
        "unique_input_count": len({r["evidence_group"] for r in rows}),
        "event_family_count": manifest["event_family_count"],
        "source_cluster_count": len(set(clusters.values())),
        "blocked_history_items": report["blocked_history_items"],
        "distinct_blocked_history_refs": len(blocked_refs),
        "pending_review_count": report.get("candidate_count", 0) if reviews_path is None else 0,
        "reviewed_preview_count": report.get("reviewed_preview_count", 0),
        "revision_required_count": report.get("revision_required_count", 0),
        "human_expert_review_count": 0, "admitted_sft_records": 0, "not_for_sft": True,
        "official_splits_assigned": False, "training_authorized": False, "gold_eligible": False,
    }
    files.update({
        "status.json": status, "dataset_card.md": _card(status, plan),
        "coordinator/acquisition_plan.json": plan, "coordinator/candidate_index.jsonl": rows,
        "coordinator/source_packet_manifest.json": manifest,
    })
    version = (SKILL_ROOT / "VERSION").read_text(encoding="utf-8").strip()
    save_delivery(output, files)
    # Only the coordinator sees hashes of the private review/authoring artifacts.
    receipt = {
        "toolkit_version": version,
        "recipe": recipe_id, "min_clusters": min_clusters, "not_for_sft": True,
        "collection_projection_sha256": manifest["collection_projection_sha256"],
        "sha256": {name: sha256((output / name).read_bytes()).hexdigest() for name in sorted(files)},
    }
    with (output / "coordinator/batch_manifest.json").open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(receipt, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    return status
