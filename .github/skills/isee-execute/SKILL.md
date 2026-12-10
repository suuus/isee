---
name: isee-execute
description: Run governed ISEE checks, capture verified Evidence, or hand off to the selected external runner.
---

# Execute

For an entry point with manifest-declared local checks, call this once from the
repository root, using the exact user action, scope, and entry point:

```sh
isee run --scope "<recorded scope>" --action "<exact user action>" --summary
```

Run it as a standalone command, without pipes, redirects, or shell/Python glue.
It reuses a matching current preflight or prepares a fresh one, runs the
declared checks if authorized, and captures, verifies, and evaluates Evidence.
It defaults to `repository-development`; use `--entry-point` only for a
different manifest-declared workflow. Intent is resolved by scope, not by
asking the developer to add a Structure pin for each rule. ISEE verifies that
the ratified execution contract maps to the selected controls before
authorization. Legacy, unresolved, or mismatched contracts block execution;
`isee approve` cannot override a coverage gap. Evidence must satisfy the exact
result declared for each mapped obligation.
Report the outcome and the run directory. Do not report invalid or missing
Evidence as success.

If it asks for approval, show the user the action and have them run
`isee approve`. Then retry the same command. Never run approval for the user.
If the outcome is `NEVER`, stop. If a pin or artifact changed, route it to the
Structure owner; do not use an external workflow to bypass it. If the contract
requires external execution or capture, use `isee-plan` to confirm the same
plan is authorized before handing off to the selected external executor.

This skill does not authorize source edits, external deployments, or changes
to Intent or Structure. If the scope, target, or action changes, get a matching
preflight and any required approval before continuing.
