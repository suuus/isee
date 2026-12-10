---
name: isee-execute
description: Execute an approved ISEE manifest through the selected agent or platform without changing governance fingerprints.
---

# Execute

Use the manifest's selected entry point, runner, elements, and gates. Preserve
the manifest fingerprint in execution metadata. If Intent, Structure, target, or
plan changes materially, rerun preflight and obtain any required approval.
If `isee status --summary` reports `STALE`, rerun preflight before executing.
