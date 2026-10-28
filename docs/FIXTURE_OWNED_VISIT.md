# Owned fixture visit

The accepted [e4c3b protocol](FIXTURE_OWNED_VISIT_PROTOCOL.md) (with its two
lead amendments of 2026-10-28) defines the admission latch, the three live
checks, the offload primitive, the visit order, the error contract and the
required evidence for this implementation. It is the second gate of the
[e4c3 integration sequence](FIXTURE_DISPATCH_INTEGRATION_SEQUENCE.md). The
installed owner dispatch (e4c3c) and whole-path acceptance (e4d) are separate and
remain open.

`runtime.fixture_visit` runs one already bound original through the existing
fixture runner under a caller-held Runtime lease and the binding context's
preparation lease, then registers one observation and audits it through an
existing-Task-resources handle. It adds no package-level export, database
format, schema, dependency, installed owner, discovery, restart, takeover,
reconciliation, Task cancellation or operator command, and changes no existing
file. The module is imported directly:

```python
from agent_harness.runtime.fixture_visit import (
    FixtureDispatchAdmission,
    visit_bound_fixture_dispatch,
)

admission = FixtureDispatchAdmission(
    resources, runtime_lease, owner, control_lock=None, fixture_test_only=True
)
with resources.binder.bind(intent, fixture_test_only=True) as bound:
    visit = await visit_bound_fixture_dispatch(
        bound,
        "observation.one",
        resources=resources,
        admission=admission,
        fixture_test_only=True,
    )
# visit.runner_observation, visit.observation (stored), visit.audit
```

## Behavior as implemented

- `FixtureDispatchAdmission` is a thread-safe one-way latch. `check()` never
  raises. It returns the live head only while the latch is open, the caller's
  Runtime lease and the resources validate, the head is not `recovery_only`, has
  no bound STOP command, and its owner record equals `owner` in state RUNNING.
  Lease loss (path or exclusivity), `recovery_only`, a bound STOP and an owner
  mismatch or non-RUNNING state latch the admission and wake every registered
  visit through `loop.call_soon_threadsafe`. A busy or otherwise unavailable
  control store, a failing `resources.validate()` and `LocalOwnerUnavailable`
  return None without latching. A latching `check()` also calls `close()`.
- A RUNNING head has no START command (`get_head()` accepts only a PENDING or
  UNKNOWN active START, and READY clears it). The START fact is therefore
  verified once, at boundary 1, with `get_history_at(head.revision,
  owner_generation, bound.original.intent.start_command_id)` under the audit's
  observer predicate. Missing or failing history is `NotAdmitted` and does not
  latch. Boundaries 2 and 3 use `check()` only, with one immediate re-check of a
  None that did not latch.
- `control_lock` (optional, an actual `threading.Lock`) is held by `check()`
  around `resources.validate()` and `get_head()`, and by the boundary-1 history
  read. `close()` never takes it and the latch uses its own internal lock.
- Every blocking call of the visit goes through one offload helper: default
  executor plus `asyncio.shield`; on cancellation it keeps awaiting the same
  future and then re-raises `CancelledError`. No executor future is abandoned.
- Boundary 1 runs before the runner. Boundary 2 is the fixed adapter wrapper
  entry (after `mark_dispatched`, before the fake adapter's execution start).
  Boundary 3 is the fixed authorizer, before each exact simulated action. A
  closed admission at boundary 2 or 3 sets the combined cancellation event that
  the real fake adapter observes, so the bridge records the fake's own CANCELLED
  receipt; the visit never raises into the bridge after the mark. A non-plan
  action is a plain denial that leaves the latch and event untouched. An
  internal failure of a check becomes cancellation, never `POLICY_ERROR`.
- Caller cancellation sets the visit's private event, drains the owned task
  completely (runner, registration, handle use, audit), keeps the shared latch
  open, and re-raises `CancelledError`. The visit acquires no lock and never
  closes or releases the caller's lease or binding context.
- Refusals before any runner call, Task file access or record write:
  `InvalidInput` (flag, types, observation ID, scenario, event types,
  admission/resources pairing), `Conflict` (foreign runtime, other-owner or
  prior-generation original, Task directory mismatch, an already used
  observation ID) and `NotAdmitted` (boundary 1).

## Interpretations

- `lease.validate()` failures `LocalOwnerPathError` and `LocalOwnerLockContended`
  are the definitive lease negatives; `LocalOwnerUnavailable` is not.
- `resources.validate()` and `get_head()` exceptions are the non-definitive
  storage/resource class and never latch.
- `cancellation` and `execution_gate` must be `asyncio.Event` or None
  (`InvalidInput`); the protocol listed only the type gates of the other inputs.
- The runner's own `UNKNOWN_OUTCOME` receipt is reported as
  `WAITING_RECONCILIATION`; a "DISPATCHED without receipt" state is reproduced in
  tests by marking the invocation after a first cancelled visit, because an
  exception inside the bridge node leaves an error pending write that the
  accepted bridge classifies as inconsistent rather than recoverable.

## Limits

A noncooperative callback can delay the visit's return; there is no deadline,
signal or hard stop. The accepted consequences of the protocol stand: a STOP or
failed admission after the mark yields a genuine CANCELLED receipt and a
CANCELLED closed Task (to be revisited by M1-05f before any live provider); a
transient BUSY that persists across the single re-check can cancel the Task the
same way without latching; same-owner originals that ended
CANCELLED_BEFORE_DISPATCH or WAITING_RECONCILIATION stay unresolved and cannot
be re-minted. Writers in other processes are not serialized by `control_lock`.
The visit is test-only and fake-provider-only; it proves no live-provider
behavior.

Focused check: `uv run --locked pytest -q tests/unit/test_fixture_visit.py`.

Acceptance: independently accepted on 2026-10-28 after lifetime, authority and
concurrency review. The reviewer reran the focused module five times and once
under 16 CPU burners (106 passed each), ruff and both mypy modes, and confirmed
neither timing-sensitive test can fail spuriously. The only finding was this
note's example call failing `ruff format --check`; the lead reformatted it
(doc-only) and the check now passes.

Evidence on frozen source and tests (implementation, not acceptance):

- 106 focused tests (about 18 seconds, three consecutive identical runs) and
  1614 full-suite tests (453.13 seconds) passed; locked sync, Ruff lint/format,
  standard and clean mypy over 114 files, and wheel/sdist build passed.
- Real bound originals at Project revisions 1 and 2 visit to CLOSED with a
  registered observation and a JOURNAL_CLOSURE audit through the existing Task
  resources handle. Boundary 1 refusals (latched, lease lost, recovery-required,
  bound STOP, STOPPING, later owner, busy control head and resources, every START
  history mismatch) leave the Task directory bytes, the runner, the fake adapter
  and the observation store untouched.
- Mark-then-close yields the fake's genuine pre-start CANCELLED receipt with no
  DISPATCHED-without-receipt state; closing before a later action keeps the
  earlier effect, leaves the later effect uncounted and records
  POLICY_CANCELLED; an internal check failure never becomes POLICY_ERROR.
- Caller cancellation (one and three cancels) and the fake request deadline
  during blocked boundary 1, boundary 3, registration, handle-open and audit
  calls drain completely with no check thread alive afterwards; a rival runner
  lock stays BUSY while the visit drains.
- The visit takes no lock: an AST check, a zero count of `LocalOwnerLock.acquire`
  and a trace of every `flock` show only revalidation of held leases and the
  runner/bridge locks of the runner itself. The audit makes no provider call,
  builds no driver and leaves both graph files byte-identical.
- Mutation probes (no drain in the offload helper, no authorizer event, an
  always-true START predicate, no boundary 2 check, an ignored `control_lock`, no
  single re-check) each made the focused tests fail.
- A source-external installed-wheel smoke (fresh venv outside the source tree,
  47 of 47 applicable exact locked runtime pins matched; one emscripten-only pin
  is not applicable) ran 26 selected tests of the copied suite against the
  installed wheel: real bind, visit and audit at revisions 1 and 2, STOP/STOPPING
  refusals, mark-then-close and a RUNNING head without START. The smoke uses
  copied development helpers and the locked pytest versions.
- The 53 baseline `.py` source files (54 with this module), 203 package exports
  and 85 public schema exposures are unchanged; only this note, the module and its
  test file are new.
