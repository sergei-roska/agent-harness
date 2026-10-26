# Fixture observation fact audit

Status: independently accepted e4b3c decision on 2026-10-25. The
[historical control read](RUNTIME_CONTROL_HISTORY.md) is accepted. The
[binding implementation](FIXTURE_INTENT_BINDING_PROTOCOL.md) must independently
pass acceptance before audit implementation assignment; it is still pending
at this protocol decision. That decision introduced no audit, settlement or dispatch behavior.

The [binding context](FIXTURE_INTENT_BINDING.md) has subsequently passed
independent acceptance. The [read-only audit implementation](FIXTURE_OBSERVATION_AUDIT.md)
subsequently passed independent acceptance on 2026-10-26. The
[combined e4b3 data-integration gate](M1_05_E4B3_ACCEPTANCE.md) is independently
accepted; e4c/d fixture owner/dispatch remain separately gated.

## Outcome and authority boundary

Audit one already retained caller report inside an existing live validated intent
binding context. Match its exact historical Task/Run inputs and, for CLOSED,
journal-verified closure. Distinguish durable support from transient caller
claims. The audit is synchronous, samples no clock, starts no context/backend,
performs no direct filesystem access, writes no store and executes no runner, graph, provider,
coordinator, evaluator or process. Existing TaskStore closure reads may access
their configured history/content ports under the accepted read contract. Bound
validation reads its manifest/path identities and store reads open their normal
connections; no zero-filesystem-IO claim is made.

The result never proves a runner was called, proves historical lock ownership,
settles/consumes an intent, changes Task state or grants retry/dispatch authority.
CLOSED support means journal closure evidence matched, not product acceptance
or independent reevaluation. BUSY, cancellation signals and historical waiting
causes are transient and cannot be proven from retained current phase alone.
Original report and observer identities stay unchanged across newer generations.

## API and pure result

Add control_plane/fixture_observation_audit.py, direct-module exports only:

```python
audit_fixture_dispatch_observation(
    bound, observation_id, *, observations, control, tasks=None, runs=None,
    invocations=None, fixture_test_only=False,
) -> FixtureObservationAudit
```

bound: live BoundFixtureDispatchIntent from the accepted binding context.
observations: FixtureDispatchObservationStore read port; only get_observation.
control: explicitly constructed SQLiteRuntimeControlStore in FIXTURE_DISPATCH.
tasks: existing SQLiteTaskStore with the accepted closure verification ports
configured; runs: ExecutionRunHistory; invocations: ProviderInvocationHistory.
These three ports may be None for BUSY, so callers need not provision execution
files just to audit a caller-only report. All three are required for non-BUSY.
No constructor is invoked by the audit. Physical root co-location of injected
ports is not established; e4c must provide fixed Runtime path wiring. Inputs and
ports remain trusted in-process objects, not a hostile-Python sandbox.

FixtureObservationAudit is frozen ContractModel/schema_version1 with forbidden
extras and no new persistence format:

| Field | Rule |
| --- | --- |
| observation_receipt | Existing FixtureDispatchObservationReceipt |
| claimed_status | CLOSED, WAITING_RECONCILIATION, CANCELLED_BEFORE_DISPATCH or BUSY |
| support | JOURNAL_CLOSURE, SCOPED_REVISIONS or CALLER_REPORT_ONLY |
| task_storage_revision | Strict positive signed-64-bit integer or None |
| run_storage_revision | Strict positive signed-64-bit integer or None |
| closure_run_storage_revision | Strict positive signed-64-bit integer or None |
| task_state | COMPLETED, FAILED, CANCELLED or None |

BUSY requires CALLER_REPORT_ONLY and all optional fields None. CLOSED requires
JOURNAL_CLOSURE, both claimed revisions, terminal task_state and a closure pin
no greater than the claimed Run revision. Other statuses require SCOPED_REVISIONS,
both claimed revisions and no task_state/closure pin. These relationships do not
certify facts in model construction. Add no verified/authorized/retry flag,
clock/timestamp, digest, generated ID, owner token or pathname.

## Ordered checks

1. Before any port/handle access require fixture_test_only boolean True, a
   BoundFixtureDispatchIntent, strict OpaqueId observation_id, and the concrete
   control type above. Supplied optional Task/Run/invocation ports must have the
   stated types/interfaces; None is allowed until a non-BUSY report is selected.
   Mode must be FIXTURE_DISPATCH. Wrong input is
   FixtureObservationAuditInvalidInput; wrong mode is Conflict.
2. Call bound.validate(), then completely revalidate its original/spec through
   supported warning-free ingestion. Read get_observation(observation_id),
   revalidate complete StoredFixtureDispatchObservation and require exact
   requested ID/Runtime and observation.original == bound.original. Missing is
   Missing, differing or malformed facts are Conflict. Return normalized data
   only. Require runner_observation.spec_digest == prepared spec.digest.
3. Read observer control facts at the report's exact control_revision/generation/
   START command ID. Require exact Runtime, selected IDs, complete observer
   identity and a successful START acknowledged by that identity with matching
   target_generation+1 and runtime_state RUNNING. The selected owner may now be
   RUNNING, STOPPING, RECOVERY_REQUIRED, STOPPED or FAILED; STARTING is incompatible.
   This checks retained observer identity, not action authority or chronology.
   Do not substitute current head or compare caller timestamps to infer order.
4. BUSY returns CALLER_REPORT_ONLY after bound.validate() again. Do not call
   tasks, runs or invocations. No durable lock or outcome fact is asserted.
5. Other statuses require all three optional ports (InvalidInput if absent),
   then read exact Task revision1 and the claim's Task revision under
   the spec TaskKey, exact Run revision1 and the claim's Run revision under the
   spec scope, and the retained invocation for the spec's exact Attempt. Cache
   repeated identical exact keys within this call. Never substitute current
   heads for a missing revision. Validate every returned receipt/record/key/
   revision through warning-free supported ingestion and explicit equality.
   Require initial Task equal to spec.task, initially unattached without closure,
   and initial Run bundle equal to spec.run. Both Task plan pins must equal
   spec.evaluation_plan.plan_sha256. Claimed Task immutable_task_inputs must equal
   spec.task's, and its current_run must equal spec.scope. The invocation's full
   plan must equal spec.invocation_plan. Every selected Run bundle, including
   the claim and any closure pin, must have immutable_task_inputs(bundle.task)
   equal to spec.task's and the exact snapshot. Require the fixture's single
   Step/Attempt and these immutable pins equal to spec.run: Run(scope,
   snapshot_id, created_at); Step(step_id, scope, description, agent_id,
   created_at); Attempt(attempt_id, scope, step_id, agent_id, provider_id,
   profile_id, attempt_number, created_at). Lifecycle fields may advance.
   Missing or incompatible facts refuse.
6. WAITING_RECONCILIATION/CANCELLED_BEFORE_DISPATCH return SCOPED_REVISIONS after
   bound.validate() again. Do not claim their transient status is verified and
   do not require today's invocation phase equal to an unrecorded earlier phase.
   A later received response or terminal Task does not invalidate exact old
   revisions or prove what signal/return was observed earlier. Reported task_state
   remains None; this makes no assertion that the exact Task was nonterminal.
7. CLOSED requires the claimed Task revision be terminal with the exact claimed
   task_state and non-null closure/current Run. Reading it through SQLiteTaskStore
   must already have verified its closure against exact pinned Run/invocation/
   byte-verified decoded report under the accepted M1-04j boundary. Propagate
   missing closure-port errors; never bypass that read validation or fabricate
   evidence. Additionally read the closure's pinned Run through runs and require
   matching scope/revision/state, the spec's single Attempt and closure Attempt
   identity, and the provided invocation's RECEIVED phase/receipt fingerprint
   equal to closure.invocation_fingerprint. Return JOURNAL_CLOSURE with its exact
   closure pin after bound.validate() again. Do not call close_task/evaluate.

The claim's Run revision must be >= the closure pin and exist exactly with the
same scope and snapshot. It need not equal the closure pin or current Run head.
The runner's _observe rereads Run after closure; a valid later identical-bundle
write with a different write ID can advance its storage revision. CLOSED claims
Task closure, not a state for that later Run bundle. Do not infer terminal Run
head state from a closed Task. Each read is independent; no cross-store snapshot
or historical caller-return time is established. Legacy selected-history reads
retain their accepted materialization/validation bounds; this audit claims no
new raw-parser or malicious-input memory bound.

## Errors and compatibility

FixtureObservationAuditError base; InvalidInput, Missing, Conflict subclasses
with the full prefix. New messages are fixed and sanitized with original causes.
Existing StorageError, preparation and binding errors propagate unchanged. Do
not expose model/serializer warnings, owner tokens or raw backend diagnostics.
After partial read failure return no support result. No cleanup, mutation,
automatic retry, replacement receipt or new observation registration occurs.
Existing models/exports/formats/runner/closure semantics remain unchanged.

## Required implementation evidence

Pure strict/frozen/JSON/schema/support-shape tests and invented data limits;
real retained reports and accepted stores tied to an actual bound fixture;
CLOSED completed, evaluation-failed, provider-failed and cancelled closure;
exact old revisions after newer facts, including a claimed Run revision newer
than closure pin; refuse later Run Task-input/Run/Step/Attempt pin drift despite
valid standalone-store writes; malformed/missing exact receipts/scope/spec/plan/state/closure/
invocation/report evidence; absent closure ports; distinct later observer and
STOPPING/terminal historical observer; BUSY with absent optional ports and every
Task/Run/invocation read forbidden; WAITING for DISPATCHED/no response and RECEIVED/unknown, cancellation
PLANNED and later progression without claiming historical signal truth;
closed bound handle/gate-before-IO; sanitized escaped input/port warnings;
no clock/writes/callbacks and unchanged quiescent files/rows, repeated equal audit.

Tests may build fixtures through the already accepted opted-in fake Task runner;
measure no additional runner/provider call during audit. No Runtime dispatch or
live-provider call is enabled. Run focused/full tests, locked tools/both mypy,
wheel/sdist, source-external exact-lock bound/report/closure audit smoke, previous
schema/export/format preservation, structural checks and independent acceptance.
Protocol-only review requires structural/source decision evidence, no application
behavior claim.

Independent decision re-review approved the selected-revision/closure support
boundary. Initial review required immutable Task inputs and static Run/Step/
Attempt pins for every claimed and closure-pinned Run bundle; the revised
protocol requires those checks. Optional execution ports let BUSY remain
caller-only without provisioning Task files. Normal bound/store reads retain
their existing IO. No application test or audit behavior is claimed.
