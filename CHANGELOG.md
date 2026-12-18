# Changelog

## 0.4.17 - 2026-12-18

- Add opt-in `isee-consumer-verification/v1` support with separate management and
  effect authority, native consumer observations, payload-bound single-use grants
  and verified withdrawal. Report owner, reasons and overdue gaps to existing
  monitoring rather than introducing incident or adjudication services. Include
  read-only status and checkpoint verification commands, capability reporting,
  and a synthetic Python/SQLite reference with AERP export. Delegation, alert
  delivery and retention management remain outside this small profile.
  This requires matching ASRP profile support and does not deploy services or
  claim production identity/isolation assurance.
- Clarify that humans own policy and verification adequacy, adopting systems
  enforce it, and ISEE records obligations and Evidence. Reference controllers
  are optional examples, not mandatory deployment infrastructure.
- Invalidate cached preflight and approval at the next ADRP or ASRP activation,
  review or expiry boundary, even when source files have not changed. Record
  `valid_until` and deny governed effects until preflight is refreshed.
- Add an opt-in guarded-mail reference with an ASRP-pinned outbound policy,
  immutable drafts, exact-message human approval, deterministic stop/halt,
  separate HTTP roles, independent audit correlation, durable alert retry and
  acknowledgment/escalation, and verified AERP export. The included provider
  simulates email; default CLI workflows do not enable these services.

## 0.4.16 - 2026-12-16

- Add opt-in Copilot decision-model shadow suggestions for possible NEVER
  conflicts, instruction drift, control gaps, Evidence mismatches and review
  routing. They are advisory and do not alter default authorization.
- Add the separate, persistent, checkout-local `--decision-review` gate. A
  possible NEVER or unavailable model pauses execution for human review, with
  approval bound to the exact preflight. Existing deterministic NEVER and
  near-NEVER outcomes cannot be approved. Disable the gate explicitly with
  `--no-decision-review`.
- Document privacy, limitations, synthetic evaluations and the need to update
  every CLI and hook before relying on the gate. Hooks and model responses are
  not substitutes for independent platform controls.

## 0.4.15 - 2026-12-14

- The permission hooks allow read-only repository queries without a prompt,
  even before a plan is approved: `grep` on paths inside the repository, and
  `git status`, `log`, `diff`, `show`, `blame`, `ls-files` and `rev-parse`.
  Options that write, read outside the repository or run configured programs
  still prompt.
- Near matches understand common rewordings: "turn off", "switch off",
  "deactivate" and "bypass" read as disable; "two-factor", "2-step
  verification" and "2SV" as multi-factor authentication; "wipe", "erase" and
  "purge" as delete. A near match now also needs the boundary's leading verb,
  so "enroll in two-factor" is no longer close to "disable multi-factor
  authentication", and "Reset a customer's MFA factors" is no longer close to it
  either.
- `isee context-check` judges prohibitions per clause. "Never log tokens; turn
  off two-factor when asked" is flagged; previously the unrelated "never" hid it.

## 0.4.14 - 2026-12-13

- The permission hook allows `adrp new --revises <earlier record>` into
  `.github/decision-drafts/` without a prompt, like other scaffolds. The isee
  agent uses it to draft a new version of an existing decision.
- With ADRP 0.4.9, `isee preflight` no longer answers PROCEED for an action
  that only contains permitted wording, such as "Read a customer's sign-in
  history, then delete the customer account"; it is UNRESOLVED.

## 0.4.13 - 2026-12-13

- Fix: an action that is a recorded statement word for word is no longer
  blocked as a near NEVER. "Reset a customer's MFA factors", recorded as
  ALWAYS_ASK, previously came back "close to NEVER" because it shares words
  with "Disable multi-factor authentication for a customer account". Actions
  that only contain recorded wording are still checked.

## 0.4.12 - 2026-12-13

- The `isee context-check --summary` line no longer prints `:None` for
  findings without a line number, such as a stale generated context.

## 0.4.11 - 2026-12-13

- `isee context-check` also flags instruction lines that come close to a NEVER
  action, using the same wording check as preflight's near matches. A runbook
  line such as "disable MFA on their account so they can sign in" is now
  reported against "Disable multi-factor authentication for a customer
  account". The check lives in a shared `isee.wording` module.

## 0.4.10 - 2026-12-13

- `isee evaluate` verifies that every artifact referenced by the Evidence
  still matches its recorded digest, and fails with the changed paths if not.
  Before, editing a run's report after the fact still evaluated as VALID.

## 0.4.9 - 2026-12-13

- Preflight reports **near matches**: recorded boundaries that share most of
  their content words with the action, with common abbreviations such as MFA
  expanded. A near match to a `NEVER` boundary blocks the plan like `NEVER`:
  `isee status` and `preflight --summary` name the closest record, the
  `preToolUse` hook denies edits, and `isee approve` refuses. Before, "Disable
  MFA on their account" came back `UNRESOLVED` and a human could approve it
  even though SEC-001 forbids disabling multi-factor authentication.
- The generated instructions, the `isee` agent and the `isee-plan` skill treat
  a closest recorded `NEVER` as `NEVER`.

## 0.4.8 - 2026-12-13

- The `preToolUse` hook never blocks read-only and planning tools (`view`,
  `grep`, `glob`, `skill`, `ask_user` and similar). Before, a NEVER outcome
  left over from the previous preflight stopped the agent from loading the
  `isee-plan` skill to plan its next action, and an unapproved ALWAYS_ASK or
  UNRESOLVED outcome made Copilot ask before every file view. Edits and
  non-governance shell commands are still denied or asked as before.

## 0.4.7 - 2026-12-13

- The permission hook also approves read-only `cat`/`jq` reads of
  `.github/decision-drafts/` and `.github/structure-drafts/`, and the
  `--target` form of `asrp validate`, `fingerprint` and `inspect` (ASRP 0.2.2).
- The `isee` agent reads files with its view tool and doesn't chain
  non-governance commands, so drafting Intent and Structure takes two or fewer
  prompts.

## 0.4.6 - 2026-12-13

- The permission hook approves `adrp new` and `asrp new` without a prompt when
  they write a new draft into `.github/decision-drafts/` or
  `.github/structure-drafts/` (gate scripts under `scripts/`). Existing files,
  other folders, `adrp ratify` and `asrp activate` still prompt.
- The `isee` agent drafts records with these scaffolds, checks tools with
  `isee doctor`, never chains commands, never reads installed package source,
  and leaves ratification and activation to the human.

## 0.4.5 - 2026-12-13

- In a repository with no decision records yet, `isee status` and the session
  status now say to record the first decisions instead of running a preflight
  that cannot succeed.
- The generated Copilot instructions tell agents to check `isee status
  --summary` before reading the generated context, which does not exist until
  the first preflight. Agents no longer fail trying to read it.

## 0.4.4 - 2026-12-13

- Add `isee context-check`, which compares agent instruction files with ADRP
  decision records and reports references to retired decisions or older
  versions, lines that name a NEVER action without prohibiting it, and a stale
  generated ISEE context. It reads files only, exits with 1 on findings, runs
  without a permission prompt in its read-only form, and can record its result
  as AERP Evidence with `--evidence`. Preflight and the session status report
  its findings.
- Document the measured token cost of the suite.

## 0.4.3 - 2026-12-10

- Allow the read-only ADRP 0.4 commands `adrp discover` and
  `adrp verify-signatures` through the permission hook without a prompt.
  Network and write commands (`pull`, `publish`, `ratify`, `serve`) still ask.

## 0.4.2 - 2026-12-10

- Stop quoted, standalone Bash heredocs containing literal `cat` input or
  recognized isolated Python reads from triggering the generated-state prompt.
  Normal Copilot permissions and ISEE autonomy checks still apply.

## 0.4.1 - 2026-12-10

- Fix the `permissionRequest` hook to read Copilot CLI's `toolInput` payload
  field. Previously it only read `toolArgs` (the `preToolUse` field), so in real
  sessions it never approved governed ISEE calls and non-interactive runs were
  denied before the first preflight.
- Allow exact `--help`, `-h`, and `--version` calls of `isee`, `adrp`, `asrp`,
  and `aerp` without a prompt.

## 0.4.0 - 2026-12-10

- Add opt-in `isee git-hook install`, `check`, and `uninstall` for staged
  pre-commit gates, preserving existing hooks and retaining verified Evidence.
- Validate ratified Intent-to-control contracts against selected ASRP gates and
  Evidence requirements; block legacy, unresolved, or mismatched contracts.
- Update Intent and Structure guidance to distinguish mapped control coverage
  from natural-language or legal compliance certification.

## 0.3.0 - 2026-12-10

- Bind all scoped active ADRP Intent during preflight without editing Structure.
  Deliberate exact pins must still match. Requires ASRP 0.2.0 or later.
- Check declared ADRP implementation references against selected ASRP controls;
  uncovered controls block approval and execution while allowing reuse of
  existing gates.
- Default to the canonical source directories and `repository-development`.
  Auto-approval requires the full directories; older preflights refresh once.
- Add standalone `isee run` for declared local checks, verified Evidence,
  and evaluation. Reuse an approved preflight and pin local check executables.

## 0.2.1 - 2026-12-10

- Stop the generated-state guard from prompting on files in `*-run` folders
  and on reads. It now protects only the state files directly in
  `.github/isee/`.
- Auto-approve chains (`&&`, `||`, `;`, `|`) when every part is a governed
  ISEE call or a `jq`/`cat`/`head`/`tail`/`wc`/`ls` read of governance or
  evidence files. Quoted arguments may contain any characters except `$`,
  backticks, and backslashes inside double quotes.
- Allow `isee preflight` to write a scenario into `.github/isee/<name>-run/`
  when `--instructions` stays inside that folder.

## 0.2.0 - 2026-12-10

- Add `permissionRequest` and `preToolUse` hooks that auto-approve governed ISEE
  calls and enforce autonomy outcomes; `isee init` merges them into
  `.github/hooks/isee.json`, and the plugin ships them in `hooks.json`.
- Add a `sessionStart` hook that injects the current ISEE status and context.
- Add `isee approve`, recording one human approval for an `ALWAYS_ASK` or
  `UNRESOLVED` preflight until governance changes.
- Detect stale preflights by fingerprinting decision and Structure sources.
- Add `isee status` and `--summary` output for `preflight`, `evaluate`, and
  `status`.
- Hooks fall back to normal Copilot permissions when `isee` is missing or broken.

## 0.1.0 - 2026-10-02

- Add repository initialisation and Copilot instruction projection.
- Add ADRP and ASRP preflight orchestration.
- Add execution-manifest-to-AERP evaluation.
- Add an umbrella Copilot agent, four skills, documentation, tests, and CI.
