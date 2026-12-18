"""Delegate consumer-contract validation to ASRP; retain ISEE's existing authority checks."""

from pathlib import Path

from . import cli
from .consumer_store import digest, require

PROFILE = "isee-consumer-verification/v1"


def load(root, path):
    root, path = Path(root).resolve(), Path(path).resolve()
    require(path.is_relative_to(root), "contract is outside the governed repository")
    result = cli.run_json("asrp", ["validate-consumer-contract", str(path),
        "--manifest", str(root / ".github/isee/execution-manifest.json"),
        "--structures", str(root / ".github/structures"), "--artifact-root", str(root)], cwd=root)
    require(result.get("valid") is True and result.get("schema_version") == PROFILE, "ASRP consumer-profile capability is unavailable")
    require(result.get("contract_fingerprint") == digest(result.get("contract")), "contract fingerprint mismatch")
    return result


class Authority:
    def __init__(self, repository, action, scope):
        self.root, self.action, self.scope = Path(repository).resolve(), action, scope

    def __call__(self):
        status = cli.governance_status(self.root)
        require(status.get("authorized") is True, "ISEE management plan is not currently authorized")
        require((status.get("action"), status.get("scope")) == (self.action, self.scope), "management action or scope changed")
        preflight = cli.read_json(self.root / ".github/isee/preflight.json")
        manifest = cli.read_json(self.root / ".github/isee/execution-manifest.json")
        cli.verify_check_inputs(self.root, preflight, manifest)
        return {"authorized": True, "action": self.action, "scope": self.scope, "valid_until": status["valid_until"],
                "preflight_digest": digest(preflight), "manifest_fingerprint": status["manifest_fingerprint"],
                "decision_bindings": manifest["intent_bindings"], "structure_bindings": manifest["structure_bindings"],
                "sources": preflight["sources"], "artifacts": manifest["artifacts"]}

    def artifact(self, reference):
        path = (self.root / reference).resolve()
        require(path.is_relative_to(self.root) and path.is_file(), "control artifact is outside the authorized repository")
        require(path.stat().st_size <= 64000, "control artifact is too large for reference delivery")
        return path.read_bytes()

    def effect(self, consumer, grantee, target, payload_digest):
        basis = self()
        answer = cli.run_json("adrp", ["autonomy", str(self.root / ".github/decisions"), "--scope", self.scope,
                                      "--action", consumer["effect_action"]], cwd=self.root)
        require(answer.get("outcome") == "PROCEED" and not answer.get("resolution_errors"),
                "the effect needs its own PROCEED decision; management permission or a controller token is not effect approval")
        matches = answer.get("matches", {}).get("proceed", [])
        fields = ("decision_id", "record_id", "record_fingerprint")
        expected = {tuple(item[field] for field in fields) for item in matches}
        bindings = [item for item in basis["decision_bindings"] if tuple(item[field] for field in fields) in expected]
        require(expected and len(bindings) == len(expected), "effect authority is outside the current bound decision set")
        return {"authorized": True, "outcome": "PROCEED", "scope": self.scope, "action": consumer["effect_action"],
                "consumer": consumer["consumer_id"], "grantee": grantee, "target": target,
                "payload_digest": payload_digest, "decision_bindings": bindings}
