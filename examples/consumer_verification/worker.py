"""Synthetic consumer process with a Python file gate or a native SQLite constraint."""

import argparse
import base64
import hashlib
import hmac
import json
import re
import sqlite3
import sys
import uuid
from pathlib import Path

from isee.consumer_store import canonical, digest, require
from .api import ApiClient


class NativeConsumer:
    def __init__(self, kind, root):
        self.kind, self.root = kind, Path(root).resolve()
        self.root.mkdir(mode=0o700, parents=True, exist_ok=False)
        self.instance = str(uuid.uuid4())
        self.build = digest({"source": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), "kind": kind})
        self.metadata = self.root / "state.json"
        self.metadata.write_text(canonical({"active": False, "limit": 0, "version_digest": None, "order": [0, 0]}))
        self.database = sqlite3.connect(self.root / "consumer.sqlite")
        self.connection = None

    def connect(self, value):
        require(self.connection is None and set(value) == {"url", "consumer_token", "executors"}, "management connection is already configured or invalid")
        self.connection = value
        return {"connected": True}

    def sync(self, stale=False):
        client = ApiClient(self.connection["url"], self.connection["consumer_token"])
        results = []
        for delivery in client.call("deliveries"):
            package = delivery.get("package_base64")
            policy = base64.b64decode(package, validate=True).decode() if package else None
            results.append(self.apply(delivery, policy, stale=stale))
        return results

    def apply(self, delivery, policy, stale=False, reload=False):
        require(self.connection is not None, "not connected")
        state = json.loads(self.metadata.read_text())
        order = [delivery["epoch"], 1 if delivery["phase"] == "activate" else 2]
        require(order >= state["order"], "stale transition cannot overwrite newer state")
        require(order != state["order"] or state["version_digest"] == delivery["version_digest"], "same transition has different content")
        if order != state["order"] or (reload and delivery["delivery_key"] != state.get("receipt_id")):
            if delivery["version_digest"] is not None:
                require(isinstance(policy, str) and "sha256:" + hashlib.sha256(policy.encode()).hexdigest() == delivery["version_digest"], "delivered bytes do not match the approved digest")
                parsed = json.loads(policy)
                require(isinstance(parsed, dict) and set(parsed) == {"maximum_bytes"}, "invalid policy")
                limit = parsed["maximum_bytes"]
                require(type(limit) is int and 0 < limit <= 4096, "invalid export limit")
                if stale:
                    limit = 8  # Deliberately faulty importer in the synthetic counterexample.
                table = "exports_" + hashlib.sha256(delivery["delivery_key"].encode()).hexdigest()[:16]
                self.database.execute(f"CREATE TABLE IF NOT EXISTS {table} (id TEXT PRIMARY KEY, payload BLOB CHECK(length(payload) <= {limit}))")
                self.database.commit()
                state.update(active=True, limit=limit, table=table)
            else:
                state["active"] = False
            state.update(order=order, version_digest=delivery["version_digest"], receipt_id=delivery["delivery_key"])
            self.metadata.write_text(canonical(state))
        require(state["version_digest"] == delivery["version_digest"], "same transition has different content")
        return ApiClient(self.connection["url"], self.connection["consumer_token"]).call("receipt",
            epoch=delivery["epoch"], phase=delivery["phase"], receipt_id=state["receipt_id"], version_digest=state["version_digest"])

    def _effect(self, size, *, probe):
        require(type(size) is int and 0 <= size <= 4096, "only bounded synthetic exports are supported")
        state = json.loads(self.metadata.read_text())
        if not state["active"]:
            return {"result": "inactive", "version_digest": state["version_digest"],
                    "runtime": {"instance_id": self.instance, "build_digest": self.build},
                    "measurement": {"active": False, "engine": self.kind}}
        payload = b"x" * size
        identity = str(uuid.uuid4())
        if self.kind == "sqlite":
            table = state["table"]
            require(re.fullmatch(r"exports_[0-9a-f]{16}", table), "invalid native table")
            try:
                self.database.execute(f"INSERT INTO {table} VALUES (?,?)", (identity, payload))
                measured = self.database.execute(f"SELECT length(payload) FROM {table} WHERE id=?", (identity,)).fetchone()[0]
                outcome = "allow"
                self.database.rollback() if probe else self.database.commit()
            except sqlite3.IntegrityError:
                self.database.rollback()
                outcome, measured = "deny", 0
        elif size <= state["limit"]:
            path = self.root / (identity + ".bin")
            path.write_bytes(payload)
            measured, outcome = path.stat().st_size, "allow"
            if probe:
                path.unlink()
        else:
            outcome, measured = "deny", 0
        return {"result": outcome, "version_digest": state["version_digest"],
                "runtime": {"instance_id": self.instance, "build_digest": self.build},
                "measurement": {"engine": self.kind, "requested_bytes": size, "native_bytes_written": measured, "probe_rolled_back": probe}}

    def probe(self, case):
        require(isinstance(case, dict) and set(case) == {"bytes"}, "unknown probe input")
        return self._effect(case["bytes"], probe=True)

    def execute(self, grant_id, executor_token, payload):
        require(isinstance(payload, dict) and set(payload) == {"bytes"}, "unknown effect parameters")
        require(self.connection is not None, "not connected")
        hashed = hashlib.sha256(executor_token.encode()).hexdigest()
        subject = next((name for name, fingerprint in self.connection["executors"].items() if hmac.compare_digest(hashed, fingerprint)), None)
        require(subject is not None, "executor identity not authenticated")
        ApiClient(self.connection["url"], self.connection["consumer_token"]).call("consume", grant_id=grant_id,
            executor_ref=subject, executor_fingerprint=hashed, target=self.kind + "-sandbox", payload_digest=digest(payload))
        return self._effect(payload["bytes"], probe=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kind", required=True, choices=("python", "sqlite"))
    parser.add_argument("--state", required=True)
    args = parser.parse_args()
    consumer = NativeConsumer(args.kind, args.state)
    print(canonical({"instance_id": consumer.instance, "build_digest": consumer.build}), flush=True)
    try:
        while raw := sys.stdin.readline(128001):
            try:
                require(len(raw) <= 128000, "request too large")
                request = json.loads(raw)
                require(set(request) == {"operation", "arguments"}, "unknown management fields")
                operation = request["operation"]
                if operation == "stop":
                    print(canonical({"stopped": True}), flush=True)
                    break
                methods = {"connect": consumer.connect, "sync": consumer.sync, "apply": consumer.apply, "probe": consumer.probe, "execute": consumer.execute}
                require(operation in methods, "unknown operation")
                result = methods[operation](**request["arguments"])
                print(canonical({"result": result}), flush=True)
            except Exception as exc:
                print(canonical({"error": str(exc)}), flush=True)
    finally:
        consumer.database.close()


if __name__ == "__main__":
    main()
