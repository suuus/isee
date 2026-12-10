# Agentic flow

Install the complete Copilot workflow from
[suuus/isee-plugins](https://github.com/suuus/isee-plugins). The conceptual
framework is documented at [agentile.org](https://agentile.org).

## Preflight

`isee preflight` performs deterministic tool orchestration:

1. ADRP set verification;
2. ADRP scope resolution;
3. ADRP autonomy evaluation;
4. ASRP Structure resolution and manifest compilation with all scoped active Intent;
5. deterministic validation of ratified ADRP execution contracts against
   selected ASRP gates and Evidence requirements;
6. Copilot projection generation.

The generated manifest is the stable handoff into Execution.
Scope is the recorded ADRP/ASRP scope, not an inferred match to the user's
wording. ADRP determines which decisions are active there and which autonomy
rules match the exact action. Each ratified `execution_contract` maps the
decision's applicable obligations to reusable ASRP gate and Evidence IDs.
ISEE checks those exact mappings and blocks unresolved or missing contracts;
`isee approve` cannot override coverage gaps. Reuse existing controls; only a
genuinely new control needs a Structure change. This proves that the declared
controls are present, not that they exhaustively interpret prose or guarantee
legal/regulatory compliance. Use advisory semantic review to flag likely gaps
and route uncertainty to a human. Keep exact Structure pins only for deliberate
implementation dependencies; a stale pin blocks compilation for review.
Use the complete canonical directories and current time for execution and
approval. Partial source sets and an explicit `--as-of` are for inspection
only.

Proceed without a second approval when the exact plan is authorized and the
change stays within existing approvals. A behavior-preserving refactor does
not reopen a policy decision; escalate a material expansion only when the
ratified Intent does not settle it.

## Execution

An execution platform receives:

- exact Intent bindings;
- exact Structure bindings;
- entry point and runner;
- required elements and gates;
- Evidence obligations;
- manifest fingerprint.

Changing any of these requires a new manifest.

### Local checks

`isee run` is an opt-in path for local validation, not a general-purpose
runner. Configure each required gate in ASRP with one linked `control-gate`
element whose `properties` contain `"isee_check": "./path/to/check fixed-arg"`.
Include the element in the selected entry point (directly or as a dependency),
and reference the executable as an ASRP artifact, relative to the repository
root, with its SHA-256 digest. Include any other files whose contents define
the check as artifacts too. Do not pin the mutable files the check is meant to
observe. Use only reviewed, side-effect-free check programs: ISEE does not
sandbox a check or discover its dependencies.

Checks run directly (no shell) from the repository root, with no stdin and a
120-second timeout. They must print one JSON object with a boolean `passed`.
Only `passed: true` with exit code 0 counts as success. An explicit false
result is recorded as failed; invalid output or execution errors are recorded
as errors. A failed blocking check stops the run after recording its Evidence.

```bash
isee run --scope "<recorded scope>" --action "<exact user action>" --summary
```

This command defaults to the canonical decision and Structure directories
and the `repository-development` entry point.
You can omit scope and action when explicitly reusing the current preflight
for the named entry point. An approval-required result leaves the preflight
ready for the operator to run `isee approve`. Retry the same command after
approval; it does not recompile a matching, current preflight.

The checks produce reports, verified AERP assessment records, and
`evaluation.json` in a fresh `.github/isee/checks-*-run/` directory. This
path supports assessment requirements attached to one gate with report
artifacts; use external capture for other Evidence contracts. Ordinary source
edits and arbitrary shell commands remain subject to normal permissions.

For commit-time feedback, [opt in to The Hook](REGULAR_COPILOT.md#opt-in-to-the-hook).
Unlike a direct `isee run` in the working tree, it runs the same declared checks
against the staged snapshot for the already authorized entry point. It does not
replace required CI or run external workflows.

## Closure

After AERP capture:

```bash
isee evaluate \
  --manifest .github/isee/execution-manifest.json \
  --evidence evidence/bundle.json \
  --preflight .github/isee/preflight.json
```

Evaluation checks binding completeness, Evidence obligations, and exact
ratified Intent control results. Signature, identity, compliance, and human
acceptance remain separate gates.
