# Changelog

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
