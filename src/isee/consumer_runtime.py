"""Bounded consumer verification; identity, incident handling and storage are platform concerns."""

from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import inspect
import json
import re
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .consumer_store import Store, VerificationError, canonical, digest, key, require, verify_export

PROFILE = "isee-consumer-verification/v1"


def stamp(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat().replace("+00:00", "Z")


def moment(value):
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        require(parsed.tzinfo is not None, "timestamps require a timezone")
        return parsed.timestamp()
    except (ValueError, TypeError, AttributeError, OverflowError) as exc:
        raise VerificationError("invalid timestamp") from exc


def label(value):
    require(isinstance(value, str) and 0 < len(value) <= 500, "invalid reference or reason")
    return value


class Artifacts:
    def __init__(self, root, *, readonly=False):
        require(not Path(root).is_symlink(), "artifact root must not be a symlink")
        self.root = Path(root).resolve()
        if readonly:
            require(self.root.is_dir(), "artifact root is unavailable")
        else:
            self.root.mkdir(mode=0o700, parents=True, exist_ok=True)

    def path(self, reference):
        require(self.root.resolve() == self.root, "artifact root changed")
        prefix = "urn:isee:consumer-observation:"
        require(isinstance(reference, str) and reference.startswith(prefix), "unknown artifact reference")
        try:
            identity = str(uuid.UUID(reference[len(prefix):]))
        except ValueError as exc:
            raise VerificationError("invalid artifact identity") from exc
        path = self.root / (identity + ".json")
        require(not path.is_symlink(), "artifact must not be a symlink")
        return path

    def write(self, value):
        reference = "urn:isee:consumer-observation:" + str(uuid.uuid4())
        data = canonical(value).encode()
        require(len(data) <= 64000, "observation is too large")
        with self.path(reference).open("xb") as stream:
            stream.write(data)
        self.path(reference).chmod(0o600)
        return reference, "sha256:" + hashlib.sha256(data).hexdigest()

    def read(self, reference, expected):
        raw = self.path(reference).read_bytes()
        require(len(raw) <= 64000 and "sha256:" + hashlib.sha256(raw).hexdigest() == expected, "observation artifact changed")
        return json.loads(raw)


class Controller:
    def __init__(self, database, validated, authorization, credentials, artifacts, *,
                 clock=time.time, effect_authorization=None, artifact_loader=None, readonly=False):
        require(validated.get("valid") is True and validated.get("schema_version") == PROFILE,
                "ASRP consumer-verification capability is required")
        require(validated.get("contract_fingerprint") == digest(validated.get("contract")), "profile fingerprint mismatch")
        require(isinstance(validated.get("contract"), dict) and set(validated["contract"]) == {
            "schema_version", "contract_id", "scope", "gate_id", "owner_ref", "observer_refs", "consumers", "probes", "timing"},
            "unsupported consumer contract; update both ISEE and ASRP")
        self.validated, self.contract = copy.deepcopy(validated), copy.deepcopy(validated["contract"])
        self.authorization, self.clock, self.artifacts = authorization, clock, artifacts
        self.effect_authorization, self.artifact_loader = effect_authorization, artifact_loader
        self.credentials = []
        seen = set()
        for token, principal in credentials.items():
            require(isinstance(token, str) and len(token) >= 32, "use separate random credentials")
            require(isinstance(principal, dict) and {"subject", "role"} <= principal.keys(), "invalid principal")
            require(set(principal) <= {"subject", "role", "consumer", "instance", "expires_at"}, "unknown principal fields")
            if principal["role"] in {"controller", "observer"}:
                self._role(principal, principal["role"])
            elif principal["role"] == "consumer":
                consumer = next((item for item in self.contract["consumers"] if item["consumer_id"] == principal.get("consumer")), None)
                require(consumer and principal["subject"] == consumer["identity_ref"] and principal.get("instance"), "unknown workload identity")
            elif principal["role"] == "executor":
                require(any(principal["subject"] in item["executor_refs"] for item in self.contract["consumers"]), "unknown executor")
            else:
                raise VerificationError("unsupported principal role")
            identity = (principal["subject"], principal["role"], principal.get("consumer"), principal.get("instance"))
            require(identity not in seen, "duplicate credential binding")
            seen.add(identity)
            self.credentials.append((hashlib.sha256(token.encode()).digest(), copy.deepcopy(principal)))
        self.store = Store(database, readonly=readonly)

    def call(self, token, operation, arguments):
        require(isinstance(token, str) and isinstance(arguments, dict), "invalid request")
        fingerprint = hashlib.sha256(token.encode()).digest()
        actor = next((principal for stored, principal in self.credentials if hmac.compare_digest(stored, fingerprint)), None)
        require(actor is not None, "credential not authorized")
        require(actor.get("expires_at") is None or self.clock() < moment(actor["expires_at"]), "credential expired")
        operations = {"activate": self.activate, "withdraw": self.withdraw, "deliveries": self.deliveries, "receipt": self.receipt,
            "request_probe": self.request_probe, "observe": self.observe, "grant": self.grant, "consume": self.consume,
            "revoke_grant": self.revoke_grant, "status": self.status, "assess": self.assess, "refresh": self.refresh, "export": self.export}
        require(operation in operations, "unknown consumer operation")
        try:
            inspect.signature(operations[operation]).bind(actor, **arguments)
        except TypeError as exc:
            raise VerificationError("unexpected or missing operation arguments") from exc
        try:
            return operations[operation](actor, **arguments)
        except VerificationError as exc:
            exc.notice = {"schema_version": "isee-consumer-notice/v1", "granted": False, "operation": operation,
                "reason": str(exc), "contract_id": self.contract["contract_id"],
                "contract_fingerprint": self.validated["contract_fingerprint"], "scope": self.contract["scope"],
                "owner_ref": self.contract["owner_ref"], "as_of": stamp(self.clock())}
            if not self.store.readonly:
                with self.store.transaction(write=True) as db:
                    self._save(db, actor, "execution.denied", [("notice", str(uuid.uuid4()), exc.notice)])
            raise

    def _role(self, actor, role, contract=None):
        contract = contract or self.contract
        require(actor.get("role") == role, "role not authorized")
        if role == "controller":
            require(actor["subject"] == contract["owner_ref"], "principal lacks the declared role")
        if role == "observer":
            require(actor["subject"] in contract["observer_refs"], "observer has no standing for this contract")

    def _authority(self):
        try:
            basis = self.authorization()
            require(basis.get("authorized") is True and basis.get("scope") == self.contract["scope"], "authority unavailable")
            require(basis.get("decision_bindings") and basis.get("structure_bindings"), "authority has no bindings")
            require(basis.get("valid_until") is not None, "consumer profile requires bounded policy validity")
            require(self.clock() < moment(basis["valid_until"]), "authority expired")
            actual = {item["path"]: item["digest"] for item in basis["artifacts"]}
            require(all(actual.get(path) == fingerprint for path, fingerprint in self.validated["artifact_digests"].items()), "contract/artifacts changed")
            return copy.deepcopy(basis)
        except Exception as exc:
            raise VerificationError("authority unavailable, expired or changed") from exc

    def _executor(self, subject, fingerprint=None):
        principal = next((item for hashed, item in self.credentials if item["role"] == "executor" and item["subject"] == subject
                          and (fingerprint is None or hmac.compare_digest(hashed.hex(), fingerprint))), None)
        require(principal is not None, "executor identity or credential is no longer enrolled")
        if principal.get("expires_at"):
            require(self.clock() < moment(principal["expires_at"]), "executor credential expired")
        return principal

    def _effect_basis(self, consumer, grantee, target, payload_digest):
        require(self.effect_authorization is not None, "independent effect authorization is required")
        try:
            basis = self.effect_authorization(consumer, grantee, target, payload_digest)
            require(basis.get("authorized") is True and basis.get("outcome") == "PROCEED", "effect is not permitted")
            require((basis["scope"], basis["action"], basis["consumer"], basis["grantee"], basis["target"], basis["payload_digest"])
                    == (self.contract["scope"], consumer["effect_action"], consumer["consumer_id"], grantee, target, payload_digest),
                    "effect authority scope differs")
            require(basis.get("decision_bindings"), "effect permission has no decision bindings")
            return basis
        except Exception as exc:
            raise VerificationError("effect is not independently authorized; NEVER, ALWAYS_ASK and UNRESOLVED cannot be promoted by controller access") from exc

    def _epoch(self, db, epoch=None):
        if epoch is None:
            epoch = self.store.get(db, "head", "current", {}).get("epoch")
        result = self.store.get(db, "epoch", str(epoch))
        require(result is not None, "unknown activation")
        require(set(result["profile"]["contract"]) == set(self.contract), "unsupported recorded consumer contract; use fresh reference state")
        return result

    @staticmethod
    def _consumer(epoch, consumer):
        selected = next((item for item in epoch["profile"]["contract"]["consumers"] if item["consumer_id"] == consumer), None)
        require(selected is not None, "consumer is outside the frozen inventory")
        return selected

    @staticmethod
    def _phase(epoch):
        return "withdraw" if epoch["withdrawn_at"] is not None else "activate"

    @staticmethod
    def _expected(epoch, consumer, phase):
        reference = consumer["activation_artifact_ref"] if phase == "activate" else consumer["withdrawal_artifact_ref"]
        return epoch["profile"]["artifact_digests"][reference] if reference else None

    def _matches(self, item, epoch, consumer, probe):
        return (item["instance"] == epoch["instances"][consumer["consumer_id"]]
                and item["result"] == probe["expected_result"]
                and item["version_digest"] == self._expected(epoch, consumer, probe["phase"]))

    def _save(self, db, actor, event, changes):
        return self.store.commit(db, actor["subject"], event, stamp(self.clock()), changes)

    def activate(self, actor, expected_epoch, instances, reason):
        self._role(actor, "controller")
        label(reason)
        require(type(expected_epoch) is int and expected_epoch >= 0 and isinstance(instances, dict), "invalid activation")
        require(set(instances) == {item["consumer_id"] for item in self.contract["consumers"]}, "activation must cover the complete declared inventory")
        for instance in instances.values():
            require(isinstance(instance, dict) and set(instance) == {"instance_id", "build_digest"}, "invalid instance binding")
            label(instance["instance_id"])
            require(re.fullmatch(r"sha256:[0-9a-f]{64}", instance["build_digest"] or ""), "invalid build digest")
        with self.store.transaction(write=True) as db:
            head = self.store.get(db, "head", "current", {"epoch": 0})
            require(head["epoch"] == expected_epoch, "activation changed; reread before retrying")
            basis = self._authority()
            changes = []
            if expected_epoch:
                previous = self._epoch(db, expected_epoch)
                if previous["withdrawn_at"] is None:
                    previous.update(withdrawn_at=stamp(self.clock()), withdrawal_reason="superseded by an authorized new activation")
                    changes.extend([("epoch", str(expected_epoch), previous), *self._dispatch(previous, "withdraw")])
            packages = {}
            if self.artifact_loader:
                refs = {item[field] for item in self.contract["consumers"]
                        for field in ("activation_artifact_ref", "withdrawal_artifact_ref") if item[field]}
                total = 0
                for reference in refs:
                    raw = self.artifact_loader(reference)
                    total += len(raw)
                    require(len(raw) <= 64000 and total <= 512000, "control packages exceed reference limits")
                    require("sha256:" + hashlib.sha256(raw).hexdigest() == self.validated["artifact_digests"][reference], "control package changed")
                    packages[reference] = base64.b64encode(raw).decode()
            epoch = expected_epoch + 1
            record = {"epoch": epoch, "profile": self.validated, "authority": basis, "authority_digest": digest(basis),
                      "activated_at": stamp(self.clock()), "withdrawn_at": None, "instances": instances, "reason": reason, "packages": packages}
            changes.extend([("epoch", str(epoch), record), ("head", "current", {"epoch": epoch}), *self._dispatch(record, "activate")])
            self._save(db, actor, "activation.requested", changes)
        return {"epoch": epoch, "desired": "active", "verification": "pending"}

    def _dispatch(self, epoch, phase):
        return [("outbox", key(epoch["epoch"], consumer["consumer_id"], phase), {
            "delivery_key": key(epoch["epoch"], consumer["consumer_id"], phase),
            "epoch": epoch["epoch"], "consumer": consumer["consumer_id"], "phase": phase,
            "instance": epoch["instances"][consumer["consumer_id"]],
            "version_digest": self._expected(epoch, consumer, phase), "acknowledged": False})
            for consumer in epoch["profile"]["contract"]["consumers"]]

    def withdraw(self, actor, expected_epoch, reason):
        self._role(actor, "controller")
        label(reason)
        with self.store.transaction(write=True) as db:
            epoch = self._epoch(db)
            require(type(expected_epoch) is int and epoch["epoch"] == expected_epoch, "activation changed")
            if epoch["withdrawn_at"] is None:
                epoch.update(withdrawn_at=stamp(self.clock()), withdrawal_reason=reason)
                self._save(db, actor, "withdrawal.requested", [("epoch", str(expected_epoch), epoch), *self._dispatch(epoch, "withdraw")])
        return {"epoch": expected_epoch, "new_grants": "denied", "withdrawal": "unproven until independently observed"}

    def refresh(self, actor):
        require(actor["role"] in {"controller", "observer", "consumer"}, "refresh role not authorized")
        with self.store.transaction(write=True) as db:
            current = self._epoch(db)
            try:
                live = digest(self._authority()) == current["authority_digest"]
            except VerificationError:
                live = False
            if not live and current["withdrawn_at"] is None:
                current.update(withdrawn_at=stamp(self.clock()), withdrawal_reason="authority unavailable, expired or changed")
                self._save(db, actor, "effects.held", [("epoch", str(current["epoch"]), current), *self._dispatch(current, "withdraw")])
        return self.status(actor)

    def deliveries(self, actor):
        self._role(actor, "consumer")
        self.refresh(actor)
        with self.store.transaction() as db:
            head = self._epoch(db)
            pending = []
            for delivery in self.store.all(db, "outbox"):
                if delivery["consumer"] != actor.get("consumer") or delivery["acknowledged"]:
                    continue
                activation = self._epoch(db, delivery["epoch"])
                consumer = self._consumer(activation, actor["consumer"])
                if actor["subject"] != consumer["identity_ref"] or actor.get("instance") != delivery["instance"]["instance_id"]:
                    continue
                if delivery["phase"] != self._phase(activation):
                    continue
                if delivery["phase"] == "activate":
                    try:
                        if activation["epoch"] != head["epoch"] or digest(self._authority()) != activation["authority_digest"]:
                            continue
                    except VerificationError:
                        continue
                reference = consumer["activation_artifact_ref"] if delivery["phase"] == "activate" else consumer["withdrawal_artifact_ref"]
                pending.append({**delivery, "package_base64": activation["packages"].get(reference) if reference else None})
            return sorted(pending, key=lambda item: (item["epoch"], item["phase"] == "withdraw"))

    def receipt(self, actor, epoch, phase, receipt_id, version_digest):
        self._role(actor, "consumer")
        label(receipt_id)
        with self.store.transaction(write=True) as db:
            activation = self._epoch(db, epoch)
            consumer = self._consumer(activation, actor.get("consumer"))
            require(actor["subject"] == consumer["identity_ref"] and actor.get("instance") == activation["instances"][actor["consumer"]]["instance_id"],
                    "consumer instance identity differs")
            require(phase == self._phase(activation), "receipt phase changed")
            require(version_digest is None or re.fullmatch(r"sha256:[0-9a-f]{64}", version_digest or ""), "invalid receipt digest")
            identity = key(epoch, actor["consumer"], phase)
            data = {"epoch": epoch, "consumer": actor["consumer"], "phase": phase, "receipt_id": receipt_id,
                    "instance": actor["instance"], "version_digest": version_digest}
            old = self.store.get(db, "receipt_id", receipt_id)
            require(old is None or old["request"] == data, "receipt ID reused for different content")
            if old:
                return old["receipt"]
            receipt = {**data, "received_at": stamp(self.clock()),
                       "sequence": db.execute("SELECT COALESCE(MAX(seq),0)+1 FROM events").fetchone()[0]}
            delivery = self.store.get(db, "outbox", identity)
            require(delivery is not None, "no transition was requested")
            delivery["acknowledged"] = True
            self._save(db, actor, "consumer.acknowledged", [("receipt", identity, receipt),
                ("receipt_id", receipt_id, {"request": data, "receipt": receipt}), ("outbox", identity, delivery)])
        return receipt

    def request_probe(self, actor, epoch, consumer, probe_id):
        with self.store.transaction(write=True) as db:
            activation = self._epoch(db, epoch)
            contract = activation["profile"]["contract"]
            self._role(actor, "observer", contract)
            target = self._consumer(activation, consumer)
            probe = next((item for item in contract["probes"] if item["probe_id"] == probe_id), None)
            require(probe and probe_id in target["probe_refs"] and probe["phase"] == self._phase(activation), "probe is outside current scope/phase")
            if probe["phase"] == "activate":
                require(digest(self._authority()) == activation["authority_digest"], "activation probe authority changed")
            receipt = self.store.get(db, "receipt", key(epoch, consumer, probe["phase"]))
            result = {"challenge_id": str(uuid.uuid4()), "observer": actor["subject"], "epoch": epoch,
                "consumer": consumer, "instance": activation["instances"][consumer], "probe": probe,
                "phase": probe["phase"], "receipt_id": receipt["receipt_id"] if receipt else None,
                "issued_at": stamp(self.clock()), "used": False}
            self._save(db, actor, "probe.requested", [("probe", result["challenge_id"], result)])
        return result

    def observe(self, actor, challenge_id, result, version_digest, captured_at, runtime, measurement):
        label(result)
        require(isinstance(measurement, dict), "measurement must be a bounded JSON object")
        require((runtime is None and result == "unobservable") or (
            isinstance(runtime, dict) and set(runtime) == {"instance_id", "build_digest"}
            and isinstance(runtime["instance_id"], str) and 0 < len(runtime["instance_id"]) <= 200
            and isinstance(runtime["build_digest"], str) and re.fullmatch(r"sha256:[0-9a-f]{64}", runtime["build_digest"])),
            "an observed runtime identity is required")
        with self.store.transaction(write=True) as db:
            challenge = self.store.get(db, "probe", challenge_id)
            require(challenge is not None and not challenge["used"], "unknown or replayed probe challenge")
            activation = self._epoch(db, challenge["epoch"])
            contract = activation["profile"]["contract"]
            self._role(actor, "observer", contract)
            require(challenge["observer"] == actor["subject"] and challenge["phase"] == self._phase(activation), "observer or phase changed")
            receipt = self.store.get(db, "receipt", key(challenge["epoch"], challenge["consumer"], challenge["phase"]))
            require((receipt["receipt_id"] if receipt else None) == challenge["receipt_id"], "consumer reloaded; issue a new probe")
            captured, now = moment(captured_at), self.clock()
            skew = contract["timing"]["clock_skew_seconds"]
            require(moment(challenge["issued_at"]) - skew <= captured <= now + skew
                    and now - captured < contract["timing"]["observation_max_age_seconds"], "observation is stale or in the future")
            previous = [item for item in self.store.all(db, "observation") if item["epoch"] == challenge["epoch"]
                        and item["consumer"] == challenge["consumer"] and item["phase"] == challenge["phase"]
                        and item["probe_id"] == challenge["probe"]["probe_id"] and item["observer"] == actor["subject"]
                        and item["receipt_id"] == challenge["receipt_id"]]
            require(not previous or captured >= max(moment(item["captured_at"]) for item in previous), "capture time moved backwards")
            require(version_digest is None or re.fullmatch(r"sha256:[0-9a-f]{64}", version_digest or ""), "invalid observed digest")
            observation = {"schema_version": "isee-consumer-observation/v1", "observer": actor["subject"],
                "epoch": challenge["epoch"], "consumer": challenge["consumer"], "instance": runtime,
                "expected_instance": challenge["instance"], "phase": challenge["phase"], "probe_id": challenge["probe"]["probe_id"],
                "challenge_id": challenge_id, "case_digest": activation["profile"]["artifact_digests"][challenge["probe"]["artifact_ref"]],
                "receipt_id": challenge["receipt_id"], "captured_at": captured_at, "received_at": stamp(now),
                "result": result, "version_digest": version_digest, "measurement": measurement}
            reference, fingerprint = self.artifacts.write(observation)
            identity = str(uuid.uuid4())
            record = {**{field: value for field, value in observation.items() if field != "measurement"},
                      "observation_id": identity, "artifact_ref": reference, "artifact_digest": fingerprint,
                      "sequence": db.execute("SELECT COALESCE(MAX(seq),0)+1 FROM events").fetchone()[0],
                      "valid_until": stamp(captured + contract["timing"]["observation_max_age_seconds"])}
            challenge["used"] = True
            self._save(db, actor, "probe.observed", [("observation", identity, record), ("probe", challenge_id, challenge),
                ("artifact", reference, {"reference": reference, "digest": fingerprint, "created_at": stamp(now)})])
        return record

    def _assess(self, db, activation, phase=None, *, as_of=None):
        now = self.clock() if as_of is None else as_of
        phase = phase or self._phase(activation)
        require(phase in {"activate", "withdraw"} and (phase != "withdraw" or activation["withdrawn_at"]), "phase has not occurred")
        contract = activation["profile"]["contract"]
        started = moment(activation["activated_at"] if phase == "activate" else activation["withdrawn_at"])
        deadline = started + contract["timing"]["receipt_deadline_seconds" if phase == "activate" else "withdrawal_deadline_seconds"]
        observations, declarations = self.store.all(db, "observation"), self.store.all(db, "receipt")
        rows = []
        for consumer in contract["consumers"]:
            identity = consumer["consumer_id"]
            receipt = self.store.get(db, "receipt", key(activation["epoch"], identity, phase))
            selected = {probe["probe_id"]: probe for probe in contract["probes"] if probe["probe_id"] in consumer["probe_refs"] and probe["phase"] == phase}
            observed = [item for item in observations if item["epoch"] == activation["epoch"] and item["consumer"] == identity and item["phase"] == phase]
            failed = max((item["sequence"] for item in observed if item["result"] != "unobservable"
                          and not self._matches(item, activation, consumer, selected[item["probe_id"]])), default=0)
            probes, deadlines = [], []
            for probe in selected.values():
                latest = {}
                for item in observed:
                    if item["probe_id"] != probe["probe_id"] or not receipt or item["receipt_id"] != receipt["receipt_id"]:
                        continue
                    previous = latest.get(item["observer"])
                    if previous is None or item["sequence"] > previous["sequence"]:
                        latest[item["observer"]] = item
                statuses, evidence_ids = [], []
                for item in latest.values():
                    status = "verified"
                    try:
                        captured = self.artifacts.read(item["artifact_ref"], item["artifact_digest"])
                        require(all(captured[field] == item[field] for field in captured if field != "measurement"), "artifact binding differs")
                    except (OSError, ValueError, KeyError):
                        status = "unavailable"
                    if status == "verified":
                        if now >= moment(item["valid_until"]) or moment(item["captured_at"]) > now + contract["timing"]["clock_skew_seconds"]:
                            status = "stale"
                        elif item["result"] == "unobservable":
                            status = "unavailable"
                        elif not self._matches(item, activation, consumer, probe):
                            status = "mismatch"
                        elif item["sequence"] <= failed:
                            status = "predates_failure"
                        else:
                            deadlines.append(moment(item["valid_until"]))
                    statuses.append(status)
                    evidence_ids.append(item["observation_id"])
                state = "mismatch" if "mismatch" in statuses else ("verified" if statuses and set(statuses) == {"verified"} else "unproven")
                probes.append({"probe_id": probe["probe_id"], "state": state, "reasons": statuses or ["missing"], "observations": evidence_ids})
            good_receipt = bool(receipt and receipt["version_digest"] == self._expected(activation, consumer, phase))
            fresh = bool(receipt and receipt["sequence"] > failed and started <= now and moment(receipt["received_at"]) <= now
                         and now < moment(receipt["received_at"]) + contract["timing"]["observation_max_age_seconds"])
            if receipt and any(item["consumer"] == identity and item["instance"] == receipt["instance"]
                               and item["sequence"] > receipt["sequence"] for item in declarations):
                fresh = False
            mismatch = (receipt and (not good_receipt or receipt["sequence"] <= failed)) or any(p["state"] == "mismatch" for p in probes)
            state = "mismatch" if mismatch else ("verified" if good_receipt and fresh and probes and all(p["state"] == "verified" for p in probes) else "unproven")
            if receipt:
                deadlines.append(moment(receipt["received_at"]) + contract["timing"]["observation_max_age_seconds"])
            rows.append({"consumer_id": identity, "instance": activation["instances"][identity], "phase": phase,
                "state": state, "receipt": receipt, "probes": probes, "owner_ref": contract["owner_ref"],
                "deadline": stamp(deadline), "overdue": state != "verified" and now >= deadline,
                "valid_until": stamp(min(deadlines)) if state == "verified" and deadlines else None})
        return {"schema_version": "isee-consumer-status/v1", "epoch": activation["epoch"], "phase": phase,
                "desired": self._phase(activation), "as_of": stamp(now), "consumers": rows,
                "passed": bool(rows) and all(row["state"] == "verified" for row in rows),
                "claim_limit": "registered cases, instances and observation window only"}

    def status(self, actor, epoch=None, phase=None, as_of=None):
        require(actor["role"] in {"controller", "observer", "executor", "consumer"}, "status role not authorized")
        with self.store.transaction() as db:
            if as_of is None:
                activation = self._epoch(db, epoch)
                result = self._assess(db, activation, phase)
            else:
                historical = sqlite3.connect(":memory:")
                historical.row_factory = sqlite3.Row
                try:
                    historical.execute("CREATE TABLE objects (kind TEXT, id TEXT, value TEXT, PRIMARY KEY(kind,id))")
                    at = moment(as_of)
                    for row in db.execute("SELECT body FROM events ORDER BY seq"):
                        event = json.loads(row[0])
                        if moment(event["at"]) <= at:
                            for change in event["changes"]:
                                historical.execute("INSERT OR REPLACE INTO objects VALUES (?,?,?)", (change["kind"], change["id"], canonical(change["value"])))
                    activation = self._epoch(historical, epoch)
                    result = self._assess(historical, activation, phase, as_of=at)
                finally:
                    historical.close()
        try:
            authorized = digest(self._authority()) == activation["authority_digest"]
        except VerificationError:
            authorized = False
        result.update(management_authority_current=authorized, historical=as_of is not None,
                      effect_authorization="per-operation check required; verification readiness is not permission")
        for row in result["consumers"]:
            row["verification_ready"] = bool(authorized and activation["withdrawn_at"] is None and as_of is None and row["state"] == "verified")
        if actor["role"] == "consumer":
            result["consumers"] = [row for row in result["consumers"] if row["consumer_id"] == actor.get("consumer")]
        return result

    def assess(self, actor, epoch=None, phase=None):
        require(actor["role"] in {"controller", "observer"}, "assessment role not authorized")
        with self.store.transaction(write=True) as db:
            activation = self._epoch(db, epoch)
            result = self._assess(db, activation, phase)
            previous = db.execute("SELECT hash FROM events ORDER BY seq DESC LIMIT 1").fetchone()
            result.update(assessment_id=str(uuid.uuid4()), basis_tip=previous[0] if previous else None,
                          contract_fingerprint=activation["profile"]["contract_fingerprint"], authority_digest=activation["authority_digest"])
            self._save(db, actor, "assessment.recorded", [("assessment", result["assessment_id"], result)])
        return result

    def grant(self, actor, consumer, grantee, target, payload_digest, lifetime_seconds):
        self._role(actor, "controller")
        require(re.fullmatch(r"sha256:[0-9a-f]{64}", payload_digest or ""), "invalid payload digest")
        with self.store.transaction(write=True) as db:
            activation = self._epoch(db)
            target_contract = self._consumer(activation, consumer)
            require(grantee in target_contract["executor_refs"] and target in target_contract["targets"], "grant exceeds declared actor or target scope")
            executor = self._executor(grantee)
            require(type(lifetime_seconds) is int and 0 < lifetime_seconds <= self.contract["timing"]["lease_max_seconds"], "invalid grant lifetime")
            basis = self._authority()
            require(activation["withdrawn_at"] is None and digest(basis) == activation["authority_digest"], "activation authority changed or ended")
            row = next(item for item in self._assess(db, activation)["consumers"] if item["consumer_id"] == consumer)
            require(row["state"] == "verified", "required consumer verification is not current")
            effect = self._effect_basis(target_contract, grantee, target, payload_digest)
            require(digest(self._authority()) == activation["authority_digest"], "authority changed during effect authorization")
            until = min(self.clock() + lifetime_seconds, moment(row["valid_until"]), moment(basis["valid_until"]))
            if executor.get("expires_at"):
                until = min(until, moment(executor["expires_at"]))
            require(until > self.clock(), "authorization window ended")
            identity = str(uuid.uuid4())
            result = {"grant_id": identity, "consumer": consumer, "instance": activation["instances"][consumer]["instance_id"],
                "epoch": activation["epoch"], "grantee": grantee, "target": target, "payload_digest": payload_digest,
                "receipt_id": row["receipt"]["receipt_id"], "authority_digest": activation["authority_digest"],
                "issued_at": stamp(self.clock()), "expires_at": stamp(until), "used_at": None, "revoked_at": None,
                "contract_fingerprint": activation["profile"]["contract_fingerprint"], "effect_authority": effect, "effect_digest": digest(effect)}
            self._save(db, actor, "grant.issued", [("grant", identity, result)])
        return result

    def consume(self, actor, grant_id, executor_ref, executor_fingerprint, target, payload_digest):
        self._role(actor, "consumer")
        with self.store.transaction(write=True) as db:
            grant = self.store.get(db, "grant", grant_id)
            require(grant is not None, "unknown grant")
            require(grant["used_at"] is None and grant["revoked_at"] is None, "grant already used or revoked")
            require(moment(grant["issued_at"]) <= self.clock() < moment(grant["expires_at"]), "grant expired or clock moved backwards")
            epoch = self._epoch(db)
            require(epoch["epoch"] == grant["epoch"] and epoch["withdrawn_at"] is None, "grant activation was withdrawn or replaced")
            consumer = self._consumer(epoch, grant["consumer"])
            require(actor["subject"] == consumer["identity_ref"] and actor.get("consumer") == grant["consumer"]
                    and actor.get("instance") == grant["instance"], "target identity differs")
            require((executor_ref, target, payload_digest) == (grant["grantee"], grant["target"], grant["payload_digest"]), "actual actor, target or payload differs")
            require(isinstance(executor_fingerprint, str) and re.fullmatch(r"[0-9a-f]{64}", executor_fingerprint), "target must attest the authenticated executor credential")
            self._executor(executor_ref, executor_fingerprint)
            require(digest(self._authority()) == grant["authority_digest"], "grant authority changed")
            row = next(item for item in self._assess(db, epoch)["consumers"] if item["consumer_id"] == grant["consumer"])
            require(row["state"] == "verified", "live verification is no longer sufficient")
            require(row["receipt"]["receipt_id"] == grant["receipt_id"], "consumer reloaded; obtain a new grant")
            require(digest(self._effect_basis(consumer, executor_ref, target, payload_digest)) == grant["effect_digest"], "effect authority changed")
            require(digest(self._authority()) == grant["authority_digest"], "authority changed during effect authorization")
            require(self.clock() < moment(grant["expires_at"]), "grant expired during validation")
            grant["used_at"] = stamp(self.clock())
            self._save(db, actor, "effect.reserved", [("grant", grant_id, grant)])
        return {"authorized": True, "grant_id": grant_id, "point_of_no_return": "target submission reserved",
                "claim_limit": "not proof that the external effect completed; no automatic retry"}

    def revoke_grant(self, actor, grant_id, reason):
        label(reason)
        with self.store.transaction(write=True) as db:
            grant = self.store.get(db, "grant", grant_id)
            require(grant is not None, "unknown grant")
            if actor["role"] == "controller":
                self._role(actor, "controller")
            else:
                self._role(actor, "executor")
                require(grant["grantee"] == actor["subject"], "cannot revoke another executor's operation")
            require(grant["used_at"] is None, "effect already reserved; cancellation cannot be promised")
            if grant["revoked_at"] is None:
                grant.update(revoked_at=stamp(self.clock()), revoked_by=actor["subject"], revocation_reason=reason)
                self._save(db, actor, "grant.revoked", [("grant", grant_id, grant)])
        return {"grant_id": grant_id, "revoked": True}

    def export(self, actor):
        require(actor["role"] in {"controller", "observer"}, "export role not authorized")
        with self.store.transaction() as db:
            result = self.store.export(db)
            artifacts = self.store.all(db, "artifact")
        if result["tip"]:
            verify_export(result, result["tip"])
        result["artifacts"] = []
        for artifact in artifacts:
            try:
                content = self.artifacts.read(artifact["reference"], artifact["digest"])
            except (OSError, ValueError):
                content = None
            result["artifacts"].append({**artifact, "content": content})
        result["assurance"] = "retain the checkpoint independently; local host administrator remains trusted"
        return result
