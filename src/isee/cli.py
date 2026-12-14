#!/usr/bin/env python3
"""Project ISEE governance into Copilot and orchestrate agentic flow gates."""

from __future__ import annotations

import argparse
import ast
import functools
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


VERSION = "0.4.15"
RESOLUTION_SCHEMA = "adrp-resolution/v1"
MANIFEST_SCHEMA = "isee-execution-manifest/v1"
DEFAULT_ENTRY_POINT = "repository-development"
MINIMUM_ASRP_VERSION = (0, 2, 0)
MINIMUM_ADRP_VERSION = (0, 2, 0)
AERP_RECORD_SCHEMA = "aerp-evidence-record/v1"
AERP_BUNDLE_SCHEMA = "aerp-evidence-bundle/v1"
HOOK_PATH = ".github/hooks/isee.json"
ASK_OUTCOMES = {"ALWAYS_ASK", "UNRESOLVED"}
APPROVAL_SCHEMA = "isee-approval/v1"
VIEWER_COMMANDS = {"cat", "head", "tail", "wc", "jq", "ls"}
GIT_READ_SUBCOMMANDS = {"status", "log", "diff", "show", "blame", "ls-files", "rev-parse"}
# Options that write files, read outside the repository, or run configured programs.
GIT_UNSAFE_OPTIONS = ("--output", "--no-index", "--ext-diff", "--textconv", "--contents", "--exec")
JQ_FILE_OPTIONS = {"-f", "--from-file", "--rawfile", "--slurpfile", "--args", "--jsonargs", "-L", "--arg", "--argjson"}
READ_ROOTS = (
    ".github/isee",
    ".github/decisions",
    ".github/decision-drafts",
    ".github/structures",
    ".github/structure-drafts",
    ".github/instructions",
)
STATE_PATH_PATTERN = re.compile(
    r"\.github/isee/(?:preflight|approval|execution-manifest|active-intent)\.json"
)
GENERATED_STATE_FILES = {"preflight.json", "approval.json", "execution-manifest.json", "active-intent.json"}
SHELL_TOOL_NAMES = {"bash", "powershell", "shell", "terminal"}
# Tools that only read or plan. Governance never blocks them: an agent must be able to look
# and load its planning skills even while the latest outcome is NEVER or awaits approval.
READ_ONLY_TOOL_NAMES = {"read", "read_file", "view", "search", "grep", "glob", "skill", "report_intent", "ask_user"}
WRITE_TOOL_NAMES = {
    "create",
    "create_file",
    "edit",
    "edit_file",
    "write",
    "write_file",
}
PATH_ARGUMENT_NAMES = {"file", "file_path", "filepath", "filename", "path", "target"}
SHELL_META = set(";&|<>`$\\\n\r(){}*?[]#~!")


class IseeError(RuntimeError):
    """Raised when ISEE integration cannot complete safely."""


def fail(condition: bool, message: str) -> None:
    if not condition:
        raise IseeError(message)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise IseeError(f"file not found: {path}") from exc
    except OSError as exc:
        raise IseeError(f"cannot read {path}: {exc}") from exc
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise IseeError(f"invalid UTF-8 JSON in {path}: {exc}") from exc
    fail(isinstance(value, dict), f"{path} must contain a JSON object")
    return value


def atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temp_path = Path(temporary)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
    finally:
        temp_path.unlink(missing_ok=True)


def atomic_write_json(path: Path, value: dict[str, Any]) -> None:
    atomic_write_text(path, json_text(value))


def json_text(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def command_path(name: str) -> str:
    override = os.environ.get(f"ISEE_{name.upper()}_COMMAND")
    if override:
        return override
    resolved = shutil.which(name)
    if not resolved:
        raise IseeError(f"required command not found: {name}")
    return resolved


def run_json(name: str, arguments: list[str], *, cwd: Path | None = None) -> dict[str, Any]:
    process = subprocess.run(
        [command_path(name), *arguments],
        cwd=cwd,
        text=True,
        capture_output=True,
        check=False,
    )
    if process.returncode != 0:
        detail = process.stderr.strip() or process.stdout.strip()
        if name == "asrp" and "--intent-resolution" in arguments and "unrecognized arguments" in detail:
            raise IseeError("scoped Intent requires ASRP 0.2.0 or later; update the suite CLIs with isee-setup")
        raise IseeError(f"{name} failed ({process.returncode}): {detail}")
    try:
        value = json.loads(process.stdout)
    except json.JSONDecodeError as exc:
        raise IseeError(f"{name} returned invalid JSON: {exc}") from exc
    fail(isinstance(value, dict), f"{name} must return a JSON object")
    return value


def intent_control_coverage(
    resolution: dict[str, Any], manifest: dict[str, Any], root: Path,
) -> dict[str, Any]:
    gates = {
        item.get("gate_id"): item for item in manifest.get("gates", [])
        if isinstance(item, dict) and isinstance(item.get("gate_id"), str)
    }
    requirements = {
        item.get("requirement_id"): item for item in manifest.get("evidence_requirements", [])
        if isinstance(item, dict) and isinstance(item.get("requirement_id"), str)
    }
    entry_point = manifest.get("entry_point", {})
    required_gates = set(entry_point.get("required_gates", [])) if isinstance(entry_point, dict) else set()
    entries = []
    for active in resolution.get("active", []):
        fail(
            isinstance(active, dict) and isinstance(active.get("path"), str),
            "ADRP active entries must include a source path",
        )
        path = resolve_from(active["path"], root)
        record = read_json(path)
        ratification = record.get("ratification")
        fail(
            record.get("schema_version") == "ape-decision-record/v1"
            and record.get("decision_id") == active.get("decision_id")
            and record.get("record_id") == active.get("record_id")
            and record.get("record_version") == active.get("record_version")
            and isinstance(ratification, dict)
            and ratification.get("record_fingerprint") == active.get("record_fingerprint"),
            f"active ADRP source does not match its resolution: {active.get('decision_id')}",
        )
        contract = record.get("execution_contract")
        uncovered = []
        if not isinstance(contract, dict):
            uncovered.append("execution_contract is missing; legacy Intent must be re-ratified")
            disposition = None
            controls = []
        else:
            disposition = contract.get("disposition")
            controls = contract.get("controls")
            if not isinstance(controls, list):
                controls = []
            if disposition == "unresolved":
                uncovered.append("execution_contract disposition is unresolved")
            elif disposition == "no_additional_controls":
                if controls != []:
                    uncovered.append("no_additional_controls must not declare controls")
            elif disposition == "mapped_controls":
                if not isinstance(controls, list) or not controls:
                    uncovered.append("mapped_controls must declare at least one control")
                    controls = []
                for control in controls:
                    if not isinstance(control, dict):
                        uncovered.append("execution_contract contains an invalid control")
                        continue
                    gate_id = control.get("gate_id")
                    requirement_id = control.get("evidence_requirement_id")
                    gate = gates.get(gate_id) if isinstance(gate_id, str) else None
                    requirement = requirements.get(requirement_id) if isinstance(requirement_id, str) else None
                    if not isinstance(gate_id, str) or gate is None or gate_id not in required_gates:
                        uncovered.append(f"gate {gate_id!r} is not required by the selected entry point")
                    if requirement is None:
                        uncovered.append(f"Evidence requirement {requirement_id!r} is not in the manifest")
                    elif not isinstance(requirement.get("gate_refs"), list) or gate_id not in requirement["gate_refs"]:
                        uncovered.append(f"Evidence requirement {requirement_id!r} is not linked to gate {gate_id!r}")
                    if requirement is not None and control.get("required_result") not in requirement.get("required_results", []):
                        uncovered.append(
                            f"Evidence requirement {requirement_id!r} does not accept result {control.get('required_result')!r}"
                        )
                    if gate is not None and control.get("blocking") is not (gate.get("mode") == "blocking"):
                        uncovered.append(f"control blocking expectation does not match gate {gate_id!r}")
            else:
                uncovered.append(f"execution_contract disposition {disposition!r} is invalid")
        entries.append({
            "decision_id": active["decision_id"],
            "title": active.get("title", record.get("title", active["decision_id"])),
            "intent_binding": {
                key: active[key]
                for key in ("decision_id", "record_id", "record_version", "record_fingerprint")
            },
            "decision_statement": record.get("decision_statement", ""),
            "disposition": disposition,
            "basis": contract.get("basis") if isinstance(contract, dict) else None,
            "controls": controls,
            "uncovered": uncovered,
            "covered": not uncovered,
        })
    return {
        "complete": bool(entries) and all(item["covered"] for item in entries),
        "decisions": entries,
    }


def render_context(
    resolution: dict[str, Any], manifest: dict[str, Any],
    coverage: dict[str, Any] | None = None,
) -> str:
    active = resolution.get("active", [])
    gates = manifest.get("gates", [])
    requirements = manifest.get("evidence_requirements", [])
    lines = [
        "# Active ISEE context",
        "",
        "> Generated projection. Canonical ADRP and ASRP records remain authoritative.",
        "",
        f"**Scope:** `{manifest['scope']}`",
        f"**Entry point:** `{manifest['entry_point']['entry_point_id']}`",
        f"**Runner:** `{manifest['entry_point']['runner']}`",
        f"**Manifest fingerprint:** `{manifest['integrity']['manifest_fingerprint']}`",
        "",
        "## Intent",
        "",
    ]
    if not active:
        lines.append("- No active Intent resolved. Do not infer permission.")
    for item in active:
        lines.extend(
            [
                f"- **{item['decision_id']} — {item['title']}**",
                f"  - Version: `{item['record_version']}`",
                f"  - Fingerprint: `{item['record_fingerprint']}`",
                f"  - Canonical path: `{item['path']}`",
            ]
        )
    lines.extend([
        "", "## Intent control coverage", "",
        "Structural mapping only: valid gate/Evidence references do not establish semantic completeness or legal/regulatory compliance.",
        "",
    ])
    if coverage is None:
        lines.append("- Not evaluated; run `isee preflight` before execution.")
    else:
        for item in coverage["decisions"]:
            statement = json.dumps(item["decision_statement"], ensure_ascii=False)
            lines.append(f"- **{item['decision_id']} — {item['title']}**: {statement}")
            lines.append(f"  - Execution contract: `{item['disposition']}` — {item['basis'] or 'no basis recorded'}")
            controls = json.dumps(item["controls"], ensure_ascii=False)
            lines.append(f"  - Ratified gate/Evidence obligations: {controls}")
            if item["covered"]:
                lines.append("  - Structural mapping to the selected Structure is verified; semantic sufficiency is not evaluated here.")
            else:
                lines.append(
                    f"  - Uncovered ({'; '.join(item['uncovered'])}); "
                    "review the ratified Intent contract and selected ASRP controls."
                )
    lines.extend(["", "## Structure", ""])
    for item in manifest["structure_bindings"]:
        lines.append(
            f"- `{item['structure_id']}` v{item['record_version']} — `{item['record_fingerprint']}`"
        )
    lines.extend(["", "## Gates", ""])
    if not gates:
        lines.append("- No gates recorded.")
    for gate in gates:
        lines.append(f"- **{gate['name']}** — `{gate['mode']}`")
    lines.extend(["", "## Required Evidence", ""])
    if not requirements:
        lines.append("- No Evidence requirements recorded.")
    for requirement in requirements:
        results = ", ".join(f"`{item}`" for item in requirement["required_results"])
        lines.append(
            f"- **{requirement['requirement_id']}**: "
            f"{requirement['evidence_type']} for `{requirement['subject']}`; "
            f"accepted result: {results}"
        )
    lines.extend(
        [
            "",
            "## Working rules",
            "",
            "1. Preserve the listed ADRP and ASRP fingerprints in plans, approvals, and traces.",
            "2. Do not weaken blocking gates or ADRP autonomy boundaries.",
            "3. Ask before an `ALWAYS_ASK` or `UNRESOLVED` action unless its current plan was already approved.",
            "4. Never perform an action whose resolved autonomy is `NEVER`.",
            "5. Produce and verify the required AERP Evidence.",
            "6. Keep failed, warning, error, and inconclusive Evidence visible.",
            "7. Route material Evidence or drift back to Intent or Structure review.",
            "",
        ]
    )
    return "\n".join(lines)


def render_instructions(context_path: str, manifest_path: str) -> str:
    return "\n".join(
        [
            "---",
            'applyTo: "**"',
            "---",
            "",
            "# ISEE governance",
            "",
            "Before planning or making a material change, run `isee status --summary`.",
            f"When it reports a current preflight, read `{context_path}` and `{manifest_path}`;",
            "until the first preflight, those files do not exist yet.",
            "",
            "- Follow active ADRP Intent and ASRP Structure.",
            "- Reuse a current preflight when scope, action, and entry point match; otherwise run scoped preflight.",
            "- If the matching preflight is authorized and the change stays within existing approvals, "
            "proceed without asking again. Routine changes that preserve governed behavior "
            "do not need a new policy decision.",
            "- Escalate only material policy changes that existing Intent does not settle. "
            "A general authorization to edit is not approval to expand the governed activity.",
            "- Stop on `NEVER`, or when the closest recorded boundary is a `NEVER`; request human approval "
            "for an unapproved `ALWAYS_ASK` or `UNRESOLVED`.",
            "- Reuse existing Structure and gates when Intent changes.",
            "- Stop if a ratified Intent execution contract does not map to the selected Structure.",
            "- Preserve their exact fingerprints in plans and execution metadata.",
            "- Do not bypass blocking gates.",
            "- Do not treat missing governance as permission.",
            "- Produce the required AERP Evidence after execution.",
            "- Never report an unexecuted, failed, error, or inconclusive check as passed.",
            "",
            "If these files are stale, missing, contradictory, or cannot be validated, stop",
            "and refresh via scoped ISEE preflight rather than guessing. Report any remaining blocker.",
            "",
        ]
    )


HOOK_SUBCOMMANDS = {
    "sessionStart": "session-start",
    "permissionRequest": "permission-request",
    "preToolUse": "pre-tool-use",
}


BROKEN_INSTALL_CONTEXT = json.dumps(
    {
        "additionalContext": "ISEE hooks are inactive: the `isee` command is installed but failed to run. "
        "Normal Copilot permission prompts apply. Mention this to the user once; do not try to "
        "repair it unless they ask (the isee-setup skill can reinstall it)."
    }
)


def hook_entry(subcommand: str, plugin: bool = False) -> dict[str, Any]:
    invocation = f"isee {subcommand}" + (" --plugin" if plugin else "")
    # A failing preToolUse hook denies every call. ISEE hooks only add guardrails on top of normal
    # permissions, so a missing, broken, or older isee falls back to the normal permission flow.
    if subcommand == "session-start":
        fallback = BROKEN_INSTALL_CONTEXT.replace("'", "'\\''")
        bash = f"command -v isee >/dev/null 2>&1 || exit 0; {invocation} 2>/dev/null || {{ [ -d .github/decisions ] && printf '%s' '{fallback}'; }}; exit 0"
    else:
        bash = f"command -v isee >/dev/null 2>&1 || exit 0; {invocation} 2>/dev/null; exit 0"
    return {
        "type": "command",
        "bash": bash,
        "powershell": f"if (Get-Command isee -ErrorAction SilentlyContinue) {{ {invocation} 2>$null }}; exit 0",
        "timeoutSec": 5,
    }


def is_isee_hook(item: Any, subcommand: str, plugin: bool = False) -> bool:
    if not isinstance(item, dict) or not isinstance(item.get("bash"), str):
        return False
    bash = item["bash"]
    return f"isee {subcommand}" in bash and ("--plugin" in bash) == plugin


def render_hooks(plugin: bool = False) -> dict[str, Any]:
    return {
        "version": 1,
        "hooks": {
            event: [hook_entry(subcommand, plugin)]
            for event, subcommand in HOOK_SUBCOMMANDS.items()
        },
    }


def repository_hook_installed(root: Path, subcommand: str) -> bool:
    try:
        hooks = read_json(root / HOOK_PATH).get("hooks")
    except IseeError:
        return False
    if not isinstance(hooks, dict):
        return False
    event = next(name for name, value in HOOK_SUBCOMMANDS.items() if value == subcommand)
    entries = hooks.get(event)
    return isinstance(entries, list) and any(is_isee_hook(item, subcommand) for item in entries)


def ensure_hooks(path: Path) -> None:
    expected = render_hooks()
    if not path.exists():
        atomic_write_json(path, expected)
        return

    existing = read_json(path)
    fail(existing.get("version") == 1, f"unsupported hook file version in {path}")
    hooks = existing.get("hooks")
    fail(isinstance(hooks, dict), f"{path} must contain a hooks object")
    changed = False
    for event, entries in expected["hooks"].items():
        configured = hooks.setdefault(event, [])
        fail(isinstance(configured, list), f"{path}: hooks.{event} must be an array")
        subcommand = HOOK_SUBCOMMANDS[event]
        kept = [item for item in configured if not is_isee_hook(item, subcommand) or item == entries[0]]
        if not any(item == entries[0] for item in kept):
            kept.append(entries[0])
        if kept != configured:
            hooks[event] = kept
            changed = True
    if changed:
        atomic_write_json(path, existing)


def project_root() -> Path:
    return Path(os.environ.get("COPILOT_PROJECT_DIR", os.getcwd())).resolve()


def read_hook_payload() -> dict[str, Any] | None:
    try:
        value = json.load(sys.stdin)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    if not isinstance(value, dict):
        return None
    # preToolUse sends toolArgs; permissionRequest sends the same arguments as toolInput.
    if "toolArgs" not in value and isinstance(value.get("toolInput"), dict):
        value["toolArgs"] = value["toolInput"]
    return value


def current_manifest(root: Path, preflight: dict[str, Any]) -> dict[str, Any] | None:
    path = root / ".github/isee/execution-manifest.json"
    manifest = read_optional_json(path)
    if manifest is None:
        return None
    integrity = manifest.get("integrity")
    fingerprint = integrity.get("manifest_fingerprint") if isinstance(integrity, dict) else None
    digest = preflight.get("manifest_digest")
    if (
        manifest.get("schema_version") == MANIFEST_SCHEMA
        and isinstance(fingerprint, str)
        and bool(fingerprint)
        and preflight.get("manifest_fingerprint") == fingerprint
        and digest is not None
        and digest == file_digest(path)
    ):
        return manifest
    return None


def source_key(value: str, root: Path) -> str:
    path = Path(value)
    resolved = (path if path.is_absolute() else Path.cwd() / path).resolve()
    try:
        return resolved.relative_to(root.resolve()).as_posix()
    except ValueError:
        return resolved.as_posix()


def file_digest(path: Path) -> str | None:
    try:
        return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
    except OSError:
        return None


def source_files(path: Path) -> list[Path]:
    if path.is_file():
        return [path]
    return sorted(item for item in path.rglob("*") if item.is_file())


def source_digest(key: str, root: Path) -> str:
    path = root / key
    if not path.exists():
        return "missing"
    digest = hashlib.sha256()
    for item in source_files(path):
        name = item.relative_to(path).as_posix() if path.is_dir() else item.name
        content_digest = file_digest(item)
        if content_digest is None:
            return "unreadable"
        digest.update(name.encode("utf-8") + b"\0")
        digest.update(bytes.fromhex(content_digest.removeprefix("sha256:")))
    return "sha256:" + digest.hexdigest()


def source_digests(values: list[str], root: Path) -> dict[str, str]:
    keys = sorted({source_key(value, root) for value in values})
    return {key: source_digest(key, root) for key in keys}


def canonical_source(path: Path, directory: Path) -> bool:
    return (
        path.resolve() == path and path.is_relative_to(directory) and path.exists()
        and all(item.resolve() == item for item in source_files(path))
    )


def complete_governance_sources(sources: dict[str, str], root: Path) -> bool:
    return sources.keys() == set(GOVERNED_SOURCE_DIRS.values()) and all(
        (root / key).is_dir() and canonical_source(root / key, root / key)
        for key in sources
    )


def read_optional_json(path: Path) -> dict[str, Any] | None:
    try:
        return read_json(path)
    except IseeError:
        return None


def governance_status(root: Path) -> dict[str, Any]:
    root = root.resolve()
    preflight = read_optional_json(root / ".github/isee/preflight.json")
    if preflight is None:
        decisions = root / ".github/decisions"
        return {
            "present": False,
            "governed": decisions.is_dir(),
            "intent_recorded": decisions.is_dir() and any(decisions.rglob("*.json")),
            "sources_governed": False,
            "historical": False,
            "intent_coverage_complete": False,
            "authorized": False,
        }
    autonomy = preflight.get("autonomy")
    outcome = autonomy.get("outcome") if isinstance(autonomy, dict) else None
    sources = preflight.get("sources")
    sources_recorded = isinstance(sources, dict)
    changed = (
        sorted(key for key, value in sources.items() if source_digest(key, root) != value)
        if sources_recorded
        else []
    )
    manifest = current_manifest(root, preflight)
    manifest_current = manifest is not None
    scoped_intent = preflight.get("scoped_intent")
    scope_intent_current = bool(
        manifest and isinstance(scoped_intent, list) and scoped_intent
        and manifest.get("intent_bindings") == scoped_intent
    )
    intent_coverage = preflight.get("intent_coverage")
    coverage_decisions = intent_coverage.get("decisions") if isinstance(intent_coverage, dict) else None
    expected_decisions = {
        item["decision_id"] for item in manifest.get("intent_bindings", [])
    } if manifest else set()
    recorded_decisions = {
        item.get("decision_id") for item in coverage_decisions if isinstance(item, dict)
    } if isinstance(coverage_decisions, list) else set()
    intent_coverage_recorded = bool(
        isinstance(intent_coverage, dict)
        and isinstance(coverage_decisions, list)
        and len(coverage_decisions) == len(expected_decisions)
        and recorded_decisions == expected_decisions
    )
    intent_coverage_complete = bool(
        intent_coverage_recorded and intent_coverage.get("complete") is True
        and all(item.get("covered") is True for item in coverage_decisions)
    )
    current = (
        manifest_current and scope_intent_current and intent_coverage_recorded
        and sources_recorded and not changed
    )
    sources_governed = sources_recorded and complete_governance_sources(sources, root)
    historical = preflight.get("historical", False)
    approval = read_optional_json(root / ".github/isee/approval.json")
    approved = bool(
        current
        and intent_coverage_complete
        and not historical
        and approval is not None
        and approval.get("schema_version") == APPROVAL_SCHEMA
        and approval.get("manifest_fingerprint") == preflight.get("manifest_fingerprint")
        and approval.get("manifest_digest") == preflight.get("manifest_digest")
        and approval.get("action") == preflight.get("action")
        and approval.get("scope") == preflight.get("scope")
        and approval.get("outcome") == outcome
        and approval.get("sources") == sources
    )
    nearby = preflight.get("near_matches") if isinstance(preflight.get("near_matches"), list) else []
    near_never = next(
        (item for item in nearby if isinstance(item, dict) and item.get("boundary") == "never"), None
    ) if outcome != "NEVER" else None
    authorized = (
        current
        and intent_coverage_complete
        and not historical
        and sources_governed
        and near_never is None
        and (outcome == "PROCEED" or (outcome in ASK_OUTCOMES and approved))
    )
    return {
        "present": True,
        "governed": True,
        "outcome": outcome,
        "action": preflight.get("action"),
        "scope": preflight.get("scope"),
        "entry_point": manifest["entry_point"]["entry_point_id"] if manifest else None,
        "as_of": preflight.get("as_of"),
        "manifest_fingerprint": preflight.get("manifest_fingerprint"),
        "current": current,
        "manifest_current": manifest_current,
        "scope_intent_current": scope_intent_current,
        "intent_coverage_recorded": intent_coverage_recorded,
        "intent_coverage_complete": intent_coverage_complete,
        "sources_recorded": sources_recorded,
        "historical": historical,
        "changed_sources": changed,
        "sources_governed": sources_governed,
        "approved": approved,
        "approved_by": approval.get("approved_by") if approved and approval else None,
        "authorized": authorized,
        "near_never": near_never,
    }


def status_summary(status: dict[str, Any]) -> str:
    if not status["present"]:
        if status["governed"] and not status.get("intent_recorded", True):
            return (
                "ISEE: no Intent recorded yet → record the first decisions with the "
                "context-wizard agent or `adrp`, then run `isee preflight`"
            )
        if status["governed"]:
            return "ISEE: no preflight yet → run `isee preflight` before material changes"
        return "ISEE: not initialised in this repository"
    parts = [f"ISEE: {status['outcome'] or 'UNKNOWN'}"]
    if status["outcome"] in ASK_OUTCOMES:
        parts.append(f"approved by {status['approved_by']}" if status["approved"] else "not approved")
    if status["current"]:
        parts.append("current")
    elif status["changed_sources"]:
        parts.append("STALE (changed: " + ", ".join(status["changed_sources"]) + ")")
    elif not status["sources_recorded"]:
        parts.append("STALE (preflight predates source tracking)")
    elif not status["intent_coverage_recorded"]:
        parts.append("STALE (preflight predates Intent control coverage)")
    elif not status["manifest_current"]:
        parts.append("STALE (manifest missing, changed, or from an older preflight)")
    else:
        parts.append("STALE (preflight predates scoped Intent)")
    if status.get("action"):
        parts.append(f"action \"{status['action']}\"")
    if status["current"]:
        parts.append(f"scope \"{status['scope']}\"")
        parts.append(f"entry {status['entry_point']}")
    if status["current"] and not status["sources_governed"]:
        parts.append("use the complete .github/decisions and .github/structures directories for auto-approval")
    if status["current"] and not status["intent_coverage_complete"]:
        parts.append("unmapped Intent obligations; review ratified contracts and ASRP gates")
    line = " · ".join(parts)
    if not status["current"]:
        line += " → rerun `isee preflight`"
    elif status["historical"] or not status["sources_governed"]:
        line += " → inspection only; rerun `isee preflight` with the default sources and current time"
    elif not status["intent_coverage_complete"]:
        line += " → review the ratified Intent contract and selected ASRP gates"
    elif status.get("near_never"):
        near = status["near_never"]
        line += (
            f" → close to NEVER \"{near['action']}\" ({near['decision_id']}); do not execute. Rerun "
            "`isee preflight` with that wording, or record a decision that covers this wording"
        )
    elif status["outcome"] in ASK_OUTCOMES and not status["approved"]:
        line += " → ask a human to run `isee approve`"
    elif status["outcome"] == "NEVER":
        line += " → do not execute"
    return line


def tool_paths(tool_args: dict[str, Any]) -> list[str]:
    paths: list[str] = []

    def collect(value: Any) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if key.casefold() in PATH_ARGUMENT_NAMES and isinstance(item, str):
                    paths.append(item)
                else:
                    collect(item)
        elif isinstance(value, list):
            for item in value:
                collect(item)

    collect(tool_args)
    return paths


def is_within(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def in_evidence_root(target: Path, root: Path) -> bool:
    root = root.resolve()
    try:
        relative = target.resolve().relative_to(root).parts
    except ValueError:
        return False
    if len(relative) > 1 and relative[0] == "evidence":
        return True
    if len(relative) > 2 and relative[:2] == (".github", "evidence"):
        return True
    if len(relative) > 2 and relative[:2] == (".github", "isee") and relative[2].endswith("-run"):
        return len(relative) > 3
    # Git-Ape deployment traces: .azure/deployments/<id>/evidence/...
    return len(relative) > 4 and relative[:2] == (".azure", "deployments") and relative[3] == "evidence"


def permitted_write_path(value: str, root: Path, cwd: Path) -> bool:
    target = Path(value)
    if not target.is_absolute():
        target = cwd / target
    return in_evidence_root(target, root)


def safe_shell_argv(command: str) -> list[str] | None:
    segments = split_shell(command)
    return segments[0] if segments and len(segments) == 1 else None


def split_shell(command: str) -> list[list[str]] | None:
    """Split a command into argv segments on unquoted &&, ||, ; and |.

    Returns None for anything that could run or redirect more than the visible words:
    substitution, expansion, redirection, globbing, background jobs, or escapes.
    """
    segments: list[str] = []
    current: list[str] = []
    quote: str | None = None
    index = 0
    while index < len(command):
        character = command[index]
        if quote == "'":
            if character == "'":
                quote = None
            current.append(character)
        elif quote == '"':
            if character in "$`\\\n!":
                return None
            if character == '"':
                quote = None
            current.append(character)
        elif character in "'\"":
            quote = character
            current.append(character)
        elif command.startswith("&&", index) or command.startswith("||", index):
            segments.append("".join(current))
            current = []
            index += 1
        elif character in ";|":
            segments.append("".join(current))
            current = []
        elif character in SHELL_META:
            return None
        else:
            current.append(character)
        index += 1
    if quote is not None:
        return None
    segments.append("".join(current))
    result = []
    for segment in segments:
        try:
            argv = shlex.split(segment, posix=True)
        except ValueError:
            return None
        if not argv:
            return None
        result.append(argv)
    return result


def invocation(
    values: set[str] | None = None,
    flags: set[str] | None = None,
    positionals: bool = True,
    outputs: dict[str, str] | None = None,
    required_outputs: set[str] | None = None,
    evidence_outputs: set[str] | None = None,
    requires_authorization: bool = False,
    draft_outputs: dict[str, str] | None = None,
) -> dict[str, Any]:
    return {
        "values": values or set(),
        "flags": flags or set(),
        "positionals": positionals,
        "outputs": outputs or {},
        "required_outputs": required_outputs or set(),
        "evidence_outputs": evidence_outputs or set(),
        "requires_authorization": requires_authorization,
        "draft_outputs": draft_outputs or {},
    }


AERP_NEW_VALUES = {
    "--artifact", "--artifact-role", "--artifact-root", "--claim", "--control-ref", "--correlation",
    "--criteria-ref", "--decision", "--derived-from", "--environment", "--identity", "--invocation-id",
    "--method", "--method-version", "--observed-at", "--output", "--policy-ref", "--producer",
    "--producer-version", "--result", "--revokes", "--structure", "--subject", "--subject-digest",
    "--subject-uri", "--summary", "--supersedes", "--target", "--type", "--valid-from", "--valid-until",
}
AERP_BUNDLE_VALUES = {
    "--decision", "--environment", "--identity", "--invocation-id", "--observed-at", "--output",
    "--producer", "--producer-version", "--structure", "--target",
}

# Every auto-approved CLI call is listed with its exact options. Option abbreviations, unknown
# options, and repeated outputs fall back to the normal prompt.
CLI_INVOCATIONS: dict[tuple[str, str], dict[str, Any]] = {
    ("isee", "doctor"): invocation(positionals=False),
    ("isee", "status"): invocation(flags={"--summary"}, positionals=False),
    ("isee", "context-check"): invocation(flags={"--summary"}, positionals=False),
    ("isee", "evaluate"): invocation(values={"--manifest", "--evidence", "--preflight"}, flags={"--summary"}, positionals=False),
    ("isee", "preflight"): invocation(
        values={"--decisions", "--structures", "--scope", "--entry-point", "--action", "--output-dir", "--instructions"},
        flags={"--require-proceed", "--summary"},
        positionals=False,
    ),
    ("adrp", "validate"): invocation(values={"--target"}, flags={"--require-ratified"}),
    ("adrp", "validate-source"): invocation(values={"--target"}),
    ("adrp", "validate-quality"): invocation(values={"--target"}),
    ("adrp", "assess"): invocation(values={"--target", "--as-of"}),
    ("adrp", "fingerprint"): invocation(values={"--target"}),
    ("adrp", "inspect"): invocation(values={"--as-of"}, flags={"--include-content"}),
    ("adrp", "resolve"): invocation(values={"--scope", "--as-of"}),
    ("adrp", "autonomy"): invocation(values={"--scope", "--action", "--as-of"}),
    ("adrp", "graph"): invocation(values={"--as-of"}),
    ("adrp", "verify-set"): invocation(flags={"--require-ratified"}),
    ("adrp", "verify-signatures"): invocation(values={"--registry", "--as-of"}),
    ("adrp", "discover"): invocation(
        values={"--registry", "--candidate", "--candidates-file", "--as-of"}, positionals=False
    ),
    ("asrp", "validate"): invocation(values={"--target"}),
    ("asrp", "fingerprint"): invocation(values={"--target"}),
    ("asrp", "inspect"): invocation(values={"--target"}),
    ("asrp", "verify"): invocation(values={"--artifact-root"}),
    ("asrp", "resolve"): invocation(values={"--scope", "--as-of"}),
    ("asrp", "graph"): invocation(),
    ("asrp", "compile"): invocation(
        values={"--scope", "--entry-point", "--as-of", "--output"},
        outputs={"--output": ".github/isee/execution-manifest.json"},
        required_outputs={"--output"},
    ),
    # Scaffolds write new drafts only; ratification and activation stay human steps.
    ("adrp", "new"): invocation(
        values={
            "--decision-id", "--statement", "--scope", "--output", "--title", "--owner", "--authority-status",
            "--proceed", "--always-ask", "--never", "--control", "--no-additional-controls", "--source-uri", "--revises",
        },
        positionals=False,
        draft_outputs={"--output": ".github/decision-drafts"},
    ),
    ("asrp", "new"): invocation(
        values={
            "--structure-id", "--title", "--scope", "--owner", "--entry-point", "--runner", "--gate",
            "--gate-command", "--gate-script", "--artifact-root", "--output",
        },
        positionals=False,
        draft_outputs={"--output": ".github/structure-drafts", "--gate-script": "scripts", "--artifact-root": "."},
    ),
    ("aerp", "validate"): invocation(),
    ("aerp", "fingerprint"): invocation(),
    ("aerp", "inspect"): invocation(),
    ("aerp", "verify"): invocation(values={"--artifact-root"}, flags={"--allow-missing-artifacts"}),
    ("aerp", "new"): invocation(
        values=AERP_NEW_VALUES, evidence_outputs={"--output"}, requires_authorization=True
    ),
    ("aerp", "bind"): invocation(values={"--output"}, evidence_outputs={"--output"}, requires_authorization=True),
    ("aerp", "bind-structure"): invocation(
        values={"--output"}, evidence_outputs={"--output"}, requires_authorization=True
    ),
    ("aerp", "bundle-git-ape"): invocation(
        values=AERP_BUNDLE_VALUES, evidence_outputs={"--output"}, requires_authorization=True
    ),
}
GOVERNED_SOURCE_DIRS = {"--decisions": ".github/decisions", "--structures": ".github/structures"}


def resolve_from(value: str, base: Path) -> Path:
    path = Path(value)
    return (path if path.is_absolute() else base / path).resolve()


def is_run_directory(path: Path, root: Path) -> bool:
    try:
        relative = path.relative_to(root.resolve()).parts
    except ValueError:
        return False
    return len(relative) == 3 and relative[:2] == (".github", "isee") and relative[2].endswith("-run")


def preflight_outputs_are_safe(values: dict[str, list[str]], root: Path, cwd: Path) -> bool:
    output_dirs = values.get("--output-dir", [])
    instructions = values.get("--instructions", [])
    if len(output_dirs) > 1 or len(instructions) > 1:
        return False
    output_dir = resolve_from(output_dirs[0] if output_dirs else ".github/isee", cwd)
    canonical_instructions = root / ".github/instructions/isee.instructions.md"
    if output_dir == root / ".github/isee":
        target = resolve_from(instructions[0], cwd) if instructions else resolve_from(
            ".github/instructions/isee.instructions.md", cwd
        )
        return target == canonical_instructions and run_paths_safe(root)
    # Scenario runs keep every projected file inside their own .github/isee/<name>-run/ folder.
    return (
        is_run_directory(output_dir, root)
        and len(instructions) == 1
        and is_within(resolve_from(instructions[0], cwd), output_dir)
    )


def run_paths_safe(root: Path) -> bool:
    state = root / ".github/isee"
    paths = [
        state, *(state / name for name in GENERATED_STATE_FILES | {"context.md"}),
        root / ".github/instructions/isee.instructions.md",
    ]
    return all(path.resolve() == path for path in paths)


def pinned_executable(command: Any, artifacts: list[dict], root: Path) -> list[str] | None:
    argv = safe_shell_argv(command) if isinstance(command, str) else None
    if not argv or not argv[0].startswith("./") or ".." in Path(argv[0]).parts:
        return None
    relative = Path(argv[0]).as_posix()
    path = root / relative
    if path.resolve() != path or in_evidence_root(path, root) or not os.access(path, os.X_OK):
        return None
    digest = file_digest(path)
    if not digest or not any(item["path"] == relative and item["digest"] == digest for item in artifacts):
        return None
    return argv


def changed_artifact(manifest: dict[str, Any], root: Path) -> str | None:
    for artifact in manifest.get("artifacts", []):
        path = root / artifact["path"]
        if path.resolve() != path or not path.is_relative_to(root) or file_digest(path) != artifact["digest"]:
            return artifact["path"]
    return None


def viewer_is_safe(argv: list[str], root: Path, cwd: Path) -> bool:
    if argv[0] not in VIEWER_COMMANDS:
        return False
    tokens = argv[1:]
    if argv[0] == "jq":
        if any(token.partition("=")[0] in JQ_FILE_OPTIONS for token in tokens):
            return False
        positionals = [token for token in tokens if not token.startswith("-")]
        if positionals:
            tokens = [token for token in tokens if token is not positionals[0]]
    read_roots = [(root / directory).resolve() for directory in READ_ROOTS]
    for token in tokens:
        if token.startswith("-") or token.isdigit():
            continue
        target = resolve_from(token, cwd)
        if not (in_evidence_root(target, root) or any(is_within(target, item) for item in read_roots)):
            return False
    return True


def repository_read_is_safe(argv: list[str], root: Path, cwd: Path) -> bool:
    """Read-only grep and git queries that stay inside the repository."""
    if argv[0] == "git":
        return (
            len(argv) >= 2
            and argv[1] in GIT_READ_SUBCOMMANDS
            and not any(token.startswith(GIT_UNSAFE_OPTIONS) for token in argv[2:])
        )
    if argv[0] != "grep":
        return False
    for token in argv[1:]:
        if token.partition("=")[0] in {"-f", "--file"}:
            return False
        if token.startswith("-"):
            continue
        # The pattern is not a path; any word naming an existing path must stay inside the repository.
        target = resolve_from(token, cwd)
        if target.exists() and not is_within(target, root):
            return False
    return True


def segment_is_safe(argv: list[str], root: Path, cwd: Path) -> bool:
    if Path(argv[0]).name != argv[0]:
        return False
    if help_invocation(argv):
        return True
    if len(argv) >= 2 and (argv[0], argv[1]) in CLI_INVOCATIONS:
        return governed_invocation_is_safe(argv, root, cwd)
    return viewer_is_safe(argv, root, cwd) or repository_read_is_safe(argv, root, cwd)


def help_invocation(argv: list[str]) -> bool:
    # Help and version output exit before any subcommand runs, so exact forms carry no side effects.
    if argv[0] not in {"isee", "adrp", "asrp", "aerp"}:
        return False
    if len(argv) == 2:
        return argv[1] in {"-h", "--help", "--version"}
    return len(argv) == 3 and argv[2] in {"-h", "--help"} and re.fullmatch(r"[a-z][a-z-]*", argv[1]) is not None


def governed_invocation_is_safe(argv: list[str], root: Path, cwd: Path) -> bool:
    spec = CLI_INVOCATIONS.get((argv[0], argv[1]))
    if spec is None:
        return False
    values: dict[str, list[str]] = {}
    tokens = argv[2:]
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if not token.startswith("-"):
            if not spec["positionals"]:
                return False
            continue
        # Exact option names only: argparse abbreviations could otherwise smuggle in other outputs.
        name, has_value, inline = token.partition("=")
        if name in spec["flags"] and not has_value:
            continue
        if name not in spec["values"]:
            return False
        if not has_value:
            if index == len(tokens):
                return False
            inline = tokens[index]
            index += 1
        values.setdefault(name, []).append(inline)
    for option, default in spec["outputs"].items():
        given = values.get(option, [])
        if len(given) > 1 or (option in spec["required_outputs"] and not given):
            return False
        target = resolve_from(given[0], cwd) if given else resolve_from(default, cwd)
        if target != (root / default).resolve():
            return False
    if argv[:2] == ["isee", "preflight"] and not preflight_outputs_are_safe(values, root, cwd):
        return False
    if (
        argv[:2] == ["isee", "preflight"] and cwd != root
        and any(option not in values for option in GOVERNED_SOURCE_DIRS)
    ):
        return False
    for option, directory in spec["draft_outputs"].items():
        given = values.get(option, [])
        if len(given) > 1 or (option == "--output" and not given):
            return False
        for value in given:
            target = resolve_from(value, cwd)
            base = (root / directory).resolve()
            if directory == ".":
                if target != base:
                    return False
            elif target.parent != base or target.exists():
                return False
    for option in spec["evidence_outputs"]:
        given = values.get(option, [])
        if len(given) != 1 or not in_evidence_root(resolve_from(given[0], cwd), root):
            return False
    if spec["requires_authorization"] and not governance_status(root)["authorized"]:
        return False
    # Preflight may only read canonical sources, so an agent cannot author its own PROCEED.
    for option, directory in GOVERNED_SOURCE_DIRS.items():
        default = [directory] if argv[:2] == ["isee", "preflight"] else []
        for value in values.get(option, default):
            if not resolve_from(value, cwd).is_relative_to(root / directory):
                return False
    return True


def allowed_shell_segments(segments: list[list[str]] | None, root: Path, cwd: Path, tool: str) -> bool:
    if segments and any(argv[:2] == ["isee", "run"] and not help_invocation(argv) for argv in segments):
        if tool != "bash" or len(segments) != 1 or cwd != root or not run_paths_safe(root):
            return False
        try:
            parse_run_args(segments[0][2:])
        except IseeError:
            return False
        # The command can prepare a plan, but only executes after checking authorization.
        return True
    return bool(segments) and all(segment_is_safe(argv, root, cwd) for argv in segments)


def allowed_manifest_runner(command: str, root: Path) -> bool:
    if not run_paths_safe(root) or not governance_status(root)["authorized"]:
        return False
    argv = safe_shell_argv(command)
    if not argv:
        return False
    try:
        manifest = read_json(root / ".github/isee/execution-manifest.json")
    except IseeError:
        return False
    preflight = read_optional_json(root / ".github/isee/preflight.json")
    if not preflight or not preflight.get("manifest_digest") or manifest.get("schema_version") != MANIFEST_SCHEMA:
        return False
    entry_point = manifest.get("entry_point")
    if not isinstance(entry_point, dict):
        return False
    runner = entry_point.get("runner")
    expected = entry_point.get("command")
    if not isinstance(runner, str) or not isinstance(expected, str):
        return False
    expected_argv = safe_shell_argv(expected)
    return (
        expected_argv == argv
        and Path(argv[0]).name == runner
        and pinned_executable(expected, manifest.get("artifacts", []), root) is not None
        and changed_artifact(manifest, root) is None
    )


def permission_request_allows(payload: dict[str, Any], root: Path) -> bool:
    root = root.resolve()
    tool_name = payload.get("toolName")
    tool_args = payload.get("toolArgs")
    if not isinstance(tool_name, str) or not isinstance(tool_args, dict):
        return False
    normalized_name = tool_name.casefold()
    cwd_value = payload.get("cwd")
    cwd = Path(cwd_value).resolve() if isinstance(cwd_value, str) else root
    if not is_within(cwd, root):
        return False
    if normalized_name in SHELL_TOOL_NAMES:
        command = tool_args.get("command")
        if not isinstance(command, str):
            return False
        segments = split_shell(command)
        return allowed_shell_segments(segments, root, cwd, normalized_name) or (
            normalized_name == "bash" and cwd == root and segments is not None
            and len(segments) == 1 and allowed_manifest_runner(command, root)
        )
    if normalized_name in WRITE_TOOL_NAMES:
        if not governance_status(root)["authorized"]:
            return False
        paths = tool_paths(tool_args)
        return bool(paths) and all(permitted_write_path(path, root, cwd) for path in paths)
    return False


def defaults_write_requested(payload: dict[str, Any]) -> bool:
    tool_name = payload.get("toolName")
    tool_args = payload.get("toolArgs")
    if not isinstance(tool_name, str) or not isinstance(tool_args, dict):
        return False
    normalized_name = tool_name.casefold()
    if normalized_name in {"read", "read_file", "search", "grep", "glob"}:
        return False
    if normalized_name in SHELL_TOOL_NAMES:
        command = tool_args.get("command")
        return isinstance(command, str) and "defaults.json" in command.casefold()
    return any(Path(path).name.casefold() == "defaults.json" for path in tool_paths(tool_args))


def safe_governance_call(payload: dict[str, Any], root: Path) -> bool:
    root = root.resolve()
    tool_name = payload.get("toolName")
    tool_args = payload.get("toolArgs")
    if not isinstance(tool_name, str) or tool_name.casefold() not in SHELL_TOOL_NAMES:
        return False
    if not isinstance(tool_args, dict) or not isinstance(tool_args.get("command"), str):
        return False
    cwd_value = payload.get("cwd")
    cwd = Path(cwd_value).resolve() if isinstance(cwd_value, str) else root
    return is_within(cwd, root) and allowed_shell_segments(
        split_shell(tool_args["command"]), root, cwd, tool_name.casefold(),
    )


def shell_command(payload: dict[str, Any]) -> str | None:
    tool_name = payload.get("toolName")
    tool_args = payload.get("toolArgs")
    if not isinstance(tool_name, str) or tool_name.casefold() not in SHELL_TOOL_NAMES:
        return None
    if not isinstance(tool_args, dict) or not isinstance(tool_args.get("command"), str):
        return None
    return tool_args["command"]


def approval_command(command: str) -> bool:
    words = command.replace(";", " ").replace("&", " ").replace("|", " ").split()
    return any(
        Path(word).name == "isee" and index + 1 < len(words) and words[index + 1] == "approve"
        for index, word in enumerate(words)
    )


def heredoc_read_only(command: str) -> bool:
    lines = command.removesuffix("\n").split("\n")
    if len(lines) < 3:
        return False
    opener = re.fullmatch(
        r"[ \t]*(?:(?P<cat>cat)|python3[ \t]+-I[ \t]+-S[ \t]+-)[ \t]*"
        r"<<[ \t]*(?P<quote>['\"])(?P<tag>[A-Za-z_][A-Za-z0-9_]*)(?P=quote)[ \t]*",
        lines[0],
    )
    if opener is None:
        return False
    tag = opener.group("tag")
    if lines[-1] != tag or tag in lines[1:-1]:
        return False
    if opener.group("cat"):
        return True
    # -I -S keeps project imports, PYTHONPATH and site startup out of the stdin script.
    try:
        statements = ast.parse("\n".join(lines[1:-1])).body
    except (SyntaxError, RecursionError):
        return False
    if not statements:
        return False
    first, *body = statements
    if not (
        isinstance(first, ast.ImportFrom)
        and first.level == 0
        and first.module == "pathlib"
        and [(alias.name, alias.asname) for alias in first.names] == [("Path", None)]
    ):
        return False

    def path_call(node: ast.AST) -> bool:
        return (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "Path"
            and len(node.args) == 1
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
            and not node.keywords
        )

    def read_expression(node: ast.AST) -> bool:
        if isinstance(node, ast.Constant):
            return isinstance(node.value, (str, int, float, bool, type(None)))
        if not isinstance(node, ast.Call) or node.keywords:
            return False
        if isinstance(node.func, ast.Attribute):
            return (
                node.func.attr in {"read_text", "read_bytes", "exists", "is_file", "is_dir", "stat"}
                and path_call(node.func.value)
                and not node.args
            )
        return False

    for statement in body:
        if not isinstance(statement, ast.Expr):
            return False
        expression = statement.value
        if read_expression(expression):
            continue
        if not (
            isinstance(expression, ast.Call)
            and isinstance(expression.func, ast.Name)
            and expression.func.id == "print"
            and not expression.keywords
            and all(read_expression(arg) for arg in expression.args)
        ):
            return False
    return True


def touches_generated_state(payload: dict[str, Any], root: Path) -> bool:
    command = shell_command(payload)
    if command is not None:
        cwd_value = payload.get("cwd")
        root = root.resolve()
        cwd = Path(cwd_value).resolve() if isinstance(cwd_value, str) else root
        segments = split_shell(command)
        if segments is None:
            return bool(STATE_PATH_PATTERN.search(command)) and not (
                payload["toolName"].casefold() == "bash" and heredoc_read_only(command)
            )
        if allowed_shell_segments(segments, root, cwd, payload["toolName"].casefold()):
            return False
        state_dir = (root / ".github/isee").resolve()
        for argv in segments:
            if segment_is_safe(argv, root, cwd):
                continue
            for token in argv[1:]:
                target = resolve_from(token.rpartition("=")[2], cwd)
                if target.parent == state_dir and target.name in GENERATED_STATE_FILES:
                    return True
        return False
    tool_name = payload.get("toolName")
    tool_args = payload.get("toolArgs")
    if not isinstance(tool_name, str) or tool_name.casefold() not in WRITE_TOOL_NAMES:
        return False
    if not isinstance(tool_args, dict):
        return False
    cwd_value = payload.get("cwd")
    cwd = Path(cwd_value) if isinstance(cwd_value, str) else root
    state_dir = (root / ".github/isee").resolve()
    for value in tool_paths(tool_args):
        target = Path(value)
        target = (target if target.is_absolute() else cwd / target).resolve()
        if target.parent == state_dir and target.name in GENERATED_STATE_FILES:
            return True
    return False


def pre_tool_use_decision(payload: dict[str, Any], root: Path) -> dict[str, str] | None:
    command = shell_command(payload)
    if command is not None and approval_command(command):
        return {
            "permissionDecision": "ask",
            "permissionDecisionReason": "`isee approve` records human approval of the current ISEE plan.",
        }
    if touches_generated_state(payload, root):
        return {
            "permissionDecision": "ask",
            "permissionDecisionReason": "This changes generated ISEE governance state; use `isee preflight` or `isee approve`.",
        }
    status = governance_status(root)
    if not status["present"]:
        if defaults_write_requested(payload):
            return {
                "permissionDecision": "deny",
                "permissionDecisionReason": "Editing defaults.json requires a PROCEED ISEE preflight.",
            }
        return None
    outcome = status["outcome"]
    tool_name = payload.get("toolName")
    normalized_name = tool_name.casefold() if isinstance(tool_name, str) else ""
    if normalized_name in READ_ONLY_TOOL_NAMES:
        return None
    is_safe_governance_call = safe_governance_call(payload, root)
    if not status["intent_coverage_complete"] and not is_safe_governance_call:
        if normalized_name not in WRITE_TOOL_NAMES | SHELL_TOOL_NAMES:
            return {
                "permissionDecision": "ask",
                "permissionDecisionReason": (
                    "Active Intent has uncovered execution-control references; review ADRP implementation "
                    "references and the selected ASRP controls before proceeding."
                ),
            }
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": (
                "Active Intent has uncovered execution-control references; review ADRP implementation "
                "references and the selected ASRP controls."
            ),
        }
    if (outcome == "NEVER" or status.get("near_never")) and not is_safe_governance_call:
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": (
                "The latest ISEE preflight outcome is NEVER."
                if outcome == "NEVER"
                else status_summary(status)
            ),
        }
    if outcome in ASK_OUTCOMES and not status["authorized"] and not is_safe_governance_call:
        return {
            "permissionDecision": "ask",
            "permissionDecisionReason": status_summary(status),
        }
    if not status["authorized"] and defaults_write_requested(payload):
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": "Editing defaults.json requires an authorized, current ISEE preflight. "
            + status_summary(status),
        }
    return None


def project(
    resolution: dict[str, Any],
    manifest: dict[str, Any],
    output_dir: Path,
    instructions_path: Path,
    coverage: dict[str, Any] | None = None,
) -> dict[str, Any]:
    fail(resolution.get("schema_version") == RESOLUTION_SCHEMA, "unsupported ADRP resolution")
    fail(manifest.get("schema_version") == MANIFEST_SCHEMA, "unsupported execution manifest")
    intent_path = output_dir / "active-intent.json"
    manifest_path = output_dir / "execution-manifest.json"
    context_path = output_dir / "context.md"
    atomic_write_json(intent_path, resolution)
    atomic_write_json(manifest_path, manifest)
    atomic_write_text(context_path, render_context(resolution, manifest, coverage))
    context_ref = context_path.as_posix()
    manifest_ref = manifest_path.as_posix()
    atomic_write_text(instructions_path, render_instructions(context_ref, manifest_ref))
    return {
        "active_intent": str(intent_path),
        "execution_manifest": str(manifest_path),
        "context": str(context_path),
        "instructions": str(instructions_path),
    }


def command_init(args: argparse.Namespace) -> dict[str, Any]:
    root = Path(args.repository).resolve()
    root.mkdir(parents=True, exist_ok=True)
    paths = [
        root / ".github/decisions",
        root / ".github/structures",
        root / ".github/isee",
        root / ".github/hooks",
        root / ".github/instructions",
        root / "evidence",
    ]
    for path in paths:
        path.mkdir(parents=True, exist_ok=True)
    instructions = root / ".github/instructions/isee.instructions.md"
    if not instructions.exists():
        atomic_write_text(
            instructions,
            render_instructions(".github/isee/context.md", ".github/isee/execution-manifest.json"),
        )
    readme = root / ".github/isee/README.md"
    if not readme.exists():
        atomic_write_text(
            readme,
            "# ISEE generated context\n\nRun `isee preflight` to refresh this directory.\n",
        )
    hooks = root / HOOK_PATH
    ensure_hooks(hooks)
    return {
        "repository": str(root),
        "created": [str(path) for path in paths],
        "instructions": str(instructions),
        "hooks": str(hooks),
    }


def command_project(args: argparse.Namespace) -> dict[str, Any]:
    resolution = read_json(Path(args.intent_resolution))
    manifest = read_json(Path(args.manifest))
    return project(
        resolution,
        manifest,
        Path(args.output_dir),
        Path(args.instructions),
    )


def command_preflight(args: argparse.Namespace) -> dict[str, Any]:
    as_of = args.as_of or utc_now()
    root = project_root()
    decisions = args.decisions or [".github/decisions"]
    structures = args.structures or [".github/structures"]
    sources = [*decisions, *structures]
    fail(args.scope.strip(), "preflight requires an explicit, non-empty scope")
    fail(args.action.strip(), "preflight requires an explicit, non-empty action")
    before = source_digests(sources, root)
    sources_governed = complete_governance_sources(before, root)
    historical = args.as_of is not None
    verification = run_json("adrp", ["verify-set", *decisions])
    fail(verification.get("valid"), "ADRP set verification failed")
    resolution = run_json(
        "adrp",
        ["resolve", *decisions, "--scope", args.scope, "--as-of", as_of],
    )
    fail(resolution.get("active"), "no active ADRP Intent resolved")
    fail(not resolution.get("errors"), "ADRP resolution contains errors")
    autonomy = run_json(
        "adrp",
        [
            "autonomy",
            *decisions,
            "--scope",
            args.scope,
            "--action",
            args.action,
            "--as-of",
            as_of,
        ],
    )
    manifest_output = Path(args.output_dir) / "execution-manifest.json"
    manifest_output.parent.mkdir(parents=True, exist_ok=True)
    # ASRP creates immutable output; only ISEE's generated projection is replaceable.
    with tempfile.TemporaryDirectory(prefix=".compile-", dir=manifest_output.parent) as temporary:
        compiled = Path(temporary) / "manifest.json"
        resolved = Path(temporary) / "intent.json"
        atomic_write_json(resolved, resolution)
        run_json(
            "asrp",
            [
                "compile", *structures, "--scope", args.scope, "--entry-point",
                args.entry_point, "--as-of", as_of, "--intent-resolution", str(resolved),
                "--output", str(compiled),
            ],
        )
        manifest = read_json(compiled)
    expected = {binding_key(item, "intent") for item in resolution["active"]}
    actual = [binding_key(item, "intent") for item in manifest["intent_bindings"]]
    fail(len(actual) == len(expected) and set(actual) == expected, "manifest does not bind all scoped active ADRP Intent")
    fail(
        "unreadable" not in before.values() and source_digests(sources, root) == before,
        "governance sources changed or could not be read during preflight; retry",
    )
    coverage = intent_control_coverage(resolution, manifest, root)
    try:
        instructions_check = context_check_module().check(root, decisions)
    except Exception as exc:
        instructions_check = {"schema_version": "isee-context-check/v1", "error": str(exc), "findings": []}
    fail(
        "unreadable" not in before.values() and source_digests(sources, root) == before,
        "governance sources changed or could not be read during preflight; retry",
    )
    projected = project(
        resolution,
        manifest,
        Path(args.output_dir),
        Path(args.instructions),
        coverage,
    )
    nearby = near_matches(args.action, resolution, autonomy)
    near_never = any(item["boundary"] == "never" for item in nearby) and autonomy.get("outcome") != "NEVER"
    result = {
        "schema_version": "isee-preflight/v1",
        "as_of": as_of,
        "scope": args.scope,
        "action": args.action,
        "autonomy": autonomy,
        "intent_coverage": coverage,
        "permitted_without_confirmation": (
            sources_governed and not historical and coverage["complete"]
            and autonomy.get("outcome") == "PROCEED" and not near_never
        ),
        "near_matches": nearby,
        "sources_governed": sources_governed,
        "historical": historical,
        "projection": projected,
        "manifest_fingerprint": manifest["integrity"]["manifest_fingerprint"],
        "scoped_intent": manifest["intent_bindings"],
        "sources": before,
        "manifest_digest": "sha256:" + hashlib.sha256(json_text(manifest).encode("utf-8")).hexdigest(),
        "context_check": instructions_check,
    }
    atomic_write_json(Path(args.output_dir) / "preflight.json", result)
    if args.require_proceed:
        fail(sources_governed, "--require-proceed needs the complete canonical governance directories")
        fail(not historical, "--require-proceed cannot use a historical preflight")
        fail(coverage["complete"], "--require-proceed needs complete Intent control coverage; review ADRP implementation references and ASRP controls")
        fail(result["permitted_without_confirmation"], f"autonomy outcome is {autonomy.get('outcome')}")
    return result


# Near matches catch paraphrases of recorded boundaries ("disable MFA" for "Disable
# multi-factor authentication"). They never grant anything: a near NEVER blocks the plan
# until preflight runs with the recorded wording or a decision covers the new wording.
def near_matches(action: str, resolution: dict[str, Any], autonomy: dict[str, Any]) -> list[dict[str, Any]]:
    """Recorded boundaries that share most of their content words with the action but did not match it."""
    def plain(text: Any) -> str:
        return " ".join(str(text).split()).casefold()

    matched = autonomy.get("matches") if isinstance(autonomy.get("matches"), dict) else {}
    matched_text = {
        (kind, item.get("decision_id"), plain(item.get("statement")))
        for kind, items in matched.items() if isinstance(items, list)
        for item in items if isinstance(item, dict)
    }
    # An action that is a recorded statement word for word is governed by that statement, not by look-alikes.
    # A mere substring match is not enough: appending recorded wording must not hide a paraphrased NEVER.
    if plain(action).rstrip(".") in {statement.rstrip(".") for _, _, statement in matched_text}:
        return []
    found = []
    for record in resolution.get("active", []):
        autonomy_lists = record.get("autonomy") or {}
        for kind in ("never", "always_ask", "proceed"):
            for boundary in autonomy_lists.get(kind) or []:
                if not isinstance(boundary, str) or (kind, record.get("decision_id"), plain(boundary)) in matched_text:
                    continue
                score = wording_module().closeness(action, boundary)
                if score is not None:
                    found.append({
                        "decision_id": record.get("decision_id"),
                        "boundary": kind,
                        "action": boundary,
                        "score": score,
                    })
    order = {"never": 0, "always_ask": 1, "proceed": 2}
    return sorted(found, key=lambda item: (order[item["boundary"]], -item["score"], item["decision_id"] or ""))



def binding_key(value: dict[str, Any], kind: str) -> tuple[Any, ...]:
    identity = "decision_id" if kind == "intent" else "structure_id"
    return (
        value[identity],
        value["record_id"],
        value["record_version"],
        value["record_fingerprint"],
    )


def check_plan(manifest: dict[str, Any], root: Path) -> list[tuple[dict, str, list[dict]]]:
    gates = {item["gate_id"]: item for item in manifest["gates"]}
    elements = {item["element_id"]: item for item in manifest["elements"]}
    artifacts = manifest["artifacts"]
    plan = []
    for gate_id in manifest["entry_point"]["required_gates"]:
        gate = gates[gate_id]
        commands = [
            elements[ref]["properties"]["isee_check"]
            for ref in gate["element_refs"]
            if ref in elements
            and elements[ref]["element_type"] == "control-gate"
            and "isee_check" in elements[ref]["properties"]
        ]
        fail(len(commands) == 1, f"gate {gate_id} needs one ASRP control-gate isee_check; use its external workflow")
        fail(pinned_executable(commands[0], artifacts, root), f"gate {gate_id} needs a matching local executable artifact")
        requirements = [item for item in manifest["evidence_requirements"] if gate_id in item["gate_refs"]]
        fail(
            all(
                item["evidence_type"] == "assessment"
                and set(item["artifact_roles"]) <= {"report"}
                and item["gate_refs"] == [gate_id]
                for item in requirements
            ),
            f"gate {gate_id} has Evidence requirements that need external capture",
        )
        plan.append((gate, commands[0], requirements))
    fail(plan, "no required gates; use the external execution workflow")
    fail(
        all(item["gate_refs"] for item in manifest["evidence_requirements"]),
        "this entry point has Evidence requirements that need external capture",
    )
    return plan


def evidence_sources(manifest: dict[str, Any], sources: dict[str, str], root: Path) -> list[str]:
    files = sorted({file for source in sources for file in source_files(root / source)})
    arguments = []
    for kind, option, directory, schema, bindings in (
        ("intent", "--decision", ".github/decisions", "ape-decision-record/v1", manifest["intent_bindings"]),
        ("structure", "--structure", ".github/structures", "ape-structure-record/v1", manifest["structure_bindings"]),
    ):
        remaining = {binding_key(item, kind)[:3] for item in bindings}
        key = "decision_id" if kind == "intent" else "structure_id"
        for path in files:
            if not path.is_relative_to(root / directory) or path.suffix != ".json":
                continue
            record = read_optional_json(path)
            if record is None or record.get("schema_version") != schema:
                continue
            identity = (record.get(key), record.get("record_id"), record.get("record_version"))
            if identity in remaining:
                arguments.extend([option, str(path)])
                remaining.remove(identity)
        fail(not remaining, f"canonical {kind} records for the manifest bindings were not found")
    return arguments


def verify_check_inputs(root: Path, preflight: dict[str, Any], manifest: dict[str, Any]) -> None:
    fail(run_paths_safe(root), "ISEE run requires non-symlink governance paths")
    fail(
        read_json(root / ".github/isee/preflight.json") == preflight
        and read_json(root / ".github/isee/execution-manifest.json") == manifest
        and governance_status(root)["authorized"],
        "the authorized ISEE plan changed during the run; rerun preflight",
    )
    changed = changed_artifact(manifest, root)
    fail(changed is None, f"manifest artifact is missing or changed: {changed}")


def observe_check(argv: list[str], root: Path) -> dict[str, Any]:
    report: dict[str, Any] = {"command": argv, "exit_code": None, "result": "error"}
    try:
        process = subprocess.run(
            argv, cwd=root, stdin=subprocess.DEVNULL, capture_output=True,
            text=True, errors="replace", timeout=120, check=False,
        )
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        report["error"] = str(exc)
        return report
    report.update(exit_code=process.returncode, stdout=process.stdout, stderr=process.stderr)
    try:
        payload = json.loads(process.stdout)
    except json.JSONDecodeError:
        return report
    if isinstance(payload, dict):
        if payload.get("passed") is True and process.returncode == 0:
            report["result"] = "passed"
        elif payload.get("passed") is False and process.returncode >= 0:
            report["result"] = "failed"
    return report


def run_gate(
    root: Path, output: Path, preflight: dict[str, Any], manifest: dict[str, Any],
    gate: dict, command: str, requirements: list[dict], sources: list[str],
) -> tuple[dict[str, Any], list[dict]]:
    verify_check_inputs(root, preflight, manifest)
    argv = pinned_executable(command, manifest["artifacts"], root)
    gate_id = gate["gate_id"]
    fail(argv, f"gate executable changed: {gate_id}")
    observed = observe_check(argv, root)
    report = output / "report.json"
    fail(output.resolve() == output, "gate output directory changed during execution")
    atomic_write_json(report, {
        **observed, "gate_id": gate_id, "manifest_fingerprint": preflight["manifest_fingerprint"],
    })
    verify_check_inputs(root, preflight, manifest)
    records, evidence_paths = [], []
    for index, requirement in enumerate(requirements or [{"subject": gate_id, "criteria_refs": []}], 1):
        path = output / f"evidence-{index}.json"
        result = observed["result"]
        arguments = [
            "new", "--type", "assessment", f"--subject={requirement['subject']}",
            f"--claim=Gate {gate_id} reported {result}", f"--summary=See {report.relative_to(root)}",
            "--result", result, "--producer", "ISEE", "--producer-version", VERSION,
            "--identity", "isee:local", f"--method={command}", "--method-version", "1",
            f"--environment={preflight['scope']}", f"--target={manifest['entry_point']['entry_point_id']}",
            f"--correlation=manifest_fingerprint={preflight['manifest_fingerprint']}",
            f"--correlation=gate_id={gate_id}", "--artifact", str(report), "--artifact-role", "report",
            f"--correlation=evidence_requirement_id={requirement['requirement_id']}",
            "--artifact-root", str(root), "--output", str(path), *sources,
            *(f"--criteria-ref={ref}" for ref in requirement["criteria_refs"]),
            *(f"--policy-ref={ref}" for ref in gate["policy_refs"]),
            f"--control-ref={gate_id}",
        ]
        run_json("aerp", arguments, cwd=root)
        fail(
            run_json("aerp", ["verify", str(path), "--artifact-root", str(root)], cwd=root).get("valid"),
            f"Evidence verification failed for gate {gate_id}",
        )
        record = read_json(path)
        for kind, field, manifest_field in (
            ("intent", "decision_bindings", "intent_bindings"),
            ("structure", "structure_bindings", "structure_bindings"),
        ):
            fail(
                {binding_key(item, kind) for item in record[field]}
                == {binding_key(item, kind) for item in manifest[manifest_field]},
                f"{kind} Evidence bindings do not match the manifest",
            )
        records.append(record)
        evidence_paths.append(str(path.relative_to(root)))
    return {
        "gate_id": gate_id, "mode": gate["mode"], "result": observed["result"],
        "report": str(report.relative_to(root)), "evidence": evidence_paths,
    }, records


def command_run(args: argparse.Namespace) -> dict[str, Any]:
    root = project_root()
    fail(Path.cwd().resolve() == root, "run `isee run` from the repository root")
    fail(run_paths_safe(root), "ISEE run requires non-symlink governance paths")
    state = root / ".github/isee"
    preflight = read_optional_json(state / "preflight.json")
    manifest = read_optional_json(state / "execution-manifest.json")
    status = governance_status(root)
    reusable = (
        status.get("current") and status["sources_governed"] and not status["historical"] and preflight and manifest
        and manifest["entry_point"]["entry_point_id"] == args.entry_point
        and (args.scope is None or (preflight["scope"], preflight["action"]) == (args.scope, args.action))
    )
    if not reusable:
        fail(args.scope is not None, "no matching current preflight; rerun with --scope and --action")
        for directory in GOVERNED_SOURCE_DIRS.values():
            source = root / directory
            fail(source.is_dir() and canonical_source(source, source), f"expected canonical sources in {directory}")
        command_preflight(argparse.Namespace(
            decisions=None, structures=None, scope=args.scope,
            action=args.action, entry_point=args.entry_point, as_of=None, require_proceed=False,
            output_dir=".github/isee", instructions=".github/instructions/isee.instructions.md",
        ))
        status = governance_status(root)
        preflight = read_json(state / "preflight.json")
        manifest = read_json(state / "execution-manifest.json")
    fail(
        manifest["entry_point"]["entry_point_id"] == args.entry_point
        and (args.scope is None or (preflight["scope"], preflight["action"]) == (args.scope, args.action)),
        "the requested plan was replaced during preflight; retry",
    )
    if (
        status["current"] and status["sources_governed"]
        and status["intent_coverage_complete"]
        and status["outcome"] in ASK_OUTCOMES and not status["approved"]
    ):
        check_plan(manifest, root)
    if not status["authorized"]:
        message = status_summary(status)
        if not status["sources_governed"]:
            message += "; ISEE run requires canonical governance sources"
        if not status["intent_coverage_complete"]:
            message += "; review the ratified Intent contract and selected ASRP gates"
        raise IseeError(message)
    verify_check_inputs(root, preflight, manifest)
    plan = check_plan(manifest, root)
    sources = evidence_sources(manifest, preflight["sources"], root)
    output = Path(tempfile.mkdtemp(prefix="checks-", suffix="-run", dir=state))
    gates, records = [], []
    try:
        for index, (gate, command, requirements) in enumerate(plan, 1):
            outcome, captured = run_gate(
                root, output / str(index), preflight, manifest, gate, command, requirements, sources,
            )
            gates.append(outcome)
            records.extend(captured)
            if outcome["mode"] == "blocking" and outcome["result"] != "passed":
                break
        verify_check_inputs(root, preflight, manifest)
        # A later gate must not invalidate an earlier report used for evaluation.
        for gate in gates[:-1]:
            for path in gate["evidence"]:
                verified = run_json("aerp", ["verify", str(root / path), "--artifact-root", str(root)], cwd=root)
                fail(verified.get("valid") and read_json(root / path) in records,
                     f"Evidence changed after gate {gate['gate_id']}")
    except IseeError as exc:
        raise IseeError(f"{exc}; run artifacts: {output.relative_to(root)}") from exc
    evaluation = evaluate_records(
        manifest, records, match_gates=True, intent_coverage=preflight["intent_coverage"],
    )
    result = {
        "valid": evaluation["valid"] and len(gates) == len(plan)
        and not any(gate["mode"] == "blocking" and gate["result"] != "passed" for gate in gates),
        "output": str(output.relative_to(root)), "gates": gates, "evaluation": evaluation,
    }
    fail(output.resolve() == output, "run output directory changed during execution")
    atomic_write_json(output / "evaluation.json", result)
    return result


def verify_evidence_artifacts(evidence: Path, root: Path) -> None:
    """Evidence only counts while every referenced artifact still matches its recorded digest."""
    process = subprocess.run(
        [command_path("aerp"), "verify", str(evidence), "--artifact-root", str(root)],
        text=True,
        capture_output=True,
        check=False,
    )
    if process.returncode == 0:
        return
    try:
        report = json.loads(process.stdout)
    except json.JSONDecodeError:
        report = {}
    changed = [
        str(item.get("path"))
        for item in report.get("artifacts", [])
        if isinstance(item, dict) and not item.get("valid")
    ]
    detail = ", ".join(changed) if changed else (process.stderr.strip() or "unknown artifact")
    raise IseeError(f"Evidence artifacts no longer match their recorded digests: {detail}")


def command_evaluate(args: argparse.Namespace) -> dict[str, Any]:
    manifest = read_json(Path(args.manifest))
    fail(manifest.get("schema_version") == MANIFEST_SCHEMA, "unsupported execution manifest")
    evidence = read_json(Path(args.evidence))
    fail(evidence.get("schema_version") in {AERP_RECORD_SCHEMA, AERP_BUNDLE_SCHEMA}, "unsupported AERP evidence")
    run_json("aerp", ["validate", args.evidence])
    verify_evidence_artifacts(Path(args.evidence), project_root())
    records = [evidence] if evidence["schema_version"] == AERP_RECORD_SCHEMA else evidence["records"]
    intent_coverage = None
    if manifest.get("intent_bindings"):
        fail(args.preflight, "evaluating evidence for active Intent requires --preflight")
        preflight = read_json(Path(args.preflight))
        integrity = manifest.get("integrity")
        fingerprint = integrity.get("manifest_fingerprint") if isinstance(integrity, dict) else None
        fail(
            preflight.get("manifest_fingerprint") == fingerprint
            and preflight.get("manifest_digest") == file_digest(Path(args.manifest)),
            "preflight does not match the manifest; rerun isee preflight",
        )
        intent_coverage = preflight.get("intent_coverage")
        fail(
            isinstance(intent_coverage, dict) and intent_coverage.get("complete") is True,
            "preflight has incomplete Intent execution-contract coverage",
        )
        expected = {binding_key(item, "intent") for item in manifest["intent_bindings"]}
        decisions = intent_coverage.get("decisions", [])
        recorded = {
            binding_key(item["intent_binding"], "intent")
            for item in decisions
            if isinstance(item, dict) and isinstance(item.get("intent_binding"), dict)
        }
        fail(recorded == expected, "preflight Intent contracts do not match the manifest bindings")
    return evaluate_records(manifest, records, intent_coverage=intent_coverage)


def evaluate_records(
    manifest: dict[str, Any], records: list[dict[str, Any]], *, match_gates: bool = False,
    intent_coverage: dict[str, Any] | None = None,
) -> dict[str, Any]:
    evidence_intent = {
        binding_key(item, "intent")
        for record in records
        for item in record["decision_bindings"]
    }
    evidence_structure = {
        binding_key(item, "structure")
        for record in records
        for item in record["structure_bindings"]
    }
    expected_intent = {binding_key(item, "intent") for item in manifest["intent_bindings"]}
    expected_structure = {binding_key(item, "structure") for item in manifest["structure_bindings"]}
    missing_intent = sorted(expected_intent - evidence_intent)
    missing_structure = sorted(expected_structure - evidence_structure)

    requirements = []
    for requirement in manifest["evidence_requirements"]:
        matches = []
        for record in records:
            artifact_roles = {item["role"] for item in record["artifacts"]}
            if (
                record["evidence_type"] == requirement["evidence_type"]
                and record["subject"]["name"].casefold() == requirement["subject"].casefold()
                and record["claim"]["result"] in requirement["required_results"]
                and set(requirement["artifact_roles"]) <= artifact_roles
                and set(requirement["criteria_refs"]) <= set(record["claim"]["criteria_refs"])
                and (
                    not match_gates
                    or record["environment"]["correlation_ids"].get("gate_id") in requirement["gate_refs"]
                )
            ):
                matches.append(record["evidence_id"])
        requirements.append(
            {
                "requirement_id": requirement["requirement_id"],
                "satisfied": bool(matches),
                "matching_evidence_ids": matches,
            }
        )
    contract_obligations = []
    if intent_coverage is not None:
        for decision in intent_coverage.get("decisions", []):
            for control in decision.get("controls", []):
                requirement = next(
                    (item for item in manifest["evidence_requirements"]
                     if item["requirement_id"] == control["evidence_requirement_id"]),
                    None,
                )
                expected_binding = binding_key(decision["intent_binding"], "intent")
                matching = [
                    record for record in records
                    for record_binding in record["decision_bindings"]
                    if binding_key(record_binding, "intent") == expected_binding
                ]
                correlation_fingerprint = manifest["integrity"]["manifest_fingerprint"]
                matched = any(
                    record["claim"]["result"] == control["required_result"]
                    and record["environment"]["correlation_ids"].get("gate_id") == control["gate_id"]
                    and record["environment"]["correlation_ids"].get("evidence_requirement_id")
                    == control["evidence_requirement_id"]
                    and record["environment"]["correlation_ids"].get("manifest_fingerprint")
                    == correlation_fingerprint
                    and requirement is not None
                    and record["evidence_type"] == requirement["evidence_type"]
                    and record["subject"]["name"].casefold() == requirement["subject"].casefold()
                    and set(requirement["criteria_refs"]) <= set(record["claim"]["criteria_refs"])
                    and set(requirement["artifact_roles"])
                    <= {artifact["role"] for artifact in record["artifacts"]}
                    for record in matching
                )
                contract_obligations.append({
                    "decision_id": decision["decision_id"],
                    "gate_id": control["gate_id"],
                    "evidence_requirement_id": control["evidence_requirement_id"],
                    "required_result": control["required_result"],
                    "satisfied": matched,
                })
    valid = (
        not missing_intent and not missing_structure
        and all(item["satisfied"] for item in requirements)
        and all(item["satisfied"] for item in contract_obligations)
    )
    return {
        "schema_version": "isee-evaluation/v1",
        "valid": valid,
        "manifest_fingerprint": manifest["integrity"]["manifest_fingerprint"],
        "missing_intent_bindings": [
            {"decision_id": item[0], "record_id": item[1], "record_version": item[2], "record_fingerprint": item[3]}
            for item in missing_intent
        ],
        "missing_structure_bindings": [
            {"structure_id": item[0], "record_id": item[1], "record_version": item[2], "record_fingerprint": item[3]}
            for item in missing_structure
        ],
        "requirements": requirements,
        "intent_contract_obligations": contract_obligations,
    }


def command_doctor(_: argparse.Namespace) -> dict[str, Any]:
    tools = {}
    compatible = True
    for name in ("adrp", "asrp", "aerp"):
        path = command_path(name)
        process = subprocess.run([path, "--version"], text=True, capture_output=True, check=False)
        tools[name] = {
            "path": path,
            "available": process.returncode == 0,
            "version": process.stdout.strip(),
            "error": process.stderr.strip() or None,
        }
        if name == "asrp" and process.returncode == 0:
            version = re.fullmatch(r"asrp (\d+)\.(\d+)\.(\d+)", process.stdout.strip())
            if not version or tuple(map(int, version.groups())) < MINIMUM_ASRP_VERSION:
                compatible = False
                tools[name]["error"] = "scoped Intent requires ASRP 0.2.0 or later; update via isee-setup"
        if name == "adrp" and process.returncode == 0:
            version = re.fullmatch(r"adrp (\d+)\.(\d+)\.(\d+)", process.stdout.strip())
            if not version or tuple(map(int, version.groups())) < MINIMUM_ADRP_VERSION:
                compatible = False
                tools[name]["error"] = "ratified execution contracts require ADRP 0.2.0 or later; update via isee-setup"
    return {"healthy": compatible and all(item["available"] for item in tools.values()), "tools": tools}


def plugin_hook_deferred(args: argparse.Namespace, root: Path) -> bool:
    # Plugin hooks step aside when the repository runs the same ISEE hook, avoiding duplicate decisions.
    return bool(getattr(args, "plugin", False)) and repository_hook_installed(root, args.command)


def command_permission_request(args: argparse.Namespace) -> dict[str, str] | None:
    root = project_root()
    payload = read_hook_payload()
    if plugin_hook_deferred(args, root):
        return None
    if payload is not None and permission_request_allows(payload, root):
        return {"behavior": "allow"}
    return None


def command_pre_tool_use(args: argparse.Namespace) -> dict[str, str] | None:
    root = project_root()
    payload = read_hook_payload()
    if plugin_hook_deferred(args, root) or payload is None:
        return None
    return pre_tool_use_decision(payload, root)


def session_context(root: Path) -> str | None:
    status = governance_status(root)
    if not status["governed"]:
        return None
    lines = ["# ISEE session status", "", status_summary(status), ""]
    # Advisory only: a failing or slow check must never break the session hook.
    try:
        findings = context_check_module().check(root, [".github/decisions"], deep=False)["findings"]
    except Exception:
        findings = []
    if findings:
        lines.extend([
            f"Agent instructions in this repository have {len(findings)} finding(s) against the "
            "decision records. Mention this to the user once and suggest `isee context-check --summary`.",
            "",
        ])
    context = root / ".github/isee/context.md"
    if status["present"] and status["current"] and status["sources_governed"] and not status["historical"] and context.is_file():
        lines.extend([context.read_text(encoding="utf-8"), ""])
    lines.append(
        "Reuse a matching current scope, action, and entry point. For declared local checks, "
        "use the isee-execute skill instead of separate check and Evidence commands."
    )
    return "\n".join(lines)


def command_session_start(args: argparse.Namespace) -> dict[str, str] | None:
    root = project_root()
    read_hook_payload()
    if plugin_hook_deferred(args, root):
        return None
    context = session_context(root)
    return {"additionalContext": context} if context else None


def command_status(_: argparse.Namespace) -> dict[str, Any]:
    return governance_status(project_root())


def wording_module() -> Any:
    if __package__:
        from . import wording as module
    else:
        import wording as module
    return module


def context_check_module() -> Any:
    if __package__:
        from . import context_check
    else:
        import context_check
    return context_check


def context_check_result(root: Path, decisions: list[str]) -> dict[str, Any]:
    result = context_check_module().check(root, decisions)
    status = governance_status(root)
    if status["present"] and not status["current"] and (root / ".github/isee/context.md").is_file():
        result["findings"].append({
            "kind": "stale-projection",
            "severity": "error",
            "path": ".github/isee/context.md",
            "line": None,
            "decision_id": None,
            "message": "the generated ISEE context is from a stale preflight; rerun `isee preflight`",
        })
        result["clean"] = False
    return result


def capture_context_check_evidence(root: Path, result: dict[str, Any], decisions: list[str]) -> str:
    output = root / "evidence/context-check" / utc_now().replace(":", "")
    output.mkdir(parents=True, exist_ok=False)
    report = output / "report.json"
    atomic_write_json(report, result)
    records = context_check_module().load_decisions(root, decisions)
    involved = sorted({item["decision_id"] for item in result["findings"] if item["decision_id"]})
    count = len(result["findings"])
    path = output / "evidence.json"
    run_json("aerp", [
        "new", "--type", "assessment", "--subject=agent instructions",
        f"--claim=Agent instruction files checked against ADRP records: {count} finding(s)",
        f"--summary=See {report.relative_to(root)}",
        "--result", "passed" if result["clean"] else "warning",
        "--producer", "ISEE", "--producer-version", VERSION, "--identity", "isee:local",
        "--method=isee context-check", "--method-version", "1",
        "--environment=local", "--target=agent-instructions",
        "--artifact", str(report), "--artifact-role", "report", "--artifact-root", str(root),
        "--output", str(path),
        *(item for decision_id in involved for item in ("--decision", str(records[decision_id]["path"]))),
    ], cwd=root)
    fail(
        run_json("aerp", ["verify", str(path), "--artifact-root", str(root)], cwd=root).get("valid"),
        "context check Evidence verification failed",
    )
    return path.relative_to(root).as_posix()


def command_context_check(args: argparse.Namespace) -> dict[str, Any]:
    root = project_root()
    decisions = args.decisions or [".github/decisions"]
    result = context_check_result(root, decisions)
    if args.evidence:
        result["evidence"] = capture_context_check_evidence(root, result, decisions)
    return result


def approver_identity() -> str:
    process = subprocess.run(
        ["git", "config", "user.email"], text=True, capture_output=True, check=False
    )
    return process.stdout.strip() or os.environ.get("USER") or "unknown"


def command_approve(args: argparse.Namespace) -> dict[str, Any]:
    root = project_root()
    status = governance_status(root)
    fail(status["present"], "no ISEE preflight to approve; run `isee preflight` first")
    fail(status["current"], "the ISEE preflight is stale; rerun `isee preflight` before approving")
    fail(
        status["intent_coverage_complete"],
        "active Intent has uncovered execution-control references; review ADRP implementation references and ASRP controls",
    )
    fail(status["sources_governed"], "approval requires the complete .github/decisions and .github/structures directories")
    fail(not status["historical"], "historical ISEE preflight is for inspection only")
    fail(status["outcome"] != "NEVER", "a NEVER autonomy outcome cannot be approved")
    fail(
        status.get("near_never") is None,
        "this action is close to a NEVER boundary and cannot be approved: "
        + (f"\"{status['near_never']['action']}\" ({status['near_never']['decision_id']}). " if status.get("near_never") else "")
        + "Rerun `isee preflight` with the recorded wording, or record a decision that covers this wording.",
    )
    fail(
        status["outcome"] in ASK_OUTCOMES,
        f"autonomy outcome {status['outcome']} does not need approval",
    )
    preflight = read_json(root / ".github/isee/preflight.json")
    approval = {
        "schema_version": APPROVAL_SCHEMA,
        "approved_at": utc_now(),
        "approved_by": approver_identity(),
        "note": args.note,
        "action": preflight.get("action"),
        "scope": preflight.get("scope"),
        "outcome": status["outcome"],
        "manifest_fingerprint": preflight.get("manifest_fingerprint"),
        "manifest_digest": preflight.get("manifest_digest"),
        "sources": preflight.get("sources"),
    }
    atomic_write_json(root / ".github/isee/approval.json", approval)
    return approval


def preflight_summary(result: dict[str, Any]) -> str:
    manifest = read_json(Path(result["projection"]["execution_manifest"]))
    gates = manifest.get("gates", [])
    blocking = sum(1 for gate in gates if gate.get("mode") == "blocking")
    requirements = manifest.get("evidence_requirements", [])
    outcome = result["autonomy"].get("outcome", "UNKNOWN")
    entry = manifest.get("entry_point", {})
    line = " · ".join(
        [
            f"ISEE: {outcome}",
            f"entry {entry.get('entry_point_id')} via {entry.get('runner')}",
            f"{len(manifest['intent_bindings'])} active Intent record(s)",
            f"{len(gates)} gate(s), {blocking} blocking",
            f"{len(requirements)} evidence requirement(s)",
            f"manifest {str(result['manifest_fingerprint'])[:19]}…",
        ]
    )
    findings = len(result.get("context_check", {}).get("findings", []))
    if findings:
        line += f" · {findings} instruction finding(s), see `isee context-check --summary`"
    nearby = result.get("near_matches") or []
    near_never = next((item for item in nearby if item["boundary"] == "never"), None)
    if nearby and outcome != "NEVER":
        closest = near_never or nearby[0]
        line += f" · closest recorded: {closest['boundary'].upper()} \"{closest['action']}\" ({closest['decision_id']})"
    if outcome == "NEVER":
        line += " → do not execute"
    elif near_never:
        line += " → close to a NEVER: do not execute or approve; rerun with the recorded wording or record a decision"
    elif result.get("historical") or not result.get("sources_governed", True):
        line += " → inspection only; rerun with the default sources and current time"
    elif not result.get("intent_coverage", {}).get("complete", False):
        line += " → review the ratified Intent contract and selected ASRP gates"
    elif outcome in ASK_OUTCOMES:
        line += " → ask a human to run `isee approve`"
    return line


def evaluation_summary(result: dict[str, Any]) -> str:
    requirements = result["requirements"]
    satisfied = sum(1 for item in requirements if item["satisfied"])
    parts = [
        "ISEE evaluation: " + ("VALID" if result["valid"] else "INVALID"),
        f"{satisfied}/{len(requirements)} evidence requirement(s) satisfied",
    ]
    unmet = [item["requirement_id"] for item in requirements if not item["satisfied"]]
    if unmet:
        parts.append("unmet: " + ", ".join(unmet))
    if result["missing_intent_bindings"]:
        parts.append(f"{len(result['missing_intent_bindings'])} missing Intent binding(s)")
    if result["missing_structure_bindings"]:
        parts.append(f"{len(result['missing_structure_bindings'])} missing Structure binding(s)")
    unmet_contracts = [
        item for item in result.get("intent_contract_obligations", []) if not item["satisfied"]
    ]
    if unmet_contracts:
        parts.append(f"{len(unmet_contracts)} Intent control obligation(s) unmet")
    return " · ".join(parts)


def run_summary(result: dict[str, Any]) -> str:
    parts = ["ISEE run: " + ("VALID" if result["valid"] else "INVALID")]
    parts.extend(f"{gate['gate_id']}: {gate['result']}" for gate in result["gates"])
    unmet = [item["requirement_id"] for item in result["evaluation"]["requirements"] if not item["satisfied"]]
    if unmet:
        parts.append("unmet: " + ", ".join(unmet))
    parts.append(result["output"])
    return " · ".join(parts)


def add_run_arguments(command: argparse.ArgumentParser) -> None:
    command.add_argument("--entry-point", default=DEFAULT_ENTRY_POINT, help="Defaults to repository-development")
    command.add_argument("--scope", help="Scope for a new preflight")
    command.add_argument("--action", help="Exact user action for a new preflight")
    command.add_argument("--summary", action="store_true", help="Print one status line instead of JSON")


def validate_run_args(args: argparse.Namespace) -> argparse.Namespace:
    fail((args.scope is None) == (args.action is None), "use --scope and --action together")
    fail(
        all(value is None or value.strip() for value in (args.entry_point, args.scope, args.action)),
        "run arguments must not be empty",
    )
    return args


def parse_run_args(argv: list[str]) -> argparse.Namespace:
    names = [token.partition("=")[0] for token in argv if token.startswith("--")]
    fail(len(names) == len(set(names)) and "--" not in names, "run options must be exact and not repeated")
    command = argparse.ArgumentParser(allow_abbrev=False, exit_on_error=False, add_help=False)
    add_run_arguments(command)
    try:
        args, unknown = command.parse_known_args(argv)
    except argparse.ArgumentError as exc:
        raise IseeError(str(exc)) from exc
    fail(not unknown and args.entry_point is not None, "invalid run arguments")
    return validate_run_args(args)


def emit(value: dict[str, Any]) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="isee", description=__doc__, allow_abbrev=False)
    root.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    commands = root.add_subparsers(
        dest="command",
        required=True,
        parser_class=functools.partial(argparse.ArgumentParser, allow_abbrev=False),
    )

    init = commands.add_parser("init", help="Scaffold ISEE repository directories and Copilot instructions")
    init.add_argument("--repository", default=".")

    git_hook = commands.add_parser("git-hook", help="Opt in to staged Git pre-commit gates")
    git_hook.add_argument("operation", choices=("install", "uninstall", "check"))

    project_parser = commands.add_parser("project", help="Project resolved Intent and Structure into Copilot context")
    project_parser.add_argument("--intent-resolution", required=True)
    project_parser.add_argument("--manifest", required=True)
    project_parser.add_argument("--output-dir", default=".github/isee")
    project_parser.add_argument("--instructions", default=".github/instructions/isee.instructions.md")

    preflight = commands.add_parser("preflight", help="Resolve Intent, compile Structure, and generate Copilot context")
    preflight.add_argument("--decisions", action="append", help="Defaults to .github/decisions")
    preflight.add_argument("--structures", action="append", help="Defaults to .github/structures")
    preflight.add_argument("--scope", required=True)
    preflight.add_argument("--entry-point", default=DEFAULT_ENTRY_POINT, help="Defaults to repository-development")
    preflight.add_argument("--action", required=True)
    preflight.add_argument("--as-of")
    preflight.add_argument("--output-dir", default=".github/isee")
    preflight.add_argument("--instructions", default=".github/instructions/isee.instructions.md")
    preflight.add_argument("--require-proceed", action="store_true")
    preflight.add_argument("--summary", action="store_true", help="Print one status line instead of JSON")

    add_run_arguments(commands.add_parser("run", help="Preflight and run declared local checks with verified Evidence"))

    evaluate = commands.add_parser("evaluate", help="Compare AERP Evidence with an ISEE execution manifest")
    evaluate.add_argument("--manifest", required=True)
    evaluate.add_argument("--evidence", required=True)
    evaluate.add_argument("--preflight", help="matching ISEE preflight for Intent contract verification")
    evaluate.add_argument("--summary", action="store_true", help="Print one status line instead of JSON")

    commands.add_parser("doctor", help="Check ADRP, ASRP, and AERP availability")

    status = commands.add_parser("status", help="Show whether the latest preflight is current and approved")
    status.add_argument("--summary", action="store_true", help="Print one status line instead of JSON")

    context_check = commands.add_parser(
        "context-check", help="Check agent instruction files against ADRP decision records"
    )
    context_check.add_argument("--decisions", action="append", help="Defaults to .github/decisions")
    context_check.add_argument("--evidence", action="store_true", help="Record the result as AERP Evidence")
    context_check.add_argument("--summary", action="store_true", help="Print one status line instead of JSON")

    approve = commands.add_parser(
        "approve", help="Record human approval of the current ALWAYS_ASK or UNRESOLVED preflight"
    )
    approve.add_argument("--note", help="Optional reason or scope of the approval")

    for name in HOOK_SUBCOMMANDS.values():
        hook = commands.add_parser(name, help=argparse.SUPPRESS)
        hook.add_argument("--plugin", action="store_true", help=argparse.SUPPRESS)
    return root


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "init":
            emit(command_init(args))
        elif args.command == "git-hook":
            if __package__:
                from .git_hooks import command
            else:
                from git_hooks import command

            result = command(args, sys.modules[__name__])
            if result is not None:
                emit(result)
        elif args.command == "project":
            emit(command_project(args))
        elif args.command == "preflight":
            result = command_preflight(args)
            print(preflight_summary(result)) if args.summary else emit(result)
        elif args.command == "evaluate":
            result = command_evaluate(args)
            print(evaluation_summary(result)) if args.summary else emit(result)
            return 0 if result["valid"] else 1
        elif args.command == "run":
            result = command_run(validate_run_args(args))
            print(run_summary(result)) if args.summary else emit(result)
            return 0 if result["valid"] else 1
        elif args.command == "status":
            result = command_status(args)
            print(status_summary(result)) if args.summary else emit(result)
        elif args.command == "context-check":
            result = command_context_check(args)
            print(context_check_module().summary(result)) if args.summary else emit(result)
            return 0 if result["clean"] else 1
        elif args.command == "approve":
            emit(command_approve(args))
        elif args.command == "doctor":
            result = command_doctor(args)
            emit(result)
            return 0 if result["healthy"] else 1
        elif args.command == "permission-request":
            result = command_permission_request(args)
            if result is not None:
                emit(result)
        elif args.command == "pre-tool-use":
            result = command_pre_tool_use(args)
            if result is not None:
                emit(result)
        elif args.command == "session-start":
            result = command_session_start(args)
            if result is not None:
                emit(result)
        else:
            raise IseeError(f"unsupported command: {args.command}")
    except IseeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
