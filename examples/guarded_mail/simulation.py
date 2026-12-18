"""A durable stand-in for a mail provider. This module cannot send email."""

from __future__ import annotations

import json
import time
import uuid

from .core import Store, address, digest, encoded, require, text, timestamp
from .transport import fields


class SimulatedMailService:
    def __init__(self, path, *, sender, audit_sink=None, clock=time.time):
        self.store, self.sender, self.audit_sink, self.clock = Store(path), address(sender), audit_sink, clock
        with self.store.transaction() as db:
            db.execute("CREATE TABLE IF NOT EXISTS messages (operation TEXT PRIMARY KEY, payload_digest TEXT NOT NULL, receipt TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS audit (id TEXT PRIMARY KEY, value TEXT NOT NULL, delivered INTEGER NOT NULL DEFAULT 0)")

    def send(self, operation_id, message):
        text(operation_id, "operation ID", 200)
        require(message["sender"] == self.sender, "provider credential cannot use another mailbox")
        fingerprint = digest(message)
        with self.store.transaction() as db:
            old = db.execute("SELECT payload_digest, receipt FROM messages WHERE operation = ?", (operation_id,)).fetchone()
            if old:
                require(old["payload_digest"] == fingerprint, "operation ID already has another payload")
                return json.loads(old["receipt"])
            message_id = "simulated-" + str(uuid.uuid4())
            receipt = {"status": "accepted", "receipt_id": message_id}
            db.execute("INSERT INTO messages VALUES (?, ?, ?)", (operation_id, fingerprint, encoded(receipt)))
            event = {"id": str(uuid.uuid4()), "operation_id": operation_id, "sender": self.sender,
                     "recipients": message["recipients"], "payload_digest": fingerprint,
                     "occurred_at": timestamp(self.clock()), "message_id": message_id, "result": "sent"}
            db.execute("INSERT INTO audit (id, value) VALUES (?, ?)", (event["id"], encoded(event)))
        self.flush_audit()
        return receipt

    def flush_audit(self):
        if self.audit_sink is None:
            return
        with self.store.transaction() as db:
            pending = [json.loads(row[0]) for row in db.execute("SELECT value FROM audit WHERE delivered = 0")]
        for event in pending:
            try:
                self.audit_sink(event)
            except Exception:
                continue
            with self.store.transaction() as db:
                db.execute("UPDATE audit SET delivered = 1 WHERE id = ?", (event["id"],))

    def audit(self):
        with self.store.transaction() as db:
            return [json.loads(row[0]) for row in db.execute("SELECT value FROM audit")]

    def dispatch(self, role, method, path, value):
        if (role, method, path) == ("sender", "POST", "/send"):
            fields(value, {"operation_id", "message"})
            return self.send(value["operation_id"], value["message"])
        if (role, method, path) == ("auditor", "GET", "/audit"):
            return self.audit()
        raise PermissionError("route is not permitted")
