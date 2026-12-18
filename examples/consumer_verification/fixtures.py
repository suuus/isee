"""Synthetic record scaffolding only; not a ratification path for real authority."""

import json
import os
import shlex
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from isee import cli
from isee.consumer_contracts import PROFILE
from isee.consumer_store import digest

SCOPE = "synthetic consumer verification"
ACTION = "Manage synthetic consumer verification"
EFFECT_ACTION = "Perform a bounded synthetic export"


def contract():
    return {"schema_version": PROFILE, "contract_id": "CV-EXPORT", "scope": SCOPE, "gate_id": "consumer-health",
        "owner_ref": "owner", "observer_refs": ["observer"],
        "consumers": [{"consumer_id": kind + "-export", "element_ref": kind + "-export", "identity_ref": kind + "-workload",
            "effect_action": EFFECT_ACTION,
            "executor_refs": ["agent"], "activation_artifact_ref": "policy.json", "withdrawal_artifact_ref": None,
            "targets": [kind + "-sandbox"], "probe_refs": ["small-export", "large-export", "inactive"]} for kind in ("python", "sqlite")],
        "probes": [
            {"probe_id": "small-export", "phase": "activate", "kind": "positive", "artifact_ref": "probes/small.json", "expected_result": "allow", "prior_result": None},
            {"probe_id": "large-export", "phase": "activate", "kind": "negative", "artifact_ref": "probes/large.json", "expected_result": "deny", "prior_result": "allow"},
            {"probe_id": "inactive", "phase": "withdraw", "kind": "withdrawal", "artifact_ref": "probes/inactive.json", "expected_result": "inactive", "prior_result": None}],
        "timing": {"observation_max_age_seconds": 300, "receipt_deadline_seconds": 10, "withdrawal_deadline_seconds": 1,
                   "clock_skew_seconds": 2, "lease_max_seconds": 30}}


def write_artifacts(root, value=None):
    root = Path(root)
    value = value or contract()
    content = {"policy.json": {"maximum_bytes": 4}, "probes/small.json": {"bytes": 2},
               "probes/large.json": {"bytes": 6}, "probes/inactive.json": {"bytes": 1}, "consumer-contract.json": value}
    artifacts = {}
    for relative, document in content.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        cli.atomic_write_json(path, document)
        artifacts[relative] = cli.file_digest(path)
    return {"valid": True, "schema_version": PROFILE, "contract": value,
            "contract_fingerprint": digest(value), "artifact_digests": artifacts}


def prepare(root, database, artifact_root):
    root = Path(root).resolve()
    (root / ".github/decisions").mkdir(parents=True)
    (root / ".github/structures").mkdir(parents=True)
    validated = write_artifacts(root)
    value = validated["contract"]
    env = dict(os.environ, COPILOT_PROJECT_DIR=str(root))
    env["PYTHONPATH"] = str(Path(cli.__file__).resolve().parents[1]) + os.pathsep + env.get("PYTHONPATH", "")

    def run(*argv):
        process = subprocess.run(argv, cwd=root, env=env, text=True, capture_output=True, timeout=90)
        if process.returncode:
            raise RuntimeError(f"Synthetic fixture failed: {argv[0]} {argv[1]}: {process.stderr}")
        return process.stdout.strip()

    capabilities = json.loads(run("asrp", "capabilities"))
    if PROFILE not in capabilities.get("profiles", []):
        raise RuntimeError("The opt-in reference needs ASRP consumer-verification support")
    gate = shlex.join([sys.executable, "-m", "isee.cli", "consumer-status", "--database", str(database),
        "--artifact-root", str(artifact_root), "--repository", str(root), "--contract", str(root / "consumer-contract.json"),
        "--action", ACTION, "--require-active"])
    run("asrp", "new", "--structure-id", "STR-CONSUMERS", "--title", "Synthetic consumer controls", "--scope", SCOPE,
        "--owner", "Reference owner", "--gate", "consumer-health", "--gate-command", gate,
        "--artifact-root", str(root), "--output", "structure-draft.json")
    structure = cli.read_json(root / "structure-draft.json")
    ids = {value["owner_ref"]}
    ids.update(value["observer_refs"])
    ids.update({"agent", "python-workload", "sqlite-workload"})
    structure["actors"].extend({"actor_id": identity, "actor_type": "system", "name": identity, "uri": None} for identity in sorted(ids))
    for path, fingerprint in validated["artifact_digests"].items():
        structure["artifacts"].append({"name": path, "path": path, "digest": fingerprint,
            "media_type": "application/vnd.isee.consumer-verification+json" if path == "consumer-contract.json" else "application/json",
            "role": "control" if path.startswith("probes/") else "policy"})
    for element in structure["elements"]:
        if element["element_type"] == "control-gate":
            element["artifact_refs"].append("consumer-contract.json")
    for consumer in value["consumers"]:
        structure["elements"].append({"element_id": consumer["element_ref"], "element_type": "component",
            "name": consumer["consumer_id"], "description": "Synthetic native consumer", "owner_refs": ["owner"],
            "artifact_refs": list(validated["artifact_digests"]), "depends_on": [], "properties": {}})
        structure["entry_points"][0]["element_refs"].append(consumer["element_ref"])
    cli.atomic_write_json(root / "structure-draft.json", structure)
    run("asrp", "activate", "--target", "structure-draft.json", "--output", ".github/structures/structure.json")
    run("adrp", "new", "--decision-id", "CONSUMER-REFERENCE", "--statement", "Authorize synthetic consumer controls",
        "--scope", SCOPE, "--owner", "Reference operator", "--authority-status", "user-confirmed",
        "--source-uri", "https://example.invalid/consumer-reference", "--never", "Disable independent production auditing",
        "--proceed", ACTION, "--proceed", EFFECT_ACTION, "--no-additional-controls", "Synthetic fixture; bounded effects additionally require consumer verification",
        "--output", "decision-draft.json")
    decision = cli.read_json(root / "decision-draft.json")
    decision["lifecycle"]["expires_at"] = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    cli.atomic_write_json(root / "decision-draft.json", decision)
    fingerprint = run("adrp", "fingerprint", "--target", "decision-draft.json")
    run("adrp", "ratify", "--target", "decision-draft.json", "--output", ".github/decisions/decision.json",
        "--confirmed-by", "synthetic-reviewer", "--authority-role", "synthetic-test", "--approval-meaning", "synthetic test only",
        "--context-fingerprint", fingerprint, "--confirm-execution-contract")
    run(sys.executable, "-m", "isee.cli", "preflight", "--scope", SCOPE, "--action", ACTION, "--require-proceed")
    return root
