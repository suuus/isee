"""Opt-in Git hooks for checking the index rather than the working tree."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


HOOK = '#!/bin/sh\n# Managed by isee git-hook install\nexec isee git-hook check\n'


def command(args, cli_module=None):
    if cli_module is None:
        from . import cli as cli_module

    IseeError = cli_module.IseeError
    governance_status = cli_module.governance_status
    run_paths_safe = cli_module.run_paths_safe

    git_directory = Path.cwd()

    def git(*arguments):
        result = subprocess.run(["git", *arguments], cwd=git_directory, capture_output=True, text=True)
        if result.returncode:
            raise IseeError(result.stderr.strip() or "Git command failed")
        return result.stdout.strip()

    root = Path(git("rev-parse", "--show-toplevel")).resolve()
    git_directory = root
    configuration = subprocess.run(
        ["git", "config", "--get", "core.hooksPath"], cwd=root, capture_output=True, text=True,
    )
    configured = configuration.stdout.strip() if configuration.returncode == 0 else None
    hook_dir = Path(configured) if configured else Path(git("rev-parse", "--git-path", "hooks"))
    hook_dir = hook_dir if hook_dir.is_absolute() else root / hook_dir
    hook = hook_dir / "pre-commit"
    if args.operation != "check":
        if hook.is_symlink() or (hook.exists() and hook.read_text() != HOOK):
            raise IseeError("An existing pre-commit hook was left unchanged; add `isee git-hook check` to it manually")
        if args.operation == "install":
            if configured:
                raise IseeError("core.hooksPath is configured; add `isee git-hook check` to your existing hook system")
            hook.parent.mkdir(parents=True, exist_ok=True)
            hook.write_text(HOOK)
            hook.chmod(0o755)
        elif hook.exists():
            hook.unlink()
        return {"hook": str(hook), "installed": hook.exists()}

    if not git("diff", "--cached", "--name-only"):
        return None
    state = root / ".github/isee"
    if not run_paths_safe(root):
        raise IseeError("The Hook requires non-symlink governance paths")
    status = governance_status(root)
    if not status.get("authorized"):
        raise IseeError("The Hook needs a current authorized ISEE preflight; run `isee preflight` and obtain any required human approval")
    tree = git("write-tree")
    runs = Path(git("rev-parse", "--absolute-git-dir")) / "isee" / "commit-runs"
    runs.mkdir(parents=True, exist_ok=True)
    snapshot = Path(tempfile.mkdtemp(prefix=tree[:12] + "-", dir=runs))
    try:
        git("checkout-index", "--all", "--prefix=" + str(snapshot) + "/")
        if any(path.is_symlink() for path in snapshot.rglob("*")):
            raise IseeError("Staged symlinks are not supported by The Hook")
        destination = snapshot / ".github/isee"
        destination.mkdir(parents=True, exist_ok=True)
        for name in ("preflight.json", "execution-manifest.json", "active-intent.json", "approval.json"):
            source = state / name
            if source.is_file():
                shutil.copyfile(source, destination / name)
        review_setting = cli_module.decision_review_path(root)
        if review_setting.is_file():
            shutil.copyfile(review_setting, destination / "decision-review.json")
        if not governance_status(snapshot).get("authorized"):
            raise IseeError("Staged governance differs from the authorized preflight; stage reviewed governance and rerun preflight")
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        env["COPILOT_PROJECT_DIR"] = str(snapshot)
        entry = status["entry_point"]
        result = subprocess.run(
            [sys.executable, "-m", "isee.cli", "run", "--entry-point", entry],
            cwd=snapshot, env=env, capture_output=True, text=True,
        )
        (snapshot / "hook-output.log").write_text(result.stdout + result.stderr)
        if result.returncode:
            raise IseeError(f"The Hook blocked this commit. Gate details and Evidence: {snapshot}\n{result.stderr.strip()}")
        if git("write-tree") != tree:
            raise IseeError("The staged index changed during checks; retry the commit")
    except Exception:
        # Retain the staged snapshot so failed checks can be reproduced.
        raise
    return None
