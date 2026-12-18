import copy
import hashlib
import secrets
import shutil
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from examples.consumer_verification.fixtures import ACTION, SCOPE, write_artifacts
from examples.consumer_verification.demo import run_demo
from examples.consumer_verification.worker import NativeConsumer
from isee import cli
from isee.consumer_runtime import Artifacts, Controller, stamp
from isee.consumer_store import VerificationError, digest, verify_export


class ConsumerVerificationTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.now = 1800000000.0
        self.validated = write_artifacts(self.root / "governance")
        self.tokens, credentials = {}, {}
        for subject, role in {"owner": "controller", "observer": "observer", "agent": "executor"}.items():
            token = secrets.token_urlsafe(32)
            self.tokens[subject] = token
            credentials[token] = {"subject": subject, "role": role}
        self.instances = {}
        for kind in ("python", "sqlite"):
            consumer, instance = kind + "-export", kind + "-instance-1"
            self.instances[consumer] = {"instance_id": instance, "build_digest": digest(kind)}
            token = secrets.token_urlsafe(32)
            self.tokens[kind] = token
            credentials[token] = {"subject": kind + "-workload", "role": "consumer", "consumer": consumer, "instance": instance}
        self.basis = {"authorized": True, "action": ACTION, "scope": SCOPE, "valid_until": stamp(self.now + 1000),
            "decision_bindings": [{"decision_id": "RULE-001", "record_fingerprint": digest("rule")}],
            "structure_bindings": [{"structure_id": "STR-REFERENCE"}], "manifest_fingerprint": digest("manifest"),
            "artifacts": [{"path": path, "digest": fingerprint} for path, fingerprint in self.validated["artifact_digests"].items()]}
        self.effect_outcome = "PROCEED"

        def effect(consumer, grantee, target, payload_digest):
            return {"authorized": self.effect_outcome == "PROCEED", "outcome": self.effect_outcome, "scope": SCOPE,
                "action": consumer["effect_action"], "consumer": consumer["consumer_id"], "grantee": grantee,
                "target": target, "payload_digest": payload_digest, "decision_bindings": self.basis["decision_bindings"]}

        self.controller = Controller(self.root / "controller.sqlite", self.validated, lambda: copy.deepcopy(self.basis),
            credentials, Artifacts(self.root / "artifacts"), clock=lambda: self.now, effect_authorization=effect)
        self.addCleanup(self.controller.store.close)
        self.epoch = self.call("owner", "activate", expected_epoch=0, instances=self.instances, reason="synthetic activation")["epoch"]

    def call(self, actor, operation, **args):
        return self.controller.call(self.tokens[actor], operation, args)

    def receipt(self, kind, phase="activate", version=None):
        if phase == "activate" and version is None:
            version = self.validated["artifact_digests"]["policy.json"]
        return self.call(kind, "receipt", epoch=self.epoch, phase=phase, receipt_id=str(uuid.uuid4()), version_digest=version)

    def observe(self, kind, probe, result=None, captured_at=None, runtime=None):
        challenge = self.call("observer", "request_probe", epoch=self.epoch, consumer=kind + "-export", probe_id=probe)
        return self.call("observer", "observe", challenge_id=challenge["challenge_id"], result=result or challenge["probe"]["expected_result"],
            version_digest=self.validated["artifact_digests"]["policy.json"] if challenge["phase"] == "activate" else None,
            captured_at=captured_at or stamp(self.now), runtime=runtime or self.instances[kind + "-export"], measurement={"fixture": True})

    def verify_consumer(self, kind, phase="activate"):
        self.receipt(kind, phase)
        return [self.observe(kind, probe) for probe in (["small-export", "large-export"] if phase == "activate" else ["inactive"])]

    def verified(self):
        for kind in ("python", "sqlite"):
            self.verify_consumer(kind)
        self.assertTrue(self.call("observer", "status")["passed"])

    def grant(self, **overrides):
        args = dict(consumer="python-export", grantee="agent", target="python-sandbox", payload_digest=digest({"bytes": 2}), lifetime_seconds=20)
        return self.call("owner", "grant", **{**args, **overrides})

    def consume(self, grant, **changes):
        return self.call("python", "consume", **{**dict(grant_id=grant["grant_id"], executor_ref=grant["grantee"],
            executor_fingerprint=hashlib.sha256(self.tokens[grant["grantee"]].encode()).hexdigest(),
            target=grant["target"], payload_digest=grant["payload_digest"]), **changes})

    def test_receipt_and_positive_case_do_not_prove_complete_behavior(self):
        self.receipt("python")
        self.assertFalse(self.call("observer", "status")["passed"])
        self.observe("python", "small-export")
        self.assertEqual(self.call("observer", "status")["consumers"][0]["state"], "unproven")
        with self.assertRaises(VerificationError):
            self.grant()

    def test_mismatch_requires_new_load_and_all_fresh_probes_without_case_management(self):
        self.verified()
        old_grant = self.grant()
        self.observe("python", "large-export", "allow")
        self.observe("python", "large-export", "deny")
        self.assertEqual(self.call("observer", "status")["consumers"][0]["state"], "mismatch")
        with self.assertRaises(VerificationError):
            self.consume(old_grant)
        self.assertTrue(self.grant(consumer="sqlite-export", target="sqlite-sandbox"))
        self.receipt("python")
        self.observe("python", "large-export")
        self.assertFalse(self.call("observer", "status")["passed"])
        self.observe("python", "small-export")
        self.assertTrue(self.call("observer", "status")["passed"])
        with self.assertRaisesRegex(VerificationError, "reloaded"):
            self.consume(old_grant)
        self.assertTrue(self.consume(self.grant())["authorized"])

    def test_observations_require_independent_identity_fresh_nonce_and_current_load(self):
        self.receipt("python")
        challenge = self.call("observer", "request_probe", epoch=self.epoch, consumer="python-export", probe_id="small-export")
        args = dict(challenge_id=challenge["challenge_id"], result="allow", version_digest=self.validated["artifact_digests"]["policy.json"],
                    captured_at=stamp(self.now), runtime=self.instances["python-export"], measurement={"fixture": True})
        with self.assertRaises(VerificationError):
            self.call("python", "observe", **args)
        with self.assertRaisesRegex(VerificationError, "future"):
            self.call("observer", "observe", **{**args, "captured_at": stamp(self.now + 3)})
        self.call("observer", "observe", **args)
        with self.assertRaisesRegex(VerificationError, "replayed"):
            self.call("observer", "observe", **args)
        challenge = self.call("observer", "request_probe", epoch=self.epoch, consumer="python-export", probe_id="large-export")
        self.receipt("python")
        with self.assertRaisesRegex(VerificationError, "reloaded"):
            self.call("observer", "observe", **{**args, "challenge_id": challenge["challenge_id"]})

    def test_wrong_runtime_build_is_a_mismatch_not_a_valid_receipt(self):
        self.receipt("python")
        runtime = {**self.instances["python-export"], "build_digest": digest("old build")}
        self.observe("python", "small-export", runtime=runtime)
        self.assertEqual(self.call("observer", "status")["consumers"][0]["state"], "mismatch")

    def test_new_epoch_cannot_reuse_old_proof_or_grants(self):
        self.verified()
        grant = self.grant()
        newer = self.call("owner", "activate", expected_epoch=self.epoch, instances=self.instances, reason="new build")
        self.assertEqual(newer["epoch"], self.epoch + 1)
        self.assertFalse(self.call("observer", "status")["passed"])
        with self.assertRaisesRegex(VerificationError, "changed"):
            self.call("owner", "activate", expected_epoch=self.epoch, instances=self.instances, reason="racing publication")
        with self.assertRaisesRegex(VerificationError, "replaced"):
            self.consume(grant)

    def test_stale_proof_stops_current_effects_without_erasing_history(self):
        self.verified()
        original = self.call("observer", "export")
        self.now += 301
        self.assertFalse(self.call("observer", "status")["passed"])
        self.assertTrue(verify_export(original, original["tip"])["valid"])
        with self.assertRaises(VerificationError):
            self.grant()

    def test_expiry_stops_grants_and_consumer_poll_queues_withdrawal(self):
        self.verified()
        grant = self.grant(lifetime_seconds=1)
        self.now += 1
        with self.assertRaisesRegex(VerificationError, "expired"):
            self.consume(grant)
        self.basis["valid_until"] = stamp(self.now)
        with self.assertRaisesRegex(VerificationError, "authority"):
            self.grant()
        deliveries = self.call("python", "deliveries")
        self.assertEqual([item["phase"] for item in deliveries], ["withdraw"])
        self.assertEqual(self.call("observer", "status")["desired"], "withdraw")

    def test_withdrawal_requires_observed_safe_state_even_after_receipts(self):
        self.verified()
        grant = self.grant()
        self.call("owner", "withdraw", expected_epoch=self.epoch, reason="exception ended")
        with self.assertRaisesRegex(VerificationError, "withdrawn"):
            self.consume(grant)
        for kind in ("python", "sqlite"):
            self.receipt(kind, "withdraw")
        self.assertFalse(self.call("observer", "status")["passed"])
        self.observe("python", "inactive")
        self.observe("sqlite", "inactive", "unobservable")
        self.now += 2
        status = self.call("observer", "status")
        self.assertEqual(status["consumers"][1]["state"], "unproven")
        self.assertTrue(status["consumers"][1]["overdue"])
        self.assertEqual(status["consumers"][1]["owner_ref"], "owner")
        self.observe("sqlite", "inactive")
        status = self.call("observer", "status")
        self.assertTrue(status["passed"])
        self.assertFalse(any(row["verification_ready"] for row in status["consumers"]))

    def test_grants_are_single_use_and_bound_to_actor_target_and_payload(self):
        self.verified()
        grant = self.grant()
        for changes in ({"payload_digest": digest("changed")}, {"target": "elsewhere"}, {"executor_ref": "other"}, {"executor_fingerprint": "0" * 64}):
            with self.subTest(changes=changes), self.assertRaises(VerificationError):
                self.consume(grant, **changes)
        with self.assertRaisesRegex(VerificationError, "target identity"):
            self.call("sqlite", "consume", grant_id=grant["grant_id"], executor_ref="agent",
                executor_fingerprint=hashlib.sha256(self.tokens["agent"].encode()).hexdigest(), target=grant["target"], payload_digest=grant["payload_digest"])
        self.assertTrue(self.consume(grant)["authorized"])
        with self.assertRaisesRegex(VerificationError, "already used"):
            self.consume(grant)

    def test_management_authority_cannot_promote_a_forbidden_or_unapproved_effect(self):
        self.verified()
        existing = self.grant()
        for outcome in ("NEVER", "ALWAYS_ASK", "UNRESOLVED"):
            with self.subTest(outcome=outcome):
                self.effect_outcome = outcome
                with self.assertRaisesRegex(VerificationError, "effect is not independently authorized"):
                    self.grant()
                with self.assertRaisesRegex(VerificationError, "effect is not independently authorized"):
                    self.consume(existing)
        status = self.call("observer", "status")
        self.assertTrue(status["management_authority_current"])
        self.assertTrue(all(row["verification_ready"] for row in status["consumers"]))
        self.assertIn("not permission", status["effect_authorization"])

    def test_expired_or_revoked_executor_credentials_cannot_issue_or_use_grants(self):
        self.verified()
        for _hashed, principal in self.controller.credentials:
            if principal["subject"] == "agent":
                principal["expires_at"] = stamp(self.now + 1)
        grant = self.grant()
        self.assertEqual(grant["expires_at"], stamp(self.now + 1))
        saved = self.controller.credentials
        self.controller.credentials = [(hashed, principal) for hashed, principal in saved if principal["subject"] != "agent"]
        with self.assertRaisesRegex(VerificationError, "no longer enrolled"):
            self.consume(grant)
        self.controller.credentials = saved
        self.now += 1
        with self.assertRaises(VerificationError):
            self.consume(grant)
        with self.assertRaises(VerificationError):
            self.grant()

    def test_stop_revokes_an_unused_grant_but_cannot_recall_an_effect(self):
        self.verified()
        grant = self.grant()
        self.call("agent", "revoke_grant", grant_id=grant["grant_id"], reason="user stopped this operation")
        with self.assertRaisesRegex(VerificationError, "revoked"):
            self.consume(grant)
        fresh = self.grant()
        self.consume(fresh)
        with self.assertRaisesRegex(VerificationError, "cancellation cannot be promised"):
            self.call("owner", "revoke_grant", grant_id=fresh["grant_id"], reason="too late")

    def test_denial_notice_routes_to_owner_without_starting_a_case_workflow(self):
        with self.assertRaises(VerificationError) as rejected:
            self.grant()
        notice = rejected.exception.notice
        self.assertFalse(notice["granted"])
        self.assertEqual(notice["owner_ref"], "owner")
        self.assertEqual(notice["contract_fingerprint"], self.validated["contract_fingerprint"])
        with self.assertRaises(VerificationError) as unknown:
            self.controller.call("unknown credential", "status", {})
        self.assertFalse(hasattr(unknown.exception, "notice"))

    def test_historical_assessment_does_not_use_later_loads_or_authorize_effects(self):
        self.verified()
        before = stamp(self.now)
        self.now += 10
        self.receipt("python")
        self.assertFalse(self.call("observer", "status")["passed"])
        historic = self.call("observer", "status", as_of=before)
        self.assertTrue(historic["passed"])
        self.assertFalse(any(row["verification_ready"] for row in historic["consumers"]))

    def test_inventory_and_capability_cannot_be_weakened(self):
        with self.assertRaisesRegex(VerificationError, "complete"):
            self.call("owner", "activate", expected_epoch=self.epoch, instances={"python-export": self.instances["python-export"]}, reason="drop failed consumer")
        self.verified()
        self.basis["artifacts"][0]["digest"] = digest("changed policy")
        with self.assertRaisesRegex(VerificationError, "authority"):
            self.grant()
        with self.assertRaisesRegex(VerificationError, "capability"):
            Controller(self.root / "unsupported.sqlite", {"valid": True}, lambda: {}, {}, self.controller.artifacts)

    def test_authority_outage_contains_effects_without_claiming_misconduct(self):
        self.verified()
        self.basis["authorized"] = False
        with self.assertRaises(VerificationError):
            self.grant()
        status = self.call("observer", "refresh")
        self.assertEqual(status["desired"], "withdraw")
        self.assertTrue(all(row["state"] == "unproven" for row in status["consumers"]))

    def test_an_older_validator_cannot_silently_admit_removed_obligations(self):
        legacy = copy.deepcopy(self.validated)
        legacy["contract"]["max_delegation_depth"] = 1
        legacy["contract_fingerprint"] = digest(legacy["contract"])
        with self.assertRaisesRegex(VerificationError, "unsupported consumer contract"):
            Controller(self.root / "legacy.sqlite", legacy, lambda: self.basis, {}, self.controller.artifacts)

    def test_history_integrity_and_missing_artifacts_are_separate_from_live_assurance(self):
        records = self.verify_consumer("python")
        report = self.call("observer", "export")
        changed = copy.deepcopy(report)
        changed["events"].pop()
        with self.assertRaisesRegex(VerificationError, "checkpoint"):
            verify_export(changed, report["tip"])
        changed = copy.deepcopy(report)
        changed["objects"][0]["value"] = {}
        with self.assertRaisesRegex(VerificationError, "state"):
            verify_export(changed, report["tip"])
        reference = records[0]["artifact_ref"]
        self.controller.artifacts.path(reference).unlink()
        self.assertFalse(self.call("observer", "status")["consumers"][0]["verification_ready"])
        retained = self.call("observer", "export")
        self.assertIn(reference, verify_export(retained, retained["tip"])["artifacts_unavailable"])
        self.assertTrue(verify_export(report, report["tip"])["valid"])


class NativeWithdrawalTest(unittest.TestCase):
    def test_withdrawal_restores_a_declared_floor_in_both_native_engines(self):
        with tempfile.TemporaryDirectory() as directory, patch("examples.consumer_verification.worker.ApiClient"):
            for kind in ("python", "sqlite"):
                with self.subTest(kind=kind):
                    native = NativeConsumer(kind, Path(directory) / kind)
                    try:
                        native.connect({"url": "http://127.0.0.1", "consumer_token": "fixture", "executors": {}})
                        for phase, limit, expected in (("activate", 8, "allow"), ("withdraw", 4, "deny")):
                            policy = '{"maximum_bytes":' + str(limit) + '}'
                            native.apply({"epoch": 1, "phase": phase, "delivery_key": str(uuid.uuid4()),
                                "version_digest": "sha256:" + hashlib.sha256(policy.encode()).hexdigest()}, policy)
                            self.assertEqual(native.probe({"bytes": 6})["result"], expected)
                            self.assertEqual(native.probe({"bytes": 2})["result"], "allow")
                    finally:
                        native.database.close()


def profile_tools_available():
    if not all(shutil.which(name) for name in ("adrp", "asrp", "aerp")):
        return False
    process = subprocess.run(["asrp", "capabilities"], text=True, capture_output=True, timeout=10)
    return process.returncode == 0 and "isee-consumer-verification/v1" in process.stdout


@unittest.skipUnless(profile_tools_available(), "updated ASRP and the profile CLIs are required")
class NativeConsumerIntegrationTest(unittest.TestCase):
    def test_native_consumers_catch_stale_behavior_and_prove_withdrawal(self):
        with tempfile.TemporaryDirectory() as directory:
            result = run_demo(Path(directory) / "reference")
            self.assertTrue(result["stale_behavior_detected"])
            self.assertTrue(result["withdrawal_unproven_while_unavailable"])
            self.assertTrue(result["withdrawal_verified_after_native_readback"])
            self.assertTrue(result["recovery_requires_fresh_proof"])
            self.assertTrue(result["overdue_withdrawal_reported"])
            exported = cli.read_json(Path(result["evidence"]["journal"]))
            self.assertTrue(verify_export(exported, result["evidence"]["checkpoint"])["valid"])


if __name__ == "__main__":
    unittest.main()
