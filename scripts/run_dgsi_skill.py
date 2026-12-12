#!/usr/bin/env python3
"""Run offline DGSI synthetic candidate preparation, intake, coverage or replay."""
import argparse
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dgsi.candidate_intake import intake
from dgsi.dataset_builder import build_dataset
from dgsi.instruction_design import RECIPES
from dgsi.l1_model_projection_audit import L1ProjectionAuditError
from dgsi.l1_model_visible_source_holdout import build_source_coverage_report
from dgsi.l1_source_document_holdout import L1DocumentHoldoutError
from dgsi.paired_application import PUBLIC_DEV, build_pairs, score_pairs
from dgsi.skill_delivery import DeliveryError, load_json, prepare, replay, save_delivery


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="Replay frozen candidates and GPT reviews")
    demo.add_argument("--bundle", type=Path, default=ROOT / "evaluation/closeout_20261119")
    demo.add_argument("--output", type=Path, required=True)
    paired = argparse.ArgumentParser(add_help=False)
    paired.add_argument("--development", type=Path, default=PUBLIC_DEV,
                        help="Development scenarios to exclude from evaluation")
    paired.add_argument("--holdout", type=Path, help="Separate, private holdout scenario catalog")
    paired.add_argument("--output", type=Path, required=True)
    commands.add_parser("paired-build", parents=[paired],
                        help="Build synthetic contrast groups or a question-only holdout")
    score = commands.add_parser("paired-score", parents=[paired],
                                help="Score a complete batch against the frozen protocol")
    score.add_argument("--batch", type=Path, required=True, help="Directory from paired-build")
    score.add_argument("--predictions", type=Path, required=True, help="Model responses in JSONL")
    score.add_argument("--reviews", type=Path, help="Optional bound explanation judgments in JSONL")
    score.add_argument("--baseline", type=Path, help="Baseline responses for the same holdout")

    sources = argparse.ArgumentParser(add_help=False)
    sources.add_argument("--collection", type=Path, required=True)
    sources.add_argument("--source-facts", type=Path, required=True)
    sources.add_argument("--output", type=Path, required=True)
    commands.add_parser("coverage", parents=[sources], help="Audit task support by source cluster")
    authoring = argparse.ArgumentParser(add_help=False, parents=[sources])
    authoring.add_argument("--recipe", choices=RECIPES, default="baseline",
                           help="Host authoring policy kept outside the messages")
    commands.add_parser("prepare", parents=[authoring], help="Prepare answer-free requests")
    receive = commands.add_parser("intake", parents=[authoring],
                                  help="Check returned reports against projected evidence")
    receive.add_argument("--responses", type=Path, required=True, help="One JSONL record per request")
    receive.add_argument("--reviews", type=Path, help="Optional paired GPT advisory reviews in JSONL")
    build = commands.add_parser("build", parents=[authoring],
                                help="Build a satellite candidate batch, coverage card and collection plan")
    build.add_argument("--responses", type=Path, help="Optional completed batch for independent review")
    build.add_argument("--reviews", type=Path, help="Optional paired advisory reviews of the responses")
    build.add_argument("--min-clusters", type=int, default=2, help="Planning target per task (default 2)")
    args = parser.parse_args(argv)
    try:
        if args.output.exists() or args.output.is_symlink():
            raise FileExistsError
        if args.command == "demo":
            report = replay(args.bundle, args.output)
        elif args.command == "build":
            report = build_dataset(args.collection, args.source_facts, args.output,
                                   responses_path=args.responses, reviews_path=args.reviews,
                                   recipe_id=args.recipe, min_clusters=args.min_clusters)
        elif args.command == "coverage":
            report = build_source_coverage_report(
                load_json(args.collection), load_json(args.source_facts)["cards"])
            save_delivery(args.output, {"source_coverage.json": report})
        elif args.command == "paired-build":
            report = build_pairs(args.output, args.development, args.holdout)
        elif args.command == "paired-score":
            report = score_pairs(args.batch, args.predictions, args.output,
                                 development=args.development, holdout=args.holdout,
                                 reviews=args.reviews, baseline=args.baseline)
        elif args.command == "intake":
            report = intake(args.collection, args.source_facts, args.responses,
                            args.output, args.recipe, args.reviews)
        else:
            report = prepare(args.collection, args.source_facts, args.output, args.recipe)
    except FileExistsError:
        code = "OUTPUT_ALREADY_EXISTS"
    except FileNotFoundError:
        code = "INPUT_FILE_NOT_FOUND"
    except (DeliveryError, L1ProjectionAuditError, L1DocumentHoldoutError) as exc:
        code = str(exc) if re.fullmatch("[A-Z0-9_]{1,120}", str(exc)) else "INPUT_OR_REPLAY_INVALID"
    except Exception:
        # Arbitrary exception text, paths and source material stay private.
        code = "INPUT_OR_REPLAY_INVALID"
    else:
        print(json.dumps(report, ensure_ascii=False))
        return 0
    print(json.dumps({"decision": "BLOCKED", "error_code": code,
                      "admitted_sft_records": 0, "training_authorized": False}))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
