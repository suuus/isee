"""Private reference state with an exportable, externally checkpointed event journal."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path


class VerificationError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise VerificationError(message)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def digest(value):
    return "sha256:" + hashlib.sha256(canonical(value).encode()).hexdigest()


def key(*parts):
    return digest(list(parts))


class Store:
    def __init__(self, path, *, readonly=False):
        path = Path(path).absolute()
        require(not path.is_symlink(), "consumer state must not be a symlink")
        self.readonly, self.lock = readonly, threading.RLock()
        if readonly:
            self.db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, check_same_thread=False, isolation_level=None)
        else:
            if not path.exists():
                path.touch(mode=0o600, exist_ok=False)
            self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=10)
            self.db.executescript("""
                CREATE TABLE IF NOT EXISTS objects (kind TEXT NOT NULL, id TEXT NOT NULL, value TEXT NOT NULL, PRIMARY KEY(kind,id));
                CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY, body TEXT NOT NULL, hash TEXT NOT NULL);
                CREATE TRIGGER IF NOT EXISTS immutable_events_update BEFORE UPDATE ON events BEGIN SELECT RAISE(ABORT, 'journal is immutable'); END;
                CREATE TRIGGER IF NOT EXISTS immutable_events_delete BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT, 'journal is append-only'); END;
            """)
        self.db.row_factory = sqlite3.Row

    @contextmanager
    def transaction(self, *, write=False):
        require(not write or not self.readonly, "read-only state")
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield self.db
            except BaseException:
                self.db.rollback()
                raise
            else:
                self.db.commit()

    @staticmethod
    def get(db, kind, identity, default=None):
        row = db.execute("SELECT value FROM objects WHERE kind=? AND id=?", (kind, str(identity))).fetchone()
        return json.loads(row[0]) if row else default

    @staticmethod
    def all(db, kind):
        return [json.loads(row[0]) for row in db.execute("SELECT value FROM objects WHERE kind=? ORDER BY id", (kind,))]

    @staticmethod
    def commit(db, actor, event, at, changes):
        previous = db.execute("SELECT seq, hash FROM events ORDER BY seq DESC LIMIT 1").fetchone()
        body = {"seq": previous["seq"] + 1 if previous else 1, "previous": previous["hash"] if previous else None,
                "actor": actor, "event": event, "at": at,
                "changes": [{"kind": kind, "id": str(identity), "value": value} for kind, identity, value in changes]}
        fingerprint = digest(body)
        for item in body["changes"]:
            db.execute("INSERT OR REPLACE INTO objects VALUES (?,?,?)", (item["kind"], item["id"], canonical(item["value"])))
        db.execute("INSERT INTO events VALUES (?,?,?)", (body["seq"], canonical(body), fingerprint))
        return fingerprint

    @staticmethod
    def export(db):
        events = [{**json.loads(row["body"]), "hash": row["hash"]} for row in db.execute("SELECT * FROM events ORDER BY seq")]
        objects = [{"kind": row["kind"], "id": row["id"], "value": json.loads(row["value"])}
                   for row in db.execute("SELECT * FROM objects ORDER BY kind,id")]
        return {"schema_version": "isee-consumer-journal/v1", "events": events, "objects": objects,
                "tip": events[-1]["hash"] if events else None}

    def close(self):
        self.db.close()


def verify_export(value, expected_tip):
    require(isinstance(expected_tip, str) and expected_tip.startswith("sha256:"), "an independently retained checkpoint is required")
    require(value.get("schema_version") == "isee-consumer-journal/v1", "unsupported journal export")
    previous, projected = None, {}
    for sequence, event in enumerate(value["events"], 1):
        body = {field: item for field, item in event.items() if field != "hash"}
        require(body["seq"] == sequence and body["previous"] == previous and digest(body) == event["hash"], "journal integrity mismatch")
        for change in body["changes"]:
            projected[(change["kind"], change["id"])] = change["value"]
        previous = event["hash"]
    require(previous == expected_tip == value["tip"], "journal checkpoint mismatch")
    actual = {(item["kind"], item["id"]): item["value"] for item in value["objects"]}
    require(len(actual) == len(value["objects"]) and actual == projected, "state does not match the journal")
    unavailable, verified = [], 0
    artifacts = value.get("artifacts", [])
    require(len({item["reference"] for item in artifacts}) == len(artifacts), "duplicate exported artifact")
    expected_artifacts = {identity for (kind, identity) in projected if kind == "artifact"}
    if "artifacts" in value:
        require({item["reference"] for item in artifacts} == expected_artifacts, "exported artifact inventory is incomplete")
    for artifact in artifacts:
        recorded = projected.get(("artifact", artifact["reference"]))
        require(recorded and all(artifact.get(field) == item for field, item in recorded.items()), "artifact metadata differs from journal")
        if artifact.get("content") is None:
            unavailable.append(artifact["reference"])
        else:
            require(digest(artifact["content"]) == artifact["digest"], "exported artifact integrity mismatch")
            verified += 1
    return {"valid": True, "checkpoint": expected_tip, "events": len(value["events"]),
            "artifacts_verified": verified, "artifacts_unavailable": unavailable,
            "artifact_inventory_complete": "artifacts" in value,
            "assurance": "integrity against the supplied checkpoint, not independent identity or legal compliance"}
