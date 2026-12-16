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

## Decision-model shadow mode

Preflight, instruction checks and Evidence evaluation can optionally ask a
GitHub Copilot decision model for suggestions. These are experimental,
**advisory-only** signals: they cannot block, approve, change ADRP outcomes,
replace deterministic checks, validate claims, assign an owner, or enforce
tool calls. A negative answer is not proof of safety or compliance. Continue
to use the existing guard, human review and independent platform controls.

Shadow mode is off by default. To try it for one preflight, use a Copilot CLI
build with the decision API and opt in to its feature flag:

```bash
COPILOT_CLI_ENABLED_FEATURE_FLAGS=DECISIONS_API isee preflight \
  --scope "this repository" \
  --action "Implement issue 42" \
  --decision-shadow --summary
```

Preflight sends the action, active scoped `NEVER` statements, their decision
IDs and fingerprints, decision statements and control mappings, selected gate
and Evidence requirement details, and any near matches to the configured
Copilot provider. It asks about possible `NEVER` paraphrases and control gaps.
If an existing review signal or possible gap exists, it also suggests a review
domain (`intent`, `structure`, `evidence` or `human`), not a specific person.
The suggestion is not an assignment and a tie is reported explicitly.

### Optional human-review gate

All ISEE commands and Copilot hooks in the repository must use an updated CLI
that lists `--decision-review` in `isee preflight --help`. Older ISEE CLIs do
not understand or enforce this gate, even if the setting file exists. Updating
the plugin alone does not update the installed CLI.

To opt in to a persistent gate for possible `NEVER` conflicts, run:

```bash
COPILOT_CLI_ENABLED_FEATURE_FLAGS=DECISIONS_API isee preflight \
  --scope "this repository" --action "Implement issue 42" \
  --decision-review --summary
```

This sends the action and active scoped `NEVER` statements, decision IDs and
fingerprints to Copilot. It does not run the other shadow checks unless
`--decision-shadow` is also specified. If the model flags a possible conflict,
or is unavailable or cannot check the input, the preflight requires a person
to review it and run `isee approve`. Inspect `isee status --summary`,
`.github/isee/preflight.json` and the active Intent before approving; a flag
does not itself establish whether the action is prohibited. An empty set of `NEVER` boundaries needs
no model call and does not by itself require review. The Copilot pre-tool hook
denies governed tool calls while review is pending; `isee run` and The Hook
also stop before executing checks. A deterministic `NEVER`, near-`NEVER`, or
uncovered Intent control cannot be approved away.

In a Git checkout, the setting is stored in its local Git directory (normally
`.git/isee/decision-review.json`), not in tracked repository files. Without Git,
it is stored in `.github/isee/decision-review.json`; do not share that file as
another person's opt-in. The setting applies to later preflights, including
ones started by `isee run`: when scoped `NEVER` boundaries exist and the input
is within the size limit, those preflights send their action and boundaries to
Copilot too. A pending
review stays pending across reruns, even if a later model answer is negative.
While it is pending, a different action or scope cannot replace that preflight;
review the current action first, or explicitly disable the gate to abandon it.
Approval is bound to the exact preflight, including action, scope, model result,
manifest and governance sources. A new preflight requires a fresh approval if
it still needs review; changing the sources also invalidates approval.
If a copied preflight refers to decision review but this checkout has no local
setting, a new preflight requires an explicit enable or disable choice; it will
not silently send the new user's data to the model.

To turn the gate off, a person can run a canonical preflight with
`--no-decision-review`. The Copilot hook prompts before this operation; it may
allow a previously flagged action to proceed without resolving that conflict.
Keep the decision API feature flag available while the gate is enabled; without
it, model calls may fail and require review. A human can approve an unavailable
result after reviewing the context, but this is not evidence that the action is
safe. Approval records are local and their displayed identity is not verified.

This is not a security boundary: model answers can miss conflicts, hooks can be
disabled or bypassed, and Copilot documentation says a timed-out pre-tool hook
allows the call. Use independent platform controls for hard prohibitions. The
gate never grants permission; it can only add a human checkpoint.

Two other commands require their own explicit opt-in:

```bash
COPILOT_CLI_ENABLED_FEATURE_FLAGS=DECISIONS_API isee context-check \
  --decision-shadow --shadow-file AGENTS.md --summary
COPILOT_CLI_ENABLED_FEATURE_FLAGS=DECISIONS_API isee evaluate \
  --manifest .github/isee/execution-manifest.json \
  --evidence evidence/bundle.json --preflight .github/isee/preflight.json \
  --decision-shadow --summary
```

The instruction check sends each selected instruction file and the latest
ratified/effective, non-replaced candidate decision statements, autonomy
boundaries and lifecycle dates.
It does **not** resolve their scope, authority or current eligibility: a human
must verify whether a flagged rule applies. It reports at file level, not line
level. `--shadow-file` can be repeated to select discovered paths; without it,
all discovered files are selected. At most eight files are checked per call;
larger selections are skipped, not silently truncated. Files resolving outside
the repository and oversized or unreadable files are skipped. The Evidence
check sends decision statements from the matching preflight, requirement
descriptions, and Evidence subjects and claims; it does not send artifacts.
Both return their shadow results separately from deterministic findings or
evaluation; the model's answer does not change the usual exit code. Evidence
evaluation rechecks its files and artifacts after the model call and fails if
they changed during review. When either command has findings or possible
conflicts, it also sends their identifiers and status for a non-binding review
domain suggestion; no owner is selected or contacted.

Check your organisation's data policy before enabling any mode: source files,
rules, and claims can contain sensitive data or prompt injection. Inputs are
sent only when explicitly opted in. The flags are not auto-approved by the
ISEE permission hook. Shadow flags do not configure the provider, select a
model, or enable subsequent commands. Unlike shadow mode, `--decision-review`
persists until explicitly disabled and causes later preflights to call the model.

The `decision_model_shadow` object in `.github/isee/preflight.json` records
the model ID, its boolean suggestion and probability for that answer, an
input digest, time and boundary count. It is an observation, **not verified
AERP Evidence** or an audit of actions taken. The summary distinguishes the
advisory shadow from the opt-in review gate. Preflight also includes
`decision_model_advice` for the other checks when `--decision-shadow` is used. The next
preflight using the same output directory replaces this report; archive it
separately if you need to compare results over time. Instruction and Evidence
shadow results are printed with command output; capture them separately if
needed. `context-check --evidence` captures the deterministic check, not the
model's shadow results.
The full input is not repeated in this object, although the action is already
present elsewhere in the preflight. Record fingerprints identify decision
versions; the digest identifies the exact JSON submitted, not the model prompt.
Model outputs are probabilistic and may be wrong or influenced by untrusted
input. Do not use the reported probability as an authorization threshold.
Instruction results include each file's content digest and candidate decision
versions; a file changed while it is being checked is marked unavailable.

Each model call is skipped if its JSON input exceeds 64 KiB; the preflight
`NEVER` check also skips when there are no such boundaries. A missing CLI,
refusal, timeout (30 seconds per call), invalid response or other execution
failure is recorded as unavailable. Shadow mode continues with its existing
deterministic results; the separately opted-in review gate pauses for human
review on an unavailable result. Defaults do not call
Copilot or include shadow fields. Results may vary between runs and an input
digest is not proof of the model's correctness.

To run the small, labelled **synthetic** evaluation from a source checkout:

```bash
COPILOT_CLI_ENABLED_FEATURE_FLAGS=DECISIONS_API PYTHONPATH=src \
  python3 tests/evaluate_decision_models.py --live
# To use the separate holdout instead:
COPILOT_CLI_ENABLED_FEATURE_FLAGS=DECISIONS_API PYTHONPATH=src \
  python3 tests/evaluate_decision_models.py --live --holdout
```

This makes one model call per case, with up to three in parallel, and may incur
usage charges. It reports per-category errors, false positives and negatives,
per-call latency and a wording-heuristic comparison for the `NEVER` cases;
unavailable calls produce exit code 2, while ties are reported separately.
The CLI response does not provide cost. The corpus is deliberately small, not a
representative safety benchmark. It sends only the synthetic examples in
`tests/decision_model_cases.json` or `tests/decision_model_holdout.json`,
never other repository content. See the
[recorded evaluation results](DECISION_MODEL_EVALUATION.md).

For the larger, repeated synthetic evaluation, use installed ADRP and ASRP
CLIs and run:

```bash
# Deterministic ADRP and ISEE preflight only; no model calls:
PYTHONPATH=src python3 tests/evaluate_decision_model_robustness.py --baseline-only
# Explicitly opt in to two calls per example, up to three at a time:
COPILOT_CLI_ENABLED_FEATURE_FLAGS=DECISIONS_API PYTHONPATH=src \
  python3 tests/evaluate_decision_model_robustness.py --live --repeats 2
```

This creates isolated synthetic governance records and runs actual preflight;
it never reads the repository's governance data for these examples. The live
mode sends the synthetic corpus and synthetic record fingerprints to Copilot
and may incur charges. It reports each response, uncertainty, agreement,
latency and the deterministic outcomes. `--repeats` accepts 1 through 5.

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
