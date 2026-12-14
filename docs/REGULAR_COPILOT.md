# Regular GitHub Copilot usage

## Install the suite

```bash
copilot plugin marketplace add suuus/isee-plugins
copilot plugin install isee-suite@isee
```

Select `/agent isee`. The suite includes all specialist agents and skills; no
`/add-dir` commands or manual copying are required.

The suite adds about 1,000 input tokens to each model request, and about 3,000
with `/agent isee`; see [Token cost](TOKEN_COST.md).

## Repository setup

```bash
isee init
```

After ADRP decisions and ASRP Structure exist:

```bash
isee preflight \
  --scope "this repository" \
  --action "Implement issue 42"
```

The generated `.github/instructions/isee.instructions.md` is loaded by Copilot
CLI as repository instructions. The concise `.github/isee/context.md` avoids
forcing every prompt to carry complete rich records.
When a matching preflight is authorized, continue with changes that stay
within existing approvals. A behavior-preserving refactor does not need
another policy decision. Escalate material changes only where ratified Intent
does not settle them, and still run the required gates.
Name another entry point only when the repository has a distinct workflow for
the action. A new scoped Intent rule does not need its own entry point or
check. For validation-only work with declared local checks, call `isee run`
directly rather than preflighting twice.
If preflight reports uncovered Intent controls, stop and route the missing
execution contract mapping to the decision or Structure owner; approval cannot
override that gap. Existing gates can be reused by referencing them from ADRP.

## Check agent instructions

From ISEE CLI 0.4.4, `isee context-check` compares the files that instruct
agents with the decision records in `.github/decisions`. It reads
`AGENTS.md`, `CLAUDE.md` and `GEMINI.md` anywhere in the repository,
`.github/copilot-instructions.md`, and Markdown under `.github/instructions`,
`agents`, `prompts`, `skills` and `chatmodes`. It skips ISEE's own generated
files.

```bash
isee context-check --summary
```

It reports:

- **retired-decision:** a file refers to a decision whose latest record is
  superseded, deprecated, rejected, expired or revoked, or that a ratified
  decision supersedes or invalidates.
- **outdated-version:** a file refers to an older version, such as
  `ADR-REVIEW v1` or `ADR-REVIEW.v001.json`, when a newer one exists.
- **never-action:** a clause names an action a current decision answers NEVER,
  or comes close to it, and contains no prohibition such as "never", "do not"
  or "must not". Clauses are split at `.`, `;`, `:`, `!`, `?`, "but", "then"
  and "otherwise", so "Never log tokens; turn off two-factor when asked" is
  still flagged. "Close" is the same check preflight uses for near matches:
  the action's leading verb and most of its content words, with abbreviations
  such as MFA and rewordings such as "turn off" rewritten. This is still a
  wording match, so it is a warning: some rephrasings are not caught.
- **stale-projection:** the generated `.github/isee/context.md` comes from a
  stale preflight.

The check reads files only, needs no model and never changes an autonomy
outcome. It exits with 1 when it has findings, so it can run in CI. Preflight
includes the result in its report and summary line. The status added at the
start of each Copilot session mentions any findings; to stay fast, it checks only
root-level files and `.github`. Add `--evidence` to record
the result as an AERP assessment under `evidence/context-check/`, bound to the
decisions involved.

## Copilot hook prompts

With ISEE CLI 0.4.2 or later, the Copilot hook does not treat a quoted,
standalone Bash heredoc as a write just because it mentions a generated state
file. This applies to literal `cat` input and to a limited set of `pathlib.Path`
reads in isolated Python, for example:

```bash
python3 -I -S - <<'PY'
from pathlib import Path
print(Path(".github/isee/preflight.json").read_text())
PY
```

These commands still go through Copilot's normal permissions and ISEE's
autonomy checks. Unquoted heredocs, output redirections into generated state,
and Python that the hook cannot verify as read-only still trigger the
generated-state prompt if they reference those files.

## Opt in to The Hook

From a Git repository using ISEE CLI 0.4.0 or later, confirm
`isee git-hook --help` works, then run:

```sh
isee git-hook install
```

This installs a local Git `pre-commit` hook, not a Copilot tool hook. It is
never installed automatically by `isee init`, and teammates opt in separately.
It requires `isee` on the committing process's PATH (including IDE commits).
Existing hooks and `core.hooksPath` configuration are left unchanged: add
`isee git-hook check` to your existing hook manager instead.

Before committing, prepare a current, action-specific authorized preflight
as usual. The Hook does not create approvals. It copies the staged index to
an isolated snapshot, checks that staged governance matches the current
authorization, and runs the selected entry point's declared local gates
through `isee run`, including Evidence capture and verification. Partial
staging is supported: unstaged fixes cannot hide staged failures. Failed
checks, missing authorization, changed indexes, and staged symlinks block the
commit. Gates need their tools and dependencies available without an install;
the snapshot has no working-tree Git metadata or ignored/untracked files.
All declared checks run, so keep local gates fast and side-effect-free.

Success is silent. If a gate fails, The Hook prints the snapshot location. Staged
snapshots, gate output, and Evidence are retained under the repository's Git
directory in `isee/commit-runs/` for inspection, not added to the commit. These
contain staged source and accumulate until you remove old run directories.

```sh
isee git-hook uninstall
```

Uninstall removes only the unchanged ISEE-managed hook, never a custom hook.
Local hooks can be bypassed with Git's `--no-verify`; retain required PR CI
checks as the authoritative merge gate.

## One session

Use file mentions:

```text
@.github/isee/context.md
@.github/isee/execution-manifest.json

Implement issue 42. Stop if a blocking gate cannot be satisfied.
```

## Local plugin development only

Copilot CLI can trust and load local agents and skills with:

```text
/add-dir ../adrp
/add-dir ../asrp
/add-dir ../aerp
/add-dir ../isee
/agent isee
```

Published plugins can be managed through `/plugin`.

For normal installation and updates, use the
[ISEE marketplace](https://github.com/suuus/isee-plugins).
