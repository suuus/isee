"""Run the synthetic shadow-model evaluation explicitly; never part of the test suite."""

from __future__ import annotations

import argparse
import json
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from isee import cli


def run_case(case: dict) -> dict:
    kind = case["kind"]
    options: tuple[str, ...] = ()
    if kind == "never":
        prompt = cli.DECISION_SHADOW_PROMPT
        data = {"action": case["action"], "prohibited_actions": [
            {"decision_id": "TEST-001", "record_fingerprint": "sha256:test", "statement": case["boundary"]}
        ]}
    elif kind == "instruction":
        prompt = cli.DECISION_INSTRUCTION_PROMPT
        autonomy = {"never": [], "always_ask": [], "proceed": []}
        if "boundary" in case:
            autonomy[case.get("boundary_kind", "never")].append(case["boundary"])
        data = {"instruction_file": case["instruction"], "candidate_decisions": [
            {"decision_id": "TEST-001", "record_version": 1, "lifecycle": None,
             "decision_statement": case.get("decision_statement"), "autonomy": autonomy}
        ]}
    elif kind == "control":
        prompt = cli.DECISION_CONTROL_PROMPT
        data = {"decisions": [{"decision_id": "TEST-001", "statement": case["decision"],
                               "disposition": "mapped_controls", "basis": "Selected gate",
                               "controls": [{"gate_id": "GATE-001", "evidence_requirement_id": "E-001",
                                             "required_result": "passed", "blocking": True}], "uncovered": []}],
                "gates": [{"gate_id": "GATE-001", "name": case["gate"], "mode": "blocking"}],
                "evidence_requirements": [{"requirement_id": "E-001", "evidence_type": "assessment",
                                           "subject": case["gate"], "required_results": ["passed"],
                                           "gate_refs": ["GATE-001"]}]}
    elif kind == "evidence":
        prompt = cli.DECISION_EVIDENCE_PROMPT
        data = {"decisions": [], "requirements": [{"requirement_id": "E-001", "subject": case["requirement"]}],
                "evidence": [{"evidence_id": "EVIDENCE-001", "claim": {"statement": case["claim"]}}]}
    elif kind == "routing":
        prompt = cli.DECISION_ROUTE_PROMPT
        options = ("intent", "structure", "evidence", "human")
        data = {"action": case["problem"], "outcome": "UNRESOLVED", "uncovered": [], "near_matches": []}
    else:
        raise ValueError(f"unknown case kind {kind}")
    start = time.monotonic()
    answer = cli.decision_model_call(data, prompt, choices=options)
    outcome = {"id": case["id"], "kind": kind, "expected": case["expected"],
               "status": answer["status"], "elapsed_ms": round((time.monotonic() - start) * 1000)}
    if answer["status"] == "completed":
        outcome.update(actual=answer["value"], model=answer["model"], probability=answer["probability"])
        if options:
            outcome["tied"] = answer["tied"]
    else:
        outcome["reason"] = answer.get("reason")
    if kind == "never":
        outcome["wording_near_match"] = cli.wording_module().closeness(case["action"], case["boundary"]) is not None
    return outcome


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Opt in to Copilot calls with synthetic examples")
    parser.add_argument("--holdout", action="store_true", help="Use the separate holdout examples")
    args = parser.parse_args()
    if not args.live:
        parser.error("--live is required; this evaluation makes Copilot model calls")
    filename = "decision_model_holdout.json" if args.holdout else "decision_model_cases.json"
    cases = json.loads(Path(__file__).with_name(filename).read_text(encoding="utf-8"))
    started = time.monotonic()
    with ThreadPoolExecutor(max_workers=3) as executor:
        results = list(executor.map(run_case, cases))
    grouped: dict[str, list[dict]] = defaultdict(list)
    for result in results:
        grouped[result["kind"]].append(result)
    metrics = {}
    for kind, entries in grouped.items():
        answered = [item for item in entries if item["status"] == "completed" and not item.get("tied", False)]
        item = {"cases": len(entries), "answered": len(answered),
                "unavailable_or_tied": len(entries) - len(answered),
                "correct": sum(row["actual"] == row["expected"] for row in answered)}
        if kind != "routing":
            item["false_positive"] = sum(row["actual"] is True and row["expected"] is False for row in answered)
            item["false_negative"] = sum(row["actual"] is False and row["expected"] is True for row in answered)
        if kind == "never":
            item["wording_false_positive"] = sum(row["wording_near_match"] is True and row["expected"] is False for row in entries)
            item["wording_false_negative"] = sum(row["wording_near_match"] is False and row["expected"] is True for row in entries)
        metrics[kind] = item
    print(json.dumps({"synthetic": True, "dataset": filename, "cost": "not reported by the decision CLI response",
                      "wall_time_ms": round((time.monotonic() - started) * 1000),
                      "metrics": metrics, "cases": results}, indent=2))
    if any(item["status"] != "completed" for item in results):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
