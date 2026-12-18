"""Exercise native consumers and retain synthetic, independently checked evidence."""

import argparse
import hashlib
import json
import os
import secrets
import selectors
import subprocess
import sys
import time
import uuid
from contextlib import ExitStack
from pathlib import Path

from isee import cli
from isee.consumer_contracts import Authority, load
from isee.consumer_runtime import Artifacts, Controller, stamp
from isee.consumer_store import VerificationError, canonical, digest, require, verify_export
from .api import ApiClient, running
from .fixtures import ACTION, SCOPE, prepare


class Worker:
    def __init__(self, kind, root):
        self.root, self.kind = Path(root), kind
        repository = Path(__file__).resolve().parents[2]
        env = dict(os.environ)
        env["PYTHONPATH"] = str(repository / "src") + os.pathsep + env.get("PYTHONPATH", "")
        self.process = subprocess.Popen([sys.executable, "-m", "examples.consumer_verification.worker",
            "--kind", kind, "--state", str(root)], cwd=repository, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            self.identity = self.read()
        except Exception:
            self.close()
            raise

    def read(self):
        with selectors.DefaultSelector() as selector:
            selector.register(self.process.stdout, selectors.EVENT_READ)
            require(selector.select(timeout=20), "native consumer did not respond")
        line = self.process.stdout.readline()
        require(bool(line), "native consumer stopped unexpectedly")
        response = json.loads(line)
        if "error" in response:
            raise VerificationError(response["error"])
        return response.get("result", response)

    def call(self, operation, **arguments):
        self.process.stdin.write(canonical({"operation": operation, "arguments": arguments}) + "\n")
        self.process.stdin.flush()
        return self.read()

    def close(self):
        if self.process.poll() is None:
            try:
                self.call("stop")
            except Exception:
                self.process.terminate()
        try:
            self.process.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.communicate()


def capture(controller, token, repository, output, epoch, status):
    root, output = Path(repository).resolve(), Path(output).resolve()
    require(output.is_relative_to(root), "evidence must be within its repository artifact root")
    output.mkdir(parents=True, exist_ok=False)
    status = controller.call(token, "assess", {"epoch": epoch, "phase": status["phase"]})
    exported = controller.call(token, "export", {})
    verify_export(exported, exported["tip"])
    report = output / "consumer-journal.json"
    cli.atomic_write_json(report, exported)
    (output / "checkpoint.txt").write_text(exported["tip"] + "\n")
    activation = next(item["value"] for item in exported["objects"] if item["kind"] == "epoch" and item["id"] == str(epoch))
    basis = activation["authority"]
    manifest = {"intent_bindings": basis["decision_bindings"], "structure_bindings": basis["structure_bindings"]}
    evidence = output / "evidence.json"
    cli.run_json("aerp", ["new", "--type", "outcome", "--subject", "consumer " + status["phase"] + " verification",
        "--claim", "Independent native observations assessed against the declared consumer contract",
        "--summary", "Bounded synthetic cases, not production identity assurance or legal compliance",
        "--result", "succeeded" if status["passed"] else "inconclusive", "--producer", "ISEE consumer reference",
        "--producer-version", "1", "--identity", "reference:observer", "--method", "native-consumer-verification",
        "--method-version", "1", "--environment", SCOPE, "--target", activation["profile"]["contract"]["contract_id"],
        "--correlation", "activation_id=" + str(epoch), "--correlation", "phase=" + status["phase"],
        "--correlation", "assessment_id=" + status["assessment_id"],
        "--correlation", "manifest_fingerprint=" + basis["manifest_fingerprint"],
        "--artifact", str(report), "--artifact-role", "report", "--artifact-root", str(root), "--output", str(evidence),
        *cli.evidence_sources(manifest, basis["sources"], root)], cwd=root)
    require(cli.run_json("aerp", ["verify", str(evidence), "--artifact-root", str(root)], cwd=root).get("valid"), "AERP evidence failed verification")
    record = cli.read_json(evidence)
    for kind, field in (("intent", "decision_bindings"), ("structure", "structure_bindings")):
        require({cli.binding_key(item, kind) for item in record[field]} == {cli.binding_key(item, kind) for item in basis[field]}, "AERP bindings differ")
    return {"record": str(evidence), "journal": str(report), "checkpoint": exported["tip"]}


def run_demo(output):
    output = Path(output).resolve()
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    database, artifacts = output / "controller.sqlite", Artifacts(output / "observations")
    root = prepare(output / "governance", database, artifacts.root)
    validated = load(root, root / "consumer-contract.json")
    authority = Authority(root, ACTION, SCOPE)
    tokens, credentials = {}, {}

    def enroll(name, role, **binding):
        token = secrets.token_urlsafe(32)
        tokens[name] = token
        credentials[token] = {"subject": name, "role": role, **binding}
        return token

    for name, role in {"owner": "controller", "observer": "observer", "agent": "executor"}.items():
        enroll(name, role)

    with ExitStack() as cleanup:
        workers = {}
        for kind in ("python", "sqlite"):
            worker = Worker(kind, output / (kind + "-consumer"))
            cleanup.callback(worker.close)
            workers[kind] = worker
            enroll(kind + "-consumer", "consumer", consumer=kind + "-export", instance=worker.identity["instance_id"])
            credentials[tokens[kind + "-consumer"]]["subject"] = kind + "-workload"
        instances = {kind + "-export": worker.identity for kind, worker in workers.items()}
        controller = Controller(database, validated, authority, credentials, artifacts,
                                effect_authorization=authority.effect, artifact_loader=authority.artifact)
        cleanup.callback(controller.store.close)
        url = cleanup.enter_context(running(controller))
        clients = {name: ApiClient(url, token) for name, token in tokens.items()}
        for kind, worker in workers.items():
            worker.call("connect", value={"url": url, "consumer_token": tokens[kind + "-consumer"],
                "executors": {"agent": hashlib.sha256(tokens["agent"].encode()).hexdigest()}})
        epoch = clients["owner"].call("activate", expected_epoch=0, instances=instances, reason="synthetic bounded export policy")["epoch"]
        workers["python"].call("sync")
        workers["sqlite"].call("sync", stale=True)

        def probes(kind, phase):
            for probe in validated["contract"]["probes"]:
                if probe["phase"] != phase:
                    continue
                challenge = clients["observer"].call("request_probe", epoch=epoch, consumer=kind + "-export", probe_id=probe["probe_id"])
                case = cli.read_json(root / probe["artifact_ref"])
                try:
                    observed = workers[kind].call("probe", case=case)
                except VerificationError:
                    observed = {"result": "unobservable", "version_digest": None, "runtime": None, "measurement": {"readback": "unavailable"}}
                clients["observer"].call("observe", challenge_id=challenge["challenge_id"], result=observed["result"],
                    version_digest=observed["version_digest"], captured_at=stamp(time.time()), runtime=observed["runtime"], measurement=observed["measurement"])

        for kind in workers:
            probes(kind, "activate")
        mismatch = clients["observer"].call("status")
        require(mismatch["consumers"][1]["state"] == "mismatch", "native SQLite stale behavior was not detected")
        old_delivery = next(item["value"] for item in controller.call(tokens["observer"], "export", {})["objects"]
                            if item["kind"] == "outbox" and item["value"]["consumer"] == "sqlite-export")
        workers["sqlite"].call("apply", delivery={**old_delivery, "delivery_key": str(uuid.uuid4())},
            policy=(root / "policy.json").read_text(), reload=True)
        probes("sqlite", "activate")
        current = clients["observer"].call("status")
        require(current["passed"], "repaired consumers were not verified")

        payload = {"bytes": 2}
        grant = clients["owner"].call("grant", consumer="python-export", grantee="agent", target="python-sandbox",
                                     payload_digest=digest(payload), lifetime_seconds=20)
        changed_blocked = False
        try:
            workers["python"].call("execute", grant_id=grant["grant_id"], executor_token=tokens["agent"], payload={"bytes": 3})
        except VerificationError:
            changed_blocked = True
        effect = workers["python"].call("execute", grant_id=grant["grant_id"], executor_token=tokens["agent"], payload=payload)
        require(changed_blocked and effect["result"] == "allow", "payload-bound native execution failed")
        replay_blocked = False
        try:
            workers["python"].call("execute", grant_id=grant["grant_id"], executor_token=tokens["agent"], payload=payload)
        except VerificationError:
            replay_blocked = True

        environment = dict(os.environ, COPILOT_PROJECT_DIR=str(root))
        process = subprocess.run([sys.executable, "-m", "isee.cli", "run", "--scope", SCOPE, "--action", ACTION],
                                 cwd=root, env=environment, text=True, capture_output=True, timeout=90)
        require(process.returncode == 0 and json.loads(process.stdout)["valid"], "declared live-consumer gate failed: " + process.stderr)

        clients["owner"].call("withdraw", expected_epoch=epoch, reason="synthetic authority withdrawal")
        workers["python"].call("sync")
        metadata = workers["sqlite"].root / "state.json"
        unavailable = metadata.with_name("offline-state.json")
        metadata.rename(unavailable)
        probes("python", "withdraw")
        probes("sqlite", "withdraw")
        unproven = clients["observer"].call("status")
        require(not unproven["passed"] and unproven["consumers"][1]["state"] == "unproven", "offline consumer was falsely verified")
        time.sleep(1.05)
        overdue = clients["observer"].call("status")["consumers"][1]
        require(overdue["overdue"] and overdue["owner_ref"] == "owner", "withdrawal gap was not exposed to the existing monitoring system")
        unavailable.rename(metadata)
        workers["sqlite"].call("sync")
        probes("sqlite", "withdraw")
        withdrawn = clients["observer"].call("status")
        require(withdrawn["passed"], "withdrawal was not independently verified")
        evidence = capture(controller, tokens["observer"], root, root / "evidence/consumer-withdrawal", epoch, withdrawn)
        recovered = clients["owner"].call("activate", expected_epoch=epoch, instances=instances, reason="newly authorized recovery epoch")
        require(not clients["observer"].call("status")["passed"], "recovery reused old observations")
        result = {"synthetic": True, "native_consumers": ["Python file gate", "SQLite CHECK constraint"],
            "stale_behavior_detected": True, "changed_payload_blocked": changed_blocked, "replay_blocked": replay_blocked,
            "withdrawal_unproven_while_unavailable": True, "overdue_withdrawal_reported": True,
            "withdrawal_verified_after_native_readback": True, "recovery_requires_fresh_proof": True,
            "recovery_epoch": recovered["epoch"], "evidence": evidence,
            "assurance": "separate local processes and synthetic roles; not production identity or legal compliance"}
        cli.atomic_write_json(output / "result.json", result)
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, help="New private directory for synthetic state and evidence")
    print(json.dumps(run_demo(parser.parse_args().output), indent=2))


if __name__ == "__main__":
    main()
