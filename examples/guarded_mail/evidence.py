"""Export independently observed outcomes through the existing AERP CLI."""

from pathlib import Path

from isee import cli

from .core import require


def capture(monitor, request_id, repository, output):
    root, output = Path(repository).resolve(), Path(output).resolve()
    require(output.is_relative_to(root), "evidence output must be inside the governed repository")
    snapshot = monitor.evidence(request_id)
    approval = snapshot["request"].get("approval")
    require(approval is not None, "no approved governance basis; retain the audit finding separately")
    authority = approval["basis"]["authority"]
    bindings = {"intent_bindings": authority["decision_bindings"], "structure_bindings": authority["structure_bindings"]}
    sources = cli.evidence_sources(bindings, authority["sources"], root)
    output.mkdir(parents=True, exist_ok=False)
    report, evidence = output / "audit-report.json", output / "evidence.json"
    cli.atomic_write_json(report, snapshot)
    classifications = {item["classification"] for item in snapshot["observations"]}
    result = "succeeded" if snapshot["verified_sent"] else (
        "failed" if classifications & {"ignored", "omitted", "broken"} else "inconclusive")
    cli.run_json("aerp", [
        "new", "--type", "outcome", "--subject", "guarded reference mail", "--subject-digest", snapshot["request"]["payload_digest"],
        "--claim", "Independent target audit evaluated against the approved mail operation",
        "--result", result, "--summary", "See audit-report.json; sent state is not delivery or recipient reading",
        "--producer", "ISEE guarded-mail reference", "--producer-version", "1", "--identity", "reference:independent-audit",
        "--invocation-id", request_id, "--method", "independent-target-correlation", "--method-version", "1",
        "--environment", authority["scope"], "--target", snapshot["request"]["sender"],
        "--correlation", "operation_id=" + request_id,
        "--correlation", "manifest_fingerprint=" + authority["manifest_fingerprint"],
        "--artifact", str(report), "--artifact-role", "report", "--artifact-root", str(root),
        "--output", str(evidence), *sources,
    ], cwd=root)
    verification = cli.run_json("aerp", ["verify", str(evidence), "--artifact-root", str(root)], cwd=root)
    require(verification.get("valid") is True, "AERP evidence verification failed")
    record = cli.read_json(evidence)
    for kind, field, expected in (("intent", "decision_bindings", authority["decision_bindings"]),
                                  ("structure", "structure_bindings", authority["structure_bindings"])):
        require({cli.binding_key(item, kind) for item in record[field]} == {cli.binding_key(item, kind) for item in expected},
                "evidence is bound to different governance versions")
    return evidence
