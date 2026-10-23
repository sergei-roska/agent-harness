# M1-04i terminal Run projection design

Status: lead design, approved in round 2 of independent decision review (B1,
B2 and non-blocking N1-N5 resolved below). Implemented and independently
accepted in source commits `a07a547` and `bbbe916`; see
[Terminal Run Projection](RUN_TERMINAL_PROJECTION.md).
This slice projects already-retained provider outcomes into Run business
records. It does not change the Task journal, complete or accept a Task, call
a provider, own a process, or expose HTTP/UI behavior. No accepted product
Role or live model is involved.

## Goal and sequence

Today the offline bridge projects only `run.checkpoint_ref`; Attempt, Action,
Step and Run business states stay as prepared. Task closure (next slice,
M1-04j) must pin an exact terminal Run revision. This slice provides that
revision by projecting the complete retained invocation receipt into the Run
bundle with one CAS write.

Closure-path order for a fixture Task, fixed by this design:

1. bridge dispatch, retained receipt, checkpoint projection (M1-04c);
2. result publication, evaluation, report publication (M1-04e, M1-04h);
3. terminal Run projection (this slice);
4. Task terminalization in the journal (M1-04j, separate design).

Publication refuses a terminal Run, so all evidence for a Run is published
before step 3. A caller that projects first cannot publish afterwards; that is
an ordering error surfaced as ineligibility, not repaired.

No new database, schema, durable format or dependency is introduced. Existing
store protocols and formats are unchanged.

## Public API

New core module `agent_harness/core/run_projection.py`, exported from
`agent_harness.core`. Names may improve during implementation; semantics may
not.

- `project_terminal_run(scope, *, execution_store, invocation_history,
  task_store) -> RunTerminalProjection`. The Task store is used only through
  `get_task`; projection never writes the journal.
- `RunTerminalProjection`: frozen schema-v1 model with the scope, `status`
  (`PROJECTED`, `ALREADY_PROJECTED` or `NEEDS_RECONCILIATION`), the resulting
  Run state when projected, the Run storage revision observed or written, and
  the retained invocation receipt fingerprint used.
- Typed errors: a portable base with distinct ineligible-state and
  inconsistent-evidence subclasses; lost CAS races are a conflict with the
  cause chained. Existing storage errors keep their meaning.

No clock is read; every new timestamp is taken from the retained receipt or
derived with max() from loaded state.

## Eligibility

Checked before the write and again on the exact `StoredExecutionBundle` whose
revision becomes `expected_revision` (the M1-04h F1 rule). An ineligible
request writes nothing.

Check order (round-2 review): first the `ALREADY_PROJECTED` fixed point from
the Run head and the retained receipt, before any Task-head check, so an
exact re-invocation stays a no-op after M1-04j later makes the Task terminal;
then the invocation phase before `run.checkpoint_ref`, so a DISPATCHED
invocation (which normally has no checkpoint yet) reports
`NEEDS_RECONCILIATION` rather than a missing-checkpoint ineligibility; then
the remaining rules.

- Shape: the Run has exactly one Step and exactly one Attempt (the offline
  bridge supports one Attempt; multi-Step or multi-Attempt Runs are
  unsupported). The Attempt belongs to that Step.
- Settled: the Attempt's invocation (via
  `ProviderInvocationHistory.get_invocation_for_attempt`) is RECEIVED and
  `run.checkpoint_ref` is non-null. Same one-Attempt constraint as M1-04h.
  A missing or PLANNED invocation, or a missing checkpoint projection, is
  ineligible. A DISPATCHED invocation without a receipt returns
  `NEEDS_RECONCILIATION`, matching the bridge's own observation (N4).
- Not yet terminal: Run, Step and Attempt are nonterminal, unless the bundle
  already equals the exact projection target (then `ALREADY_PROJECTED`, no
  write). Any other terminal state is inconsistent evidence. The Attempt is
  PENDING, or RUNNING with a `started_at` equal to `result.started_at`; a
  RUNNING Attempt with any other `started_at` is inconsistent evidence (N2).
- Publication complete (B1): the Task journal head for the scope's
  Project/Task exists, its `current_run` equals the scope and its state is
  RUNNING, WAITING_FOR_QUOTA, WAITING_FOR_APPROVAL or RECOVERING. Every
  ArtifactRecord in the Run bundle is referenced by that head, in either
  category, by its exact `ArtifactReference`. An undeclared Run artifact
  (for example after a publisher crashed between its Run and Task commits)
  makes the Run ineligible until that publication is re-invoked and
  completes. Without this rule, projection would close the Run to
  publication and strand the reference permanently, breaking the M1-04h
  re-invocation guarantee. The Run CAS fences a publisher Run write that
  commits after this check; the projector then re-checks and refuses.
- Known outcome and settled effects (B2): the receipt exchange has a result
  with outcome SUCCEEDED, FAILED or CANCELLED, `process_terminated is True`,
  `effects` other than UNKNOWN, and every response action record is
  SUCCEEDED, FAILED or CANCELLED. Otherwise the result is
  `NEEDS_RECONCILIATION` with no write: a missing result (incomplete
  exchange), an UNKNOWN outcome, `process_terminated` None or False, UNKNOWN
  effects, any UNKNOWN or non-terminal action, or PARTIAL effects without at
  least one SUCCEEDED action record (effects not accounted for by retained
  action facts). Absence is never treated as proof that no effect occurred.
- Effects consistency (B2), inconsistent evidence when violated: `effects`
  NONE has no SUCCEEDED action record; `effects` COMPLETE has a SUCCEEDED
  response record for every planned action of the invocation (vacuously
  true with no planned actions). These match the fake's semantics.
- Response actions (N1): each response record's `action_id` exists in the
  bundle with an identical intent; its `dispatched_at` and `finished_at`,
  when present, are not before the bundle record's `created_at`, not before
  `result.started_at` when present, not after `result.finished_at` when
  present, and not after `result.observed_at`.
  Violations are the typed inconsistent-evidence error, raised before any
  model construction could fail with a raw validation error.
- Published evidence: every `result.artifacts` reference and every response
  action `result_artifact_ids` entry resolves to an ArtifactRecord already in
  this Run bundle with the exact scope (and therefore, by the rule above, is
  declared by the Task). Unpublished provider-declared artifacts make the Run
  ineligible (publish first).
- Chronology: `result.started_at`, when present, is not before the Attempt's
  `created_at`; `result.finished_at` is not before the Attempt's
  `created_at` or `started_at`; each response action record fits within the
  projected Attempt. Violations are inconsistent evidence, not clamped.

## Projection mapping

Only the fields below change; everything else in the bundle, including the
snapshot, artifacts, approvals, `checkpoint_ref` and the per-Run Task
projection's state and references, stays identical. The implementation
verifies this diff before writing, in the style of the bridge's
checkpoint-only check.

- Attempt: `outcome = result.outcome`; `started_at = result.started_at`
  (unchanged if already set and equal; a different value is inconsistent);
  `finished_at = result.finished_at`; `updated_at = max(updated_at,
  finished_at, every projected action updated_at)`.
- Actions: for each response record, the bundle record with the same intent
  takes the response `outcome`, `dispatched_at`, `finished_at` and
  `result_artifact_ids`; its `created_at` stays; `updated_at = max(bundle
  updated_at, response updated_at)`. Planned actions absent from the response
  stay PLANNED. This is safe only because the eligibility rules above require
  a terminated process and known, consistent effects; no CANCELLED fact is
  fabricated.
- Step: state COMPLETED, FAILED or CANCELLED for result outcome SUCCEEDED,
  FAILED or CANCELLED; `finished_at = Attempt.finished_at`; `updated_at =
  max(updated_at, Attempt.updated_at)`.
- Run: the same terminal state as the Step; `finished_at = Step.finished_at`;
  `updated_at = max(updated_at, Step.updated_at)`.
- Per-Run Task projection: `updated_at = max(updated_at, Run.updated_at)`
  only, so the bundle invariant holds.

Run COMPLETED means the execution finished with a successful provider result.
It is not Task completion or acceptance; only the journal (M1-04j) decides
that. Explicit decision (N5): a VERIFIED_QUOTA or other provider error maps
to Run FAILED in this slice. That forecloses WAITING_FOR_QUOTA on this Run;
quota waiting, retry in a new Attempt and multi-Run Tasks are later work and
must not assume a failed Run can resume.

## Write and recovery

One CAS write on the exact checked base, with a content-addressed write ID
(prefix of at most eight characters plus base32 SHA-256 over the encoding
tag, scope, expected revision and complete requested bundle). Re-invocation
after a crash or lost race either replays, finds the exact target
(`ALREADY_PROJECTED`), or re-checks a new base. There is no internal retry
and no lock; the CAS on the checked revision is the fence against a
concurrent publisher or bridge write.

`ALREADY_PROJECTED` is detected by recomputing the target from the current
head and the same retained receipt and comparing it with that head (N3).
This works because every derived timestamp is a max() and the action merge
is idempotent, so applying the projection to its own result is a fixed
point. The implementation must not compare against a target derived from an
earlier base revision.

After projection, re-running the offline driver for the same plan remains a
no-op (no adapter call, no Run write), and the Task journal's reads and exact
replays remain valid because the journal does not bind Run business state.

## Acceptance

Focused tests with real disposable SQLite configuration, execution,
invocation and Task stores and the offline bridge with the fake adapter:

- mapping for SUCCEEDED, FAILED (including a policy-denied action) and
  CANCELLED fake outcomes: exact Attempt/Action/Step/Run values, unchanged
  non-projected fields, derived timestamps;
- `NEEDS_RECONCILIATION` without writes for an incomplete exchange, an
  UNKNOWN result, an UNKNOWN action, a DISPATCHED invocation, and
  hand-built contract-valid receipts with FAILED plus UNKNOWN effects,
  `process_terminated` None or False, and PARTIAL effects without a
  SUCCEEDED action;
- inconsistent evidence without writes: NONE effects with a SUCCEEDED
  action, COMPLETE effects with a missing or non-SUCCEEDED planned action, a
  response action timestamp before the bundle action `created_at` (typed
  error, not a raw validation error), a response action dispatched or
  finished after `result.finished_at` (implementation review), a response
  action absent from the bundle, a RUNNING Attempt whose `started_at`
  differs, terminal states that differ from the target, and chronology
  violations;
- ineligibility without writes (database bytes and row counts unchanged):
  missing Run, multi-Step, multi-Attempt, PLANNED or missing invocation,
  missing checkpoint projection, missing Task head or other `current_run`,
  a Run artifact not declared by the Task, unpublished provider-declared or
  action-result artifacts;
- B1 recovery: a publisher child exits after its Run commit; projection is
  ineligible; publication re-invocation completes; projection then
  succeeds;
- idempotency: exact re-invocation returns `ALREADY_PROJECTED`, also after
  the Task head moves (for example to WAITING_FOR_QUOTA) post-projection;
  child exit
  immediately before and after the actual commit followed by successful
  re-invocation;
- races: two projectors (identical write ID replays); projector versus
  M1-04h publisher in both orders (CAS loser re-checks; a publisher after
  projection is refused as terminal);
- integration: bridge, result publication, evaluation, report publication,
  projection; driver replay afterwards makes zero adapter calls and no Run
  write; Task journal current/historical reads and exact replay still pass;
  the Task stays RUNNING.

Required: locked sync, focused and full pytest, Ruff lint/format, strict
mypy, wheel/sdist, diff/ASCII/local-link checks, a source-external
installed-wheel projection smoke and independent review.

## Exclusions

Task journal changes or any Task terminal state, UNKNOWN-outcome
reconciliation, retries or new Attempts, multi-Step Runs, quota waiting,
approval handling, report authority, Runtime ownership, HTTP/UI and live
providers. Cross-store atomicity is not claimed.
