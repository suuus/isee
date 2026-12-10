#!/usr/bin/env python3
"""Project ISEE governance into Copilot and orchestrate agentic flow gates."""

from __future__ import annotations

import argparse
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


VERSION = "0.2.1"
RESOLUTION_SCHEMA = "adrp-resolution/v1"
MANIFEST_SCHEMA = "isee-execution-manifest/v1"
AERP_RECORD_SCHEMA = "aerp-evidence-record/v1"
AERP_BUNDLE_SCHEMA = "aerp-evidence-bundle/v1"
HOOK_PATH = ".github/hooks/isee.json"
ASK_OUTCOMES = {"ALWAYS_ASK", "UNRESOLVED"}
APPROVAL_SCHEMA = "isee-approval/v1"
VIEWER_COMMANDS = {"cat", "head", "tail", "wc", "jq", "ls"}
JQ_FILE_OPTIONS = {"-f", "--from-file", "--rawfile", "--slurpfile", "--args", "--jsonargs", "-L", "--arg", "--argjson"}
READ_ROOTS = (".github/isee", ".github/decisions", ".github/structures", ".github/instructions")
STATE_PATH_PATTERN = re.compile(
    r"\.github/isee/(?:preflight|approval|execution-manifest|active-intent)\.json"
)
GENERATED_STATE_FILES = {"preflight.json", "approval.json", "execution-manifest.json", "active-intent.json"}
SHELL_TOOL_NAMES = {"bash", "powershell", "shell", "terminal"}
WRITE_TOOL_NAMES = {
    "create",
    "create_file",
    "edit",
    "edit_file",
    "write",
    "write_file",
}
PATH_ARGUMENT_NAMES = {"file", "file_path", "filepath", "filename", "path", "target"}
SHELL_META = set(";&|<>`$\\\n\r(){}*?[]#")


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
    atomic_write_text(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def command_path(name: str) -> str:
    override = os.environ.get(f"ISEE_{name.upper()}_COMMAND")
    if override:
        return override
    resolved = shutil.which(name)
    if not resolved:
        raise IseeError(f"required command not found: {name}")
    return resolved


def run_json(name: str, arguments: list[str]) -> dict[str, Any]:
    process = subprocess.run(
        [command_path(name), *arguments],
        text=True,
        capture_output=True,
        check=False,
    )
    if process.returncode != 0:
        detail = process.stderr.strip() or process.stdout.strip()
        raise IseeError(f"{name} failed ({process.returncode}): {detail}")
    try:
        value = json.loads(process.stdout)
    except json.JSONDecodeError as exc:
        raise IseeError(f"{name} returned invalid JSON: {exc}") from exc
    fail(isinstance(value, dict), f"{name} must return a JSON object")
    return value


def render_context(resolution: dict[str, Any], manifest: dict[str, Any]) -> str:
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
            "3. Ask before actions whose resolved autonomy is `ALWAYS_ASK` or `UNRESOLVED`.",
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
            f"Before planning or making a material change, read `{context_path}` and",
            f"`{manifest_path}`.",
            "",
            "- Follow active ADRP Intent and ASRP Structure.",
            "- Preserve their exact fingerprints in plans and execution metadata.",
            "- Do not bypass blocking gates.",
            "- Do not treat missing governance as permission.",
            "- Produce the required AERP Evidence after execution.",
            "- Never report an unexecuted, failed, error, or inconclusive check as passed.",
            "",
            "If these files are stale, missing, contradictory, or cannot be validated, stop",
            "and request ISEE preflight rather than guessing.",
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
    return value if isinstance(value, dict) else None


def preflight_manifest_is_current(root: Path) -> bool:
    try:
        preflight = read_json(root / ".github/isee/preflight.json")
        manifest = read_json(root / ".github/isee/execution-manifest.json")
    except IseeError:
        return False
    integrity = manifest.get("integrity")
    fingerprint = integrity.get("manifest_fingerprint") if isinstance(integrity, dict) else None
    return (
        manifest.get("schema_version") == MANIFEST_SCHEMA
        and isinstance(fingerprint, str)
        and bool(fingerprint)
        and preflight.get("manifest_fingerprint") == fingerprint
    )


def source_key(value: str, root: Path) -> str:
    path = Path(value)
    resolved = (path if path.is_absolute() else Path.cwd() / path).resolve()
    try:
        return resolved.relative_to(root.resolve()).as_posix()
    except ValueError:
        return resolved.as_posix()


def source_digest(key: str, root: Path) -> str:
    path = Path(key)
    if not path.is_absolute():
        path = root / path
    if path.is_file():
        files = [path]
    elif path.is_dir():
        files = sorted(
            item
            for item in path.rglob("*")
            if item.is_file()
            and not any(part.startswith(".") for part in item.relative_to(path).parts)
        )
    else:
        return "missing"
    digest = hashlib.sha256()
    for item in files:
        name = item.relative_to(path).as_posix() if path.is_dir() else item.name
        digest.update(name.encode("utf-8") + b"\0")
        digest.update(hashlib.sha256(item.read_bytes()).digest())
    return "sha256:" + digest.hexdigest()


def source_digests(values: list[str], root: Path) -> dict[str, str]:
    keys = sorted({source_key(value, root) for value in values})
    return {key: source_digest(key, root) for key in keys}


def read_optional_json(path: Path) -> dict[str, Any] | None:
    try:
        return read_json(path)
    except IseeError:
        return None


def governance_status(root: Path) -> dict[str, Any]:
    preflight = read_optional_json(root / ".github/isee/preflight.json")
    if preflight is None:
        return {
            "present": False,
            "governed": (root / ".github/decisions").is_dir(),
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
    manifest_current = preflight_manifest_is_current(root)
    current = manifest_current and sources_recorded and not changed
    governed_roots = [(root / directory).resolve() for directory in GOVERNED_SOURCE_DIRS.values()]
    sources_governed = sources_recorded and bool(sources) and all(
        any(is_within(resolve_from(key, root), directory) for directory in governed_roots)
        for key in sources
    )
    approval = read_optional_json(root / ".github/isee/approval.json")
    approved = bool(
        current
        and approval is not None
        and approval.get("schema_version") == APPROVAL_SCHEMA
        and approval.get("manifest_fingerprint") == preflight.get("manifest_fingerprint")
        and approval.get("action") == preflight.get("action")
        and approval.get("outcome") == outcome
        and approval.get("sources") == sources
    )
    authorized = (
        current
        and sources_governed
        and (outcome == "PROCEED" or (outcome in ASK_OUTCOMES and approved))
    )
    return {
        "present": True,
        "governed": True,
        "outcome": outcome,
        "action": preflight.get("action"),
        "scope": preflight.get("scope"),
        "as_of": preflight.get("as_of"),
        "manifest_fingerprint": preflight.get("manifest_fingerprint"),
        "current": current,
        "manifest_current": manifest_current,
        "sources_recorded": sources_recorded,
        "changed_sources": changed,
        "sources_governed": sources_governed,
        "approved": approved,
        "approved_by": approval.get("approved_by") if approved and approval else None,
        "authorized": authorized,
    }


def status_summary(status: dict[str, Any]) -> str:
    if not status["present"]:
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
    else:
        parts.append("STALE (manifest changed)")
    if status.get("action"):
        parts.append(f"action \"{status['action']}\"")
    if status["current"] and not status["sources_governed"]:
        parts.append("sources outside .github/decisions and .github/structures (no auto-approval)")
    line = " · ".join(parts)
    if not status["current"]:
        line += " → rerun `isee preflight`"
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
            if character in "$`\\\n":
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
) -> dict[str, Any]:
    return {
        "values": values or set(),
        "flags": flags or set(),
        "positionals": positionals,
        "outputs": outputs or {},
        "required_outputs": required_outputs or set(),
        "evidence_outputs": evidence_outputs or set(),
        "requires_authorization": requires_authorization,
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
    ("isee", "evaluate"): invocation(values={"--manifest", "--evidence"}, flags={"--summary"}, positionals=False),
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
    ("asrp", "validate"): invocation(),
    ("asrp", "fingerprint"): invocation(),
    ("asrp", "inspect"): invocation(),
    ("asrp", "verify"): invocation(values={"--artifact-root"}),
    ("asrp", "resolve"): invocation(values={"--scope", "--as-of"}),
    ("asrp", "graph"): invocation(),
    ("asrp", "compile"): invocation(
        values={"--scope", "--entry-point", "--as-of", "--output"},
        outputs={"--output": ".github/isee/execution-manifest.json"},
        required_outputs={"--output"},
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
    canonical_instructions = (root / ".github/instructions/isee.instructions.md").resolve()
    if output_dir == (root / ".github/isee").resolve():
        target = resolve_from(instructions[0], cwd) if instructions else resolve_from(
            ".github/instructions/isee.instructions.md", cwd
        )
        return target == canonical_instructions
    # Scenario runs keep every projected file inside their own .github/isee/<name>-run/ folder.
    return (
        is_run_directory(output_dir, root)
        and len(instructions) == 1
        and is_within(resolve_from(instructions[0], cwd), output_dir)
    )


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


def segment_is_safe(argv: list[str], root: Path, cwd: Path) -> bool:
    if Path(argv[0]).name != argv[0]:
        return False
    if len(argv) >= 2 and (argv[0], argv[1]) in CLI_INVOCATIONS:
        return governed_invocation_is_safe(argv, root, cwd)
    return viewer_is_safe(argv, root, cwd)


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
    for option in spec["evidence_outputs"]:
        given = values.get(option, [])
        if len(given) != 1 or not in_evidence_root(resolve_from(given[0], cwd), root):
            return False
    if spec["requires_authorization"] and not governance_status(root)["authorized"]:
        return False
    # Preflight may only read canonical sources, so an agent cannot author its own PROCEED.
    for option, directory in GOVERNED_SOURCE_DIRS.items():
        for value in values.get(option, []):
            if not is_within(resolve_from(value, cwd), root / directory):
                return False
    return True


def allowed_cli_call(command: str, root: Path, cwd: Path) -> bool:
    segments = split_shell(command)
    return bool(segments) and all(segment_is_safe(argv, root, cwd) for argv in segments)


def allowed_manifest_runner(command: str, root: Path) -> bool:
    if not governance_status(root)["authorized"]:
        return False
    argv = safe_shell_argv(command)
    if not argv:
        return False
    try:
        manifest = read_json(root / ".github/isee/execution-manifest.json")
    except IseeError:
        return False
    if manifest.get("schema_version") != MANIFEST_SCHEMA:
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
    )


def permission_request_allows(payload: dict[str, Any], root: Path) -> bool:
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
        return allowed_cli_call(command, root, cwd) or allowed_manifest_runner(command, root)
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
    tool_name = payload.get("toolName")
    tool_args = payload.get("toolArgs")
    if not isinstance(tool_name, str) or tool_name.casefold() not in SHELL_TOOL_NAMES:
        return False
    if not isinstance(tool_args, dict) or not isinstance(tool_args.get("command"), str):
        return False
    cwd_value = payload.get("cwd")
    cwd = Path(cwd_value).resolve() if isinstance(cwd_value, str) else root
    return is_within(cwd, root) and allowed_cli_call(tool_args["command"], root, cwd)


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


def touches_generated_state(payload: dict[str, Any], root: Path) -> bool:
    command = shell_command(payload)
    if command is not None:
        cwd_value = payload.get("cwd")
        cwd = Path(cwd_value).resolve() if isinstance(cwd_value, str) else root
        segments = split_shell(command)
        if segments is None:
            return bool(STATE_PATH_PATTERN.search(command))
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
    is_safe_governance_call = safe_governance_call(payload, root)
    if outcome == "NEVER" and not is_safe_governance_call:
        return {
            "permissionDecision": "deny",
            "permissionDecisionReason": "The latest ISEE preflight outcome is NEVER.",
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
) -> dict[str, Any]:
    fail(resolution.get("schema_version") == RESOLUTION_SCHEMA, "unsupported ADRP resolution")
    fail(manifest.get("schema_version") == MANIFEST_SCHEMA, "unsupported execution manifest")
    intent_path = output_dir / "active-intent.json"
    manifest_path = output_dir / "execution-manifest.json"
    context_path = output_dir / "context.md"
    atomic_write_json(intent_path, resolution)
    atomic_write_json(manifest_path, manifest)
    atomic_write_text(context_path, render_context(resolution, manifest))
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
    run_json("adrp", ["verify-set", *args.decisions])
    resolution = run_json(
        "adrp",
        ["resolve", *args.decisions, "--scope", args.scope, "--as-of", as_of],
    )
    fail(resolution.get("active"), "no active ADRP Intent resolved")
    autonomy = run_json(
        "adrp",
        [
            "autonomy",
            *args.decisions,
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
    run_json(
        "asrp",
        [
            "compile",
            *args.structures,
            "--scope",
            args.scope,
            "--entry-point",
            args.entry_point,
            "--as-of",
            as_of,
            "--output",
            str(manifest_output),
        ],
    )
    manifest = read_json(manifest_output)
    projected = project(
        resolution,
        manifest,
        Path(args.output_dir),
        Path(args.instructions),
    )
    result = {
        "schema_version": "isee-preflight/v1",
        "as_of": as_of,
        "scope": args.scope,
        "action": args.action,
        "autonomy": autonomy,
        "permitted_without_confirmation": autonomy.get("outcome") == "PROCEED",
        "projection": projected,
        "manifest_fingerprint": manifest["integrity"]["manifest_fingerprint"],
        "sources": source_digests([*args.decisions, *args.structures], project_root()),
    }
    atomic_write_json(Path(args.output_dir) / "preflight.json", result)
    if args.require_proceed:
        fail(result["permitted_without_confirmation"], f"autonomy outcome is {autonomy.get('outcome')}")
    return result


def binding_key(value: dict[str, Any], kind: str) -> tuple[Any, ...]:
    identity = "decision_id" if kind == "intent" else "structure_id"
    return (
        value[identity],
        value["record_id"],
        value["record_version"],
        value["record_fingerprint"],
    )


def command_evaluate(args: argparse.Namespace) -> dict[str, Any]:
    manifest = read_json(Path(args.manifest))
    fail(manifest.get("schema_version") == MANIFEST_SCHEMA, "unsupported execution manifest")
    evidence = read_json(Path(args.evidence))
    fail(evidence.get("schema_version") in {AERP_RECORD_SCHEMA, AERP_BUNDLE_SCHEMA}, "unsupported AERP evidence")
    run_json("aerp", ["validate", args.evidence])
    records = [evidence] if evidence["schema_version"] == AERP_RECORD_SCHEMA else evidence["records"]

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
            ):
                matches.append(record["evidence_id"])
        requirements.append(
            {
                "requirement_id": requirement["requirement_id"],
                "satisfied": bool(matches),
                "matching_evidence_ids": matches,
            }
        )
    valid = not missing_intent and not missing_structure and all(item["satisfied"] for item in requirements)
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
    }


def command_doctor(_: argparse.Namespace) -> dict[str, Any]:
    tools = {}
    for name in ("adrp", "asrp", "aerp"):
        path = command_path(name)
        process = subprocess.run([path, "--version"], text=True, capture_output=True, check=False)
        tools[name] = {
            "path": path,
            "available": process.returncode == 0,
            "version": process.stdout.strip(),
            "error": process.stderr.strip() or None,
        }
    return {"healthy": all(item["available"] for item in tools.values()), "tools": tools}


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
    context = root / ".github/isee/context.md"
    if status["present"] and context.is_file():
        lines.extend([context.read_text(encoding="utf-8"), ""])
    lines.append(
        "Use `isee status --summary` to recheck. Run `isee doctor` only when an ISEE command fails."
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
    fail(status["outcome"] != "NEVER", "a NEVER autonomy outcome cannot be approved")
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
            f"{len(gates)} gate(s), {blocking} blocking",
            f"{len(requirements)} evidence requirement(s)",
            f"manifest {str(result['manifest_fingerprint'])[:19]}…",
        ]
    )
    if outcome in ASK_OUTCOMES:
        line += " → ask a human to run `isee approve`"
    elif outcome == "NEVER":
        line += " → do not execute"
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
    return " · ".join(parts)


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

    project_parser = commands.add_parser("project", help="Project resolved Intent and Structure into Copilot context")
    project_parser.add_argument("--intent-resolution", required=True)
    project_parser.add_argument("--manifest", required=True)
    project_parser.add_argument("--output-dir", default=".github/isee")
    project_parser.add_argument("--instructions", default=".github/instructions/isee.instructions.md")

    preflight = commands.add_parser("preflight", help="Resolve Intent, compile Structure, and generate Copilot context")
    preflight.add_argument("--decisions", action="append", required=True)
    preflight.add_argument("--structures", action="append", required=True)
    preflight.add_argument("--scope", required=True)
    preflight.add_argument("--entry-point", required=True)
    preflight.add_argument("--action", required=True)
    preflight.add_argument("--as-of")
    preflight.add_argument("--output-dir", default=".github/isee")
    preflight.add_argument("--instructions", default=".github/instructions/isee.instructions.md")
    preflight.add_argument("--require-proceed", action="store_true")
    preflight.add_argument("--summary", action="store_true", help="Print one status line instead of JSON")

    evaluate = commands.add_parser("evaluate", help="Compare AERP Evidence with an ISEE execution manifest")
    evaluate.add_argument("--manifest", required=True)
    evaluate.add_argument("--evidence", required=True)
    evaluate.add_argument("--summary", action="store_true", help="Print one status line instead of JSON")

    commands.add_parser("doctor", help="Check ADRP, ASRP, and AERP availability")

    status = commands.add_parser("status", help="Show whether the latest preflight is current and approved")
    status.add_argument("--summary", action="store_true", help="Print one status line instead of JSON")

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
        elif args.command == "project":
            emit(command_project(args))
        elif args.command == "preflight":
            result = command_preflight(args)
            print(preflight_summary(result)) if args.summary else emit(result)
        elif args.command == "evaluate":
            result = command_evaluate(args)
            print(evaluation_summary(result)) if args.summary else emit(result)
            return 0 if result["valid"] else 1
        elif args.command == "status":
            result = command_status(args)
            print(status_summary(result)) if args.summary else emit(result)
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
