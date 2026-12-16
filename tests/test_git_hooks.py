import argparse
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from isee import cli, git_hooks


class GitHookTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        previous = Path.cwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, previous)
        env = patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})
        env.start()
        self.addCleanup(env.stop)
        self.git("init", "-q")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.test")

    def git(self, *args):
        return subprocess.run(["git", *args], check=True, capture_output=True, text=True)

    def invoke(self, operation):
        return git_hooks.command(argparse.Namespace(operation=operation))

    def test_install_and_uninstall_are_idempotent(self):
        self.invoke("install")
        self.invoke("install")
        hook = self.root / ".git/hooks/pre-commit"
        self.assertTrue(os.access(hook, os.X_OK))
        self.assertEqual(hook.read_text(), git_hooks.HOOK)
        self.invoke("uninstall")
        self.invoke("uninstall")
        self.assertFalse(hook.exists())

    def test_existing_hooks_and_hook_configuration_are_preserved(self):
        hook = self.root / ".git/hooks/pre-commit"
        hook.write_text("#!/bin/sh\necho custom\n")
        for operation in ("install", "uninstall"):
            with self.assertRaises(cli.IseeError):
                self.invoke(operation)
        self.assertIn("echo custom", hook.read_text())
        self.git("config", "core.hooksPath", ".custom-hooks")
        with self.assertRaisesRegex(cli.IseeError, "core.hooksPath"):
            self.invoke("install")
        self.assertFalse((self.root / ".custom-hooks").exists())

    def test_decision_review_uses_local_git_and_worktree_directories(self):
        setting = self.root / ".git/isee/decision-review.json"
        self.assertEqual(cli.decision_review_path(self.root), setting)
        edit = {"toolName": "edit", "toolArgs": {"path": str(setting)}, "cwd": str(self.root)}
        self.assertEqual(cli.pre_tool_use_decision(edit, self.root)["permissionDecision"], "ask")
        worktree = self.root / "worktree"
        worktree.mkdir()
        git_dir = self.root / ".git/worktrees/example"
        git_dir.mkdir(parents=True)
        (worktree / ".git").write_text("gitdir: ../.git/worktrees/example\n")
        self.assertEqual(cli.decision_review_path(worktree), git_dir / "isee/decision-review.json")

    def test_checks_index_not_worktree_and_retains_output(self):
        (self.root / "app.py").write_text("staged\n")
        state = self.root / ".git/isee"
        state.mkdir(parents=True)
        (state / "decision-review.json").write_text('{"enabled": true}\n')
        self.git("add", "app.py")
        (self.root / "app.py").write_text("unstaged\n")
        original_run = subprocess.run

        def run(args, **kwargs):
            if args[0] == "git":
                return original_run(args, **kwargs)
            snapshot = kwargs["cwd"]
            self.assertEqual((snapshot / "app.py").read_text(), "staged\n")
            self.assertEqual((snapshot / ".github/isee/decision-review.json").read_text(), '{"enabled": true}\n')
            self.assertEqual(kwargs["env"]["COPILOT_PROJECT_DIR"], str(snapshot))
            self.assertFalse(any(key.startswith("GIT_") for key in kwargs["env"]))
            return subprocess.CompletedProcess(args, 0, "gate passed", "")

        with patch.object(cli, "governance_status", return_value={"authorized": True, "entry_point": "custom"}), \
             patch.object(git_hooks.subprocess, "run", side_effect=run):
            self.invoke("check")
        self.assertEqual((self.root / "app.py").read_text(), "unstaged\n")
        self.assertEqual(self.git("show", ":app.py").stdout, "staged\n")
        outputs = list((self.root / ".git/isee/commit-runs").glob("*/hook-output.log"))
        self.assertEqual(len(outputs), 1)
        self.assertEqual(outputs[0].read_text(), "gate passed")

    def test_missing_authorization_and_staged_symlinks_block(self):
        (self.root / "app.py").write_text("staged\n")
        self.git("add", "app.py")
        with self.assertRaisesRegex(cli.IseeError, "authorized"):
            self.invoke("check")
        (self.root / "link").symlink_to("app.py")
        self.git("add", "link")
        with patch.object(cli, "governance_status", return_value={"authorized": True}):
            with self.assertRaisesRegex(cli.IseeError, "symlinks"):
                self.invoke("check")

    def test_staged_governance_mismatch_blocks(self):
        (self.root / "app.py").write_text("staged\n")
        self.git("add", "app.py")
        with patch.object(cli, "governance_status", side_effect=[{"authorized": True}, {"authorized": False}]):
            with self.assertRaisesRegex(cli.IseeError, "Staged governance"):
                self.invoke("check")

    def test_failed_gate_blocks_commit(self):
        (self.root / "app.py").write_text("staged\n")
        self.git("add", "app.py")
        original_run = subprocess.run

        def run(args, **kwargs):
            if args[0] == "git":
                return original_run(args, **kwargs)
            return subprocess.CompletedProcess(args, 1, "failed gate report", "")

        with patch.object(cli, "governance_status", return_value={"authorized": True, "entry_point": "custom"}), \
             patch.object(git_hooks.subprocess, "run", side_effect=run):
            with self.assertRaisesRegex(cli.IseeError, "blocked this commit"):
                self.invoke("check")

    def test_index_changes_during_gate_block_commit(self):
        (self.root / "app.py").write_text("staged\n")
        self.git("add", "app.py")
        original_run = subprocess.run

        def run(args, **kwargs):
            if args[0] == "git":
                return original_run(args, **kwargs)
            (self.root / "app.py").write_text("changed during check\n")
            self.git("add", "app.py")
            return subprocess.CompletedProcess(args, 0, "gate passed", "")

        with patch.object(cli, "governance_status", return_value={"authorized": True, "entry_point": "custom"}), \
             patch.object(git_hooks.subprocess, "run", side_effect=run):
            with self.assertRaisesRegex(cli.IseeError, "index changed"):
                self.invoke("check")

    def test_empty_index_needs_no_preflight(self):
        self.assertIsNone(self.invoke("check"))
