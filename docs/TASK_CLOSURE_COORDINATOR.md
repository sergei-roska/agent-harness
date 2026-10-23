# Task closure coordinator

Status: M1-04k passed independent acceptance; source commit `af78ae5`. The accepted design
is [TASK_CLOSURE_DESIGN.md](TASK_CLOSURE_DESIGN.md) Part B; this document records
what the code does. It is local, provider-neutral coordination of four existing
stores through their read ports plus one Task-journal write
([M1-04j](TASK_CLOSURE.md) closure evidence). It does not call a provider, own a
process, reconcile UNKNOWN outcomes, cancel on user request, abandon a Task with
a stale or missing report, or expose HTTP/UI behavior. No accepted product Role
or live model is involved; it uses the fixture evaluator and so requires an
explicit test-only opt-in.

## API

Module `agent_harness.core.task_closure`, exported from `agent_harness.core`:

```python
close_task(task_key, *, task_store, execution_store, invocation_history,
    content_store, fixture_test_only=False) -> TaskClosure
```

`fixture_test_only` must be the boolean `True`; anything else raises
`EvaluationValidationError` before any store call (the same error as the
evaluator and report publisher). `TaskClosure` is a frozen schema-v1 model:
`key`, `status` (`CLOSED` or `ALREADY_CLOSED`), `task_state` (COMPLETED, FAILED
or CANCELLED), `task_storage_revision` (written or observed) and `evidence` (the
`TaskClosureEvidence` of the terminal revision). Errors: `TaskClosureError` base,
`TaskClosureIneligible` (stored state does not permit closure, nothing written),
`TaskClosureInconsistentEvidence` (a published report contradicts its
recomputation, or the loaded facts cannot form a valid terminal Task; nothing
written) and `TaskClosureConflict` (a compare-and-swap was
lost or the journal rejected the write; the store error is chained as
`__cause__`). Existing `StorageCorruptionError`, `StorageUnavailable`,
`TaskClosurePortsMissing` and caller `TypeError`/`ValueError` keep their meaning
(for example, writing through a Task store without the closure ports raises
`TaskClosurePortsMissing` and stores nothing). No clock is read: the closing
timestamp is `max()` of loaded timestamps.

`ALREADY_CLOSED` is a result, not an error. Only `CLOSED` writes anything.

## Check order and rules

Each pass reads the Task head, then the Run head, and evaluates every rule on
those exact heads. The first pass is advisory; the pass immediately before the
write is repeated and its Task revision becomes the CAS `expected_revision`, so a
concurrent Run or Task change shows up as a lost CAS or a journal rejection
(both `TaskClosureConflict`).

1. Fixed point. A terminal Task head with closure evidence is compared with the
   evidence derived from current immutable facts: the Run head (its revision
   must equal the pinned one), the retained receipt fingerprint and the
   deterministic report selection applied to the Task revision before the
   closing one. The evaluator is never called (it rejects terminal Tasks). Equal
   evidence and state return `ALREADY_CLOSED`; any other terminal head,
   including one without closure, is ineligible.
2. The Task head is RUNNING or RECOVERING with a selected Run. PENDING and WAITING
   states are ineligible; a WAITING Task must resume first.
3. The Run head is terminal, has exactly one Step and one Attempt, a retained
   invocation, and is the M1-04i projection fixed point for that receipt. This
   uses `is_terminal_projection_fixed_point(bundle, invocation)`, a new read-only
   pure helper in `core/run_projection.py` that never touches a store and never
   calls `project_terminal_run`. A nonterminal Run, including one whose
   projection would return `NEEDS_RECONCILIATION`, is ineligible and the Task
   stays open.
4. Every Run artifact is declared by the Task in either category.
5. Run COMPLETED: the Task must pin an evaluation plan. The coordinator walks the
   validation references from last to first and selects the first whose verified
   bytes (bounded to 1 MiB) decode to a report with `plan_sha256` equal to the
   pin and `task_input_sha256` equal to `task_evaluation_input_sha256` of the
   current Task; undecodable and stale artifacts are skipped, and none selected
   is ineligible. The selected report is recomputed with
   `evaluate_fixture_task(task, report.plan, execution_store, content_store,
   evaluated_at=max(report.evaluated_at, task.updated_at), fixture_test_only=True)`;
   every field except `evaluated_at` must equal the published report, else
   `TaskClosureInconsistentEvidence`. Report outcome PASSED selects COMPLETED and
   FAILED selects FAILED. A schema-valid fabricated report therefore cannot close
   a Task even though the journal alone would accept it.
6. Run FAILED or CANCELLED: no evaluation; the Task becomes FAILED or CANCELLED.
7. The terminal Task is written with `updated_at = finished_at = max(task
   updated_at, pinned Run updated_at)`, references and plan pin unchanged, the
   closure evidence, a fixed reason and a content-addressed write ID
   (`tc.<base32 SHA-256>` of the key, Task, Run, pin, evidence, reason and
   expected revision). Only state and the two timestamps may differ from the
   loaded head; this is verified before writing. Storage errors from reading
   artifact bytes propagate unchanged.

Because the write ID is deterministic, two closers on the same base replay one
write; a closer that loses the CAS to another Task transition raises
`TaskClosureConflict` and the Task stays open (re-invocation then reports it
ineligible while it waits).

## Known gap (N1)

A COMPLETED Run whose Task has no plan pin, no published report, or only stale
reports cannot be closed and stays open. Abandoning or cancelling an attached
Task is later work; the tests pin this ineligibility.

## Checks

`tests/unit/test_task_closure_coordinator.py` uses real SQLite stores and the
shared helper `tests/unit/closure_fixtures.py` (real bridge, publisher and
projector chains plus raw store writes for shapes the publishers refuse). It
covers the fixture gate before any store call; COMPLETED for a fake SUCCEEDED Run
with a passing report; FAILED for mismatching bytes, FAILED Runs and CANCELLED
Runs; exact evidence, one closing write, reopened reads, history reads and exact
replay; RECOVERING closure; every ineligibility with database file digests and
row counts unchanged (missing, PENDING, WAITING and terminal Tasks, nonterminal
and reconciliation-pending Runs, a terminal Run that is not the fixed point, an
undeclared artifact, no plan pin, no report, only a report for another plan,
only a report for older Task inputs); report selection of a fresh report beside
stale and junk validation artifacts in both orders and of the last fresh
report; fabricated and drifted report bytes as inconsistent evidence with no
write; the journal-trust boundary; `ALREADY_CLOSED` with the evaluator forbidden,
also after the Run head moved and across reopen; lost CAS races against a Task
transition and a Run head move; two closers replaying one write in process and
as two real processes; child-process exit immediately before and after the real
Task commit followed by re-invocation; both orders of a closer-versus-transition
process race; and, after closure, bridge replay with zero adapter calls,
projection `ALREADY_PROJECTED`, publication no-ops and refusal of new artifacts.
The crash and concurrency helper is `tests/task_closure_crash_worker.py`.

## Limits

Cross-store atomicity is not claimed; the fixed order of earlier steps and
idempotent re-invocation are the recovery mechanism. Reading a closed Task needs
the invocation and content ports on the Task store. Not implemented: UNKNOWN or
NEEDS_RECONCILIATION resolution, user cancellation or abandonment, WAITING-state
closure, retries or multi-Run Tasks, report authentication beyond the stated
boundary, per-Run Task projection updates, product evaluator policy, Runtime
ownership, HTTP/UI and live providers. SQLite transaction tests do not establish
power-loss durability.
