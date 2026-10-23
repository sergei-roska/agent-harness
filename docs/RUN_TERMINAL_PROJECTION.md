# Terminal Run projection

Status: M1-04i implemented on branch `feat/run-terminal-projection`; pending
independent acceptance. The reviewed design is
[RUN_TERMINAL_PROJECTION_DESIGN.md](RUN_TERMINAL_PROJECTION_DESIGN.md); this
document records what the code does. It is local, provider-neutral coordination
of three existing stores through their read ports plus one execution-store
write. It does not change the Task journal, complete or accept a Task, call a
provider, own a process, or expose HTTP/UI behavior. No accepted product Role
or live model is involved. Task closure (M1-04j) is separate and not
implemented.

## API

Module `agent_harness.core.run_projection`, exported from `agent_harness.core`:

```python
project_terminal_run(scope, *, execution_store, invocation_history,
    task_store) -> RunTerminalProjection
```

`RunTerminalProjection` is a frozen schema-v1 model: `scope`, `status`
(`PROJECTED`, `ALREADY_PROJECTED` or `NEEDS_RECONCILIATION`), `run_state` (the
terminal Run state for the first two, `None` for `NEEDS_RECONCILIATION`),
`run_storage_revision` (written or observed) and `receipt_fingerprint` (the
retained invocation receipt fingerprint used; `None` only for a DISPATCHED
invocation that has no receipt). Errors: `RunProjectionError` base,
`RunProjectionIneligible` (stored state does not permit projection),
`RunProjectionInconsistentEvidence` (retained evidence contradicts the stored
Run or itself) and `RunProjectionConflict` (a compare-and-swap was lost; the
store error is chained as `__cause__`). Existing `StorageCorruptionError` and
caller `TypeError`/`ValueError` keep their meaning. The Task store is used only
through `get_task`; the journal is never written. No clock is read: every new
timestamp comes from the retained receipt or is `max()` of loaded timestamps.

`NEEDS_RECONCILIATION` and `ALREADY_PROJECTED` are results, not errors; ineligible
state and inconsistent evidence are raised. No outcome other than `PROJECTED`
writes anything.

## Check order and rules

Evaluated on the loaded Run head, again on the exact head that becomes the CAS
base (the M1-04h F1 rule), in this order:

1. Shape: exactly one Step and one Attempt, otherwise ineligible. Missing Run,
   missing or mismatched invocation are ineligible or `StorageCorruptionError`.
2. Fixed point: if the invocation is RECEIVED, `checkpoint_ref` is set and the
   Run is terminal, the target is derived from the head and the same receipt;
   if it equals the head the result is `ALREADY_PROJECTED`, before any Task
   check, so an exact re-invocation stays a no-op after the Task head moves.
3. Invocation phase before checkpoint: PLANNED is ineligible; DISPATCHED (or
   no receipt) is `NEEDS_RECONCILIATION`; then a missing `checkpoint_ref` is
   ineligible.
4. Not yet terminal: Run, Step and Attempt nonterminal (Attempt PENDING or
   RUNNING), else inconsistent evidence.
5. Publication complete (B1): the Task head exists, selects this Run and is
   RUNNING, WAITING_FOR_QUOTA, WAITING_FOR_APPROVAL or RECOVERING, and every
   ArtifactRecord in the Run is referenced by it in either category. An
   undeclared Run artifact (a publisher that exited between its Run and Task
   commits) keeps the Run ineligible until that publication is re-invoked.
   This keeps projection from closing the Run to publication and stranding the
   reference.
6. Known outcome and settled effects (B2) are `NEEDS_RECONCILIATION` when the
   exchange has no result, the outcome is UNKNOWN, `process_terminated` is not
   `True`, effects are UNKNOWN, any response action is not SUCCEEDED, FAILED
   or CANCELLED, or effects are PARTIAL without a SUCCEEDED action record.
7. Effects consistency (inconsistent evidence): effects NONE with a SUCCEEDED
   action; effects COMPLETE without a SUCCEEDED record for every planned action.
8. Response actions (N1, inconsistent evidence, raised before any model
   construction): each record exists in the bundle with an identical intent;
   its `dispatched_at` and `finished_at` are not before the bundle action
   `created_at`, not before `result.started_at` and not after
   `result.observed_at` or `result.finished_at`.
9. Published evidence (ineligible): every `result.artifacts` reference and
   action `result_artifact_ids` entry is an ArtifactRecord already in this Run
   bundle with the exact scope. Publish first.
10. Chronology (inconsistent evidence): an Attempt `started_at` that is set must
    equal `result.started_at` (a RUNNING Attempt with another value is
    inconsistent); `result.started_at` and `result.finished_at` are not before
    the Attempt `created_at`; `result.finished_at` is not before the Attempt
    `started_at`. Response action times are bounded directly against the source
    timestamps in rule 8, including `result.finished_at`, so no Action can
    dispatch or finish after its Attempt, Step and Run; the bundle validator
    cannot catch this because the projector raises the Attempt `updated_at` to
    the maximum of the action updates itself.

Any contract validation failure while building the target is converted to
`RunProjectionInconsistentEvidence`; a raw validation error never escapes.

## Mapping and write

Only these fields change; the implementation verifies the diff before writing.

- Attempt: `outcome = result.outcome`, `started_at = result.started_at`,
  `finished_at = result.finished_at`, `updated_at = max(updated_at,
  finished_at, every projected action updated_at)`.
- Actions present in the response take its `outcome`, `dispatched_at`,
  `finished_at` and `result_artifact_ids`; `created_at` stays and `updated_at`
  is the maximum. An action that already holds different facts is inconsistent
  evidence. Planned actions absent from the response stay PLANNED.
- Step: COMPLETED, FAILED or CANCELLED for SUCCEEDED, FAILED or CANCELLED;
  `finished_at` is the Attempt's; `updated_at` is the maximum.
- Run: the same terminal state; `finished_at` is the Step's; `updated_at` is
  the maximum. `checkpoint_ref`, the snapshot and artifacts stay identical.
- Per-Run Task projection: only `updated_at = max(updated_at, Run.updated_at)`.

Run COMPLETED means the provider execution finished successfully, not that the
Task is complete or accepted. A VERIFIED_QUOTA or any other provider error maps
to Run FAILED; this slice does not model quota waiting or retry, and later work
must not assume a failed Run can resume.

The single write uses `expected_revision` equal to the checked head and the
write ID `pr.` plus lowercase unpadded base32 SHA-256 over an encoding tag, the
scope, the expected revision and the complete requested bundle. An exact
concurrent projector therefore replays the original receipt; a lost race is a
`RunProjectionConflict` (re-invocation re-checks the new head). There is no lock
and no internal retry. Applying the projection to its own result is a fixed
point because every derived timestamp is a `max()` and the action merge is
idempotent, which is how `ALREADY_PROJECTED` is detected.

Closure-path order: bridge, retained receipt and checkpoint projection;
result publication, evaluation and report publication; terminal Run
projection; (later) Task terminalization. Publication refuses a terminal Run,
so a caller that projects first cannot publish afterwards; that is an ordering
error reported as ineligibility, not repaired. After projection, re-running the
offline driver for the same plan makes no adapter call and no Run write, and
the Task journal reads and exact replays still pass because the journal does not
bind Run business state.

## Evidence

`uv run --locked pytest -q tests/unit/test_run_terminal_projection.py` uses real
disposable SQLite configuration, execution, invocation, Task and artifact
stores, the offline bridge with the fake adapter and hand-built contract-valid
receipts. It covers: exact mapping for fake SUCCESS, policy-denied FAILED,
CANCELLATION, AUTHENTICATION, VERIFIED_QUOTA, TRANSIENT_FAILURE and TIMEOUT
outcomes with unchanged non-projected fields and derived timestamps;
`NEEDS_RECONCILIATION` for ten unsettled shapes plus a DISPATCHED invocation
with and without a checkpoint and the fake UNKNOWN_OUTCOME; inconsistent
evidence and ineligible states, each with database file digests and row counts
unchanged; the N1 typed error; the ALREADY_PROJECTED fixed point, also after the
Task head moves and with an unusable Task store; the B1 recovery in process and
with a publisher child process that exits after its Run commit; lost CAS
races against a publisher write (cause chained), a publisher between the two
checks and a projector between a publisher's check and write, and two projectors
with one base replaying one write ID, in process and as two real processes;
child-process exit immediately before and after the real Run commit followed by
re-invocation; both orders of a projector-versus-publisher process race; and the
full path bridge, publication, evaluation, report publication, projection,
driver replay with zero adapter calls and no Run write, Task journal reads and
exact replay, with the Task still RUNNING. The crash and concurrency helper is
`tests/run_projection_crash_worker.py`.

## Limits

Cross-store atomicity is not claimed; the fixed order and idempotent
re-invocation are the recovery mechanism. Not implemented: Task terminal
states or acceptance, UNKNOWN-outcome reconciliation, retries or new Attempts,
multi-Step or multi-Attempt Runs, quota waiting, approval handling, report
authority, Runtime ownership, HTTP/UI and live providers. SQLite transaction
tests do not establish power-loss durability or exactly-once external effects.
