# Architecture

```text
ISEE agent and CLI
  ├── orchestrates adrp
  ├── orchestrates asrp
  ├── projects Copilot instructions
  └── evaluates aerp
```

ISEE does not reimplement the three profiles. The CLIs remain independently
usable and independently enforce their schemas and fingerprints.

Humans own policy applicability, acceptable risk, adequate verification and
accountability. Adopting systems own enforcement, observation and incident
response. ISEE makes those obligations and their Evidence links inspectable;
it does not replace the people or platforms responsible for fulfilling them.

The optional [consumer-verification profile](CONSUMER_VERIFICATION.md) describes
what consumers must demonstrate. Existing platform checks can fulfill it through
ASRP gates and AERP reports. The bundled Python/SQLite controller illustrates one
implementation; it is not an additional runtime every adopting team must deploy.

## Trust boundaries

| Boundary | Owner |
|---|---|
| Decision authority and standing | ADRP |
| Architecture, ownership, gates, entry points | ASRP |
| Work execution | Selected external system |
| Declared local check orchestration | ISEE, using ASRP-pinned executables |
| Evidence semantics and artifact integrity | AERP |
| Orchestration and Copilot projection | ISEE |
| Tool-call guardrails and local approval (`isee approve`) | ISEE hooks |
| Optional staged pre-commit checks | ISEE Git hook; required CI remains authoritative |
| Signatures and producer authentication | External attestation system |
| Compliance standing | Applicable governance process |

Before authorization, ISEE checks each active ADRP execution contract against
the selected ASRP entry point's required gates and their Evidence requirements.
Missing legacy contracts, unresolved dispositions, or unmatched gate/result
obligations block authorization. This deterministic mapping check does not
interpret natural-language statements or certify legal/regulatory compliance;
advisory semantic review can flag likely drift, while humans own applicability
and ratification.

The ISEE projection is disposable and regenerable. Canonical ADRP, ASRP, and
AERP records remain the durable sources.

`isee approve` records who approved a plan in the local git identity, bound to
the manifest fingerprint and file digest, scope, action, outcome, and source
fingerprints. It is a
local convenience, not a signed attestation, and the hooks are guardrails
rather than isolation: an agent that can run arbitrary commands could still
bypass them.

The Git pre-commit hook is separate from the Copilot hooks. It runs the
authorized local checks on a staged snapshot, not on unstaged files. The
snapshot isolates inputs from working-tree changes; it is not a sandbox for
gate executables. Use reviewed checks and let required CI independently verify
the commit.
