import contextlib
import io
import json
import os
import stat
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from isee import cli


def binding(kind: str) -> dict:
    key = "decision_id" if kind == "intent" else "structure_id"
    value = "ADR-SECURITY-GATE" if kind == "intent" else "STR-PRODUCTION-DEPLOYMENT"
    return {
        key: value,
        "record_id": str(uuid.uuid4()),
        "record_version": 1,
        "record_fingerprint": "sha256:" + ("a" * 64 if kind == "intent" else "b" * 64),
    }


def resolution(intent: dict) -> dict:
    return {
        "schema_version": "adrp-resolution/v1",
        "as_of": "2026-10-02T14:00:00Z",
        "requested_scopes": ["this repository"],
        "active": [
            {
                **intent,
                "title": "Require security gate",
                "path": ".github/decisions/ADR-SECURITY-GATE/v001.json",
            }
        ],
        "excluded": [],
        "warnings": [],
        "errors": [],
        "summary": {"active_records": 1},
    }


def manifest(intent: dict, structure: dict) -> dict:
    return {
        "schema_version": "isee-execution-manifest/v1",
        "manifest_id": str(uuid.uuid4()),
        "compiled_at": "2026-10-02T14:00:00Z",
        "scope": "this repository",
        "intent_bindings": [intent],
        "structure_bindings": [structure],
        "entry_point": {
            "entry_point_id": "repository-development",
            "name": "Repository development",
            "runner": "github-copilot",
            "command": None,
            "element_refs": ["copilot"],
            "required_gates": ["tests"],
        },
        "elements": [],
        "gates": [
            {
                "gate_id": "tests",
                "name": "Tests",
                "mode": "blocking",
                "element_refs": [],
                "policy_refs": [],
            }
        ],
        "evidence_requirements": [
            {
                "requirement_id": "TEST-RESULT",
                "evidence_type": "assessment",
                "subject": "tests",
                "required_results": ["passed"],
                "artifact_roles": ["report"],
                "criteria_refs": ["TEST-01"],
                "gate_refs": ["tests"],
            }
        ],
        "artifacts": [],
        "integrity": {"manifest_fingerprint": "sha256:" + ("c" * 64)},
    }


def evidence(intent: dict, structure: dict) -> dict:
    return {
        "schema_version": "aerp-evidence-record/v1",
        "evidence_id": str(uuid.uuid4()),
        "evidence_type": "assessment",
        "subject": {"name": "tests", "uri": None, "digest": None},
        "claim": {
            "statement": "Tests passed",
            "result": "passed",
            "summary": "All required tests passed.",
            "criteria_refs": ["TEST-01"],
        },
        "producer": {"name": "test", "version": "1", "identity": "ci:test", "invocation_id": None},
        "method": {"name": "tests", "version": "1", "parameters_digest": None},
        "timing": {"observed_at": "2026-10-02T14:05:00Z", "valid_from": None, "valid_until": None},
        "environment": {"name": "ci", "target": "repository", "correlation_ids": {}},
        "decision_bindings": [intent],
        "structure_bindings": [structure],
        "policy_refs": [],
        "control_refs": [],
        "artifacts": [
            {
                "name": "test report",
                "path": "reports/tests.json",
                "media_type": "application/json",
                "digest": "sha256:" + ("d" * 64),
                "role": "report",
            }
        ],
        "relationships": {"derived_from": [], "supersedes": [], "revokes": []},
        "integrity": {"record_fingerprint": None},
    }


class CliTest(unittest.TestCase):
    def invoke(self, args: list[str]) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = cli.main(args)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_init_and_project(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, _, stderr = self.invoke(["init", "--repository", str(root)])
            self.assertEqual(code, 0, stderr)
            self.assertTrue((root / ".github/instructions/isee.instructions.md").is_file())
            hook_path = root / ".github/hooks/isee.json"
            hook = json.loads(hook_path.read_text(encoding="utf-8"))
            self.assertIn("permissionRequest", hook["hooks"])
            custom_hook = {"type": "command", "command": "echo custom"}
            hook_path.write_text(
                json.dumps({"version": 1, "hooks": {"sessionStart": [custom_hook]}}),
                encoding="utf-8",
            )
            code, _, stderr = self.invoke(["init", "--repository", str(root)])
            self.assertEqual(code, 0, stderr)
            merged_hook = json.loads(hook_path.read_text(encoding="utf-8"))
            self.assertEqual(merged_hook["hooks"]["sessionStart"][0], custom_hook)
            self.assertEqual(len(merged_hook["hooks"]["sessionStart"]), 2)
            self.assertIn("permissionRequest", merged_hook["hooks"])
            permission_hooks = merged_hook["hooks"]["permissionRequest"]
            code, _, stderr = self.invoke(["init", "--repository", str(root)])
            self.assertEqual(code, 0, stderr)
            self.assertEqual(
                json.loads(hook_path.read_text(encoding="utf-8"))["hooks"]["permissionRequest"],
                permission_hooks,
            )

            intent = binding("intent")
            structure = binding("structure")
            resolution_path = root / "resolution.json"
            manifest_path = root / "manifest.json"
            resolution_path.write_text(json.dumps(resolution(intent)), encoding="utf-8")
            manifest_path.write_text(json.dumps(manifest(intent, structure)), encoding="utf-8")
            code, stdout, stderr = self.invoke(
                [
                    "project",
                    "--intent-resolution",
                    str(resolution_path),
                    "--manifest",
                    str(manifest_path),
                    "--output-dir",
                    str(root / ".github/isee"),
                    "--instructions",
                    str(root / ".github/instructions/isee.instructions.md"),
                ]
            )
            self.assertEqual(code, 0, stderr)
            projected = json.loads(stdout)
            context = Path(projected["context"]).read_text(encoding="utf-8")
            self.assertIn("Require security gate", context)
            self.assertIn("TEST-RESULT", context)

    def governed_repository(
        self, root: Path, outcome: str = "PROCEED", command: str | None = None
    ) -> dict:
        decisions = root / ".github/decisions"
        decisions.mkdir(parents=True, exist_ok=True)
        (decisions / "ADR-1.json").write_text('{"v": 1}', encoding="utf-8")
        state = root / ".github/isee"
        state.mkdir(parents=True, exist_ok=True)
        manifest_value = manifest(binding("intent"), binding("structure"))
        if command is not None:
            manifest_value["entry_point"]["runner"] = command.split()[0]
            manifest_value["entry_point"]["command"] = command
        (state / "execution-manifest.json").write_text(json.dumps(manifest_value), encoding="utf-8")
        (state / "context.md").write_text("# Active ISEE context\n", encoding="utf-8")
        preflight = {
            "action": "Implement the change",
            "scope": "this repository",
            "autonomy": {"outcome": outcome},
            "manifest_fingerprint": manifest_value["integrity"]["manifest_fingerprint"],
            "sources": cli.source_digests([str(decisions)], root),
        }
        (state / "preflight.json").write_text(json.dumps(preflight), encoding="utf-8")
        return manifest_value

    def run_hook(self, root: Path, args: list[str], payload: dict) -> tuple[int, str, str]:
        with patch.dict(os.environ, {"COPILOT_PROJECT_DIR": str(root)}):
            with patch.object(cli.sys, "stdin", io.StringIO(json.dumps(payload))):
                return self.invoke(args)

    def test_permission_hook_allows_only_governed_single_commands(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.governed_repository(root)
            payload = {"toolName": "bash", "toolArgs": {"command": "isee doctor"}, "cwd": str(root)}
            self.assertTrue(cli.permission_request_allows(payload, root))
            for command in [
                "isee doctor && rm -rf evidence",
                "isee preflight --output-dir /tmp",
                "isee approve",
                "asrp compile --output /tmp/manifest.json",
            ]:
                payload["toolArgs"]["command"] = command
                self.assertFalse(cli.permission_request_allows(payload, root), command)
            payload["toolArgs"]["command"] = "isee preflight"
            payload["cwd"] = str(root / "nested")
            self.assertFalse(cli.permission_request_allows(payload, root))
            payload["cwd"] = str(root)
            payload["toolArgs"]["command"] = "asrp compile --output .github/isee/execution-manifest.json"
            self.assertTrue(cli.permission_request_allows(payload, root))

    def test_governed_invocations_reject_smuggled_outputs_and_sources(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.governed_repository(root)
            payload = {"toolName": "bash", "toolArgs": {}, "cwd": str(root)}
            allowed = (
                "isee preflight --decisions .github/decisions --structures .github/structures"
                " --scope repo --entry-point dev --action change --summary"
            )
            payload["toolArgs"]["command"] = allowed
            self.assertTrue(cli.permission_request_allows(payload, root))
            for command in [
                allowed + " --instr /tmp/zshrc",
                allowed + " --o /tmp/x",
                allowed + " --as-of 2020-01-01T00:00:00Z",
                allowed.replace("--decisions .github/decisions", "--decisions evidence/d.json"),
                allowed.replace("--structures .github/structures", "--structures evidence"),
                "asrp compile s --output .github/isee/execution-manifest.json --outp /tmp/x",
                "asrp compile s --output .github/isee/execution-manifest.json"
                " --output /tmp/x",
                "asrp compile s -o /tmp/x --output .github/isee/execution-manifest.json",
            ]:
                payload["toolArgs"]["command"] = command
                self.assertFalse(cli.permission_request_allows(payload, root), command)
            stderr = io.StringIO()
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(stderr):
                cli.parser().parse_args(allowed.split()[1:] + ["--instr", "x"])
            self.assertIn("unrecognized arguments: --instr", stderr.getvalue())

    def test_preflight_from_non_canonical_sources_is_not_authorized(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.governed_repository(root, command="python3 evidence/p.py")
            preflight_path = root / ".github/isee/preflight.json"
            preflight = json.loads(preflight_path.read_text(encoding="utf-8"))
            (root / "evidence").mkdir()
            (root / "evidence/d.json").write_text("{}", encoding="utf-8")
            preflight["sources"] = cli.source_digests([str(root / "evidence/d.json")], root)
            preflight_path.write_text(json.dumps(preflight), encoding="utf-8")
            status = cli.governance_status(root)
            self.assertTrue(status["current"])
            self.assertFalse(status["authorized"])
            payload = {"toolName": "bash", "toolArgs": {"command": "python3 evidence/p.py"}, "cwd": str(root)}
            self.assertFalse(cli.permission_request_allows(payload, root))

    def test_read_only_profile_commands_are_strictly_allowlisted(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            payload = {"toolName": "bash", "toolArgs": {}, "cwd": str(root)}
            for command in [
                "adrp inspect .github/decisions --as-of 2026-01-01T00:00:00Z",
                "adrp validate --target .github/decisions/ADR-1/v001.json --require-ratified",
                "asrp graph .github/structures",
                "aerp verify evidence/bundle.json --artifact-root .",
                "isee evaluate --manifest m.json --evidence e.json --summary",
            ]:
                payload["toolArgs"]["command"] = command
                self.assertTrue(cli.permission_request_allows(payload, root), command)
            for command in [
                "adrp inspect .github/decisions --as 2026",
                "adrp render --target x --output y",
                "adrp check-source --target x --metadata m --update-metadata",
                "aerp verify evidence/bundle.json -h",
                "/tmp/evil/adrp inspect .github/decisions",
            ]:
                payload["toolArgs"]["command"] = command
                self.assertFalse(cli.permission_request_allows(payload, root), command)

    def test_aerp_writes_need_authorization_and_an_evidence_root(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            payload = {"toolName": "bash", "toolArgs": {}, "cwd": str(root)}
            new = "aerp new --type assessment --subject tests --result passed --output {}"
            payload["toolArgs"]["command"] = new.format("evidence/r.json")
            self.assertFalse(cli.permission_request_allows(payload, root))
            self.governed_repository(root)
            for output in [
                "evidence/r.json",
                ".github/evidence/context-bootstrap/r.json",
                ".azure/deployments/dep-1/evidence/bundle.json",
                ".github/isee/check-run/r.json",
            ]:
                payload["toolArgs"]["command"] = new.format(output)
                self.assertTrue(cli.permission_request_allows(payload, root), output)
            for command in [
                new.format("src/r.json"),
                new.format(".azure/deployments/dep-1/r.json"),
                new.format("evidence/r.json") + " --output src/x.json",
                new.format("evidence/r.json") + " --out src/x.json",
            ]:
                payload["toolArgs"]["command"] = command
                self.assertFalse(cli.permission_request_allows(payload, root), command)

    def test_chained_preflight_into_run_folder_with_viewers_is_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.governed_repository(root)
            preflight = (
                "isee preflight --summary --decisions .github/decisions --structures .github/structures"
                " --scope 'catalogue pagination' --entry-point edit-default --action 'Apply page size (50)'"
                " --output-dir .github/isee/default-50-run --instructions .github/isee/default-50-run/i.md"
            )
            command = (
                preflight
                + " && jq -c '{action,outcome:.autonomy.outcome}' .github/isee/default-50-run/preflight.json"
                + " && jq -r '.entry_point.required_gates[]' .github/isee/default-50-run/execution-manifest.json"
                + " | head -n 5"
            )
            payload = {"toolName": "bash", "toolArgs": {"command": command}, "cwd": str(root)}
            self.assertTrue(cli.permission_request_allows(payload, root))
            self.assertIsNone(cli.pre_tool_use_decision(payload, root))
            for unsafe in [
                command + " > /tmp/out",
                command + " && rm -rf evidence",
                preflight.replace(" --instructions .github/isee/default-50-run/i.md", ""),
                preflight.replace("default-50-run/i.md", "other-run/i.md"),
                preflight.replace(".github/isee/default-50-run --", ".github/isee/default-50 --"),
                "jq . ~/.ssh/id_rsa",
                "cat .github/isee/*.json",
                'jq "$HOME" .github/isee/preflight.json',
                "isee status & rm evidence/x",
            ]:
                payload["toolArgs"]["command"] = unsafe
                self.assertFalse(cli.permission_request_allows(payload, root), unsafe)

    def test_generated_state_check_ignores_run_folders_and_reads(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.governed_repository(root)
            payload = {"toolName": "bash", "toolArgs": {}, "cwd": str(root)}
            for command in [
                "python3 scripts/check.py .github/isee/default-50-run/preflight.json",
                "jq . .github/isee/preflight.json",
                "isee preflight --decisions .github/decisions --structures .github/structures"
                " --scope s --entry-point e --action a",
            ]:
                payload["toolArgs"]["command"] = command
                self.assertFalse(cli.touches_generated_state(payload, root), command)
            for command in [
                "cp /tmp/x.json .github/isee/approval.json",
                "jq . .github/isee/preflight.json | tee .github/isee/approval.json",
                "echo {} > .github/isee/preflight.json",
            ]:
                payload["toolArgs"]["command"] = command
                self.assertTrue(cli.touches_generated_state(payload, root), command)

    def test_permission_request_cli_emits_allow_only_for_approved_call(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            payload = {"toolName": "bash", "toolArgs": {"command": "isee status --summary"}, "cwd": str(root)}
            code, stdout, stderr = self.run_hook(root, ["permission-request"], payload)
            self.assertEqual(code, 0, stderr)
            self.assertEqual(json.loads(stdout), {"behavior": "allow"})
            payload["toolArgs"]["command"] = "isee doctor && rm -rf evidence"
            code, stdout, stderr = self.run_hook(root, ["permission-request"], payload)
            self.assertEqual((code, stdout), (0, ""), stderr)

    def test_permission_hook_only_allows_manifest_runner_command(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.governed_repository(root, command="catalogue-gate check")
            payload = {"toolName": "bash", "toolArgs": {"command": "catalogue-gate check"}, "cwd": str(root)}
            self.assertTrue(cli.permission_request_allows(payload, root))
            payload["toolArgs"]["command"] = "catalogue-gate check && echo bypass"
            self.assertFalse(cli.permission_request_allows(payload, root))

    def test_permission_hook_limits_write_approvals_to_run_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.governed_repository(root)
            payload = {"toolName": "write_file", "toolArgs": {"file_path": "evidence/result.json"}, "cwd": str(root)}
            self.assertTrue(cli.permission_request_allows(payload, root))
            payload["toolArgs"]["file_path"] = ".github/isee/check-run/result.json"
            self.assertTrue(cli.permission_request_allows(payload, root))
            for path in ["src/result.json", "evidence/../../outside.json"]:
                payload["toolArgs"]["file_path"] = path
                self.assertFalse(cli.permission_request_allows(payload, root), path)
            payload["toolArgs"] = {"files": [{"path": "evidence/ok.json"}, {"path": "src/no.json"}]}
            self.assertFalse(cli.permission_request_allows(payload, root))

    def test_stale_sources_withdraw_automatic_approval(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.governed_repository(root)
            payload = {"toolName": "write_file", "toolArgs": {"file_path": "evidence/result.json"}, "cwd": str(root)}
            self.assertTrue(cli.permission_request_allows(payload, root))
            (root / ".github/decisions/ADR-2.json").write_text("{}", encoding="utf-8")
            status = cli.governance_status(root)
            self.assertFalse(status["current"])
            self.assertEqual(status["changed_sources"], [".github/decisions"])
            self.assertIn("rerun `isee preflight`", cli.status_summary(status))
            self.assertFalse(cli.permission_request_allows(payload, root))

    def test_pre_tool_use_enforces_preflight_autonomy_and_defaults_gate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            defaults = {"toolName": "write_file", "toolArgs": {"path": ".github/decisions/defaults.json"}}
            self.assertEqual(cli.pre_tool_use_decision(defaults, root)["permissionDecision"], "deny")
            self.governed_repository(root, outcome="NEVER")
            self.assertEqual(cli.pre_tool_use_decision(defaults, root)["permissionDecision"], "deny")
            governance_call = {"toolName": "bash", "toolArgs": {"command": "isee doctor"}, "cwd": str(root)}
            self.assertIsNone(cli.pre_tool_use_decision(governance_call, root))
            self.governed_repository(root, outcome="ALWAYS_ASK")
            self.assertEqual(cli.pre_tool_use_decision(defaults, root)["permissionDecision"], "ask")
            self.governed_repository(root)
            self.assertIsNone(cli.pre_tool_use_decision(defaults, root))
            preflight_path = root / ".github/isee/preflight.json"
            preflight = json.loads(preflight_path.read_text(encoding="utf-8"))
            preflight["manifest_fingerprint"] = "sha256:stale"
            preflight_path.write_text(json.dumps(preflight), encoding="utf-8")
            self.assertEqual(cli.pre_tool_use_decision(defaults, root)["permissionDecision"], "deny")

    def test_pre_tool_use_guards_approval_and_generated_state(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.governed_repository(root)
            for payload in [
                {"toolName": "bash", "toolArgs": {"command": "isee approve --note ok"}, "cwd": str(root)},
                {"toolName": "bash", "toolArgs": {"command": "true; isee approve"}, "cwd": str(root)},
                {"toolName": "edit", "toolArgs": {"path": ".github/isee/preflight.json"}, "cwd": str(root)},
                {"toolName": "bash", "toolArgs": {"command": "echo {} > .github/isee/approval.json"}, "cwd": str(root)},
            ]:
                decision = cli.pre_tool_use_decision(payload, root)
                self.assertEqual(decision["permissionDecision"], "ask", payload)
            read = {"toolName": "bash", "toolArgs": {"command": "cat .github/isee/preflight.json"}, "cwd": str(root)}
            self.assertIsNone(cli.pre_tool_use_decision(read, root))

    def test_approve_unlocks_ask_outcome_until_preflight_changes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.governed_repository(root, outcome="ALWAYS_ASK")
            edit = {"toolName": "bash", "toolArgs": {"command": "make build"}, "cwd": str(root)}
            self.assertEqual(cli.pre_tool_use_decision(edit, root)["permissionDecision"], "ask")
            with patch.dict(os.environ, {"COPILOT_PROJECT_DIR": str(root)}):
                code, stdout, stderr = self.invoke(["approve", "--note", "reviewed"])
            self.assertEqual(code, 0, stderr)
            self.assertEqual(json.loads(stdout)["outcome"], "ALWAYS_ASK")
            self.assertTrue(cli.governance_status(root)["approved"])
            self.assertIsNone(cli.pre_tool_use_decision(edit, root))
            (root / ".github/decisions/ADR-1.json").write_text('{"v": 2}', encoding="utf-8")
            self.assertFalse(cli.governance_status(root)["approved"])
            self.assertEqual(cli.pre_tool_use_decision(edit, root)["permissionDecision"], "ask")

    def test_approve_rejects_never_proceed_and_stale(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.dict(os.environ, {"COPILOT_PROJECT_DIR": str(root)}):
                self.assertEqual(self.invoke(["approve"])[0], 2)
                for outcome in ["NEVER", "PROCEED"]:
                    self.governed_repository(root, outcome=outcome)
                    self.assertEqual(self.invoke(["approve"])[0], 2, outcome)
                self.governed_repository(root, outcome="UNRESOLVED")
                (root / ".github/decisions/ADR-1.json").write_text("{}", encoding="utf-8")
                code, _, stderr = self.invoke(["approve"])
            self.assertEqual(code, 2)
            self.assertIn("stale", stderr)
            self.assertFalse((root / ".github/isee/approval.json").exists())

    def test_session_start_injects_status_and_context(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            code, stdout, _ = self.run_hook(root, ["session-start"], {})
            self.assertEqual((code, stdout), (0, ""))
            (root / ".github/decisions").mkdir(parents=True)
            code, stdout, _ = self.run_hook(root, ["session-start"], {})
            self.assertIn("no preflight yet", json.loads(stdout)["additionalContext"])
            self.governed_repository(root, outcome="ALWAYS_ASK")
            code, stdout, _ = self.run_hook(root, ["session-start"], {})
            context = json.loads(stdout)["additionalContext"]
            self.assertIn("ISEE: ALWAYS_ASK · not approved · current", context)
            self.assertIn("# Active ISEE context", context)

    def test_plugin_hooks_defer_to_repository_hooks(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.governed_repository(root, outcome="ALWAYS_ASK")
            payload = {"toolName": "bash", "toolArgs": {"command": "make build"}, "cwd": str(root)}
            code, stdout, _ = self.run_hook(root, ["pre-tool-use", "--plugin"], payload)
            self.assertEqual(json.loads(stdout)["permissionDecision"], "ask")
            self.invoke(["init", "--repository", str(root)])
            code, stdout, _ = self.run_hook(root, ["pre-tool-use", "--plugin"], payload)
            self.assertEqual((code, stdout), (0, ""))
            code, stdout, _ = self.run_hook(root, ["pre-tool-use"], payload)
            self.assertEqual(json.loads(stdout)["permissionDecision"], "ask")

    def test_hooks_fail_open_when_isee_cannot_run(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            fake = Path(directory) / "isee"
            fake.write_text("#!/bin/sh\necho broken >&2\nexit 134\n", encoding="utf-8")
            fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
            environment = {**os.environ, "PATH": f"{directory}:/usr/bin:/bin"}
            repository = Path(directory) / "repo"
            (repository / ".github/decisions").mkdir(parents=True)
            ungoverned = subprocess.run(
                ["/bin/bash", "-c", cli.hook_entry("session-start")["bash"]],
                input="{}", capture_output=True, text=True, env=environment, cwd=directory, check=False,
            )
            self.assertEqual((ungoverned.returncode, ungoverned.stdout), (0, ""))
            for subcommand in cli.HOOK_SUBCOMMANDS.values():
                process = subprocess.run(
                    ["/bin/bash", "-c", cli.hook_entry(subcommand)["bash"]],
                    input="{}",
                    capture_output=True,
                    text=True,
                    env=environment,
                    cwd=repository,
                    check=False,
                )
                self.assertEqual(process.returncode, 0, subcommand)
                if subcommand == "session-start":
                    self.assertIn("ISEE hooks are inactive", json.loads(process.stdout)["additionalContext"])
                else:
                    self.assertEqual(process.stdout, "", subcommand)

    def test_init_replaces_older_isee_hook_entries(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            hook_path = root / ".github/hooks/isee.json"
            hook_path.parent.mkdir(parents=True)
            old = {"type": "command", "bash": "exec isee pre-tool-use", "timeoutSec": 5}
            custom = {"type": "command", "bash": "./audit.sh"}
            hook_path.write_text(json.dumps({"version": 1, "hooks": {"preToolUse": [custom, old]}}), encoding="utf-8")
            self.invoke(["init", "--repository", str(root)])
            entries = json.loads(hook_path.read_text(encoding="utf-8"))["hooks"]["preToolUse"]
            self.assertEqual(entries, [custom, cli.hook_entry("pre-tool-use")])

    def test_plugin_hook_file_matches_generator(self) -> None:
        shipped = json.loads((Path(__file__).resolve().parents[1] / "hooks.json").read_text(encoding="utf-8"))
        self.assertEqual(shipped, cli.render_hooks(plugin=True))

    def test_summaries(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.governed_repository(root, outcome="ALWAYS_ASK")
            with patch.dict(os.environ, {"COPILOT_PROJECT_DIR": str(root)}):
                code, stdout, _ = self.invoke(["status", "--summary"])
            self.assertEqual(code, 0)
            self.assertEqual(stdout.count("\n"), 1)
            self.assertIn("isee approve", stdout)
            result = {
                "valid": False,
                "requirements": [{"requirement_id": "TEST-RESULT", "satisfied": False}],
                "missing_intent_bindings": [],
                "missing_structure_bindings": [{}],
            }
            self.assertEqual(
                cli.evaluation_summary(result),
                "ISEE evaluation: INVALID · 0/1 evidence requirement(s) satisfied · unmet: TEST-RESULT"
                " · 1 missing Structure binding(s)",
            )

    def test_evaluate_satisfied_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            intent = binding("intent")
            structure = binding("structure")
            manifest_path = root / "manifest.json"
            evidence_path = root / "evidence.json"
            manifest_path.write_text(json.dumps(manifest(intent, structure)), encoding="utf-8")
            evidence_path.write_text(json.dumps(evidence(intent, structure)), encoding="utf-8")

            fake = root / "aerp"
            fake.write_text("#!/bin/sh\nprintf '{\"valid\":true,\"kind\":\"record\"}\\n'\n", encoding="utf-8")
            fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
            previous = os.environ.get("ISEE_AERP_COMMAND")
            os.environ["ISEE_AERP_COMMAND"] = str(fake)
            try:
                code, stdout, stderr = self.invoke(
                    [
                        "evaluate",
                        "--manifest",
                        str(manifest_path),
                        "--evidence",
                        str(evidence_path),
                    ]
                )
            finally:
                if previous is None:
                    os.environ.pop("ISEE_AERP_COMMAND", None)
                else:
                    os.environ["ISEE_AERP_COMMAND"] = previous
            self.assertEqual(code, 0, stderr)
            result = json.loads(stdout)
            self.assertTrue(result["valid"])
            self.assertTrue(result["requirements"][0]["satisfied"])

    def test_evaluate_rejects_missing_structure_binding(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            intent = binding("intent")
            structure = binding("structure")
            manifest_path = root / "manifest.json"
            evidence_value = evidence(intent, structure)
            evidence_value["structure_bindings"] = []
            evidence_path = root / "evidence.json"
            manifest_path.write_text(json.dumps(manifest(intent, structure)), encoding="utf-8")
            evidence_path.write_text(json.dumps(evidence_value), encoding="utf-8")
            fake = root / "aerp"
            fake.write_text("#!/bin/sh\nprintf '{\"valid\":true,\"kind\":\"record\"}\\n'\n", encoding="utf-8")
            fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
            previous = os.environ.get("ISEE_AERP_COMMAND")
            os.environ["ISEE_AERP_COMMAND"] = str(fake)
            try:
                code, stdout, _ = self.invoke(
                    ["evaluate", "--manifest", str(manifest_path), "--evidence", str(evidence_path)]
                )
            finally:
                if previous is None:
                    os.environ.pop("ISEE_AERP_COMMAND", None)
                else:
                    os.environ["ISEE_AERP_COMMAND"] = previous
            self.assertEqual(code, 1)
            self.assertFalse(json.loads(stdout)["valid"])


if __name__ == "__main__":
    unittest.main()
