# ISEE Framework integration

> Put governed Intent, Structure, Execution, and Evidence into an ordinary
> GitHub Copilot session or an automated agentic flow.

ISEE is the operating framework for AI-native engineering teams. Read the
framework overview at [agentile.org](https://agentile.org).

This repository is the thin user-facing integration over:

- [ADRP](https://github.com/suuus/adrp) — durable Intent;
- [ASRP](https://github.com/suuus/asrp) — durable Structure;
- execution agents and platforms;
- [AERP](https://github.com/suuus/aerp) — durable Evidence.

It does not duplicate their standards. It orchestrates their deterministic
CLIs and projects the result into files GitHub Copilot already understands.
Humans remain responsible for the rules and adequate verification; adopting
systems enforce them. ISEE makes the obligations and their Evidence inspectable.
Reference controllers illustrate integrations, not mandatory new infrastructure.

## Install

Install the complete [ISEE plugin suite](https://github.com/suuus/isee-plugins):

```bash
copilot plugin marketplace add suuus/isee-plugins
copilot plugin install isee-suite@isee
```

Then select `/agent isee`. The suite also includes the ADRP, ASRP, AERP, and
ISEE Advisor agents and skills. Use `isee-setup` to install or diagnose the
deterministic CLIs.

To load only this integration plugin:

```bash
copilot plugin install isee@isee
```

## Regular Copilot session

```bash
isee init

isee preflight \
  --scope "this repository" \
  --action "Implement the requested change"
```

This creates:

```text
.github/
├── hooks/
│   └── isee.json
├── instructions/
│   └── isee.instructions.md
└── isee/
    ├── active-intent.json
    ├── execution-manifest.json
    ├── context.md
    ├── preflight.json
    └── approval.json          # after `isee approve`
```

Copilot CLI automatically loads `.github/instructions/**/*.instructions.md`.

Use one confirmed ASRP `repository-development` entry point for ordinary
work and reuse its checks. Preflight defaults to that entry point and the
complete `.github/decisions` and `.github/structures` directories. It binds
all active ADRP Intent for the selected scope into the manifest. Adding or
replacing a routine decision does not require a Structure edit. Deliberate
exact ASRP pins still have to match the active version; ISEE reports the pin
to review instead of silently replacing it.

Preflight validates each ratified ADRP `execution_contract` against the
selected entry point's required ASRP gates and their Evidence requirements.
Missing legacy contracts, unresolved mappings, and mismatches leave preflight
inspection-only and block approval and `isee run`. This deterministic check
proves that declared controls are selected and evidenced; it does not prove
that they exhaustively interpret natural-language, legal, or regulatory Intent.
Use advisory semantic review to surface likely gaps, with uncertain or
high-impact cases routed to a human. Reuse existing controls rather than adding
per-decision Structure pins.

For optional, non-enforcing Copilot decision-model suggestions about rules,
instructions, control gaps, Evidence and review routing, see
[decision-model shadow mode](docs/REGULAR_COPILOT.md#decision-model-shadow-mode).
It is off by default and does not change authorization or evaluation results.
An optional persistent `--decision-review` gate can instead require human
review of a possible `NEVER` conflict or an unavailable model; it does not
allow a model to approve actions or override deterministic prohibitions.
All ISEE commands and hooks must use a CLI that lists `--decision-review` in
`isee preflight --help`; older installed CLIs do not enforce the gate.
See [A Decision Model Is Not the Decision](docs/DECISION_MODELS_BLOG.md) for
the experiment and the governance gap it addresses.

### Hooks

Opt in to **The Hook**, a local Git pre-commit gate, with
`isee git-hook install`; opt out with `isee git-hook uninstall`.
This requires the ISEE CLI 0.4.0 or later; updating the Copilot plugin alone
does not update the CLI.
It checks the staged snapshot using the current authorized preflight, blocks
failed gates, and captures verified Evidence. Existing hooks are never replaced.
See [setup, partial staging, and limitations](docs/REGULAR_COPILOT.md#opt-in-to-the-hook).
Keep required PR CI checks: local Git hooks are optional and bypassable.

ISEE hooks keep routine governance work out of the developer's way. They run
from the plugin's `hooks.json` and, once the folder is trusted, from the
repository's `.github/hooks/isee.json`. When both are present, the plugin's
hooks step aside so that each decision is made once.

- **Session start** injects a one-line status, for example
  `ISEE: ALWAYS_ASK · not approved · current · action "…"`, plus the generated
  context. The agent can reuse a current preflight instead of re-running it.
- **Permission requests** auto-approve read-only `adrp`, `asrp`, `aerp`, and
  `isee` calls, such as `validate`, `inspect`, `resolve`, `verify`, `status`,
  and `evaluate`. These can be chained with `&&`, `||`, `;` or `|`, together
  with `jq`, `cat`, `head`, `tail`, `wc` or `ls` reads of governance and
  evidence files, as long as every part is allowed. Read-only repository
  queries are allowed too, even before a plan is approved: `grep` on paths
  inside the repository, and `git status`, `log`, `diff`, `show`, `blame`,
  `ls-files` and `rev-parse` without options that write or reach outside it
  (`--output`, `--no-index`, `--ext-diff`, `--textconv`, `--contents`). ISEE does not
  auto-approve redirects, `$(…)`, variables, globs, or background jobs.
  A standalone `isee run` from the repository root is allowed by the Bash hook;
  the command itself stops before executing any check if authorization is missing.
  The `adrp new` and `asrp new` scaffolds are allowed when they write a new
  draft into `.github/decision-drafts/` or `.github/structure-drafts/`;
  `adrp ratify` and `asrp activate` always prompt, because they are human steps.
  `isee preflight` may also write a scenario run into
  `.github/isee/<name>-run/`, with `--instructions` inside that folder. While the preflight is
  authorized and current, the hooks also approve the manifest's exact runner
  command when its local executable and declared artifacts match the manifest
  digests, and evidence writes, made either by file tools or by
  `aerp new`/`bind`/`bind-structure`/`bundle-git-ape`, into an evidence
  location:
  - `evidence/`
  - `.github/evidence/` (used by Ape Context)
  - `.azure/deployments/<id>/evidence/` (used by Git-Ape)
  - `.github/isee/*-run/`
- **Before each tool call**, an `ALWAYS_ASK` or `UNRESOLVED` outcome prompts
  until a human approves it, and `NEVER` denies the call. Writes to
  `defaults.json` are denied unless the preflight is authorized. Running
  `isee approve` or editing generated state in `.github/isee/` directly asks
  a human. With CLI 0.4.2 or later, a standalone Bash heredoc that only prints
  literal text or performs a recognized read does not trigger the additional
  state prompt. [Normal permissions and autonomy still apply](docs/REGULAR_COPILOT.md#copilot-hook-prompts).

A preflight is **authorized** when it is current, Intent control coverage is
complete, and its outcome is `PROCEED`, or `ALWAYS_ASK`/`UNRESOLVED` with a
matching `isee approve`. If the optional decision-review gate requires review,
authorization also needs approval bound to that preflight. Preflight also lists **near matches**: recorded
boundaries that share most of their content words with the action, with common
abbreviations such as MFA expanded. A near match to a `NEVER` boundary blocks
the plan like `NEVER` and cannot be approved; rerun preflight with the recorded
wording, or record a decision that covers the new wording. An action that is
a recorded statement word for word is governed by that statement alone, so
"Reset a customer's MFA factors" recorded as `ALWAYS_ASK` stays askable even
though it resembles a MFA `NEVER`; containing recorded wording is not enough. This is a
deterministic word check, not semantic understanding. It expands
abbreviations and common rewordings, so "disable MFA", "turn off two-factor"
and "bypass 2-step verification" are all close to "disable multi-factor
authentication". The boundary's leading verb must be present, so "enroll in
two-factor" is not. Paraphrases outside that vocabulary are not caught. A preflight is
**current** while the manifest fingerprint and the fingerprints of the decision
and Structure sources still match and its policy validity window has not ended.
Preflight records `valid_until` at the next activation, review or expiry boundary
in its ADRP/ASRP sources. Reaching that boundary marks the plan `STALE` and
withdraws approval even without a file change. Editing a decision or Structure
record also marks the preflight `STALE` and withdraws any approval.
Auto-approval also requires the complete canonical directories
`.github/decisions` and `.github/structures`. This prevents a partial source
set from omitting a restrictive rule. Auto-approved
governance commands must use exact option names; abbreviated, repeated, or
unknown options fall back to a prompt.

The hooks are guardrails on top of Copilot's normal permissions; they don't
replace filesystem or command isolation. If `isee` is missing, broken, or older
than the hooks, they fall back to normal permission prompts instead of
blocking work. `isee init` merges its hooks into an existing
`.github/hooks/isee.json`, replacing older ISEE entries and keeping your own.

For a one-off session:

```text
@.github/isee/context.md
@.github/isee/execution-manifest.json

Implement the requested change.
```

## Agentic flow

For [manifest-declared local checks](docs/AGENTIC_FLOW.md#local-checks),
the `isee-execute` skill uses one command to preflight, run the checks, and
capture, verify, and evaluate Evidence:

```bash
isee run --scope "this repository" --action "Check the requested change" --summary
```

If human approval is required, run `isee approve` and retry the same command.
The run does not make source edits or launch an undeclared external workflow.

For other entry points:

```text
isee preflight
    ↓
human or policy approval
    ↓
execution agent or platform
    ↓
AERP Evidence capture and verification
    ↓
isee evaluate
```

Evaluate the outcome:

```bash
isee evaluate \
  --manifest .github/isee/execution-manifest.json \
  --evidence evidence/bundle.json \
  --preflight .github/isee/preflight.json
```

The evaluation first checks that every artifact referenced by the Evidence
still matches its recorded digest, relative to the repository root, and fails
if any was changed. It then verifies that Evidence carries the expected ADRP and ASRP
bindings, satisfies the manifest's Evidence requirements, and meets each
ratified Intent contract's exact required result.

## Commands

```bash
isee init
isee doctor
isee capabilities
isee project --intent-resolution resolved.json --manifest manifest.json
isee preflight --scope ... --action ... [--entry-point ...] [--summary]
isee status [--summary]
isee context-check [--evidence] [--summary]
isee approve [--note "..."]
isee run [--entry-point ...] [--scope ... --action ...] [--summary]
isee git-hook install
isee git-hook check
isee git-hook uninstall
isee evaluate --manifest ... --evidence ... --preflight ... [--summary]
```

## Documentation

- [Consumer verification reference](docs/CONSUMER_VERIFICATION.md): opt-in native
  behavior checks, bounded grants, verified withdrawal and monitoring-ready status.
- [Guarded mail reference](docs/GUARDED_MAIL_REFERENCE.md): an opt-in, simulated
  workflow with exact-message approval, independent audit and supervised alerts.
- [Regular Copilot usage](docs/REGULAR_COPILOT.md)
- [Agentic flows](docs/AGENTIC_FLOW.md)
- [Architecture and trust boundaries](docs/ARCHITECTURE.md)
- [Token cost](docs/TOKEN_COST.md): about 1,000 added input tokens per request
  with the plugin, about 3,000 with the `isee` agent, plus the session status
  in a governed repository

## Status

This checkout contains ISEE integration `0.4.17` (alpha).
The governed workflow requires ADRP and ASRP `0.2.0` or later and AERP for
Evidence capture and verification. ISEE orchestrates deterministic local tools;
approval, signing, producer authentication, policy applicability, and general
work execution remain explicit external boundaries.

## License

[MIT](LICENSE)
