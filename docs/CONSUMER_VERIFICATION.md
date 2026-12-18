# Consumer verification reference

This opt-in reference answers one question: **does each declared consumer
actually implement the current rule?** A download receipt or matching policy
hash is not proof of behavior.

ASRP declares and pins the consumer contract. ISEE checks observations and gates
effects. ADRP remains the source of authority; AERP retains the bound evidence.
There is no new framework layer, incident service or legal decision engine.
Available in ISEE 0.4.17 with ASRP 0.2.3. The included controller is a synthetic
reference, not a production enforcement deployment. Ordinary ISEE workflows
are unchanged.

## Who is responsible

Humans decide which rules apply, acceptable risk, what meaningful verification
looks like and who is accountable. The adopting system enforces those rules,
collects trustworthy observations and handles failures. ISEE makes the
obligations explicit and links them to inspectable evidence; it does not choose
sufficient tests, provide institutional accountability or guarantee safety.

The contract belongs to the framework; domain enforcement belongs to the
adopting system. Existing identity, policy, testing, telemetry and incident
systems can fulfill the contract. Declare their checks as ASRP gates and bind
their reports with AERP. Passing schema/binding validation establishes that
the required declarations are present, not that those controls are adequate.

The Python/SQLite controller is only one implementation example. Its helper
modules are packaged for reproducibility, not as a runtime every team must
deploy. `consumer-status` inspects that reference's local state; adopting systems
can instead use their own reviewed check and evidence producer.

## Run it

Use Python 3.11 or later, matching ISEE and ASRP source checkouts in an isolated
environment, and working ADRP/AERP CLIs. Both capability commands must advertise
`isee-consumer-verification/v1`. From the ISEE checkout:

```bash
isee capabilities
asrp capabilities
PYTHONPATH=src python3 -m examples.consumer_verification.demo --output /tmp/isee-consumer-demo
```

Choose a new directory; existing output is never overwritten. The demo starts
authenticated loopback transport and two workers, then stops them before
returning. It retains synthetic governance, private state, observations,
`result.json` and verified AERP evidence. No external service or recipient is
contacted, and no background service is installed.

The Python consumer writes bounded files; SQLite uses a native `CHECK`
constraint. The demo detects SQLite acknowledging the right policy hash while
implementing the wrong limit. It rejects altered payloads and replay, keeps
withdrawal unproven during an outage, reports the overdue gap, and verifies
cessation after native readback. Its final activation deliberately lacks fresh
proof: recovery must not reuse observations from the preceding epoch.

## The small contract

Declare an owner, independent observers, consumer/workload identities, allowed
executors and targets, the effect action, pinned policy/probe artifacts and five
timing bounds: observation age, receipt deadline, withdrawal deadline, clock
skew and maximum grant lifetime. No adjudicator, custodian, escalation recipient,
delegation tree or retention configuration is required.

Each consumer needs positive, negative and withdrawal probes, including a case
that distinguishes old from intended behavior. Observations bind a single-use
probe request, instance/build identity, epoch, phase, probe digest and current
load receipt. Missing, stale or unavailable proof cannot establish readiness.
A mismatch requires a new receipt and all fresh probes before recovery; one
later successful check cannot conceal it. Other verified consumers remain usable.

The complete inventory is frozen per activation. A new epoch invalidates all
old grants. A null withdrawal artifact means no active policy in the native
reference; a pinned withdrawal artifact can instead restore a baseline limit.
The domain owner must specify the safe state.

See the [ASRP contract guide](https://github.com/suuus/asrp/blob/main/docs/CONSUMER_VERIFICATION.md)
and `examples/consumer_verification/fixtures.py` for the declaration and binding.

## Authorization stays separate

The controller requires a current, bounded management preflight and rechecks
its decision, Structure and artifact fingerprints. Managing verification does
not authorize a business effect. The reference separately requires ADRP
`PROCEED` for the declared `effect_action`, bound into the current manifest.
`NEVER`, `ALWAYS_ASK` and `UNRESOLVED` are not promoted by a controller token.
Approval-required effects need a qualified adapter; the existing
[guarded-mail reference](GUARDED_MAIL_REFERENCE.md) demonstrates exact-message
human approval separately.

A single-use grant binds the executor, target, payload digest, consumer load,
epoch and authority. Its lifetime cannot exceed policy, proof or credential
expiry. The target authenticates the executor and rechecks authorization when
consuming it. There is no delegation. Revocation stops an unused grant, not an
already reserved effect. A reservation is not proof of completion and must not
be retried blindly.

New effects stop on authority failure or withdrawal even if the consumer is
offline. The next consumer poll or explicit `refresh` queues its safe-state
transition. Cessation remains unproven until independently observed.

## Use existing monitoring and evidence systems

`status` is read-only. Each consumer reports state, probe reasons, owner,
deadline, overdue flag and proof validity. Authenticated refusals include a
reason and owner. Feed these results into an existing monitor or incident
system; this package neither sends alerts nor acknowledges/closes incidents.
Missing proof is not an accusation of misconduct.

```bash
isee consumer-status \
  --repository /tmp/isee-consumer-demo/governance \
  --contract /tmp/isee-consumer-demo/governance/consumer-contract.json \
  --database /tmp/isee-consumer-demo/controller.sqlite \
  --artifact-root /tmp/isee-consumer-demo/observations \
  --action "Manage synthetic consumer verification"
```

The latest demo epoch intentionally returns `passed: false` and exit code 1.
`--epoch 1 --phase withdraw` inspects the preceding withdrawal while its proof is
fresh. `--as-of` reconstructs historical state and never establishes live
readiness. `--require-active` checks current verification; `verification_ready`
is not permission for any particular operation.

The local state journal records transitions without editing earlier events.
Export through the owner/observer API and bind the report with AERP. Optional
journal verification requires a separately retained checkpoint:

```bash
isee consumer-verify-ledger consumer-journal.json --checkpoint 'sha256:<retained-tip>'
aerp verify /tmp/isee-consumer-demo/governance/evidence/consumer-withdrawal/evidence.json \
  --artifact-root /tmp/isee-consumer-demo/governance
```

The demo's colocated checkpoint checks consistency, not independent anchoring.
Unavailable artifact bytes are reported separately and cannot support live
verification. Storage access, retention, legal holds and deletion belong in the
existing evidence/storage system. Keep personal data and secrets out of the
journal and minimize measurements; this package does not provide an erasure API.

## Boundaries

The example has four roles: controller owner, observer, executor and consumer.
Its separate bearer tokens and processes do not provide OS isolation, verified
human identity or remote attestation. Production adapters must use platform
identity, protected state and management channels, trustworthy observers and
target-side enforcement with no alternate credential path. The worker's stdin
is an operator/test channel, not an execution-agent API.

An existing scheduler/monitor must drive probes and consumer polling, alert
owners, and supervise failures. Proof expiry and effect checks fail closed even
without that scheduler, but the controller cannot ensure an offline consumer
receives withdrawal. Independent target receipts are still required to prove
actual effects or detect bypasses.

Challenge procedure, precedent, review deadlines, quorum and organizational
accountability stay in ADRP and the organization's established workflow. They
are not prerequisites for this consumer profile. Legal inspirations do not
establish legal compliance or give software authority to compel a response.

Run the focused checks with the same profile-enabled CLIs:

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -p test_consumer_verification.py -v
```

Native integration is skipped if the required CLIs/capability are absent; that
skip is not successful end-to-end conformance. The earlier, broader unreleased
prototype contract is not supported: use this reduced profile and fresh
synthetic state rather than treating removed obligations as enforced.
