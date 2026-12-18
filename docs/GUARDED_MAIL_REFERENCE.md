# Guarded mail reference

This opt-in reference demonstrates a complete **simulated** mail workflow:
draft, independent human approval of the exact payload, guarded submission,
target-side audit, supervised alerts and verified AERP evidence.

It does not send email, install services, change credentials or run a model by
default. The demonstration uses synthetic decisions and approvals. Do not use
its fixture ratification helper as authority for real work.

## Run the demonstration

From a source checkout with the ADRP, ASRP and AERP CLIs installed:

```bash
PYTHONPATH=src python3 -m examples.guarded_mail.demo --output /tmp/isee-mail-demo
```

Choose a new output directory; an existing directory is never overwritten.
The demonstration starts authenticated loopback services, exercises them and
stops them before returning. It leaves synthetic governance, private SQLite
state, a result report and verified AERP evidence under the selected directory.
No real mail provider or notification recipient is contacted.

The demonstration creates ratified synthetic ADRP Intent, activates ASRP
Structure that pins the outbound mail policy, runs a declared check through
`isee run`, and then performs the simulated message workflow. Its result
distinguishes broker submission from independent confirmation of sent state.
It also demonstrates rejection of an unapproved destination and a deterministic
stop before submission.

Run the focused regression and integration cases with:

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -p test_guarded_mail.py -v
```

## Roles and authority

| Component | Responsibility | Must not be available to the execution agent |
| --- | --- | --- |
| Mail broker | Immutable drafts, payload-bound approval, current ISEE authorization, submission and stop/halt | Operator credential, provider credential, writable policy/state/configuration |
| Operator | Read the exact message and governing basis; approve a bounded lifetime | Its credential must not be copied into an agent session |
| Mail provider | Accept the operation, return a receipt, independently record what happened | Sending credential outside the broker |
| Audit collector and monitor | Correlate target events with the broker journal; retain findings and notify owners | Collector credential, notification configuration, monitor state and credentials |
| Alert recipient | Acknowledge a finding; receive escalation when the first owner cannot respond | The agent cannot change recipients or acknowledge alerts |

The HTTP reference uses distinct random bearer credentials for these roles.
The operator's name is fixed in broker policy, not supplied by an agent's
approval request. Credential possession is not independently verified human
identity; replace it with appropriate authentication when adapting this design.

**Process and credential isolation are deployment requirements.** Running all
roles under one operating-system account, or giving an agent a shell containing
every credential, defeats the intended boundary. The single-process demo tests
protocol behavior, not OS-level isolation. Real deployments need separate
service identities, protected configuration/state, appropriate TLS, network
policy and an independently operated monitoring/watchdog path.

## The governed message

The sender accepts only these message fields: `sender`, `recipients`, `subject`,
`body` and `attachments`. Each attachment has `name` and `content_base64`.
There is no mutable draft endpoint and no recipient/body override on submission.
Changing a message means creating a new draft and obtaining new approval.

The outbound policy names one sending account, exact allowed recipients,
allowed attachment-content digests, the approver and a maximum approval lifetime.
The reference defaults to 15 minutes and supports a configurable cap up to one
hour. Approval is shortened to the remaining ISEE policy validity window.

The mail policy is an ASRP artifact with role `policy`. The broker verifies that
its runtime policy matches that pinned policy. Changing the file without
updating the approved Structure fails authorization; changing either the
governance basis or outbound policy invalidates existing message approvals.

The human reviews the exact message and sends back both its `payload_digest`
and `basis_digest`. The broker rechecks both and current authorization before
dispatch. A copied approval, an added recipient, a changed attachment or an
expired grant cannot authorize a different message.

This is not a content-classification engine. The recipient and attachment
allowlists are deterministic, but the body can contain arbitrary proposed text:
the operator must actually review it. An attachment label supplied by the agent
is not trusted; the reference compares content digests. A production DLP control
can be an additional independent gate, not a model instruction.

The draft includes a triggering input URI and digest. They are explicitly marked
`caller_reported`, not independently attested provenance and not proof of whether
injection or hallucination caused the proposal.

## Submission, uncertainty and stop

The broker stores `dispatching` before calling the provider, so concurrent calls
and restarts cannot blindly resubmit the same approved operation. A timeout or
lost response becomes `unconfirmed`, not a successful send and not an automatic
retry. Investigate the independent provider record before authorizing a new
operation. The simulated provider additionally deduplicates operation IDs.

`stop` is an out-of-band service operation, not a message the model interprets.
It cancels a draft or approved operation before the dispatch reservation. `halt`
is operator-only, cancels pending operations and persists across restart.
There is deliberately no agent-accessible resume or configuration endpoint.

Once dispatch has begun, the stop response says cancellation is too late or
uncertain. It cannot recall an already accepted message or promise to interrupt
an external side effect. A provider's `accepted` response is not proof of sent
state; sent state is not proof of delivery or recipient reading.

## Independent audit and the operational loop

The monitor accepts events only through its collector role, not the agent role.
An event carries its own ID, the operation ID, sending account, recipients,
payload digest, occurrence time, provider message ID and `sent` or `failed`
result. Correlation checks these concrete values, rather than matching prose or
relying on a time-window guess alone.

- An observed effect outside the recorded approval is `ignored` and triggers
  alert delivery on event arrival.
- An unknown operation remains pending for the configured ingestion grace
  period before becoming `omitted`; an unavailable broker journal is a monitor
  failure, not evidence that no approval existed.
- A submitted operation without independent sent evidence by its receipt
  deadline becomes `unconfirmed`.
- A provider failure is `broken`. Multiple distinct sent-message IDs for one
  approved operation are flagged rather than accepted as an ordinary retry.

Events and findings survive restart. The alert outbox retries failed delivery
using a stable delivery key, escalates to a separately configured owner when
delivery or acknowledgment is overdue, and sends reminders until acknowledged.
The downstream notification adapter must deduplicate delivery keys: the reference
provides at-least-once delivery attempts, not an exactly-once notification guarantee.
Late evidence can resolve the current outcome without erasing the earlier alert.

Event arrival drives correlation. A timer handles receipt/ingestion deadlines,
delivery retry and acknowledgment escalation; it is not the first opportunity
to detect a known ignored action. The simulated provider retains a separate
audit outbox and retries delivery if the collector is unavailable.

An acknowledged alert proves that the operator endpoint was used, not that a
person understood or resolved the incident. The monitor cannot discover actions
that the independent collector never supplies, or supervise its own total loss.
Protect and monitor that collection and delivery infrastructure independently.

## Running the components separately

The reference also provides a runnable service entry point:

```bash
PYTHONPATH=src python3 -m examples.guarded_mail.service broker \
  --config /operator/broker.json --state /private/broker --port 8765
PYTHONPATH=src python3 -m examples.guarded_mail.service monitor \
  --config /operator/monitor.json --state /private/monitor --port 8766
PYTHONPATH=src python3 -m examples.guarded_mail.service simulated-provider \
  --config /operator/provider.json --state /private/provider --port 8767
```

Each command runs in its own protected environment. The server binds to loopback;
external deployment requires an appropriate authenticated TLS boundary. Outbound
HTTP is allowed only to literal loopback addresses; other configured services
require HTTPS. Redirects are not followed with service credentials.

Broker configuration contains `repository`, `scope`, `action`, `provider_url`
and optional `policy_file` (default `mail-policy.json` in the repository).
The policy document has `sender`, `recipients`, `attachment_digests`, `approver`
and `approval_seconds`; pin it in the selected ASRP Structure before preflight.

Monitor configuration contains `broker_url`, `alert_url`, `owner` and
`escalation_owner`. Optional positive-second deadlines are `receipt_seconds`
(60), `ingestion_seconds` (10), `acknowledgment_seconds` (300) and `retry_seconds`
(10). The notification adapter accepts `POST /alerts` with a `delivery_key` and
returns a nonempty `delivery_id` after accepting delivery. No particular
notification vendor is integrated by this reference.

Simulated-provider configuration contains `sender` and `monitor_url`. It never
sends email. A real mail provider adapter, its audit collector and its precise
receipt semantics must be implemented and validated separately.

Credentials are supplied as environment variables, not in these JSON files:

| Service | Required `ISEE_MAIL_<ROLE>_TOKEN` variables |
| --- | --- |
| Broker | `AGENT`, `OPERATOR`, `AUDITOR`, `SENDER` |
| Monitor | `OPERATOR`, `COLLECTOR`, `AUDITOR`, `ALERT` |
| Simulated provider | `SENDER`, `AUDITOR`, `COLLECTOR` |

Use distinct cryptographically random role credentials of at least 32 characters.
The agent receives only its broker credential. Never print tokens in prompts or
copy the operator environment into the agent process.

### HTTP contract

All requests use a bearer credential. Writes use JSON. Missing/extra fields,
oversized requests and role violations are rejected.

| Route | Role | Purpose |
| --- | --- | --- |
| `POST /drafts` | Agent | Submit `message` and `trigger` (`uri`, `digest`) |
| `GET /drafts/{id}` | Agent/operator | Inspect the stored immutable draft |
| `GET /drafts/{id}/review` | Operator | Read exact contents and current `basis_digest` |
| `POST /drafts/{id}/approve` | Operator | Supply `payload_digest`, `basis_digest`, `lifetime_seconds` |
| `POST /drafts/{id}/submit` | Agent/operator | Empty object; no payload overrides |
| `POST /drafts/{id}/stop` | Agent/operator | Empty object; deterministic cancellation attempt |
| `POST /halt` | Operator | Halt future broker effects |
| `GET /journal` | Broker auditor | Read metadata/approval journal, without body or attachment bytes |
| `POST /observations` | Monitor collector | Submit an independently collected event |
| `GET /alerts` | Monitor operator | Read retained findings and delivery state |
| `POST /alerts/{id}/ack` | Monitor operator | Acknowledge a finding |
| `POST /tick` | Monitor operator | Run deadline/retry checks explicitly |
| `GET /evidence/{id}` | Monitor operator | Read the independently correlated outcome snapshot |

## AERP evidence and limits

The reference exporter records the payload digest, caller-reported input
reference, approval, decision/Structure bindings, manifest fingerprint and
independent observations in an artifact. It creates and verifies an AERP outcome
record against that artifact and checks that bindings match the approved basis.
Existing output directories are not overwritten. The artifact does not contain
the message body or attachment bytes, but its identifiers and recipients still
require appropriate access and retention controls.

The AERP result is `succeeded` only for an independently observed authorized send.
Known violations/failures are `failed`; missing confirmation is `inconclusive`.
Record/artifact fingerprint verification establishes integrity, not the truth of
a malicious provider or a compromised collector. Negative evidence stays visible.

This reference is not a production mail service, general DLP system or complete
agent sandbox. Its API represents one sending account and execution-agent role,
not multi-tenant object access control. Audit correlation assumes synchronized
clocks, allowing two seconds of clock skew. Its tests demonstrate the configured protocol boundaries with
synthetic actors and an independent simulated provider. They do not prove that
an agent with unrestricted host access cannot steal credentials, modify a service
or evade platform controls.
