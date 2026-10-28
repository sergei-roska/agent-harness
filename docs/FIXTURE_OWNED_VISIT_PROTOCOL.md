# Owned fixture visit protocol

Status: independently accepted e4c3b decision on 2026-10-28, baseline develop
`597b91a`; the [implementation](FIXTURE_OWNED_VISIT.md) is independently
accepted on 2026-10-28. This is the second [e4c3 integration gate](FIXTURE_DISPATCH_INTEGRATION_SEQUENCE.md).
Implementation additionally requires the accepted e4c3a
[existing Task resource](FIXTURE_TASK_RESOURCES_PROTOCOL.md) implementation.
It adds no installed owner dispatch, discovery, restart, takeover, reconciliation,
Task cancellation or operator command. e4c3c and e4d remain separate.

## Problem in the current code

`run_fixture_task` (core/fixture_task.py) composes the runner lock, the
OfflineRunDriver bridge lock and the F05 cancellation drain, but it checks
neither a Runtime owner nor a retained preparation handle. In the bridge node
(core/offline_run.py) the only pre-mark gates are adapter eligibility and the
cooperative cancellation event; `mark_dispatched` precedes `adapter.execute`.
A refusal raised inside `execute` would therefore leave DISPATCHED without a
receipt, which every later visit must report as WAITING_RECONCILIATION. The
fake adapter checks only its cancellation event before execution start and
inside its per-action policy wait. No source path registers observations or
calls the audit; the e4c2 owner refuses any retained intent/report history.

## Decision summary

Add one asynchronous visit that runs one already bound original through the
existing runner, under a caller-retained Runtime lease and the bound preparation
lease, with a live admission check at three boundaries:

1. Visit start, before any runner call or Task file access.
2. Fixed adapter wrapper entry, before the fake adapter's execution start.
3. Fixed authorizer, before each exact simulated action effect.

A closed admission never raises into the bridge after `mark_dispatched`. At
boundaries 2 and 3 it becomes cooperative cancellation delivered to the actual
fake adapter, which returns its own genuine pre-start or in-policy CANCELLED
result; the bridge records that receipt. No receipt is fabricated and the visit
introduces no DISPATCHED-without-receipt state. The visit then registers one
observation and audits it through an e4c3a handle.

No existing source file, package export, model, schema, database format or
dependency changes. The runner, bridge, fake adapter, binder, audit, stores and
e4c2 owner keep their accepted behavior.

## API and scope

Add runtime/fixture_visit.py, direct-module exports only:

```python
class FixtureDispatchAdmission:
    def __init__(
        self, resources: FixtureRuntimeResources, lease: LocalOwnerLock,
        owner: RuntimeOwnerIdentity, *,
        control_lock: threading.Lock | None = None,
        fixture_test_only: bool = False,
    ) -> None: ...
    @property
    def closed(self) -> bool: ...
    def close(self) -> None: ...
    def check(self) -> RuntimeControlHead | None: ...

async def visit_bound_fixture_dispatch(
    bound: BoundFixtureDispatchIntent, observation_id: str, *,
    resources: FixtureRuntimeResources, admission: FixtureDispatchAdmission,
    cancellation: asyncio.Event | None = None,
    scenario: FakeScenario = "SUCCESS",
    execution_gate: asyncio.Event | None = None,
    fixture_test_only: bool = False,
) -> FixtureDispatchVisit
```

FixtureDispatchVisit is a frozen in-process dataclass, not a ContractModel:
`runner_observation: FixtureTaskObservation`,
`observation: StoredFixtureDispatchObservation`,
`audit: FixtureObservationAudit`. Add FixtureDispatchVisitError,
FixtureDispatchVisitInvalidInput, FixtureDispatchVisitNotAdmitted and
FixtureDispatchVisitConflict with fixed sanitized messages.

`scenario` and `execution_gate` are passed only to a FakeProviderAdapter that
the visit constructs itself with `fixture_test_only=True`. No caller adapter,
authorizer, clock, path, state directory or store is accepted.

## Admission

FixtureDispatchAdmission is a trusted in-process, thread-safe, one-way latch
guarded by one internal threading lock. The constructor requires the actual
boolean flag, the exact concrete types, a FIXTURE_DISPATCH resources handle,
and an owner identity whose runtime_id equals resources.runtime_id. It performs
no IO. `lease` must be the caller's acquired Runtime root lease of
resources.state_root; LocalOwnerLock exposes no public root, so this is a
caller contract that the visit does not verify and must not verify by reading
private attributes.

`control_lock`, when supplied, must be an actual `threading.Lock`. `check()`
holds it (blocking acquire, in its worker thread) around its
`resources.validate()` and `get_head()` calls, and the visit holds it around
the boundary 1 `get_history_at` read. The owner process that shares the
control store in-process holds the same lock around each of its own individual
control-store calls, never across a sleep or retry, so its own writes cannot
make a boundary 2 or 3 head read BUSY. Writers in other processes are not
serialized by it; their contention remains the accepted transient-BUSY cost.
The latch lock and `control_lock` are distinct; `close()` never takes
`control_lock`.

`check()` is synchronous and never raises. It returns the observed head only
when all of the following hold:

- the latch is open;
- `lease.validate()` and `resources.validate()` succeed;
- the head from `resources.control.get_head()` is not recovery_only and has no
  bound STOP command;
- the head owner record identity equals `owner` and its state is RUNNING.

The head carries no START command after READY: `get_head()` accepts an active
START only while it is PENDING or UNKNOWN, and READY clears it. The START fact
is therefore checked once, at boundary 1, against immutable history (see Visit
order step 4), not by `check()`. Because a SUCCEEDED START is immutable,
boundaries 2 and 3 rely on the live owner identity and RUNNING state only.

A definitive negative (latched, lease not held or not exclusive, a predicate
above false) latches the admission closed. A storage or resource exception
that is not a definitive negative (for example control BUSY) returns None
without latching. At boundaries 2 and 3, a None while the latch is still open
is re-checked exactly once, immediately and without sleeping; only a second
None is treated as closed. At boundary 1 and after a re-check, the caller of
`check()` treats None as closed for the current boundary. An unbound pending STOP command is not read here; the
e4c3c owner loop must call `close()` when it observes one or a termination
signal. `check()` costs about five file opens and one control head read.

Active visits register their private cooperative event with the latch, under
the latch lock, as a pair of the event and the loop returned by
`asyncio.get_running_loop()` at registration. If the latch is already closed,
registration sets the event immediately. `close()` takes the lock, latches,
then sets every registered event through `loop.call_soon_threadsafe`,
suppressing the RuntimeError of a closed loop; it is idempotent and never
reopens. Deregistration happens in the owned task's `finally`.

## Offload primitive

Every blocking call in the visit (each `check()`, `bound.validate()`,
`resources.validate()`, `lease.validate()`, observation store read and
registration, e4c3a open/validate and audit) runs through one helper:
submit the call to the default executor and await the resulting future through
`asyncio.shield`. If the awaiting coroutine is cancelled, the helper keeps
awaiting the same future to completion, absorbing repeated cancellation, and
then re-raises CancelledError. No executor future is abandoned.

This matters at boundary 3: the fake adapter cancels its policy task when its
cancellation event fires or its request deadline passes, then awaits that task
in `gather(...)`. With the helper, the fixed authorizer finishes the running
`check()` before the policy task completes, so no check thread outlives the
fake call, the drain or the caller's lease release.

## Visit order

Strict gates before any IO and before creating the owned task, in this order:
actual boolean flag; exact types of bound, resources and admission; strict
OpaqueId observation_id; supported fake scenario; `admission` was constructed
for this exact `resources` object. Everything else runs inside one owned task:

1. Register the private event with the admission latch. Relay the caller event
   to the private event without mutating the caller event, as F05 does.
2. `bound.validate()`. Require bound.original's receipt runtime_id equal to
   resources.runtime_id, the original intent's owner_identity equal to
   `admission.owner`, and bound.preparation.state_directory equal to the
   canonical `resources.state_root / original.intent.relative_task_root`.
   A different-owner or prior-generation original is Conflict.
3. Read `resources.observations.get_observation(observation_id)`. An existing
   row is Conflict before the runner: the visit samples a fresh timestamp, so
   it never replays an observation ID. Identical replay exists only at the
   store level.
4. Boundary 1: `check()`. None is NotAdmitted. Then read
   `resources.control.get_history_at(head.revision,
   owner_generation=owner.generation,
   command_id=bound.original.intent.start_command_id)` and apply exactly the
   accepted audit's `_verify_observer` predicate with this visit's observer:
   history runtime/revision/generation/command match, owner record identity
   equals `owner`, START command runtime equals the owner runtime,
   target_generation + 1 equals the owner generation, outcome SUCCEEDED,
   acknowledged by `owner`, runtime_state RUNNING. Missing or failing history
   is NotAdmitted and does not latch. No runner call, Task file access or
   record write happens on any refusal in steps 2 to 4. Retain head.revision
   and the original's start_command_id as this visit's observer
   control_revision and start_command_id.
5. Run `run_fixture_task(bound.preparation.spec,
   bound.preparation.state_directory, wrapper, authorizer=fixed_authorizer,
   cancellation=private_event, fixture_test_only=True)`.
6. After a genuine runner return: `bound.validate()`, `resources.validate()`
   and `lease.validate()` (ownership, not admission). Sample one aware UTC
   timestamp. Register a FixtureDispatchObservation with the caller's
   observation_id, bound.original, observer `admission.owner`, the retained
   control_revision/start_command_id and the runner observation.
7. Audit: for BUSY, call the accepted audit without execution ports. Otherwise
   open `open_existing_fixture_task_resources(bound.preparation,
   fixture_test_only=True)`, audit with its tasks/runs/invocations ports, then
   call its `validate()`.
8. Final `bound.validate()`; deregister; return the visit result.

The visit acquires no lock; the caller retains the Runtime lease before binding
and the binding context holds the preparation lease, so the order Runtime ->
preparation -> runner -> bridge is preserved. The visit never closes or
releases a caller context or lease.

## Wrapper and authorizer

The wrapper owns a per-visit slot for the current combined event; the fixed
authorizer is a closure over the same slot. No contextvar is used, because the
runner executes the bridge in a fresh `contextvars.Context()`. One visit has
exactly one invocation plan, so one slot suffices.

The wrapper's `capabilities` delegates to the fixed fake adapter. Its
`execute(...)` creates the combined event, stores it in the slot, relays the
bridge's cancellation and the private event into it for the call's duration,
then runs boundary 2. If `check()` returned None it sets the combined event.
It always delegates to the fake adapter with the combined event and returns the
fake's result unchanged. It never raises its own error after the bridge has
marked the invocation DISPATCHED: any unexpected internal failure sets the
combined event and still delegates. Relays are cancelled and awaited when the
call returns.

The fixed authorizer catches every exception except CancelledError, which the
offload helper re-raises after draining its check and which propagates
unchanged to the fake adapter's own cancellation handling. For an ActionIntent that is not
exactly equal to one of the pinned `spec.invocation_plan.actions`, it returns a
plain denial without touching the latch or the event; the bridge passes only
plan actions, so this is a defensive path. For a plan action it runs boundary
3; when the result is None or an exception occurred, it sets the slot's
combined event directly, in the loop thread, before returning a denial. The
fake adapter checks its event as soon as the policy wait returns, so a closed
admission yields its own cancellation result with NONE or PARTIAL effects and
POLICY_CANCELLED, never a POLICY_DENIED or POLICY_ERROR FAILED result. A check
that observed admission open admits that single action; a later STOP cannot
recall its effect.

A close observed through the latch reaches the bridge through the private event
and the runner and driver relays. If it arrives before the bridge's final
pre-mark check, the bridge returns CANCELLED_BEFORE_DISPATCH and the Task stays
open. A close that races the mark, or a condition that nobody reports through
`close()` (for example a lost lease), is first seen at boundary 2.

## Accepted consequences

- A Runtime STOP or failed admission after `mark_dispatched` produces the fake
  adapter's genuine CANCELLED receipt, and the existing Task graph settles and
  closes the Task as CANCELLED with no resume path. This follows from the
  accepted sequence: cooperative cancellation reaches admitted work and closure
  facts of admitted work may persist during drain. It is a user-visible effect
  that overlaps open M1-05f Task cancellation; that slice must revisit it
  before any live provider.
- A transient control BUSY that persists across the single re-check at
  boundary 2 or 3 is treated as closed for that boundary and can therefore
  cancel the Task in the same way, although it does not latch the admission. A slow boundary 3 check can exceed the fake
  request deadline and yield its genuine FAILED TIMEOUT result.
- A same-owner original that ended CANCELLED_BEFORE_DISPATCH or
  WAITING_RECONCILIATION cannot be visited by a later owner generation and
  cannot be re-minted (one intent per Task and per submission). It remains
  unresolved; e4c3c must not treat it as settled.

## Lifetime and cancellation

If the awaiting caller task is cancelled, the visit closes nothing global; it
sets the private event and drains the owned task completely, including
registration, e4c3a handle use and audit, then re-raises CancelledError.
Repeated cancellation cannot shorten that lifetime. With the offload primitive
no thread, callback, relay or registration is detached. A noncooperative
callback can delay return; no deadline, signal or hard stop is claimed.

## Retained facts, retries and ambiguity

- The visit never retries internally, never mints IDs, intents, Runs, Tasks or
  receipts, and never resolves WAITING_RECONCILIATION or an UNKNOWN outcome.
- observation_id is caller-supplied and must be unused. A registration race
  that still conflicts raises the existing DispatchObservationConflict;
  capacity raises the existing DispatchObservationStoreFull. Both propagate
  unchanged after drain.
- A later visit of the same original by the same owner, through a new binding
  context and a new observation_id, relies on the runner's idempotent node
  re-entry: a RECEIVED invocation is not re-called and DISPATCHED without a
  receipt returns WAITING_RECONCILIATION without calling the adapter. A report
  write failure after a genuine runner return is recovered only this way.
- BUSY is a caller report with no Task facts. CANCELLED_BEFORE_DISPATCH and
  WAITING_RECONCILIATION are not terminal settlement. Only an audit with
  JOURNAL_CLOSURE support establishes CLOSED.
- The visit does not decide when to revisit, how many observations to spend
  (the store caps 64 per intent), or what restart does. e4c3c owns those rules.

## Errors

New errors: InvalidInput for flag/type/ID/scenario/admission-resources gates;
NotAdmitted when boundary 1 returns None; Conflict for runtime, owner,
generation or Task-directory mismatch and for an already used observation_id.
Runner, bridge, preparation, binding, observation store, e4c3a and audit errors
propagate unchanged with their existing sanitized messages, after the owned
task has drained. New messages contain no path, token, dump or diagnostic.

## Required implementation evidence

- Real bound originals at selected Project revisions 1 and 2: CLOSED visit,
  registered observation, JOURNAL_CLOSURE audit through an e4c3a handle.
- Boundary 1 refusals (latched, lease not held, recovery_only, bound STOP,
  STOPPING, other owner, START predicate mismatch, control BUSY without latch):
  no runner call, no Task file created or opened, no record write.
- `admission.close()` or caller STOP whose signal reaches the bridge before its
  final pre-mark check: CANCELLED_BEFORE_DISPATCH, Task open, observation with
  scoped support, adapter never called. Close before registration sets the
  event at registration.
- Admission closed between mark and execution start: genuine CANCELLED receipt
  with execution not started and effects NONE; no DISPATCHED-without-receipt;
  audited closure.
- Admission closed before a later simulated action: earlier effect retained,
  later effect count unchanged, CANCELLED with PARTIAL effects and
  POLICY_CANCELLED, not POLICY_DENIED or POLICY_ERROR.
- Authorizer unit cases: non-plan intent plain denial with latch untouched;
  internal exception yields cancellation, not POLICY_ERROR.
- Caller cancellation, repeated cancellation and fake deadline during a
  blocked boundary-1, boundary-3, registration and audit call: complete drain,
  no check thread alive after the visit returns, locks released only
  afterwards, CancelledError re-raised.
- Rival runner lock holder: BUSY observation with caller-only support.
- Pre-existing DISPATCHED without receipt: adapter call count zero,
  WAITING_RECONCILIATION with scoped support.
- Injected registration failure, then a new binding and observation_id: no
  second adapter call, identical Task/Run revisions, audited result.
- Used observation_id, prior-owner, foreign-runtime and wrong-directory
  originals refused before runner IO.
- No lock acquired by the visit; no graph/provider call in audit; no existing
  file, export, schema or format change.
- Focused/frozen full tests, locked sync/Ruff, standard and clean mypy,
  wheel/sdist, source-external exact-lock installed-wheel bind/visit/audit
  smoke at revisions 1 and 2 with one STOP case, preservation and structural
  checks, and independent lifetime/authority/concurrency acceptance.

This protocol-only batch needs structural/source checks and independent
decision review. It claims no visit implementation or new application test.

Independent decision review rejected the first draft for detachable offloaded
admission checks, a registration lost-wakeup, deferred authorizer cancellation
and unrecorded consequences; the revision resolved them and was approved after
re-review against the actual bridge, fake adapter, runner drain, audit observer
predicate and observation store APIs. Two non-blocking clarifications
(CancelledError propagation, one transient re-check) were applied afterwards.
Only e4c3b implementation may be assigned from this decision, after e4c3a
implementation acceptance; e4c3c remains unapproved.

Lead amendment on 2026-10-28, from implementation evidence: the accepted text
required a SUCCEEDED START in the live head, which `get_head()` never returns
after READY (a real RUNNING head has no start_command). The START predicate now
applies once at boundary 1 to `get_history_at` at the head revision, using the
original intent's START command, exactly as the audit verifies observers.
Admission, lifetime, wrapper and error rules are otherwise unchanged; the
implementation acceptance review covers this amendment.

Second lead amendment on 2026-10-28, from e4c3c design: the optional
`control_lock` keyword lets the installed owner serialize its own control-store
calls with admission reads. Without it, an owner write committing during a
boundary 2 or 3 check could make the head read BUSY and, across the single
re-check, cancel an admitted Task through the accepted transient-BUSY path.
