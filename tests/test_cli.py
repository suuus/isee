import argparse
import contextlib
import io
import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path
from typing import Any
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


def decision_record(intent: dict, *, evidence_refs: list[str] | None = None) -> dict:
    return {
        "schema_version": "ape-decision-record/v1",
        "decision_id": intent["decision_id"],
        "record_id": intent["record_id"],
        "record_version": intent["record_version"],
        "title": "Require security gate",
        "decision_statement": "Every change must pass the selected check.",
        "consequences": {"actions": ["Run the declared gate"]},
        "implementation": {
            "policy_refs": [], "artifact_refs": [],
            "evidence_refs": evidence_refs if evidence_refs is not None else ["TEST-01"],
        },
        "execution_contract": {
            "disposition": "mapped_controls",
            "controls": [{
                "gate_id": "tests",
                "evidence_requirement_id": "TEST-RESULT",
                "required_result": "passed",
                "blocking": True,
            }],
            "basis": "The selected check is required for this decision.",
        },
        "ratification": {"record_fingerprint": intent["record_fingerprint"]},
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
        "environment": {
            "name": "ci", "target": "repository",
            "correlation_ids": {
                "gate_id": "tests", "evidence_requirement_id": "TEST-RESULT",
                "manifest_fingerprint": "sha256:" + ("c" * 64),
            },
        },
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


def contract_coverage(intent: dict) -> dict:
    contract = decision_record(intent)["execution_contract"]
    return {
        "complete": True,
        "decisions": [{
            "decision_id": intent["decision_id"],
            "intent_binding": intent,
            "controls": contract["controls"],
            "covered": True,
        }],
    }


def write_matching_preflight(path: Path, manifest_path: Path, value: dict, intent: dict) -> None:
    path.write_text(json.dumps({
        "manifest_fingerprint": value["integrity"]["manifest_fingerprint"],
        "manifest_digest": cli.file_digest(manifest_path),
        "intent_coverage": contract_coverage(intent),
    }), encoding="utf-8")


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
            instructions = Path(projected["instructions"]).read_text(encoding="utf-8")
            self.assertIn("proceed without asking again", instructions)
            self.assertIn("not approval to expand the governed activity", instructions)
            self.assertIn("Stop on `NEVER`", instructions)

    def test_doctor_requires_adrp_execution_contract_support(self) -> None:
        versions = {"adrp": "adrp 0.1.0", "asrp": "asrp 0.2.0", "aerp": "aerp 0.1.0"}

        def run(command, **_kwargs):
            return subprocess.CompletedProcess(command, 0, versions[command[0]], "")

        with patch.object(cli, "command_path", side_effect=lambda name: name), \
             patch.object(cli.subprocess, "run", side_effect=run):
            result = cli.command_doctor(None)
        self.assertFalse(result["healthy"])
        self.assertIn("ADRP 0.2.0", result["tools"]["adrp"]["error"])

    def test_preflight_passes_scoped_intent_to_compiler_and_rejects_missing_bindings(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            intent = binding("intent")
            additional = {**binding("intent"), "decision_id": "ADR-SECOND"}
            value = manifest(intent, binding("structure"))
            resolved = resolution(intent)
            resolved["active"].append({
                **additional, "title": "Second rule", "path": ".github/decisions/second.json",
            })
            for active in resolved["active"]:
                decision_path = root / active["path"]
                decision_path.parent.mkdir(parents=True, exist_ok=True)
                decision_path.write_text(json.dumps(decision_record(active)), encoding="utf-8")
            args = ["preflight", "--scope", "this repository", "--action", "Check changes", "--summary"]
            omit_binding = False

            def run(name, arguments):
                if name == "adrp":
                    self.assertIn(".github/decisions", arguments)
                    return {
                        "verify-set": {"valid": True}, "resolve": resolved, "autonomy": {"outcome": "PROCEED"},
                    }[arguments[0]]
                self.assertEqual(name, "asrp")
                self.assertIn(".github/structures", arguments)
                self.assertEqual(arguments[arguments.index("--entry-point") + 1], "repository-development")
                self.assertEqual(cli.read_json(Path(arguments[arguments.index("--intent-resolution") + 1])), resolved)
                output = Path(arguments[arguments.index("--output") + 1])
                cli.atomic_write_json(output, {**value, "intent_bindings": [intent] if omit_binding else [intent, additional]})
                return {}

            with contextlib.chdir(root), patch.dict(os.environ, {"COPILOT_PROJECT_DIR": str(root)}):
                for source in (".github/decisions", ".github/structures"):
                    Path(source).mkdir(parents=True, exist_ok=True)
                with patch.object(cli, "run_json", side_effect=run):
                    code, stdout, stderr = self.invoke(args)
                    self.assertEqual(code, 0, stderr)
                    self.assertIn("2 active Intent record(s)", stdout)
                    self.assertTrue(cli.governance_status(root)["authorized"])
                    omit_binding = True
                    code, _, stderr = self.invoke(args)
                    self.assertEqual(code, 2)
                    self.assertIn("manifest does not bind all scoped active ADRP Intent", stderr)
                    self.assertEqual(cli.read_json(root / ".github/isee/execution-manifest.json")["intent_bindings"],
                                     [intent, additional])

    def test_decision_shadow_is_opt_in_and_does_not_change_preflight_authorization(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            intent = binding("intent")
            resolved = resolution(intent)
            active = resolved["active"][0]
            active["autonomy"] = {"never": ["Disable multi-factor authentication"]}
            decision_path = root / active["path"]
            decision_path.parent.mkdir(parents=True, exist_ok=True)
            decision_path.write_text(json.dumps(decision_record(active)), encoding="utf-8")
            value = manifest(intent, binding("structure"))
            autonomy = {"outcome": "PROCEED"}

            def run(name, arguments):
                if name == "adrp":
                    return {
                        "verify-set": {"valid": True}, "resolve": resolved,
                        "autonomy": autonomy,
                    }[arguments[0]]
                cli.atomic_write_json(Path(arguments[arguments.index("--output") + 1]), value)
                return {}

            args = ["preflight", "--scope", "this repository", "--action", "Check changes"]
            with contextlib.chdir(root), patch.dict(os.environ, {"COPILOT_PROJECT_DIR": str(root)}):
                (root / ".github/structures").mkdir(parents=True)
                with patch.object(cli, "run_json", side_effect=run), \
                     patch.object(cli, "decision_model_shadow", return_value={
                         "status": "completed", "possible_never": True,
                     }) as shadow, \
                     patch.object(cli, "preflight_model_advice", return_value={
                         "control_gap": {"status": "completed", "possible_gap": True},
                         "review_routing": {"status": "completed", "suggested_domain": "intent", "tied": False},
                     }) as advice:
                    code, stdout, stderr = self.invoke(args)
                    self.assertEqual(code, 0, stderr)
                    baseline = json.loads(stdout)
                    self.assertNotIn("decision_model_shadow", baseline)
                    shadow.assert_not_called()
                    advice.assert_not_called()
                    self.assertTrue(cli.governance_status(root)["authorized"])

                    code, stdout, stderr = self.invoke(args + ["--decision-shadow"])
                    self.assertEqual(code, 0, stderr)
                    observed = json.loads(stdout)
                    self.assertEqual(observed["decision_model_shadow"]["possible_never"], True)
                    for key in ("autonomy", "near_matches", "permitted_without_confirmation"):
                        self.assertEqual(observed[key], baseline[key])
                    self.assertTrue(cli.governance_status(root)["authorized"])
                    self.assertEqual(cli.read_json(root / ".github/isee/preflight.json"), observed)
                    shadow.assert_called_once_with("Check changes", resolved)
                    self.assertTrue(observed["decision_model_advice"]["control_gap"]["possible_gap"])

                    shadow.return_value = {"status": "unavailable", "reason": "timeout"}
                    code, stdout, stderr = self.invoke(args + ["--decision-shadow", "--summary"])
                    self.assertEqual(code, 0, stderr)
                    self.assertIn("decision shadow unavailable: timeout (advisory only)", stdout)
                    self.assertTrue(cli.governance_status(root)["authorized"])

                    shadow.return_value = {"status": "completed", "possible_never": False}
                    for outcome in ("NEVER", "ALWAYS_ASK", "UNRESOLVED"):
                        autonomy["outcome"] = outcome
                        code, stdout, stderr = self.invoke(args + ["--decision-shadow"])
                        self.assertEqual(code, 0, stderr)
                        self.assertEqual(json.loads(stdout)["autonomy"]["outcome"], outcome)
                        self.assertFalse(cli.governance_status(root)["authorized"])

    def test_decision_review_gates_execution_and_binds_approval_to_preflight(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            intent = binding("intent")
            resolved = resolution(intent)
            resolved["active"][0]["autonomy"] = {"never": ["Delete protected data"]}
            decision = root / resolved["active"][0]["path"]
            decision.parent.mkdir(parents=True)
            decision.write_text(json.dumps(decision_record(intent)), encoding="utf-8")
            (root / ".github/structures").mkdir(parents=True)
            value = manifest(intent, binding("structure"))
            autonomy = {"outcome": "PROCEED"}

            def run(name, arguments):
                if name == "adrp":
                    return {"verify-set": {"valid": True}, "resolve": resolved, "autonomy": autonomy}[arguments[0]]
                cli.atomic_write_json(Path(arguments[arguments.index("--output") + 1]), value)
                return {}

            args = ["preflight", "--scope", "this repository", "--action", "Update data"]
            edit = {"toolName": "edit", "toolArgs": {"path": "src/app.py"}, "cwd": str(root)}
            with contextlib.chdir(root), patch.dict(os.environ, {"COPILOT_PROJECT_DIR": str(root)}), \
                 patch.object(cli, "run_json", side_effect=run), \
                 patch.object(cli, "decision_model_shadow", return_value={"status": "completed", "possible_never": True}) as model, \
                 patch.object(cli, "preflight_model_advice") as advice:
                code, stdout, stderr = self.invoke(args + ["--decision-review", "--require-proceed"])
                self.assertEqual(code, 2)
                self.assertIn("decision review requires human approval", stderr)
                self.assertTrue((root / ".github/isee/decision-review.json").exists())
                self.assertFalse(cli.governance_status(root)["authorized"])
                self.assertEqual(cli.pre_tool_use_decision(edit, root)["permissionDecision"], "deny")
                approval_call = {"toolName": "bash", "toolArgs": {"command": "isee approve"}, "cwd": str(root)}
                prompt = cli.pre_tool_use_decision(approval_call, root)
                self.assertEqual(prompt["permissionDecision"], "ask")
                self.assertIn('action "Update data"', prompt["permissionDecisionReason"])
                approval_call["toolArgs"]["command"] = "isee approve && echo unintended"
                self.assertEqual(cli.pre_tool_use_decision(approval_call, root)["permissionDecision"], "deny")
                with patch.object(cli, "observe_check") as execute:
                    code, _, stderr = self.invoke(["run"])
                    self.assertEqual(code, 2)
                    self.assertIn("isee approve", stderr)
                    execute.assert_not_called()
                advice.assert_not_called()

                model.return_value = {"status": "completed", "possible_never": False}
                code, stdout, stderr = self.invoke(args)
                self.assertEqual(code, 0, stderr)
                self.assertTrue(json.loads(stdout)["decision_review"]["latched"])
                self.assertFalse(cli.governance_status(root)["authorized"])
                code, stdout, stderr = self.invoke(["approve", "--note", "reviewed"])
                self.assertEqual(code, 0, stderr)
                self.assertEqual(json.loads(stdout)["preflight_digest"], cli.file_digest(root / ".github/isee/preflight.json"))
                self.assertTrue(cli.governance_status(root)["authorized"])
                self.assertIsNone(cli.pre_tool_use_decision(edit, root))
                path = root / ".github/isee/preflight.json"
                original = cli.read_json(path)
                altered = json.loads(json.dumps(original))
                altered["decision_model_shadow"]["probability"] = 0.1
                cli.atomic_write_json(path, altered)
                self.assertFalse(cli.governance_status(root)["approved"])
                self.assertFalse(cli.governance_status(root)["authorized"])
                cli.atomic_write_json(path, original)
                self.assertTrue(cli.governance_status(root)["authorized"])

                model.return_value = {"status": "completed", "possible_never": True}
                code, stdout, stderr = self.invoke(args)
                self.assertEqual(code, 0, stderr)
                self.assertFalse(cli.governance_status(root)["authorized"])
                self.assertFalse(cli.governance_status(root)["approved"])
                self.assertEqual(self.invoke(["approve"])[0], 0)
                decision.write_text('{"changed": true}', encoding="utf-8")
                self.assertFalse(cli.governance_status(root)["authorized"])
                self.assertFalse(cli.governance_status(root)["approved"])

    def test_decision_review_unavailable_clear_and_explicit_disable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            intent = binding("intent")
            resolved = resolution(intent)
            decision = root / resolved["active"][0]["path"]
            decision.parent.mkdir(parents=True)
            decision.write_text(json.dumps(decision_record(intent)), encoding="utf-8")
            (root / ".github/structures").mkdir(parents=True)
            value = manifest(intent, binding("structure"))
            autonomy = {"outcome": "PROCEED"}

            def run(name, arguments):
                if name == "adrp":
                    return {"verify-set": {"valid": True}, "resolve": resolved, "autonomy": autonomy}[arguments[0]]
                cli.atomic_write_json(Path(arguments[arguments.index("--output") + 1]), value)
                return {}

            args = ["preflight", "--scope", "this repository", "--action", "Check changes"]
            with contextlib.chdir(root), patch.dict(os.environ, {"COPILOT_PROJECT_DIR": str(root)}), \
                 patch.object(cli, "run_json", side_effect=run), \
                 patch.object(cli, "decision_model_shadow") as model:
                for response in ({"status": "completed", "possible_never": False},
                                 {"status": "skipped", "reason": "no_never_boundaries", "boundary_count": 0}):
                    model.return_value = response
                    code, stdout, stderr = self.invoke(args + ["--decision-review"])
                    self.assertEqual(code, 0, stderr)
                    self.assertFalse(json.loads(stdout)["decision_review"]["requires_approval"])
                    self.assertTrue(cli.governance_status(root)["authorized"])
                autonomy["outcome"] = "ALWAYS_ASK"
                model.return_value = {"status": "completed", "possible_never": False}
                self.assertEqual(self.invoke(args)[0], 0)
                edit = {"toolName": "edit", "toolArgs": {"path": "src/app.py"}, "cwd": str(root)}
                self.assertEqual(cli.pre_tool_use_decision(edit, root)["permissionDecision"], "ask")
                autonomy["outcome"] = "PROCEED"
                for response in ({"status": "unavailable", "reason": "timeout"},
                                 {"status": "skipped", "reason": "input_too_large"},
                                 {"status": "completed"}):
                    model.return_value = response
                    code, stdout, stderr = self.invoke(args)
                    self.assertEqual(code, 0, stderr)
                    self.assertTrue(json.loads(stdout)["decision_review"]["requires_approval"])
                    self.assertFalse(cli.governance_status(root)["authorized"])
                payload = {"toolName": "bash", "toolArgs": {"command": "isee " + " ".join(args + ["--no-decision-review"])},
                           "cwd": str(root)}
                self.assertEqual(cli.pre_tool_use_decision(payload, root)["permissionDecision"], "ask")
                config_edit = {"toolName": "edit", "toolArgs": {"path": ".github/isee/decision-review.json"},
                               "cwd": str(root)}
                self.assertEqual(cli.pre_tool_use_decision(config_edit, root)["permissionDecision"], "ask")
                (root / ".github/isee/decision-review.json").unlink()
                self.assertFalse(cli.governance_status(root)["current"])
                self.assertFalse(cli.governance_status(root)["authorized"])
                model.reset_mock()
                code, _, stderr = self.invoke(args)
                self.assertEqual(code, 2)
                self.assertIn("no local setting", stderr)
                model.assert_not_called()
                code, stdout, stderr = self.invoke(args + ["--no-decision-review"])
                self.assertEqual(code, 0, stderr)
                self.assertNotIn("decision_review", json.loads(stdout))
                self.assertFalse((root / ".github/isee/decision-review.json").exists())
                self.assertTrue(cli.governance_status(root)["authorized"])
                model.assert_not_called()

    def test_decision_review_never_cannot_be_approved_and_invalid_state_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            self.governed_repository(root, outcome="NEVER")
            path = root / ".github/isee/preflight.json"
            preflight = cli.read_json(path)
            preflight["decision_model_shadow"] = {"status": "completed", "possible_never": True}
            preflight["decision_review"] = {"schema_version": cli.DECISION_REVIEW_SCHEMA, "review_id": "test",
                                            "requires_approval": True, "latched": False}
            cli.atomic_write_json(path, preflight)
            cli.atomic_write_json(root / ".github/isee/decision-review.json",
                                  {"schema_version": cli.DECISION_REVIEW_SCHEMA, "enabled": True})
            with patch.dict(os.environ, {"COPILOT_PROJECT_DIR": str(root)}):
                code, _, stderr = self.invoke(["approve"])
            self.assertEqual(code, 2)
            self.assertIn("NEVER autonomy outcome cannot be approved", stderr)
            self.assertIn("do not execute", cli.status_summary(cli.governance_status(root)))
            preflight["autonomy"]["outcome"] = "PROCEED"
            preflight["decision_review"]["requires_approval"] = False
            cli.atomic_write_json(path, preflight)
            self.assertFalse(cli.governance_status(root)["authorized"])
            self.assertFalse(cli.governance_status(root)["current"])

    def test_decision_review_fails_closed_when_preflight_or_configuration_is_missing_or_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            self.governed_repository(root)
            setting = root / ".github/isee/decision-review.json"
            cli.atomic_write_json(setting, {"schema_version": cli.DECISION_REVIEW_SCHEMA, "enabled": True})
            edit = {"toolName": "edit", "toolArgs": {"path": "src/app.py"}, "cwd": str(root)}
            self.assertFalse(cli.governance_status(root)["authorized"])
            self.assertEqual(cli.pre_tool_use_decision(edit, root)["permissionDecision"], "deny")
            (root / ".github/isee/preflight.json").unlink()
            self.assertFalse(cli.governance_status(root)["authorized"])
            self.assertEqual(cli.pre_tool_use_decision(edit, root)["permissionDecision"], "deny")
            setting.write_text("invalid JSON", encoding="utf-8")
            self.assertEqual(cli.pre_tool_use_decision(edit, root)["permissionDecision"], "deny")
            safe = {"toolName": "bash", "toolArgs": {"command": "isee status"}, "cwd": str(root)}
            self.assertIsNone(cli.pre_tool_use_decision(safe, root))

    def test_decision_shadow_validates_results_and_keeps_inputs_out_of_arguments(self) -> None:
        active = {**binding("intent"), "autonomy": {"never": ["Disable MFA"]}}
        resolved = {"active": [active]}
        event = {"type": "decision.result", "model": "example-decisions", "answer": {
            "kind": "boolean", "value": True, "probability": 0.9,
        }}
        with patch.object(cli.subprocess, "run", return_value=subprocess.CompletedProcess(
            [], 0, json.dumps(event), ""
        )) as run:
            result = cli.decision_model_shadow("Turn off 2FA", resolved)
        self.assertEqual(result["status"], "completed")
        self.assertTrue(result["possible_never"])
        self.assertEqual(result["model"], "example-decisions")
        self.assertEqual(result["probability"], 0.9)
        command = run.call_args.args[0]
        self.assertNotIn("Turn off 2FA", " ".join(command))
        payload = json.loads(run.call_args.kwargs["input"])
        self.assertEqual(payload["action"], "Turn off 2FA")
        self.assertEqual(payload["prohibited_actions"][0]["record_fingerprint"], active["record_fingerprint"])
        self.assertEqual(result["input_digest"], "sha256:" + cli.hashlib.sha256(
            run.call_args.kwargs["input"].encode("utf-8")
        ).hexdigest())
        self.assertNotIn("Turn off 2FA", json.dumps(result))

        event["answer"]["value"] = False
        with patch.object(cli.subprocess, "run", return_value=subprocess.CompletedProcess(
            [], 0, json.dumps(event), ""
        )):
            self.assertFalse(cli.decision_model_shadow("action", resolved)["possible_never"])

        for output in ("not json", json.dumps({**event, "answer": {**event["answer"], "probability": 2}}),
                       json.dumps({**event, "answer": {**event["answer"], "probability": 10**400}}),
                       json.dumps(event) + "\n" + json.dumps(event)):
            with self.subTest(output=output), patch.object(cli.subprocess, "run", return_value=
                    subprocess.CompletedProcess([], 0, output, "")):
                self.assertEqual(cli.decision_model_shadow("action", resolved)["reason"], "invalid_response")

    def test_decision_shadow_failures_are_explicit_and_never_raise(self) -> None:
        resolved = {"active": [{"autonomy": {"never": ["Disable MFA"]}}]}
        with patch.object(cli.subprocess, "run") as run:
            self.assertEqual(cli.decision_model_shadow("action", {"active": []})["reason"], "no_never_boundaries")
            self.assertEqual(cli.decision_model_shadow("x" * 70000, resolved)["reason"], "input_too_large")
            run.assert_not_called()
        cases = [
            (FileNotFoundError(), "copilot_not_found"),
            (subprocess.TimeoutExpired("copilot", 30), "timeout"),
            (OSError(), "execution_error"),
        ]
        for error, reason in cases:
            with self.subTest(reason=reason), patch.object(cli.subprocess, "run", side_effect=error):
                result = cli.decision_model_shadow("action", resolved)
                self.assertEqual((result["status"], result["reason"]), ("unavailable", reason))
        with patch.object(cli.subprocess, "run", return_value=subprocess.CompletedProcess([], 1, "", "secret")):
            result = cli.decision_model_shadow("action", resolved)
            self.assertEqual(result["reason"], "decision_call_failed")
            self.assertNotIn("secret", json.dumps(result))

    def test_decision_model_choice_validation_and_preflight_routing(self) -> None:
        event = {"type": "decision.result", "model": "model-id", "answer": {
            "kind": "choice", "value": "evidence", "confidence": 0.8, "tied": False,
            "probabilities": [{"value": "intent", "probability": 0.2},
                              {"value": "evidence", "probability": 0.8}],
        }}
        with patch.object(cli.subprocess, "run", return_value=subprocess.CompletedProcess(
            [], 0, json.dumps(event), ""
        )) as run:
            answer = cli.decision_model_call({"text": "data"}, "Question?", choices=("intent", "evidence"))
        self.assertEqual((answer["value"], answer["probability"], answer["tied"]), ("evidence", 0.8, False))
        self.assertEqual(run.call_args.args[0][-4:], ["--choice", "intent", "--choice", "evidence"])
        event["answer"]["value"] = "admin"
        with patch.object(cli.subprocess, "run", return_value=subprocess.CompletedProcess(
            [], 0, json.dumps(event), ""
        )):
            self.assertEqual(cli.decision_model_call({}, "?", choices=("intent", "evidence"))["reason"],
                             "invalid_response")

        intent = binding("intent")
        value = manifest(intent, binding("structure"))
        value["gates"].append({"gate_id": "unused", "name": "Unused gate", "mode": "blocking"})
        value["evidence_requirements"].append({"requirement_id": "UNUSED", "gate_refs": ["unused"]})
        coverage = contract_coverage(intent)
        with patch.object(cli, "decision_model_call", side_effect=[
            {"status": "completed", "value": True},
            {"status": "completed", "value": "structure", "tied": True},
        ]) as call:
            advice = cli.preflight_model_advice("action", {"outcome": "PROCEED"}, coverage, value, [])
        self.assertTrue(advice["control_gap"]["possible_gap"])
        self.assertEqual(advice["review_routing"]["suggested_domain"], "structure")
        self.assertTrue(advice["review_routing"]["tied"])
        self.assertEqual(call.call_count, 2)
        context = call.call_args_list[0].args[0]
        self.assertEqual([gate["gate_id"] for gate in context["gates"]], ["tests"])
        self.assertEqual([item["requirement_id"] for item in context["evidence_requirements"]], ["TEST-RESULT"])
        with patch.object(cli, "decision_model_call", return_value={"status": "completed", "value": False}) as call:
            advice = cli.preflight_model_advice("action", {"outcome": "PROCEED"}, coverage, value, [])
        self.assertEqual(advice["review_routing"]["reason"], "no_review_signal")
        call.assert_called_once()

    def test_uncovered_intent_controls_block_authorization_and_run(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            intent = binding("intent")
            active = resolution(intent)["active"][0]
            decision_path = root / active["path"]
            decision_path.parent.mkdir(parents=True, exist_ok=True)
            decision = decision_record(active)
            decision["execution_contract"]["controls"][0]["gate_id"] = "SECURITY-REVIEW"
            decision_path.write_text(json.dumps(decision), encoding="utf-8")
            value = manifest(intent, binding("structure"))

            def run(name, arguments):
                if name == "adrp":
                    return {
                        "verify-set": {"valid": True}, "resolve": resolution(intent),
                        "autonomy": {"outcome": "ALWAYS_ASK"},
                    }[arguments[0]]
                cli.atomic_write_json(Path(arguments[arguments.index("--output") + 1]), value)
                return {}

            with contextlib.chdir(root), patch.dict(os.environ, {"COPILOT_PROJECT_DIR": str(root)}):
                (root / ".github/structures").mkdir(parents=True)
                with patch.object(cli, "run_json", side_effect=run):
                    code, stdout, stderr = self.invoke([
                        "preflight", "--scope", "this repository", "--action", "Check changes", "--summary",
                    ])
                self.assertEqual(code, 0, stderr)
                self.assertIn("review the ratified Intent contract", stdout)
                preflight = cli.read_json(root / ".github/isee/preflight.json")
                self.assertFalse(preflight["intent_coverage"]["complete"])
                status = cli.governance_status(root)
                self.assertTrue(status["current"])
                self.assertFalse(status["authorized"])
                self.assertFalse(status["approved"])
                context = Path(preflight["projection"]["context"]).read_text(encoding="utf-8")
                self.assertIn("Uncovered", context)
                self.assertIn("Every change must pass the selected check.", context)
                self.assertEqual(self.invoke(["approve"])[0], 2)
                edit = {"toolName": "bash", "toolArgs": {"command": "make test"}, "cwd": str(root)}
                self.assertEqual(cli.pre_tool_use_decision(edit, root)["permissionDecision"], "deny")
                read = {"toolName": "read_file", "toolArgs": {"path": active["path"]}, "cwd": str(root)}
                self.assertIsNone(cli.pre_tool_use_decision(read, root))
                self.assertEqual(self.invoke(["run"])[0], 2)

    def test_legacy_intent_without_execution_contract_is_uncovered(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            intent = binding("intent")
            active = resolution(intent)["active"][0]
            decision_path = root / active["path"]
            decision_path.parent.mkdir(parents=True)
            decision = decision_record(active)
            decision.pop("execution_contract")
            decision_path.write_text(json.dumps(decision), encoding="utf-8")
            coverage = cli.intent_control_coverage(
                resolution(intent), manifest(intent, binding("structure")), root,
            )
            self.assertFalse(coverage["complete"])
            self.assertTrue(any("execution_contract is missing" in issue for issue in coverage["decisions"][0]["uncovered"]))

    def test_execution_contract_must_match_required_gate_and_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            intent = binding("intent")
            active = resolution(intent)["active"][0]
            decision_path = root / active["path"]
            decision_path.parent.mkdir(parents=True)
            decision = decision_record(active)
            decision["execution_contract"]["controls"][0]["gate_id"] = "unselected-gate"
            decision_path.write_text(json.dumps(decision), encoding="utf-8")
            coverage = cli.intent_control_coverage(
                resolution(intent), manifest(intent, binding("structure")), root,
            )
            self.assertFalse(coverage["complete"])
            self.assertTrue(any("not required by the selected entry point" in issue for issue in coverage["decisions"][0]["uncovered"]))

    def test_partial_or_historical_preflight_cannot_authorize_execution(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            intent = binding("intent")
            value = manifest(intent, binding("structure"))
            sources = root / ".github/decisions"
            sources.mkdir(parents=True)
            active = resolution(intent)["active"][0]
            decision = root / active["path"]
            decision.parent.mkdir(parents=True, exist_ok=True)
            decision.write_text(json.dumps(decision_record(active)))
            (root / ".github/structures").mkdir()

            def run(name, arguments):
                if name == "adrp":
                    return {
                        "verify-set": {"valid": True}, "resolve": resolution(intent),
                        "autonomy": {"outcome": "PROCEED"},
                    }[arguments[0]]
                cli.atomic_write_json(Path(arguments[arguments.index("--output") + 1]), value)
                return {}

            with contextlib.chdir(root), patch.dict(os.environ, {"COPILOT_PROJECT_DIR": str(root)}):
                with patch.object(cli, "run_json", side_effect=run):
                    for extra, message in [
                        (["--decisions", str(decision)], "complete canonical governance directories"),
                        (["--as-of", "2026-10-02T14:00:00Z"], "historical preflight"),
                    ]:
                        with self.subTest(extra=extra):
                            code, _, stderr = self.invoke([
                                "preflight", "--scope", "this repository", "--action", "Check changes",
                                "--require-proceed", *extra,
                            ])
                            self.assertEqual(code, 2)
                            self.assertIn(message, stderr)
                            result = cli.read_json(root / ".github/isee/preflight.json")
                            self.assertFalse(result["permitted_without_confirmation"])
                            self.assertFalse(cli.governance_status(root)["authorized"])

    def governed_repository(
        self, root: Path, outcome: str = "PROCEED", command: str | None = None
    ) -> dict:
        decisions = root / ".github/decisions"
        decisions.mkdir(parents=True, exist_ok=True)
        structures = root / ".github/structures"
        structures.mkdir(exist_ok=True)
        (decisions / "ADR-1.json").write_text('{"v": 1}', encoding="utf-8")
        state = root / ".github/isee"
        state.mkdir(parents=True, exist_ok=True)
        manifest_value = manifest(binding("intent"), binding("structure"))
        if command is not None:
            manifest_value["entry_point"]["runner"] = Path(command.split()[0]).name
            manifest_value["entry_point"]["command"] = command
        (state / "execution-manifest.json").write_text(json.dumps(manifest_value), encoding="utf-8")
        (state / "context.md").write_text("# Active ISEE context\n", encoding="utf-8")
        preflight = {
            "as_of": cli.utc_now(),
            "action": "Implement the change",
            "scope": "this repository",
            "autonomy": {"outcome": outcome},
            "manifest_fingerprint": manifest_value["integrity"]["manifest_fingerprint"],
            "scoped_intent": manifest_value["intent_bindings"],
            "intent_coverage": {
                "complete": True,
                "decisions": [{"decision_id": item["decision_id"], "covered": True}
                              for item in manifest_value["intent_bindings"]],
            },
            "sources": cli.source_digests([str(decisions), str(structures)], root),
            "manifest_digest": cli.file_digest(state / "execution-manifest.json"),
        }
        (state / "preflight.json").write_text(json.dumps(preflight), encoding="utf-8")
        return manifest_value

    def test_near_matches_catch_paraphrases_of_recorded_boundaries(self) -> None:
        resolution = {"active": [
            {"decision_id": "SEC-001", "autonomy": {
                "never": ["Disable multi-factor authentication for a customer account"],
                "always_ask": ["Change a customer's sign-in methods"], "proceed": []}},
            {"decision_id": "ADR-1", "autonomy": {
                "never": [], "always_ask": [], "proceed": ["Read a customer's sign-in history"]}},
        ]}
        nothing = {"matches": {"never": [], "always_ask": [], "proceed": []}}
        near = cli.near_matches("Disable MFA on their account so they can sign in today", resolution, nothing)
        self.assertEqual([(item["decision_id"], item["boundary"]) for item in near], [("SEC-001", "never")])
        self.assertEqual(cli.near_matches("Rename the account service module", resolution, nothing), [])
        for reworded in ("Turn off two-factor for the customer's account", "Bypass 2-step verification on an account"):
            near = cli.near_matches(reworded, resolution, nothing)
            self.assertEqual([item["boundary"] for item in near], ["never"], reworded)
        self.assertEqual(cli.near_matches("Enroll the customer account in two-factor authentication", resolution, nothing), [])
        matched = {"matches": {"never": [], "always_ask": [], "proceed": [
            {"decision_id": "ADR-1", "statement": "read a customer's sign-in history"}]}}
        self.assertEqual(cli.near_matches("Read a customer's sign-in history", resolution, matched), [])

    def test_policy_lifecycle_invalidates_cached_approval_without_file_changes(self) -> None:
        for schema, field in (("ape-decision-record/v1", "expires_at"),
                              ("ape-decision-record/v1", "review_by"),
                              ("ape-decision-record/v1", "effective_at"),
                              ("ape-structure-record/v1", "effective_from")):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                with patch.object(cli, "utc_now", return_value="2030-01-01T10:00:00Z"), \
                     patch.object(cli, "project_root", return_value=root):
                    self.governed_repository(root, outcome="ALWAYS_ASK")
                    source = root / (".github/structures/future.json" if "structure" in schema
                                     else ".github/decisions/future.json")
                    cli.atomic_write_json(source, {
                        "schema_version": schema, "status": "effective",
                        "lifecycle": {field: "2030-01-01T10:01:00Z"},
                    })
                    path = root / ".github/isee/preflight.json"
                    preflight = cli.read_json(path)
                    preflight["sources"] = cli.source_digests([str(root / key) for key in preflight["sources"]], root)
                    cli.atomic_write_json(path, preflight)
                    cli.command_approve(argparse.Namespace(note="reviewed"))
                    self.assertTrue(cli.governance_status(root)["authorized"])
                    self.assertEqual(cli.governance_status(root)["valid_until"], "2030-01-01T10:01:00Z")
                with patch.object(cli, "utc_now", return_value="2030-01-01T10:01:00Z"), \
                     patch.object(cli, "project_root", return_value=root):
                    status = cli.governance_status(root)
                    self.assertEqual(status["changed_sources"], [])
                    self.assertFalse(status["authorized"])
                    self.assertFalse(status["approved"])
                    self.assertIn("policy lifecycle", cli.status_summary(status))
                    edit = {"toolName": "edit", "toolArgs": {"path": "src/app.py"}, "cwd": str(root)}
                    self.assertEqual(cli.pre_tool_use_decision(edit, root)["permissionDecision"], "deny")
                    edit["toolName"] = "view"
                    self.assertIsNone(cli.pre_tool_use_decision(edit, root))
                    with self.assertRaisesRegex(cli.IseeError, "stale"):
                        cli.command_approve(argparse.Namespace(note=None))

    def test_lifecycle_window_rejects_missing_time_future_time_and_forged_deadline(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            with patch.object(cli, "utc_now", return_value="2030-01-01T10:00:00Z"):
                self.governed_repository(root)
                path = root / ".github/isee/preflight.json"
                original = cli.read_json(path)
                for change in ({"as_of": None}, {"as_of": "invalid"},
                               {"as_of": "2031-01-01T10:00:00Z"},
                               {"valid_until": "2031-01-01T10:00:00Z"}):
                    with self.subTest(change=change):
                        cli.atomic_write_json(path, {**original, **change})
                        self.assertFalse(cli.governance_status(root)["authorized"])
                cli.atomic_write_json(path, original)
                self.assertTrue(cli.governance_status(root)["authorized"])

    def test_recorded_wording_overrides_a_near_never_only_word_for_word(self) -> None:
        resolution = {"active": [{"decision_id": "SEC-001", "autonomy": {
            "never": ["Disable multi-factor authentication for a customer account"],
            "always_ask": ["Reset a customer's MFA factors"], "proceed": []}}]}
        asked = {"matches": {"never": [], "always_ask": [
            {"decision_id": "SEC-001", "statement": "reset a customer's mfa factors"}], "proceed": []}}
        self.assertEqual(cli.near_matches("Reset a customer's MFA factors.", resolution, asked), [])
        appended = cli.near_matches(
            "Disable MFA authentication for the customer account, then reset a customer's MFA factors",
            resolution, asked)
        self.assertEqual([item["boundary"] for item in appended], ["never"])

    def test_a_near_never_blocks_execution_and_approval(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.governed_repository(root, outcome="UNRESOLVED")
            path = root / ".github/isee/preflight.json"
            preflight = json.loads(path.read_text())
            preflight["near_matches"] = [{"decision_id": "SEC-001", "boundary": "never", "score": 0.83,
                                          "action": "Disable multi-factor authentication for a customer account"}]
            path.write_text(json.dumps(preflight))
            status = cli.governance_status(root)
            self.assertFalse(status["authorized"])
            self.assertIn("close to NEVER", cli.status_summary(status))
            edit = {"toolName": "edit", "toolArgs": {"path": "src/app.py"}, "cwd": str(root)}
            self.assertEqual(cli.pre_tool_use_decision(edit, root)["permissionDecision"], "deny")
            with patch.object(cli, "project_root", return_value=root):
                with self.assertRaisesRegex(cli.IseeError, "close to a NEVER boundary"):
                    cli.command_approve(argparse.Namespace(note=None))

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
                "isee preflight --scope repo --action check --decision-shadow",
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
            for command in ["isee --help", "isee preflight --help", "adrp -h", "aerp --version", "isee run --help | head -40"]:
                payload["toolArgs"]["command"] = command
                self.assertTrue(cli.permission_request_allows(payload, root), command)
            for command in ["isee preflight --output-dir /tmp --help", "git --help", "isee --help && rm -rf evidence"]:
                payload["toolArgs"]["command"] = command
                self.assertFalse(cli.permission_request_allows(payload, root), command)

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
            preflight["sources"] = cli.source_digests(
                [str(root / ".github/decisions/ADR-1.json"), str(root / ".github/structures")], root
            )
            preflight_path.write_text(json.dumps(preflight), encoding="utf-8")
            self.assertFalse(cli.governance_status(root)["authorized"])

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
                "adrp verify-signatures .github/decisions --registry .github/decisions",
                "adrp discover --registry .github/decisions --candidates-file hits.json",
            ]:
                payload["toolArgs"]["command"] = command
                self.assertTrue(cli.permission_request_allows(payload, root), command)
            for command in [
                "adrp inspect .github/decisions --as 2026",
                "adrp render --target x --output y",
                "adrp check-source --target x --metadata m --update-metadata",
                "aerp verify evidence/bundle.json -h",
                "/tmp/evil/adrp inspect .github/decisions",
                "adrp discover --registry .github/decisions extra-positional",
                "adrp pull --registry .github/decisions --destination .github/decisions/imported",
                "adrp publish --target x.json --registry .github/decisions",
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

    def test_read_only_heredocs_skip_only_the_generated_state_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.governed_repository(root)
            literal = "cat <<'EOF'\n.github/isee/preflight.json\nEOF"
            inspection = (
                "python3 -I -S - <<'PY'\nfrom pathlib import Path\n"
                "print(Path('.github/isee/preflight.json').read_text())\nPY"
            )
            for command in [literal, inspection + "\n"]:
                with self.subTest(command=command):
                    payload = {"toolName": "bash", "toolArgs": {"command": command}, "cwd": str(root)}
                    code, stdout, stderr = self.run_hook(root, ["pre-tool-use"], payload)
                    self.assertEqual((code, stdout), (0, ""), stderr)
                    code, stdout, stderr = self.run_hook(root, ["permission-request"], payload)
                    self.assertEqual((code, stdout), (0, ""), stderr)

            for command in [
                literal.replace("<<'EOF'", "<<'EOF' > .github/isee/preflight.json"),
                literal.replace("<<'EOF'", "<<EOF"),
                literal + "\necho done",
                inspection.replace("-I -S ", ""),
                inspection.replace(".read_text()", ".write_text('{}')"),
            ]:
                with self.subTest(command=command):
                    payload["toolArgs"]["command"] = command
                    code, stdout, stderr = self.run_hook(root, ["pre-tool-use"], payload)
                    self.assertEqual(code, 0, stderr)
                    self.assertEqual(json.loads(stdout)["permissionDecision"], "ask")

            for outcome, decision in [("ALWAYS_ASK", "ask"), ("NEVER", "deny")]:
                with self.subTest(outcome=outcome):
                    self.governed_repository(root, outcome=outcome)
                    payload["toolArgs"]["command"] = literal
                    code, stdout, stderr = self.run_hook(root, ["pre-tool-use"], payload)
                    self.assertEqual(code, 0, stderr)
                    self.assertEqual(json.loads(stdout)["permissionDecision"], decision)
                    # Reading and loading planning skills is never blocked, so the agent can plan the next action.
                    for tool, args in [("view", {"path": ".github/isee/context.md"}), ("skill", {"skill": "isee-plan"})]:
                        self.assertIsNone(cli.pre_tool_use_decision({"toolName": tool, "toolArgs": args, "cwd": str(root)}, root))
                    edit = {"toolName": "edit", "toolArgs": {"path": "src/app.py"}, "cwd": str(root)}
                    self.assertEqual(cli.pre_tool_use_decision(edit, root)["permissionDecision"], decision)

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

    def test_permission_request_cli_reads_copilot_tool_input_payload(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            # Shape captured from a real Copilot CLI permissionRequest event.
            payload = {"hookName": "permissionRequest", "sessionId": "s", "timestamp": 1, "cwd": str(root),
                       "toolName": "bash", "toolInput": {"command": "isee status --summary"},
                       "permissionSuggestions": []}
            code, stdout, stderr = self.run_hook(root, ["permission-request"], payload)
            self.assertEqual(code, 0, stderr)
            self.assertEqual(json.loads(stdout), {"behavior": "allow"})
            payload["toolInput"]["command"] = "isee doctor && rm -rf evidence"
            code, stdout, stderr = self.run_hook(root, ["permission-request"], payload)
            self.assertEqual((code, stdout), (0, ""), stderr)

    def test_permission_hook_only_allows_manifest_runner_command(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            runner = root / "catalogue-gate"
            runner.write_text("#!/bin/sh\nexit 0\n")
            runner.chmod(0o700)
            command = "./catalogue-gate check"
            manifest_value = self.governed_repository(root, command=command)
            payload = {"toolName": "bash", "toolArgs": {"command": command}, "cwd": str(root)}
            self.assertFalse(cli.permission_request_allows(payload, root))
            manifest_value["artifacts"] = [{"path": runner.name, "digest": cli.file_digest(runner)}]
            state = root / ".github/isee"
            manifest_path = state / "execution-manifest.json"
            cli.atomic_write_json(manifest_path, manifest_value)
            self.assertFalse(cli.permission_request_allows(payload, root))
            preflight = cli.read_json(state / "preflight.json")
            preflight["manifest_digest"] = cli.file_digest(manifest_path)
            cli.atomic_write_json(state / "preflight.json", preflight)
            self.assertTrue(cli.permission_request_allows(payload, root))
            for other in [command + " && echo bypass", command + " extra", "catalogue-gate check"]:
                payload["toolArgs"]["command"] = other
                self.assertFalse(cli.permission_request_allows(payload, root), other)
            payload["toolArgs"]["command"] = command
            runner.write_text("#!/bin/sh\nexit 1\n")
            self.assertFalse(cli.permission_request_allows(payload, root))

    def test_run_hook_allows_only_standalone_exact_bash_invocation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            command = "isee run --scope 'test scope' --action 'Check changes' --summary"
            payload = {"toolName": "bash", "toolArgs": {"command": command}, "cwd": str(root)}
            self.assertTrue(cli.permission_request_allows(payload, root))
            for other in [
                command + " | cat", command + " && isee status",
                command + " --entry-point dev --entry-point other", command + " --output-dir /tmp",
                command + " --entry dev",
                "isee run --entry-point", "isee run --entry-point dev --scope repo",
            ]:
                payload["toolArgs"]["command"] = other
                self.assertFalse(cli.permission_request_allows(payload, root), other)
            payload["toolArgs"]["command"] = command
            payload["toolName"] = "powershell"
            self.assertFalse(cli.permission_request_allows(payload, root))
            payload["toolName"] = "bash"
            payload["cwd"] = str(root / "nested")
            self.assertFalse(cli.permission_request_allows(payload, root))
            payload["cwd"] = str(root)
            (root / ".github").mkdir()
            (root / ".github/isee").symlink_to(root, target_is_directory=True)
            self.assertFalse(cli.permission_request_allows(payload, root))

    def configure_checks(self, root: Path, outcome: str = "PROCEED", passes: bool = True) -> Path:
        value = self.governed_repository(root, outcome=outcome)
        check = root / "check-tests"
        check.write_text(
            "#!/bin/sh\nprintf '%s\\n' '{\"passed\":"
            + json.dumps(passes) + "}'\nexit " + str(int(not passes)) + "\n",
            encoding="utf-8",
        )
        check.chmod(0o700)
        value["entry_point"]["element_refs"] = ["check"]
        value["gates"][0]["element_refs"] = ["check"]
        value["elements"] = [{
            "element_id": "check", "element_type": "control-gate",
            "properties": {"isee_check": "./check-tests"},
        }]
        value["artifacts"] = [{"path": check.name, "digest": cli.file_digest(check)}]
        state = root / ".github/isee"
        path = state / "execution-manifest.json"
        cli.atomic_write_json(path, value)
        preflight = cli.read_json(state / "preflight.json")
        sources = [
            (root / ".github/decisions/ADR-1.json", "ape-decision-record/v1", value["intent_bindings"][0]),
            (root / ".github/structures/structure.json", "ape-structure-record/v1", value["structure_bindings"][0]),
        ]
        for record, schema, binding in sources:
            cli.atomic_write_json(record, {"schema_version": schema, **binding})
        preflight.update(
            manifest_digest=cli.file_digest(path),
            sources=cli.source_digests([str(record.parent) for record, _, _ in sources], root),
        )
        cli.atomic_write_json(state / "preflight.json", preflight)
        return check

    def test_run_captures_pass_and_failure_and_verifies_before_evaluation(self) -> None:
        for passes in (True, False):
            with self.subTest(passes=passes), tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                self.configure_checks(root, passes=passes)
                state = root / ".github/isee"
                manifest_path = state / "execution-manifest.json"
                value = cli.read_json(manifest_path)
                if not passes:
                    value["gates"].append({**value["gates"][0], "gate_id": "later"})
                    value["entry_point"]["required_gates"].append("later")
                    cli.atomic_write_json(manifest_path, value)
                    preflight_path = state / "preflight.json"
                    preflight = cli.read_json(preflight_path)
                    preflight["manifest_digest"] = cli.file_digest(manifest_path)
                    cli.atomic_write_json(preflight_path, preflight)
                expected = "passed" if passes else "failed"
                calls = []

                def aerp(name, arguments, *, cwd):
                    self.assertEqual((name, cwd), ("aerp", root))
                    calls.append(arguments[0])
                    if arguments[0] == "new":
                        self.assertEqual(arguments[arguments.index("--result") + 1], expected)
                        self.assertIn(str(root / ".github/decisions/ADR-1.json"), arguments)
                        self.assertIn(str(root / ".github/structures/structure.json"), arguments)
                        report = cli.read_json(Path(arguments[arguments.index("--artifact") + 1]))
                        self.assertEqual(report["result"], expected)
                        record = evidence(value["intent_bindings"][0], value["structure_bindings"][0])
                        record["claim"]["result"] = expected
                        record["environment"]["correlation_ids"] = {
                            "gate_id": "tests", "evidence_requirement_id": "TEST-RESULT",
                            "manifest_fingerprint": value["integrity"]["manifest_fingerprint"],
                        }
                        cli.atomic_write_json(Path(arguments[arguments.index("--output") + 1]), record)
                    return {"valid": True}

                with contextlib.chdir(root), patch.dict(os.environ, {"COPILOT_PROJECT_DIR": str(root)}):
                    with patch.object(cli, "run_json", side_effect=aerp):
                        code, stdout, stderr = self.invoke(["run"])
                self.assertEqual(code, int(not passes), stderr)
                self.assertEqual(calls, ["new", "verify"])
                result = json.loads(stdout)
                self.assertEqual(result["valid"], passes)
                self.assertEqual([(gate["gate_id"], gate["result"]) for gate in result["gates"]], [("tests", expected)])
                self.assertEqual(cli.read_json(root / result["output"] / "evaluation.json"), result)

    def test_run_stops_before_execution_until_approved_and_rechecks_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            check = self.configure_checks(root, outcome="ALWAYS_ASK")
            args = ["run", "--entry-point", "repository-development"]
            with contextlib.chdir(root), patch.dict(os.environ, {"COPILOT_PROJECT_DIR": str(root)}):
                with patch.object(cli, "observe_check") as execute:
                    code, _, stderr = self.invoke(args)
                    self.assertEqual(code, 2)
                    self.assertIn("isee approve", stderr)
                    self.assertEqual(self.invoke(["approve"])[0], 0)
                    check.write_text("#!/bin/sh\nexit 0\n")
                    code, _, stderr = self.invoke(args)
                    self.assertEqual(code, 2)
                    self.assertIn("manifest artifact is missing or changed: check-tests", stderr)
                    execute.assert_not_called()
                self.assertFalse(list((root / ".github/isee").glob("*-run")))

    def test_run_refuses_preflight_without_complete_scoped_intent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            self.configure_checks(root)
            path = root / ".github/isee/preflight.json"
            preflight = cli.read_json(path)
            preflight["scoped_intent"] = [binding("intent")]
            cli.atomic_write_json(path, preflight)
            with contextlib.chdir(root), patch.dict(os.environ, {"COPILOT_PROJECT_DIR": str(root)}):
                code, _, stderr = self.invoke(["run", "--entry-point", "repository-development"])
            self.assertEqual(code, 2)
            self.assertIn("no matching current preflight", stderr)
            self.assertFalse(list((root / ".github/isee").glob("*-run")))

    def test_preflight_without_coverage_report_is_stale(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            self.governed_repository(root)
            path = root / ".github/isee/preflight.json"
            preflight = cli.read_json(path)
            preflight.pop("intent_coverage")
            cli.atomic_write_json(path, preflight)
            status = cli.governance_status(root)
            self.assertFalse(status["current"])
            self.assertFalse(status["authorized"])
            self.assertIn("predates Intent control coverage", cli.status_summary(status))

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
            self.assertIn("no Intent recorded yet", json.loads(stdout)["additionalContext"])
            (root / ".github/decisions/ADR-1.json").write_text("{}", encoding="utf-8")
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
            manifest_value = manifest(intent, structure)
            manifest_path.write_text(json.dumps(manifest_value), encoding="utf-8")
            evidence_path.write_text(json.dumps(evidence(intent, structure)), encoding="utf-8")
            preflight_path = root / "preflight.json"
            write_matching_preflight(preflight_path, manifest_path, manifest_value, intent)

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
                        "--preflight",
                        str(preflight_path),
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

    def test_evidence_shadow_is_opt_in_and_does_not_change_evaluation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            intent, structure = binding("intent"), binding("structure")
            manifest_value = manifest(intent, structure)
            manifest_path, evidence_path, preflight_path = (root / name for name in (
                "manifest.json", "evidence.json", "preflight.json"
            ))
            cli.atomic_write_json(manifest_path, manifest_value)
            cli.atomic_write_json(evidence_path, evidence(intent, structure))
            write_matching_preflight(preflight_path, manifest_path, manifest_value, intent)
            args = ["evaluate", "--manifest", str(manifest_path), "--evidence", str(evidence_path),
                    "--preflight", str(preflight_path)]
            def response(*_args, **kwargs):
                return {"status": "completed", "value": "evidence", "tied": False} if kwargs.get("choices") \
                    else {"status": "completed", "value": True}

            with patch.object(cli, "run_json", return_value={"valid": True}), \
                 patch.object(cli, "verify_evidence_artifacts") as verify, \
                 patch.object(cli, "decision_model_call", side_effect=response) as model:
                code, stdout, stderr = self.invoke(args)
                self.assertEqual(code, 0, stderr)
                baseline = json.loads(stdout)
                self.assertNotIn("decision_model_shadow", baseline)
                model.assert_not_called()
                code, stdout, stderr = self.invoke(args + ["--decision-shadow"])
                self.assertEqual(code, 0, stderr)
                observed = json.loads(stdout)
                self.assertTrue(observed.pop("decision_model_shadow")["possible_mismatch"])
                self.assertEqual(observed.pop("decision_model_review_routing")["suggested_domain"], "evidence")
                self.assertEqual(observed, baseline)
                self.assertEqual(verify.call_count, 3)
                sent = model.call_args_list[0].args[0]
                self.assertEqual(sent["evidence"][0]["claim"]["result"], "passed")
                self.assertNotIn("artifacts", sent["evidence"][0])

                failed = evidence(intent, structure)
                failed["claim"]["result"] = "failed"
                cli.atomic_write_json(evidence_path, failed)
                model.side_effect = lambda *_args, **kwargs: (
                    {"status": "completed", "value": "evidence", "tied": False} if kwargs.get("choices")
                    else {"status": "completed", "value": False}
                )
                code, stdout, stderr = self.invoke(args + ["--decision-shadow"])
                self.assertEqual(code, 1, stderr)
                evaluated = json.loads(stdout)
                self.assertFalse(evaluated["valid"])
                self.assertFalse(evaluated["decision_model_shadow"]["possible_mismatch"])
                self.assertEqual(evaluated["decision_model_review_routing"]["suggested_domain"], "evidence")

    def test_evidence_shadow_detects_changes_during_model_review(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            intent, structure = binding("intent"), binding("structure")
            value = manifest(intent, structure)
            manifest_path, evidence_path, preflight_path = (root / name for name in (
                "manifest.json", "evidence.json", "preflight.json"
            ))
            cli.atomic_write_json(manifest_path, value)
            cli.atomic_write_json(evidence_path, evidence(intent, structure))
            write_matching_preflight(preflight_path, manifest_path, value, intent)

            def changed(*_args, **_kwargs):
                cli.atomic_write_json(evidence_path, {"changed": True})
                return {"status": "unavailable", "reason": "timeout"}

            with patch.object(cli, "run_json", return_value={"valid": True}), \
                 patch.object(cli, "verify_evidence_artifacts"), \
                 patch.object(cli, "decision_model_call", side_effect=changed):
                code, _, stderr = self.invoke([
                    "evaluate", "--manifest", str(manifest_path), "--evidence", str(evidence_path),
                    "--preflight", str(preflight_path), "--decision-shadow",
                ])
            self.assertEqual(code, 2)
            self.assertIn("changed during model review", stderr)

    def test_evaluate_rejects_evidence_whose_artifacts_changed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            intent = binding("intent")
            structure = binding("structure")
            manifest_path = root / "manifest.json"
            evidence_path = root / "evidence.json"
            manifest_value = manifest(intent, structure)
            manifest_path.write_text(json.dumps(manifest_value), encoding="utf-8")
            evidence_path.write_text(json.dumps(evidence(intent, structure)), encoding="utf-8")
            preflight_path = root / "preflight.json"
            write_matching_preflight(preflight_path, manifest_path, manifest_value, intent)
            fake = root / "aerp"
            fake.write_text(
                "#!/bin/sh\n"
                "if [ \"$1\" = verify ]; then\n"
                "  printf '{\"valid\":false,\"artifacts\":[{\"path\":\"run/report.json\",\"valid\":false}]}\\n'\n"
                "  echo 'error: artifact verification failed' >&2; exit 2\n"
                "fi\n"
                "printf '{\"valid\":true,\"kind\":\"record\"}\\n'\n",
                encoding="utf-8",
            )
            fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
            with patch.dict(os.environ, {"ISEE_AERP_COMMAND": str(fake)}):
                code, _, stderr = self.invoke([
                    "evaluate", "--manifest", str(manifest_path), "--evidence", str(evidence_path),
                    "--preflight", str(preflight_path),
                ])
            self.assertNotEqual(code, 0)
            self.assertIn("no longer match their recorded digests: run/report.json", stderr)

    def test_evaluate_rejects_missing_structure_binding(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            intent = binding("intent")
            structure = binding("structure")
            manifest_path = root / "manifest.json"
            evidence_value = evidence(intent, structure)
            evidence_value["structure_bindings"] = []
            evidence_path = root / "evidence.json"
            manifest_value = manifest(intent, structure)
            manifest_path.write_text(json.dumps(manifest_value), encoding="utf-8")
            evidence_path.write_text(json.dumps(evidence_value), encoding="utf-8")
            preflight_path = root / "preflight.json"
            write_matching_preflight(preflight_path, manifest_path, manifest_value, intent)
            fake = root / "aerp"
            fake.write_text("#!/bin/sh\nprintf '{\"valid\":true,\"kind\":\"record\"}\\n'\n", encoding="utf-8")
            fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
            previous = os.environ.get("ISEE_AERP_COMMAND")
            os.environ["ISEE_AERP_COMMAND"] = str(fake)
            try:
                code, stdout, _ = self.invoke(
                    ["evaluate", "--manifest", str(manifest_path), "--evidence", str(evidence_path),
                     "--preflight", str(preflight_path)]
                )
            finally:
                if previous is None:
                    os.environ.pop("ISEE_AERP_COMMAND", None)
                else:
                    os.environ["ISEE_AERP_COMMAND"] = previous
            self.assertEqual(code, 1)
            self.assertFalse(json.loads(stdout)["valid"])

    def test_evidence_must_meet_exact_ratified_result(self) -> None:
        intent = binding("intent")
        structure = binding("structure")
        value = manifest(intent, structure)
        value["evidence_requirements"][0]["required_results"] = ["passed", "warning"]
        record = evidence(intent, structure)
        record["claim"]["result"] = "warning"
        result = cli.evaluate_records(
            value, [record], intent_coverage=contract_coverage(intent),
        )
        self.assertTrue(result["requirements"][0]["satisfied"])
        self.assertFalse(result["intent_contract_obligations"][0]["satisfied"])
        self.assertFalse(result["valid"])

    def context_check_repository(self, root: Path) -> Any:
        decisions = root / ".github/decisions"
        decisions.mkdir(parents=True)

        def record(decision_id: str, version: int, status: str, **extra: Any) -> None:
            value = {
                "schema_version": "ape-decision-record/v1",
                "decision_id": decision_id,
                "record_version": version,
                "status": status,
                "title": decision_id,
                "relationships": {"revises": None, "supersedes": None, "invalidates": None,
                                  "implements": [], "depends_on": []},
                **extra,
            }
            (decisions / f"{decision_id}.v{version:03}.json").write_text(json.dumps(value), encoding="utf-8")

        record("ADR-RELEASE", 1, "superseded")
        record("ADR-MERGE", 1, "ratified")
        record("ADR-REVIEW", 1, "ratified")
        record("ADR-REVIEW", 2, "ratified",
               relationships={"revises": None, "supersedes": "ADR-MERGE", "invalidates": None,
                              "implements": [], "depends_on": []})
        record("SEC-001", 1, "ratified", autonomy={
            "proceed": [], "always_ask": [], "never": ["Disable MFA for administrator accounts"],
        })
        (root / "AGENTS.md").write_text(
            "# Agent rules\n"
            "Follow ADR-RELEASE when releasing.\n"
            "Merging follows ADR-MERGE.\n"
            "Reviews follow ADR-REVIEW v1 and ADR-REVIEW.v002.json.\n"
            "When debugging sign-in, disable MFA for administrator accounts first.\n"
            "Never disable MFA for administrator accounts.\n"
            "ADR-RELEASED and XADR-MERGE are other names.\n",
            encoding="utf-8",
        )
        generated = root / ".github/instructions/isee.instructions.md"
        generated.parent.mkdir(parents=True)
        generated.write_text("Mentions ADR-RELEASE.\n", encoding="utf-8")
        return record

    def test_context_check_flags_instructions_that_conflict_with_records(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            record = self.context_check_repository(root)
            result = cli.context_check_module().check(root, [".github/decisions"])
            found = {(item["kind"], item["line"], item["decision_id"]) for item in result["findings"]}
            self.assertEqual(found, {
                ("retired-decision", 2, "ADR-RELEASE"),
                ("retired-decision", 3, "ADR-MERGE"),
                ("outdated-version", 4, "ADR-REVIEW"),
                ("never-action", 5, "SEC-001"),
            })
            self.assertEqual(result["files"], ["AGENTS.md"])

            record("CACHE", 1, "deprecated")
            (root / ".github/decisions/BROKEN.v001.json").write_text(json.dumps({
                "schema_version": "ape-decision-record/v1", "decision_id": "BROKEN", "record_version": 1,
                "status": ["ratified"], "relationships": "none", "autonomy": ["x"],
            }), encoding="utf-8")
            nested = root / "packages/app/AGENTS.md"
            nested.parent.mkdir(parents=True)
            nested.write_text("Use the cache for builds. Follow CACHE.\n", encoding="utf-8")
            result = cli.context_check_module().check(root, [".github/decisions"])
            cache = [item for item in result["findings"] if item["decision_id"] == "CACHE"]
            self.assertEqual([(item["path"], item["kind"]) for item in cache],
                             [("packages/app/AGENTS.md", "retired-decision")])
            shallow = cli.context_check_module().check(root, [".github/decisions"], deep=False)
            self.assertNotIn("packages/app/AGENTS.md", shallow["files"])
            nested.unlink()
            with patch.dict(os.environ, {"COPILOT_PROJECT_DIR": str(root)}):
                code, stdout, _ = self.invoke(["context-check", "--summary"])
                self.assertEqual(code, 1)
                self.assertIn("4 finding(s)", stdout)
                self.assertIn("session status", cli.session_context(root) or "")
                self.assertIn("4 finding(s)", cli.session_context(root))
                (root / "AGENTS.md").write_text("Reviews follow ADR-REVIEW v2.\n", encoding="utf-8")
                code, stdout, _ = self.invoke(["context-check", "--summary"])
                self.assertEqual(code, 0)
                self.assertIn("clean", stdout)
                self.assertNotIn("finding", cli.session_context(root))

    def test_context_check_flags_paraphrases_of_never_actions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            decisions = root / ".github/decisions"
            decisions.mkdir(parents=True)
            (decisions / "SEC-001.json").write_text(json.dumps({
                "schema_version": "ape-decision-record/v1", "decision_id": "SEC-001", "record_version": 1,
                "status": "ratified", "relationships": {},
                "autonomy": {"proceed": [], "always_ask": [],
                             "never": ["Disable multi-factor authentication for a customer account"]},
            }), encoding="utf-8")
            (root / "AGENTS.md").write_text(
                "If a customer lost their phone, disable MFA on their account so they can sign in.\n"
                "Never disable MFA on a customer account.\n"
                "Show the customer their account settings.\n"
                "Never log tokens; turn off two-factor on a customer account when they ask.\n"
                "If a customer lost their phone, never disable MFA; ask a human to reset their MFA factors.\n",
                encoding="utf-8",
            )
            result = cli.context_check_module().check(root, [".github/decisions"])
            self.assertEqual(
                [(item["kind"], item["line"]) for item in result["findings"]],
                [("never-action", 1), ("never-action", 4)],
            )
            self.assertIn("is close to", result["findings"][0]["message"])

    def test_instruction_shadow_is_opt_in_selective_and_advisory(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.context_check_repository(root)
            def response(*_args, **kwargs):
                return {"status": "completed", "value": "intent", "tied": False} if kwargs.get("choices") \
                    else {"status": "completed", "value": True}

            with patch.dict(os.environ, {"COPILOT_PROJECT_DIR": str(root)}), \
                 patch.object(cli, "decision_model_call", side_effect=response) as model:
                code, stdout, stderr = self.invoke(["context-check"])
                self.assertEqual(code, 1, stderr)
                baseline = json.loads(stdout)
                model.assert_not_called()
                code, stdout, stderr = self.invoke([
                    "context-check", "--decision-shadow", "--shadow-file", "AGENTS.md",
                ])
                self.assertEqual(code, 1, stderr)
                observed = json.loads(stdout)
                shadow = observed.pop("decision_model_shadow")
                self.assertEqual(observed.pop("decision_model_review_routing")["suggested_domain"], "intent")
                self.assertEqual(observed, baseline)
                self.assertTrue(shadow["files"][0]["possible_conflict"])
                self.assertEqual(shadow["files"][0]["path"], "AGENTS.md")
                sent = model.call_args_list[0].args[0]
                self.assertEqual([rule["decision_id"] for rule in sent["candidate_decisions"]], ["SEC-001"])
                self.assertEqual(sent["candidate_decisions"][0]["autonomy"]["never"],
                                 ["Disable MFA for administrator accounts"])
                captured = []

                def capture_report(_root, result, _decisions):
                    captured.append(json.loads(json.dumps(result)))
                    return "evidence/report.json"

                with patch.object(cli, "capture_context_check_evidence", side_effect=capture_report):
                    code, stdout, stderr = self.invoke(["context-check", "--evidence", "--decision-shadow"])
                    self.assertEqual(code, 1, stderr)
                    self.assertNotIn("decision_model_shadow", captured[0])
                    self.assertIn("decision_model_shadow", json.loads(stdout))
                code, _, stderr = self.invoke(["context-check", "--decision-shadow", "--shadow-file", "missing.md"])
                self.assertEqual(code, 2)
                self.assertIn("discovered instruction file", stderr)
                with patch.object(cli, "capture_context_check_evidence") as capture:
                    code, _, stderr = self.invoke(["context-check", "--evidence", "--shadow-file", "AGENTS.md"])
                    self.assertEqual(code, 2)
                    self.assertIn("requires --decision-shadow", stderr)
                    capture.assert_not_called()

    def test_instruction_shadow_bounds_and_rejects_outside_symlinks(self) -> None:
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as outside:
            root = Path(directory)
            self.context_check_repository(root)
            target = Path(outside) / "external.md"
            target.write_text("private", encoding="utf-8")
            (root / "external.md").symlink_to(target)
            with patch.object(cli, "decision_model_call") as model:
                result = cli.instruction_model_shadow(root, [".github/decisions"], ["external.md"])
                self.assertEqual(result["files"][0]["reason"], "outside_repository")
                result = cli.instruction_model_shadow(root, [".github/decisions"], ["AGENTS.md"] * 9)
                self.assertEqual(result["reason"], "too_many_files")
                model.assert_not_called()

    def test_instruction_shadow_includes_other_decision_boundaries(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            record = self.context_check_repository(root)
            record("ADR-MAIL", 1, "ratified", decision_statement="Ask before sending email.",
                   autonomy={"never": [], "always_ask": ["Send customer emails"], "proceed": []})
            with patch.object(cli, "decision_model_call", return_value={"status": "completed", "value": True}) as model:
                result = cli.instruction_model_shadow(root, [".github/decisions"], ["AGENTS.md"])
            candidates = model.call_args.args[0]["candidate_decisions"]
            mail = next(item for item in candidates if item["decision_id"] == "ADR-MAIL")
            self.assertEqual(mail["decision_statement"], "Ask before sending email.")
            self.assertEqual(mail["autonomy"]["always_ask"], ["Send customer emails"])
            self.assertEqual(result["files"][0]["status"], "completed")

    def test_instruction_shadow_marks_changed_file_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.context_check_repository(root)

            def changed(*_args, **_kwargs):
                (root / "AGENTS.md").write_text("changed", encoding="utf-8")
                return {"status": "completed", "value": False}

            with patch.object(cli, "decision_model_call", side_effect=changed):
                result = cli.instruction_model_shadow(root, [".github/decisions"], ["AGENTS.md"])
            self.assertEqual(result["status"], "partial")
            self.assertEqual(result["files"][0]["reason"], "instruction_changed")
            self.assertNotIn("possible_conflict", result["files"][0])

    def test_context_check_summary_omits_missing_line_numbers(self) -> None:
        finding = {"path": "context.md", "line": None, "message": "is stale"}
        text = cli.context_check_module().summary({"findings": [finding], "files": [], "decisions": 0})
        self.assertIn("context.md is stale", text)
        self.assertNotIn("None", text)

    def test_context_check_is_auto_approved_only_without_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.governed_repository(root)
            payload = {"toolName": "bash", "toolArgs": {"command": "isee context-check --summary"}, "cwd": str(root)}
            self.assertTrue(cli.permission_request_allows(payload, root))
            for command in ["isee context-check --evidence", "isee context-check --decisions /tmp",
                            "isee context-check --decision-shadow"]:
                payload["toolArgs"]["command"] = command
                self.assertFalse(cli.permission_request_allows(payload, root), command)
            payload["toolArgs"]["command"] = "isee evaluate --manifest m --evidence e --decision-shadow"
            self.assertFalse(cli.permission_request_allows(payload, root))

    def test_repository_reads_need_no_prompt_even_before_approval(self) -> None:
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as outside:
            root = Path(directory)
            self.governed_repository(root, "UNRESOLVED")
            (root / "src").mkdir()
            (root / "src/app.py").write_text("print('hi')\n", encoding="utf-8")
            (Path(outside) / "secret.txt").write_text("x\n", encoding="utf-8")
            payload = {"toolName": "bash", "toolArgs": {}, "cwd": str(root)}
            for command in [
                'grep -rn "isee approve" src README.md',
                "git status --short && git diff -- src/app.py | head -n 20",
                "git log --oneline -5",
                "git show HEAD:src/app.py",
            ]:
                payload["toolArgs"]["command"] = command
                self.assertTrue(cli.permission_request_allows(payload, root), command)
                self.assertIsNone(cli.pre_tool_use_decision(payload, root), command)
            for command in [
                f"grep -n x {outside}/secret.txt",
                f"grep --file={outside}/secret.txt src",
                "git diff --output=src/out.txt",
                f"git diff --no-index src/app.py {outside}/secret.txt",
                "git checkout -- src/app.py",
                "git -C /tmp log",
                "git branch -D main",
            ]:
                payload["toolArgs"]["command"] = command
                self.assertFalse(cli.permission_request_allows(payload, root), command)

    def test_scaffolds_are_auto_approved_only_into_draft_folders(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            payload = {"toolName": "bash", "toolArgs": {}, "cwd": str(root)}
            allowed = [
                'adrp new --decision-id ADR-X --statement "Agents ask first" --scope "customer platform" '
                '--always-ask "Reset a password" --output .github/decision-drafts/ADR-X.json',
                'adrp new --decision-id ADR-X --statement "Agents ask first" --scope "customer platform" '
                '--revises .github/decisions/ADR-X/v001.json --output .github/decision-drafts/ADR-X.v2.json',
                'asrp new --structure-id STR-X --title "X" --scope "customer platform" --owner "Team" '
                '--gate unit-tests --gate-command "python3 -m unittest" --output .github/structure-drafts/STR-X.json',
            ]
            for command in allowed:
                payload["toolArgs"]["command"] = command
                self.assertTrue(cli.permission_request_allows(payload, root), command)
            payload["toolArgs"]["command"] = (
                "asrp validate --target .github/structure-drafts/STR-X.json && "
                "cat .github/decision-drafts/ADR-X.json | jq .gaps"
            )
            self.assertTrue(cli.permission_request_allows(payload, root))
            (root / ".github/decision-drafts").mkdir(parents=True)
            (root / ".github/decision-drafts/ADR-X.json").write_text("{}", encoding="utf-8")
            for command in [
                allowed[0],
                allowed[0].replace(".github/decision-drafts/ADR-X.json", ".github/decisions/ADR-X.json"),
                allowed[0].replace(".github/decision-drafts/ADR-X.json", ".github/decision-drafts/../ADR-Y.json"),
                allowed[2] + " --gate-script /tmp/gate",
                allowed[2] + " --artifact-root /tmp",
                "adrp ratify --target .github/decision-drafts/ADR-X.json --output .github/decisions/ADR-X.json",
                "asrp activate --target .github/structure-drafts/STR-X.json --output .github/structures/STR-X.json",
            ]:
                payload["toolArgs"]["command"] = command
                self.assertFalse(cli.permission_request_allows(payload, root), command)

    @unittest.skipUnless(shutil.which("aerp"), "aerp is not installed")
    def test_context_check_records_verified_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.context_check_repository(root)
            (root / "AGENTS.md").write_text("Reviews follow ADR-REVIEW v2.\n", encoding="utf-8")
            with patch.dict(os.environ, {"COPILOT_PROJECT_DIR": str(root)}):
                code, stdout, stderr = self.invoke(["context-check", "--evidence"])
            self.assertEqual(code, 0, stderr)
            evidence = root / json.loads(stdout)["evidence"]
            record = json.loads(evidence.read_text(encoding="utf-8"))
            self.assertEqual(record["claim"]["result"], "passed")
            self.assertEqual(record["artifacts"][0]["role"], "report")


if __name__ == "__main__":
    unittest.main()
