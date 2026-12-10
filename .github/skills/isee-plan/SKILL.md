---
name: isee-plan
description: Resolve ADRP Intent, compile ASRP Structure, evaluate autonomy, and project context for Copilot.
---

# Plan governed work

Check `isee status --summary` first; reuse a `current` preflight whose action
matches. Otherwise run `isee preflight --summary` with the user's exact action
and scope. Present:

- autonomy outcome;
- active Intent;
- Structure fingerprints;
- entry point and runner;
- blocking gates;
- required Evidence;
- unresolved conditions.

Do not proceed through `ALWAYS_ASK`, `UNRESOLVED`, or `NEVER` as if they were
ordinary approval. For `ALWAYS_ASK` or `UNRESOLVED`, ask the human to run
`isee approve`; one approval covers the session until governance changes.
