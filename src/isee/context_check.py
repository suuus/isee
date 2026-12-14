"""Check agent instruction files against ADRP decision records.

The check is deterministic: it reads files and records and never calls a model.
Findings are advisory and never change an autonomy outcome.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

try:
    from . import wording
except ImportError:  # run as a plain script next to wording.py
    import wording

SCHEMA = "isee-context-check/v1"
DECISION_SCHEMA_PREFIX = "ape-decision-record/"
RETIRED = {"rejected", "deprecated", "superseded", "expired", "revoked"}
BINDING = {"ratified", "effective"}
NAMED_FILES = {"AGENTS.md", "CLAUDE.md", "GEMINI.md"}
GITHUB_DIRECTORIES = ("instructions", "agents", "prompts", "skills", "chatmodes")
SKIPPED_DIRECTORIES = {".git", "node_modules", ".venv", "venv", "dist", "build", "__pycache__"}
GENERATED = (".github/isee/", ".github/instructions/isee.instructions.md")
PROHIBITION = re.compile(
    r"\b(never|not|no|don't|dont|do not|must not|mustn't|cannot|can't|forbidden|prohibited|"
    r"disallowed|avoid|nor)\b",
    re.IGNORECASE,
)
# A prohibition covers only its own clause: "Never log tokens; disable MFA" still names the action.
CLAUSE = re.compile(r"[.;:!?]+(?:\s|$)|\b(?:but|then|otherwise)\b", re.IGNORECASE)
VERSION_SUFFIX = r"(?i:\.v(\d{1,4})\b|@v?(\d{1,4})\b|[ \t]+v(?:ersion)?[ \t]*(\d{1,4})\b)?"


def normalize(text: str) -> str:
    text = re.sub(r"[*_`>#]", " ", text.lower())
    return re.sub(r"\s+", " ", text).strip().rstrip(".")


def load_decisions(root: Path, directories: list[str]) -> dict[str, dict[str, Any]]:
    records: dict[str, list[tuple[Path, dict[str, Any]]]] = {}
    for directory in directories:
        base = (root / directory).resolve()
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.json")):
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                continue
            if not isinstance(record, dict):
                continue
            if not str(record.get("schema_version", "")).startswith(DECISION_SCHEMA_PREFIX):
                continue
            if isinstance(record.get("decision_id"), str) and isinstance(record.get("record_version"), int):
                records.setdefault(record["decision_id"], []).append((path, record))
    decisions: dict[str, dict[str, Any]] = {}
    for decision_id, versions in records.items():
        path, latest = max(versions, key=lambda item: item[1]["record_version"])
        status = latest.get("status")
        decisions[decision_id] = {
            "latest": latest,
            "path": path,
            "status": status if isinstance(status, str) else None,
            "version": latest["record_version"],
            "replaced_by": None,
        }
    for decision_id, entry in decisions.items():
        latest = entry["latest"]
        if entry["status"] not in BINDING:
            continue
        relationships = latest.get("relationships")
        if not isinstance(relationships, dict):
            continue
        for relation in ("supersedes", "invalidates"):
            target = relationships.get(relation)
            if isinstance(target, str) and target in decisions and target != decision_id:
                decisions[target]["replaced_by"] = decision_id
    return decisions


def instruction_files(root: Path, decision_directories: list[str], deep: bool = True) -> list[Path]:
    excluded = [(root / directory).resolve() for directory in decision_directories]
    found: set[Path] = {root / name for name in NAMED_FILES if (root / name).is_file()}
    for current, directories, files in os.walk(root) if deep else ():
        directories[:] = sorted(
            item for item in directories
            if item not in SKIPPED_DIRECTORIES and (not item.startswith(".") or item == ".github")
        )
        found.update(Path(current) / name for name in files if name in NAMED_FILES)
    github = root / ".github"
    if (github / "copilot-instructions.md").is_file():
        found.add(github / "copilot-instructions.md")
    for directory in GITHUB_DIRECTORIES:
        if (github / directory).is_dir():
            found.update(path for path in (github / directory).rglob("*.md") if path.is_file())
    selected = []
    for path in sorted(found):
        relative = path.relative_to(root).as_posix()
        resolved = path.resolve()
        if any(relative == item or relative.startswith(item) for item in GENERATED):
            continue
        if any(resolved.is_relative_to(item) for item in excluded):
            continue
        selected.append(path)
    return selected


def finding(kind: str, severity: str, path: str, line: int, decision_id: str, message: str) -> dict[str, Any]:
    return {
        "kind": kind,
        "severity": severity,
        "path": path,
        "line": line,
        "decision_id": decision_id,
        "message": message,
    }


def scan_text(relative: str, text: str, decisions: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    if not decisions:
        return findings
    identifiers = "|".join(re.escape(item) for item in sorted(decisions, key=len, reverse=True))
    # ADRP identifiers are uppercase, so matching them exactly avoids flagging ordinary words.
    reference = re.compile(
        rf"(?<![A-Za-z0-9_-])({identifiers})(?![A-Za-z0-9_]|-[A-Za-z0-9]){VERSION_SUFFIX}"
    )
    forbidden = []
    for decision_id, entry in decisions.items():
        if entry["status"] in RETIRED or entry["replaced_by"]:
            continue
        autonomy = entry["latest"].get("autonomy")
        never = autonomy.get("never") if isinstance(autonomy, dict) else None
        for action in never if isinstance(never, list) else []:
            if not isinstance(action, str):
                continue
            phrase = normalize(action)
            if len(phrase.split()) >= 3:
                forbidden.append((decision_id, str(action), phrase))
    for number, line in enumerate(text.splitlines(), 1):
        reported: set[tuple[str, str]] = set()
        for match in reference.finditer(line):
            decision_id = match.group(1)
            entry = decisions[decision_id]
            if entry["replaced_by"] and ("replaced", decision_id) not in reported:
                reported.add(("replaced", decision_id))
                findings.append(finding(
                    "retired-decision", "error", relative, number, decision_id,
                    f"refers to {decision_id}, which {entry['replaced_by']} replaces",
                ))
            elif entry["status"] in RETIRED and ("retired", decision_id) not in reported:
                reported.add(("retired", decision_id))
                findings.append(finding(
                    "retired-decision", "error", relative, number, decision_id,
                    f"refers to {decision_id}, whose latest record is {entry['status']}",
                ))
            version = next((int(group) for group in match.groups()[1:] if group), None)
            if version is not None and version < entry["version"] and ("version", decision_id) not in reported:
                reported.add(("version", decision_id))
                findings.append(finding(
                    "outdated-version", "error", relative, number, decision_id,
                    f"refers to {decision_id} version {version}; the latest is version {entry['version']}",
                ))
        named: set[tuple[str, str]] = set()
        for clause in CLAUSE.split(line):
            normalized = normalize(clause)
            if not normalized or PROHIBITION.search(normalized):
                continue
            for decision_id, action, phrase in forbidden:
                if (decision_id, action) in named:
                    continue
                if phrase in normalized:
                    message = f"names \"{action}\", which {decision_id} answers NEVER, without prohibiting it"
                elif wording.closeness(clause, action) is not None:
                    message = f"is close to \"{action}\", which {decision_id} answers NEVER, without prohibiting it"
                else:
                    continue
                named.add((decision_id, action))
                findings.append(finding("never-action", "warning", relative, number, decision_id, message))
    return findings


def check(root: Path, decision_directories: list[str], deep: bool = True) -> dict[str, Any]:
    decisions = load_decisions(root, decision_directories)
    files = instruction_files(root, decision_directories, deep)
    findings: list[dict[str, Any]] = []
    for path in files:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        findings.extend(scan_text(path.relative_to(root).as_posix(), text, decisions))
    return {
        "schema_version": SCHEMA,
        "decisions": len(decisions),
        "files": [path.relative_to(root).as_posix() for path in files],
        "findings": findings,
        "clean": not findings,
    }


def summary(result: dict[str, Any]) -> str:
    findings = result["findings"]
    if not findings:
        return (
            f"ISEE context check: clean · {len(result['files'])} instruction file(s) · "
            f"{result['decisions']} decision(s)"
        )
    shown = [
        f"{item['path']}{'' if item['line'] is None else ':' + str(item['line'])} {item['message']}"
        for item in findings[:3]
    ]
    if len(findings) > 3:
        shown.append(f"{len(findings) - 3} more")
    return (
        f"ISEE context check: {len(findings)} finding(s) · " + " · ".join(shown)
        + " → update the instructions or the records"
    )
