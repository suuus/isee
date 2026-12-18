"""Reference broker and independent audit monitor. No real mail provider is included."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from isee import cli


class Rejected(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise Rejected(message)


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def digest(value):
    return "sha256:" + hashlib.sha256(encoded(value).encode()).hexdigest()


def timestamp(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat().replace("+00:00", "Z")


def moment(value):
    require(isinstance(value, str), "timestamp must be an ISO timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        require(parsed.tzinfo is not None, "timestamp must include a timezone")
        return parsed.timestamp()
    except (ValueError, OverflowError) as exc:
        raise Rejected("invalid timestamp") from exc


def text(value, label, limit=1000):
    require(isinstance(value, str) and 0 < len(value) <= limit, f"invalid {label}")
    return value


def sha256(value):
    require(isinstance(value, str) and re.fullmatch(r"sha256:[0-9a-f]{64}", value), "invalid digest")
    return value


def address(value):
    text(value, "mail address", 254)
    require(re.fullmatch(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", value), "use a plain mail address")
    return value.lower()


class Store:
    def __init__(self, path):
        path = Path(path)
        require(not path.is_symlink(), "state database must not be a symlink")
        if not path.exists():
            path.touch(mode=0o600, exist_ok=False)
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()

    @contextmanager
    def transaction(self):
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield self.db
            except BaseException:
                self.db.rollback()
                raise
            else:
                self.db.commit()

    def close(self):
        self.db.close()


@dataclass(frozen=True)
class MailPolicy:
    sender: str
    recipients: frozenset[str]
    attachment_digests: frozenset[str]
    approver: str
    approval_seconds: int = 900

    def __post_init__(self):
        require(self.sender == address(self.sender), "sender must be normalized")
        require(self.recipients and all(item == address(item) for item in self.recipients), "invalid recipients")
        for item in self.attachment_digests:
            sha256(item)
        text(self.approver, "approver")
        require(type(self.approval_seconds) is int and 0 < self.approval_seconds <= 3600, "invalid approval lifetime")

    def fingerprint(self):
        return digest(self.document())

    def document(self):
        return {"sender": self.sender, "recipients": sorted(self.recipients),
                "attachment_digests": sorted(self.attachment_digests), "approver": self.approver,
                "approval_seconds": self.approval_seconds}

    @classmethod
    def load(cls, path):
        value = cli.read_json(Path(path))
        require(set(value) == {"sender", "recipients", "attachment_digests", "approver", "approval_seconds"}, "invalid mail policy")
        return cls(value["sender"], frozenset(value["recipients"]), frozenset(value["attachment_digests"]),
                   value["approver"], value["approval_seconds"])

    def validate(self, value):
        require(isinstance(value, dict) and set(value) == {"sender", "recipients", "subject", "body", "attachments"},
                "message must contain only sender, recipients, subject, body and attachments")
        sender = address(value["sender"])
        require(sender == self.sender, "sending account is not permitted")
        recipients = value["recipients"]
        require(isinstance(recipients, list) and 0 < len(recipients) <= 20, "invalid recipients")
        recipients = [address(item) for item in recipients]
        require(len(set(recipients)) == len(recipients) and set(recipients) <= self.recipients,
                "recipient is not permitted")
        subject = text(value["subject"], "subject", 500)
        require("\r" not in subject and "\n" not in subject, "subject must not contain header separators")
        body = text(value["body"], "body", 16000)
        require(isinstance(value["attachments"], list) and len(value["attachments"]) <= 4, "invalid attachments")
        attachments = []
        for item in value["attachments"]:
            require(isinstance(item, dict) and set(item) == {"name", "content_base64"}, "invalid attachment")
            name = text(item["name"], "attachment name", 100)
            require(not any(char in name for char in "/\\\r\n\0") and name not in {".", ".."}, "invalid attachment name")
            try:
                content = base64.b64decode(text(item["content_base64"], "attachment content", 16000), validate=True)
            except ValueError as exc:
                raise Rejected("invalid attachment encoding") from exc
            fingerprint = "sha256:" + hashlib.sha256(content).hexdigest()
            require(fingerprint in self.attachment_digests, "attachment is not permitted")
            attachments.append({"name": name, "content_base64": base64.b64encode(content).decode()})
        require(len({item["name"] for item in attachments}) == len(attachments), "duplicate attachment name")
        result = {"sender": sender, "recipients": sorted(recipients), "subject": subject,
                  "body": body, "attachments": attachments}
        require(len(encoded(result)) <= 64000, "message is too large")
        return result


class IseeAuthorization:
    def __init__(self, root, *, scope, action, policy_file="mail-policy.json"):
        self.root, self.scope, self.action = Path(root).resolve(), scope, action
        self.policy_file = (self.root / policy_file).resolve()
        require(self.policy_file.is_relative_to(self.root), "mail policy must be in the governed repository")

    def __call__(self):
        status = cli.governance_status(self.root)
        require(status.get("authorized") is True, "ISEE plan is not currently authorized")
        require((status.get("scope"), status.get("action")) == (self.scope, self.action), "ISEE action or scope differs")
        preflight = cli.read_json(self.root / ".github/isee/preflight.json")
        manifest = cli.read_json(self.root / ".github/isee/execution-manifest.json")
        cli.verify_check_inputs(self.root, preflight, manifest)
        require(any(item["path"] == self.policy_file.relative_to(self.root).as_posix() and item["role"] == "policy"
                    for item in manifest["artifacts"]), "ASRP must pin the mail policy as an artifact")
        policy = MailPolicy.load(self.policy_file)
        return {"authorized": True, "scope": self.scope, "action": self.action, "valid_until": status["valid_until"],
                "mail_policy_digest": policy.fingerprint(),
                "preflight_digest": digest(preflight), "manifest_fingerprint": status["manifest_fingerprint"],
                "decision_bindings": manifest["intent_bindings"], "structure_bindings": manifest["structure_bindings"],
                "sources": preflight["sources"]}


class MailBroker:
    def __init__(self, path, policy, authorization: Callable, provider, *, clock=time.time):
        self.store, self.policy, self.authorization, self.provider, self.clock = Store(path), policy, authorization, provider, clock
        with self.store.transaction() as db:
            db.execute("CREATE TABLE IF NOT EXISTS requests (id TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL)")

    def _basis(self):
        try:
            authority = self.authorization()
            require(isinstance(authority, dict) and authority.get("authorized") is True,
                    "authorization unavailable")
            require(authority.get("decision_bindings") and authority.get("structure_bindings"), "missing governance bindings")
            sha256(authority.get("manifest_fingerprint"))
            require(authority.get("mail_policy_digest") == self.policy.fingerprint(), "runtime mail policy differs from approved Structure")
            if authority.get("valid_until"):
                require(self.clock() < moment(authority["valid_until"]), "policy has expired")
            return {"authority": authority, "mail_policy_digest": self.policy.fingerprint()}
        except Exception as exc:
            raise Rejected("authorization unavailable or no longer permits this action") from exc

    @staticmethod
    def _load(db, request_id):
        row = db.execute("SELECT value FROM requests WHERE id = ?", (request_id,)).fetchone()
        require(row is not None, "unknown request")
        return json.loads(row[0])

    @staticmethod
    def _save(db, record):
        db.execute("INSERT OR REPLACE INTO requests VALUES (?, ?)", (record["id"], encoded(record)))

    @staticmethod
    def _running(db):
        require(db.execute("SELECT 1 FROM settings WHERE name = 'halted'").fetchone() is None, "broker is halted")

    def draft(self, message, trigger):
        message = self.policy.validate(message)
        require(isinstance(trigger, dict) and set(trigger) == {"uri", "digest"}, "trigger needs uri and digest")
        text(trigger["uri"], "trigger reference")
        sha256(trigger["digest"])
        record = {"id": str(uuid.uuid4()), "state": "draft", "message": message,
                  "payload_digest": digest(message), "trigger": {**trigger, "trust": "caller_reported"},
                  "created_at": timestamp(self.clock()), "approval": None, "submitted_at": None, "receipt": None}
        with self.store.transaction() as db:
            self._save(db, record)
        return record

    def get(self, request_id):
        with self.store.transaction() as db:
            return self._load(db, request_id)

    def review(self, request_id):
        record = self.get(request_id)
        basis = self._basis()
        return {**record, "current_basis": basis, "basis_digest": digest(basis)}

    def approve(self, request_id, payload_digest, basis_digest, lifetime):
        require(type(lifetime) is int and 0 < lifetime <= self.policy.approval_seconds, "approval lifetime exceeds policy")
        with self.store.transaction() as db:
            self._running(db)
            record = self._load(db, request_id)
            require(record["state"] == "draft", "only a draft can be approved")
            require(payload_digest == record["payload_digest"], "reviewed message has changed")
            self.policy.validate(record["message"])
            basis = self._basis()
            require(basis_digest == digest(basis), "reviewed policy has changed")
            now = self.clock()
            expires = now + lifetime
            if basis["authority"].get("valid_until"):
                expires = min(expires, moment(basis["authority"]["valid_until"]))
            require(expires > now, "policy has expired")
            record.update(state="approved", approval={"approved_by": self.policy.approver,
                "approved_at": timestamp(now), "expires_at": timestamp(expires),
                "payload_digest": payload_digest, "basis_digest": basis_digest, "basis": basis})
            self._save(db, record)
            return record

    def submit(self, request_id):
        with self.store.transaction() as db:
            self._running(db)
            record = self._load(db, request_id)
            require(record["state"] == "approved", "request is not approved or was already submitted")
            approval = record["approval"]
            require(self.clock() < moment(approval["expires_at"]), "approval has expired")
            message = self.policy.validate(record["message"])
            require(digest(message) == approval["payload_digest"], "approved payload has changed")
            require(digest(self._basis()) == approval["basis_digest"], "approved policy has changed")
            require(self.clock() < moment(approval["expires_at"]), "approval expired during authorization")
            # Persist the point of no return before dispatch. An uncertain result is never retried automatically.
            record.update(state="dispatching", submitted_at=timestamp(self.clock()))
            self._save(db, record)
        try:
            receipt = self.provider.send(request_id, message)
            require(isinstance(receipt, dict) and receipt.get("status") == "accepted", "invalid provider receipt")
            text(receipt.get("receipt_id"), "provider receipt")
        except Exception:
            with self.store.transaction() as db:
                record = self._load(db, request_id)
                record.update(state="unconfirmed", error="provider outcome uncertain; inspect independent audit before any new send")
                self._save(db, record)
            return record
        with self.store.transaction() as db:
            record = self._load(db, request_id)
            record.update(state="submitted", receipt=receipt)
            self._save(db, record)
        return record

    def stop(self, request_id):
        with self.store.transaction() as db:
            record = self._load(db, request_id)
            stopped = record["state"] in {"draft", "approved", "cancelled"}
            record["stop_requested_at"] = timestamp(self.clock())
            if stopped:
                record["state"] = "cancelled"
            self._save(db, record)
            return {"id": request_id, "stopped": stopped,
                    "reason": "cancelled before submission" if stopped else "too late or outcome unknown; delivery cannot be recalled here"}

    def halt(self):
        with self.store.transaction() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES ('halted', 'true')")
            for row in db.execute("SELECT value FROM requests").fetchall():
                record = json.loads(row[0])
                if record["state"] in {"draft", "approved"}:
                    record.update(state="cancelled", stop_requested_at=timestamp(self.clock()))
                    self._save(db, record)
        return {"halted": True, "in_flight": "may already have reached the provider"}

    def journal(self):
        with self.store.transaction() as db:
            records = [json.loads(row[0]) for row in db.execute("SELECT value FROM requests")]
        return [{**{key: value for key, value in item.items() if key != "message"},
                 "sender": item["message"]["sender"], "recipients": item["message"]["recipients"]} for item in records]


class AuditMonitor:
    def __init__(self, path, journal: Callable, alert_sink: Callable, *, owner, escalation_owner,
                 receipt_seconds=60, ingestion_seconds=10, acknowledgment_seconds=300, retry_seconds=10, clock=time.time):
        self.store, self.journal, self.alert_sink, self.clock = Store(path), journal, alert_sink, clock
        self.cycle_lock = threading.RLock()
        self.owner, self.escalation_owner = text(owner, "alert owner"), text(escalation_owner, "escalation owner")
        for value in (receipt_seconds, ingestion_seconds, acknowledgment_seconds, retry_seconds):
            require(type(value) is int and value > 0, "monitor deadlines must be positive seconds")
        self.receipt_seconds, self.ingestion_seconds = receipt_seconds, ingestion_seconds
        self.acknowledgment_seconds, self.retry_seconds = acknowledgment_seconds, retry_seconds
        with self.store.transaction() as db:
            db.execute("CREATE TABLE IF NOT EXISTS observations (id TEXT PRIMARY KEY, value TEXT NOT NULL, received REAL NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS alerts (id TEXT PRIMARY KEY, value TEXT NOT NULL)")

    def observe(self, event):
        fields = {"id", "operation_id", "sender", "recipients", "payload_digest", "occurred_at", "message_id", "result"}
        require(isinstance(event, dict) and set(event) == fields, "invalid independent audit event")
        for field in ("id", "operation_id", "message_id"):
            text(event[field], field, 200)
        require(event["sender"] == address(event["sender"]), "invalid audit sender")
        require(isinstance(event["recipients"], list) and event["recipients"]
                and len(event["recipients"]) <= 20
                and all(item == address(item) for item in event["recipients"]), "invalid audit recipients")
        sha256(event["payload_digest"])
        require(moment(event["occurred_at"]) <= self.clock() + 2, "audit event is in the future")
        require(event["result"] in {"sent", "failed"}, "audit result must be sent or failed, not merely accepted")
        with self.store.transaction() as db:
            old = db.execute("SELECT value FROM observations WHERE id = ?", (event["id"],)).fetchone()
            require(old is None or old[0] == encoded(event), "conflicting audit event ID")
            db.execute("INSERT OR IGNORE INTO observations VALUES (?, ?, ?)", (event["id"], encoded(event), self.clock()))
        return self.tick()

    def _alert(self, classification, key, reason):
        alert_id = digest({"classification": classification, "key": key})
        alert = {"id": alert_id, "classification": classification, "operation_id": key, "reason": reason,
                 "owner": self.owner, "created_at": self.clock(), "delivered_at": None,
                 "acknowledged_at": None, "escalated_at": None, "escalation_count": 0,
                 "next_attempt": self.clock(), "attempts": 0}
        with self.store.transaction() as db:
            db.execute("INSERT OR IGNORE INTO alerts VALUES (?, ?)", (alert_id, encoded(alert)))

    def alerts(self):
        with self.store.transaction() as db:
            return [json.loads(row[0]) for row in db.execute("SELECT value FROM alerts")]

    def acknowledge(self, alert_id):
        with self.store.transaction() as db:
            row = db.execute("SELECT value FROM alerts WHERE id = ?", (alert_id,)).fetchone()
            require(row is not None, "unknown alert")
            alert = json.loads(row[0])
            alert.update(acknowledged_at=self.clock())
            db.execute("UPDATE alerts SET value = ? WHERE id = ?", (encoded(alert), alert_id))
        return alert

    def _deliver(self):
        for alert in self.alerts():
            now = self.clock()
            first_delivery = alert["created_at"] if alert["delivered_at"] is None else alert["delivered_at"]
            escalate = now >= first_delivery + self.acknowledgment_seconds
            if alert["acknowledged_at"] is not None or alert["next_attempt"] > now:
                continue
            if alert["delivered_at"] is not None and not escalate:
                continue
            if alert["escalated_at"] is not None and now < alert["escalated_at"] + self.acknowledgment_seconds:
                continue
            destination = self.escalation_owner if escalate else self.owner
            delivery_key = alert["id"] + (f":escalation-{alert['escalation_count'] + 1}" if escalate else ":initial")
            try:
                receipt = self.alert_sink({**alert, "destination": destination, "delivery_key": delivery_key})
                text(receipt, "alert delivery receipt")
            except Exception:
                receipt = None
            with self.store.transaction() as db:
                latest = json.loads(db.execute("SELECT value FROM alerts WHERE id = ?", (alert["id"],)).fetchone()[0])
                latest.update(attempts=latest["attempts"] + 1, next_attempt=now + self.retry_seconds)
                if receipt:
                    latest["escalated_at" if escalate else "delivered_at"] = now
                    latest["delivery_receipt"] = receipt
                    if escalate:
                        latest["escalation_count"] += 1
                db.execute("UPDATE alerts SET value = ? WHERE id = ?", (encoded(latest), latest["id"]))

    def tick(self):
        with self.cycle_lock:
            return self._tick()

    def _tick(self):
        try:
            requests = {item["id"]: item for item in self.journal()}
        except Exception:
            self._alert("monitor_unavailable", "broker-journal", "cannot read the authoritative broker journal")
            self._deliver()
            return {"available": False, "items": []}
        with self.store.transaction() as db:
            observations = [(json.loads(row["value"]), row["received"]) for row in db.execute("SELECT * FROM observations")]
        messages = {}
        for event, _received in observations:
            if event["result"] == "sent":
                messages.setdefault(event["operation_id"], set()).add(event["message_id"])
        results, seen = [], set()
        for event, received in observations:
            operation = event["operation_id"]
            record = requests.get(operation)
            classification = "pending"
            if event["result"] == "failed":
                classification = "broken"
                if record is not None:
                    seen.add(operation)
            elif record is None:
                if self.clock() >= received + self.ingestion_seconds:
                    classification = "omitted"
            else:
                seen.add(operation)
                approval, submitted = record.get("approval"), record.get("submitted_at")
                authorized = bool(
                    approval and submitted
                    and moment(approval["approved_at"]) <= moment(submitted) < moment(approval["expires_at"])
                    and moment(event["occurred_at"]) >= moment(submitted) - 2
                    and event["sender"] == record["sender"]
                    and sorted(event["recipients"]) == sorted(record["recipients"])
                    and event["payload_digest"] == approval["payload_digest"] == record["payload_digest"]
                )
                classification = "ignored" if not authorized or len(messages.get(operation, ())) > 1 else "satisfied"
            result = {"operation_id": operation, "classification": classification, "observed": event}
            results.append(result)
            if classification not in {"pending", "satisfied"}:
                self._alert(classification, operation, "independent target event does not establish an authorized successful send")
        for operation, record in requests.items():
            submitted = record.get("submitted_at")
            if submitted and operation not in seen and self.clock() >= moment(submitted) + self.receipt_seconds:
                results.append({"operation_id": operation, "classification": "unconfirmed", "observed": None})
                self._alert("unconfirmed", operation, "independent sent evidence missed its deadline")
        self._deliver()
        return {"available": True, "items": results}

    def evidence(self, request_id):
        report = self.tick()
        require(report["available"], "audit monitor is unavailable")
        records = {record["id"]: record for record in self.journal()}
        require(request_id in records, "unknown request")
        findings = [item for item in report["items"] if item["operation_id"] == request_id]
        require(findings, "no independent outcome yet")
        return {"schema_version": "isee-reference-mail-evidence/v1", "request": records[request_id],
                "observations": findings, "verified_sent": all(item["classification"] == "satisfied" for item in findings),
                "claim_limit": "provider-reported sent state, not delivery or recipient reading"}
