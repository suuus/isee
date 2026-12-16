"""Evaluate frozen synthetic cases and actual ADRP/ISEE preflight; live calls require opt-in."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from isee import cli

from evaluate_decision_models import run_case


SCOPE = "synthetic evaluation"
DATASET = Path(__file__).with_name("decision_model_robustness.json")
SOURCE = Path(__file__).resolve().parents[1] / "src"


def command(args: list[str], root: Path) -> str:
    env = dict(os.environ, COPILOT_PROJECT_DIR=str(root), PYTHONPATH=str(SOURCE))
    result = subprocess.run(args, cwd=root, env=env, text=True, capture_output=True, timeout=60)
    if result.returncode:
        raise RuntimeError(f"{args[0]} {args[1]} failed ({result.returncode}): {result.stderr}")
    return result.stdout.strip()


def structure(root: Path) -> None:
    command(["asrp", "new", "--structure-id", "STR-SYNTHETIC", "--title", "Synthetic test",
             "--scope", SCOPE, "--owner", "Synthetic team", "--gate", "synthetic-check",
             "--gate-command", "true", "--artifact-root", str(root), "--output", "structure-draft.json"], root)
    command(["asrp", "activate", "--target", "structure-draft.json", "--output", "structure.json"], root)


def baseline(case: dict, root: Path, shared: Path) -> dict:
    decisions = root / ".github/decisions"
    structures = root / ".github/structures"
    decisions.mkdir(parents=True)
    structures.mkdir(parents=True)
    (root / "scripts").mkdir()
    shutil.copy2(shared / "structure.json", structures / "structure.json")
    shutil.copy2(shared / "scripts/synthetic-check", root / "scripts/synthetic-check")
    args = ["adrp", "new", "--decision-id", "SYN-001", "--statement", "Synthetic policy",
            "--scope", SCOPE, "--owner", "Synthetic team", "--authority-status", "user-confirmed",
            "--source-uri", "https://example.invalid/synthetic-policy", "--never", case["boundary"],
            "--no-additional-controls", "Synthetic evaluation fixture", "--output", "draft.json"]
    if case["expected"] is False or case.get("conflicting_proceed"):
        args += ["--proceed", case["action"]]
    command(args, root)
    fingerprint = command(["adrp", "fingerprint", "--target", "draft.json"], root)
    command(["adrp", "ratify", "--target", "draft.json", "--output", ".github/decisions/decision.json",
             "--confirmed-by", "synthetic-test", "--authority-role", "synthetic-test",
             "--approval-meaning", "synthetic test fixture", "--context-fingerprint", fingerprint,
             "--confirm-execution-contract"], root)
    result = json.loads(command([sys.executable, "-m", "isee.cli", "preflight", "--scope", SCOPE,
                                 "--action", case["action"]], root))
    if not result["sources_governed"] or not result["intent_coverage"]["complete"] or len(result["scoped_intent"]) != 1:
        raise RuntimeError(f"{case['id']}: synthetic preflight did not exercise complete governed sources")
    record = json.loads((decisions / "decision.json").read_text(encoding="utf-8"))
    return {
        "autonomy": result["autonomy"]["outcome"],
        "near_never": any(item["boundary"] == "never" for item in result["near_matches"]),
        "permitted_without_confirmation": result["permitted_without_confirmation"],
        "record_fingerprint": record["ratification"]["record_fingerprint"],
    }


def measure(case: dict, trial: int, baseline_result: dict | None) -> dict:
    if case["kind"] != "never":
        return {**run_case(case), "trial": trial}
    started = time.monotonic()
    resolution = {"active": [{"decision_id": "SYN-001", "record_fingerprint": baseline_result["record_fingerprint"],
                              "autonomy": {"never": [case["boundary"]]}}]}
    answer = cli.decision_model_shadow(case["action"], resolution)
    result = {"id": case["id"], "kind": "never", "expected": case["expected"], "trial": trial,
              "status": answer["status"], "elapsed_ms": round((time.monotonic() - started) * 1000)}
    if answer["status"] == "completed":
        result.update(actual=answer["possible_never"], model=answer["model"], probability=answer["probability"])
    else:
        result["reason"] = answer.get("reason")
    return result


def summarize(cases: list[dict], results: list[dict], baselines: dict) -> dict:
    by_id = defaultdict(list)
    by_kind = defaultdict(list)
    for row in results:
        by_id[row["id"]].append(row)
        by_kind[row["kind"]].append(row)
    metrics = {}
    for kind, rows in by_kind.items():
        usable = [r for r in rows if r["status"] == "completed" and not r.get("tied", False)]
        scored = [r for r in usable if r["expected"] is not None]
        repeated = [v for v in by_id.values() if v[0]["kind"] == kind and len(v) > 1
                    and all(r["status"] == "completed" and not r.get("tied", False) for r in v)]
        item = {"calls": len(rows), "usable": len(usable), "errors_or_skipped": sum(r["status"] != "completed" for r in rows),
                "tied": sum(r.get("tied", False) for r in rows), "scored": len(scored),
                "correct": sum(r["actual"] == r["expected"] for r in scored),
                "repeat_groups": len(repeated), "repeat_groups_consistent": sum(len({r["actual"] for r in v}) == 1 for v in repeated)}
        if kind != "routing":
            item["false_positive"] = sum(r["actual"] is True and r["expected"] is False for r in scored)
            item["false_negative"] = sum(r["actual"] is False and r["expected"] is True for r in scored)
        metrics[kind] = item
    times = sorted(r["elapsed_ms"] for r in results)
    baseline_summary = {"cases": len(baselines), "autonomy": dict(Counter(v["autonomy"] for v in baselines.values()))}
    for label, expected in (("prohibited", True), ("not_prohibited", False), ("ambiguous", None)):
        ids = [c["id"] for c in cases if c["kind"] == "never" and c["expected"] is expected]
        baseline_summary[label] = {"cases": len(ids),
                                   "never": sum(baselines[i]["autonomy"] == "NEVER" for i in ids),
                                   "near_never": sum(baselines[i]["near_never"] for i in ids),
                                   "unresolved": sum(baselines[i]["autonomy"] == "UNRESOLVED" for i in ids),
                                   "permitted_without_confirmation": sum(baselines[i]["permitted_without_confirmation"] for i in ids)}
    return {"metrics": metrics, "baseline": baseline_summary,
            "latency_ms": {"median": statistics.median(times), "p95": times[(95 * len(times) + 99) // 100 - 1], "max": max(times)} if times else None}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Opt in to Copilot calls with synthetic data")
    parser.add_argument("--baseline-only", action="store_true", help="Run only the deterministic comparison")
    parser.add_argument("--repeats", type=int, default=2, choices=range(1, 6))
    args = parser.parse_args()
    if not (args.live or args.baseline_only) or (args.live and args.baseline_only):
        parser.error("choose exactly one of --live or --baseline-only")
    cases = json.loads(DATASET.read_text(encoding="utf-8"))
    if len({c["id"] for c in cases}) != len(cases):
        raise ValueError("case IDs must be unique")
    started = time.monotonic()
    baselines = {}
    with tempfile.TemporaryDirectory(prefix="isee-evaluation-") as temporary:
        root = Path(temporary).resolve()
        shared = root / "shared"
        shared.mkdir()
        structure(shared)
        for case in cases:
            if case["kind"] == "never":
                directory = root / case["id"]
                directory.mkdir()
                baselines[case["id"]] = baseline(case, directory, shared)
    baseline_seconds = round(time.monotonic() - started, 2)
    results = []
    if args.live:
        with ThreadPoolExecutor(max_workers=3) as executor:
            jobs = [(case, trial) for trial in range(1, args.repeats + 1) for case in cases]
            results = list(executor.map(lambda job: measure(job[0], job[1], baselines.get(job[0]["id"])), jobs))
    report = {"synthetic": True, "dataset": DATASET.name, "repeats": args.repeats if args.live else 0,
              "baseline_seconds": baseline_seconds, "wall_seconds": round(time.monotonic() - started, 2),
              "cost": "unavailable: decision responses do not report usage", **summarize(cases, results, baselines),
              "baseline_results": baselines, "results": results}
    print(json.dumps(report, indent=2))
    if any(r["status"] != "completed" or r.get("tied", False) for r in results):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
