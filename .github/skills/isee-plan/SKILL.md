---
name: isee-plan
description: Resolve ADRP Intent, compile ASRP Structure, evaluate autonomy, and project context for Copilot.
---

# Plan governed work

Reuse the session's current preflight only when scope, action, and entry point
match. If the session status is unavailable, check `isee status --summary`.
When a new plan is needed, run this from the repository root:

```sh
isee preflight --scope "<recorded scope>" --action "<exact user action>" --summary
```

Use the canonical source directories and the `repository-development` default.
Pass `--entry-point` only for a different, confirmed workflow. If the task is
only to run declared checks, use `isee-execute` instead of a separate preflight.

Preflight binds active ADRP decisions for the selected scope, validates exact
ASRP pins, and checks each ratified `execution_contract` against gates required
by the selected entry point and their Evidence requirements. Legacy records
without a contract and unresolved or unmatched controls block authorization;
route them to the Intent or Structure owner. Do not claim that a mapped control
proves natural-language, legal, or regulatory compliance. Present:

- autonomy outcome;
- active Intent;
- Structure fingerprints;
- entry point and runner;
- blocking gates;
- required Evidence;
- ratified Intent-to-control coverage and any semantic uncertainty;
- unresolved conditions.

For material changes that touch broad principle-based or regulatory Intent,
invoke ISEE Advisor's `isee-assess-intent` review using the proposed action and
changed surfaces to flag likely semantic drift. Skip it when the active Intent
is unrelated or the action does not affect its obligation. This review is
advisory, cannot change the deterministic authorization outcome, and routes
high-impact or uncertain findings to an accountable human.

Proceed without a second approval when the current plan is authorized and the
change stays within existing approvals. A behavior-preserving refactor does not
reopen an approved policy decision. If the change materially expands governed
activity, check the ratified Intent and escalate only what it leaves unresolved.

Do not proceed through `ALWAYS_ASK`, `UNRESOLVED`, or `NEVER` as if they were
ordinary approval. If the summary names a closest recorded `NEVER`, treat the
request as `NEVER`: it cannot be approved. If `ALWAYS_ASK` or `UNRESOLVED` is not already approved,
or the opt-in decision review gate requires approval,
ask the human to run `isee approve` once for the current plan. Do not ask
again while the same plan is authorized.
