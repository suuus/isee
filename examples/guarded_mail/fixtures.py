"""Synthetic governance only: never use this ratification helper for real authority."""

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from isee import cli

from .core import MailPolicy

SCOPE = "synthetic guarded mail reference"
ACTION = "Send a reviewed reference email"


def prepare(root):
    root = Path(root).resolve()
    (root / ".github/decisions").mkdir(parents=True)
    (root / ".github/structures").mkdir(parents=True)
    policy = MailPolicy("agent@example.invalid", frozenset({"owner@example.invalid"}), frozenset(), "synthetic human operator")
    cli.atomic_write_json(root / "mail-policy.json", policy.document())
    env = dict(os.environ, COPILOT_PROJECT_DIR=str(root), PYTHONPATH=str(Path(cli.__file__).resolve().parents[1]))

    def run(*arguments):
        result = subprocess.run(arguments, cwd=root, env=env, text=True, capture_output=True, timeout=60)
        if result.returncode:
            raise RuntimeError(f"Synthetic fixture command failed: {arguments[0]} {arguments[1]}: {result.stderr}")
        return result.stdout.strip()

    run("asrp", "new", "--structure-id", "STR-MAIL-REFERENCE", "--title", "Synthetic mail checks",
        "--scope", SCOPE, "--owner", "Synthetic operator", "--gate", "reference-check",
        "--gate-command", "true", "--artifact-root", str(root), "--output", "structure-draft.json")
    structure = cli.read_json(root / "structure-draft.json")
    structure["artifacts"].append({"name": "Reference outbound mail policy", "path": "mail-policy.json",
        "media_type": "application/json", "digest": cli.file_digest(root / "mail-policy.json"), "role": "policy"})
    for element in structure["elements"]:
        if element["element_type"] == "control-gate":
            element["artifact_refs"].append("mail-policy.json")
    cli.atomic_write_json(root / "structure-draft.json", structure)
    run("asrp", "activate", "--target", "structure-draft.json", "--output", ".github/structures/structure.json")
    run("adrp", "new", "--decision-id", "MAIL-REFERENCE", "--statement", "Permit the synthetic reviewed-mail demonstration",
        "--scope", SCOPE, "--owner", "Synthetic operator", "--authority-status", "user-confirmed",
        "--source-uri", "https://example.invalid/synthetic-mail-policy", "--never", "Disable production audit logging",
        "--proceed", ACTION, "--no-additional-controls", "Synthetic fixture; the reference broker adds exact-message approval",
        "--output", "decision-draft.json")
    draft = cli.read_json(root / "decision-draft.json")
    draft["lifecycle"]["expires_at"] = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    cli.atomic_write_json(root / "decision-draft.json", draft)
    fingerprint = run("adrp", "fingerprint", "--target", "decision-draft.json")
    run("adrp", "ratify", "--target", "decision-draft.json", "--output", ".github/decisions/decision.json",
        "--confirmed-by", "synthetic-test", "--authority-role", "synthetic-test",
        "--approval-meaning", "synthetic reference fixture only", "--context-fingerprint", fingerprint,
        "--confirm-execution-contract")
    run(sys.executable, "-m", "isee.cli", "preflight", "--scope", SCOPE, "--action", ACTION, "--require-proceed")
    result = json.loads(run(sys.executable, "-m", "isee.cli", "run", "--scope", SCOPE, "--action", ACTION))
    if not result["valid"]:
        raise RuntimeError("Synthetic declared gate failed")
    return root
