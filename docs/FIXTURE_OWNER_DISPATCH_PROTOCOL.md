# Installed fixture owner dispatch protocol

Status: independently accepted e4c3c decision on 2026-10-28, baseline develop
`4a9bb6b`. This is the third and last [e4c3 integration gate](FIXTURE_DISPATCH_INTEGRATION_SEQUENCE.md).
Implementation additionally requires the accepted e4c3b
[owned visit](FIXTURE_OWNED_VISIT_PROTOCOL.md) implementation. It changes the
accepted [e4c2 owner](FIXTURE_OWNER_PROCESS.md) only where stated below. No
restart with retained history, takeover, reconciliation, Task cancellation,
operator command, live provider or product Role is added. e4d remains the
whole-path acceptance.

## Current code

The installed child (`runtime/fixture_owner.py`) is fully synchronous: a
`time.sleep` polling loop over the control journal, with SIGTERM/SIGINT setting
a one-way flag. In RUNNING it only processes commands. The START and READY
guards refuse any retained intent or observation (`_empty_dispatch_journal`).
STOP commits BEGIN_STOP, then CONFIRM_STOP within 5.0 seconds of BEGIN_STOP;
exceeding that budget, a signal or any escaping exception attempts
REQUIRE_RECOVERY and exits, releasing the lease last. No source creates
dispatch intents from submissions, calls the binder, the visit or the audit.

## Decision summary

1. Single-generation dispatch. The empty-journal START/READY gate stays exactly
   as accepted. A Runtime whose journal holds any intent or observation cannot
   START again. Within one generation the owner dispatches only its own
   originals. Restart with retained history and abandoned-generation handling
   move to a new gate, e4c4, sequenced before e4d (see Sequencing amendment).
2. One dispatch lane. After READY the owner runs at most one dispatch worker
   thread at a time. The worker mints or reuses the original, binds it and runs
   one e4c3b visit in its own event loop. The owner loop stays synchronous.
3. STOP, signal and failure close admission and drain the lane completely
   before CONFIRM_STOP, REQUIRE_RECOVERY or lease release. No deadline
   abandons a running worker.
4. Discovery rescans the submission catalog each idle cycle with an in-memory
   ledger; a cursor is never consumption, and nothing is skipped permanently
   except by the explicit parking rules below.

## Sequencing amendment

The accepted e4c2 protocol says e4c3 must replace the empty-journal gate with
accepted execution/recovery integration before dispatch is enabled, and the
integration sequence and the mode protocol place conservative restart and an
abandoned-generation protocol inside e4c. This decision splits that work:

- e4c3c enables dispatch while keeping the gate. That is strictly more
  conservative than any replacement: no generation can start over retained
  history it has not audited. It supersedes the e4c2 replacement sentence for
  e4c3c only.
- A new gate e4c4, "retained-history restart and abandoned-generation
  recovery", owns replacing the gate: closure-audited START over retained
  originals, the treatment of parked and unresolved originals, and fixture
  recovery of a crashed nonterminal owner. It needs its own protocol after
  accepted e4c3c implementation.
- e4d whole-path acceptance requires accepted e4c4. Until then, a fixture
  Runtime that has dispatched cannot START again, and a crashed owner blocks
  every later START.

Within one generation, parking (below) is the explicit exception to "discovery
must revisit unresolved originals": a parked original stays unresolved and
retained, and only e4c4 may revisit it.

## Components

Add runtime/fixture_dispatch_lane.py with one private-by-convention class,
`FixtureDispatchLane`, imported only by runtime/fixture_owner.py; no package
export. It owns: the e4c3b FixtureDispatchAdmission built from the owner's
resources, its retained Runtime lease, its identity and a `control_lock`; the
in-memory ledger; and at most one worker thread with a result slot.

Changes to runtime/fixture_owner.py are limited to:

- create one `threading.Lock` as `control_lock` at candidate construction and
  hold it around each individual control-store call the owner makes (head,
  command, list, receipt reads and `apply`), never across a sleep or retry;
- construct the lane after READY commits, with the START command ID from argv;
- one lane `step()` call per RUNNING loop iteration, before the bounded sleep;
- the STOP, signal and failure paths below;
- a private test-only constructor keyword on `_OwnerCandidate` carrying fake
  `scenario` and `execution_gate` for the lane. It is unreachable from `main()`,
  argv or the controller; the installed child always uses scenario SUCCESS and
  no gate.

## Lane step

`step()` never raises into the owner loop; any unexpected lane error is
recorded and closes admission (see Failure). Per call:

1. If a worker has finished, join it, read its result and update the ledger.
2. If a worker is still running, return.
3. If the admission is closed, return.
4. If less than 1 second has passed since the previous scan, return.
5. Otherwise run one discovery scan and, if it selects a submission, start one
   worker for it and return.

## Discovery

A scan pages `resources.submissions.list_submissions(limit=64, cursor=...)`
from the start, in ascending sequence, at most 16 pages (the catalog cap is
1024). For each summary, in order, skip ledger entries RESOLVED or PARKED and
entries whose retry is not yet due; otherwise read
`intents.get_submission_intent(submission_id)`:

- an original whose owner_identity is not this owner: PARKED as foreign; it is
  not visited and continues to block any later START;
- an original owned by this owner: select it for a revisit;
- no original: select the submission for minting.

The first selected submission ends the scan. Each scan sees new submissions
and unresolved originals again; the ledger, not the cursor, records progress.

Discovery runs in the owner thread. StorageUnavailable (busy or locked) from
any discovery read ends that scan with no selection, no ledger change and no
admission close; external submission and intent writers make this routine.
Corruption, unsupported format, resource identity and every other error from
discovery is a lane failure (see Signal and failure).

## Worker

The worker runs entirely in its thread; the owner never releases the Runtime
lease while it is alive. In order:

1. Pre-bind admission: `admission.check()` must return a head and the history
   predicate of the e4c3b boundary 1 must pass for this owner's START (read
   under `control_lock`). Refusal ends the worker as NOT_ADMITTED; nothing is
   prepared or written.
2. Mint, only when no original exists. Immediately before preparing, require
   `admission.closed` to be false (else NOT_ADMITTED). Enter
   `resources.preparer.prepare(submission_id)`, read and revalidate its result
   and spec, exit the context. Build FixtureDispatchIntent with
   - intent_id `intent-` plus the first 40 hex characters of SHA-256 over the
     ID JSON `{"encoding": "agent-harness-fixture-intent-id-v1",
     "generation": ..., "runtime_id": ..., "submission_id": ...}`;
   - owner_identity this owner; control_revision the step 1 head revision;
     start_command_id this owner's START; requested_at one aware UTC sample;
   - submission_receipt, spec_sha256, history_sha256,
     prepared_project_revision, snapshot_id and relative_task_root from the
     preparation result (`result.receipt` and the matching fields), exactly as
     the binder compares them.
   A crash or failure after registration is recovered by the next scan finding
   the retained original, never by minting another.
3. Observation ID: `obs-` plus the first 40 hex characters of SHA-256 over the
   ID JSON `{"attempt": n, "encoding":
   "agent-harness-fixture-observation-id-v1", "generation": ...,
   "intent_id": ...}`. Start n at the number of retained observations for the
   intent; while `observations.get_observation(id)` finds a row, increase n
   (at most 64 times, then the outcome is a counted error).
4. Bind: immediately before binding, require `admission.closed` to be false
   (else NOT_ADMITTED). Enter `resources.binder.bind(intent,
   fixture_test_only=True)` with the minted or retained original. Inside it,
   run the e4c3b visit (`resources=resources, admission=admission`, the fixed
   scenario and gate) on an event loop the worker creates and owns, then exit
   the binding context.
5. Event loop: do not use `asyncio.run`, whose default-executor shutdown stops
   waiting after a fixed timeout and can leave offloaded threads running. The
   worker creates a loop with its own ThreadPoolExecutor as default executor,
   runs the visit to completion, shuts down async generators, then calls
   `executor.shutdown(wait=True)` with no timeout and closes the loop, all
   before returning.
6. Catch every Exception; a joined worker that left no result (for example
   after a BaseException) is a recorded lane failure. Return only a sanitized outcome: the visit status
   and audit support on return, or the exception class and whether the
   attempt registered an intent or an observation (known from the store reads
   in steps 2 and 3 and a final `get_observation(id)`).

ID JSON is `json.dumps(..., sort_keys=True, separators=(",", ":"),
ensure_ascii=True)` encoded as UTF-8; generation is the owner generation
integer.

Lock order is Runtime (held by the owner for the process lifetime) ->
preparation lease (preparer or binder) -> runner -> bridge. The worker never
prepares while bound, never binds two originals and never holds a preparation
lease outside its own context managers.

## Ledger and retry rules

The ledger maps submission_id to state, attempt counts and next-due loop time.

| Worker outcome | Ledger effect | Counts |
| --- | --- | --- |
| CLOSED with JOURNAL_CLOSURE support | RESOLVED | - |
| WAITING_RECONCILIATION | PARKED (unresolved; never revisited) | - |
| CANCELLED_BEFORE_DISPATCH | PARKED (only reachable after admission closed) | - |
| DispatchIntentStoreFull or DispatchObservationStoreFull | PARKED | - |
| BUSY observation | retry, due after 1 s | yes |
| Any error after the attempt registered an intent or an observation | retry, due after 1 s | yes |
| Any visit Conflict, binding or preparation error, ID exhaustion | retry, due after 1 s | yes |
| NOT_ADMITTED, FixturePreparationBusy or StorageUnavailable before any write by this attempt | retry, due after 1 s | no |

A submission parks on its fifth counted outcome in a generation. Uncounted
outcomes wrote nothing and only wait for the 1 second backoff; NOT_ADMITTED
with a closed latch never retries because step 3 of the lane returns first.
At most five counted visits register observations, so an intent stays far
below the store's 64. A PARKED or unresolved original is not settled; with the
unchanged START gate it blocks any later START until e4c4. The ledger is in
memory only and never authorizes anything after the process exits.

## STOP

For an eligible own-generation STOP the owner keeps the accepted order and
then drains:

1. BEGIN_STOP as accepted (expired before BEGIN_STOP still leaves the owner
   RUNNING with admission open, as accepted).
2. Immediately after BEGIN_STOP commits, `admission.close()`. The bound STOP
   is also visible to every later admission `check()`. This amends the e4c3b
   text "must call close() when it observes one": closing after BEGIN_STOP
   keeps an expired, never-bound STOP from permanently latching a RUNNING
   owner, as the accepted e4c2 expiry rule requires.
3. Drain: join the worker with no deadline, polling `join(0.05)` so signal
   flags are still recorded. During drain the owner starts no worker, issues
   no new control operation except `_check_boundary` reads, and lets neither
   repeated signals nor further STOP commands shorten the drain.
4. CONFIRM_STOP with the existing 5.0 second settlement budget, measured from
   drain completion instead of from BEGIN_STOP. The accepted late confirmation
   of a retained eligible BEGIN_STOP proof remains valid. If a signal arrived
   during drain, the accepted confirm guard refuses, and the owner takes the
   accepted REQUIRE_RECOVERY path with the STOP outcome unresolved; it never
   confirms STOPPED over a pending signal.

The controller's synchronous STOP wait may therefore return TIMED_OUT while the
owner drains; a later inspect shows the committed result. This amends the e4c2
budget origin only; it never claims STOPPED before the drain ends.

## Signal and failure

A pending signal, a failed `_check_boundary`, an owner identity or state change
observed by the loop, any exception escaping the owner loop, and a recorded
unexpected lane error all take the same path: `admission.close()`, drain the
worker as in STOP step 3, then the accepted REQUIRE_RECOVERY attempt where it
applies today, then exit and release the lease last. Every return path of
`_run_owned`, `_run_locked` and `_run` drains the lane first; `_run` ensures
this in its `finally` before `lease.close()`. A noncooperative worker holds the
owner, its lease and the process indefinitely; no signal escalation, deadline,
detach or hard termination is introduced. SIGKILL or a crash leaves retained
history and a nonterminal owner; later START candidates exit without claiming,
as today.

## Accepted consequences

- A fixture Runtime dispatches in one generation only. After STOP, START is
  refused while any intent or observation is retained.
- The e4c3b consequences apply: a STOP or failed admission after
  mark_dispatched closes that Task CANCELLED through the genuine fake receipt.
- STOP latency includes the active visit's drain; the operator's STOP call can
  time out while the owner is still correctly draining.
- Control-store writers in other processes (for example command registration)
  can still make a boundary 2 or 3 read BUSY; only the owner's own calls are
  serialized by `control_lock`. Binder, bound validation and audit history
  reads are not under `control_lock`, so the owner's own writes can make them
  BUSY too; before the runner that costs an uncounted or counted retry, after
  the runner a counted retry whose revisit relies on runner re-entry.
- Until e4c4, a crashed owner leaves a nonterminal owner record, and every
  later START candidate exits without claiming; the START command is never
  claimed.

## Errors and compatibility

No new public error, export, schema, database format, dependency, operator
command or controller API. The installed child's argv, environment, isolation,
resource fingerprint and lease handling are unchanged. Existing e4c2 behavior
is unchanged for Runtimes without submissions, except that the owner now holds
`control_lock` around its own control calls.

## Required implementation evidence

- Installed child end to end, outside the source tree with exact locked pins:
  register submissions, START, automatic mint/bind/visit, CLOSED observations
  with JOURNAL_CLOSURE audits at Project revisions 1 and 2, STOP to STOPPED,
  then START refused because history is retained.
- Several submissions processed one at a time in catalog order; a submission
  registered while RUNNING is discovered by a later scan.
- STOP while a visit is blocked in the adapter (test seam gate) and while it is
  blocked before mark: admission closed after BEGIN_STOP, CANCELLED receipt or
  CANCELLED_BEFORE_DISPATCH respectively, CONFIRM_STOP only after the worker
  ends, lease released last, controller wait honest.
- Signal and injected `_check_boundary` failure during a blocked visit: drain,
  then REQUIRE_RECOVERY, then lease release; no worker thread alive at exit.
- Crash windows: kill after intent registration and before visit, and after
  runner return before observation registration; a later START is never
  claimed (the candidate exits without claiming) and retained facts are
  unchanged.
- Discovery under a held external submission or intent write lock: no
  selection, no ledger change, owner stays RUNNING; a later scan proceeds.
- Retry accounting: uncounted NOT_ADMITTED/preparation-BUSY outcomes never
  park; counted outcomes park on the fifth; an existing observation_id
  advances n before the visit.
- Worker event loop: after a visit whose offloaded call outlasts the visit
  body, no executor thread is alive when the worker returns.
- Admission closed between pre-bind check and mint or bind: nothing prepared,
  registered or bound.
- Foreign original (registered externally while RUNNING) parked, not visited.
- Retry and parking: a rival holding the runner lock throughout yields
  uncounted FixturePreparationBusy retries that never park; a counted BUSY
  observation (rival lock taken after binding) parks at the limit;
  preparation failure parked; WAITING_RECONCILIATION parked without a second
  adapter call; observation_id conflict advances the attempt.
- `control_lock`: owner writes during boundary 2 and 3 checks do not produce
  BUSY (instrumented interleaving, not timing).
- No change to e4c2 behavior without submissions: the full accepted owner test
  module passes unchanged.
- Focused/frozen full tests, locked sync/Ruff, standard and clean mypy,
  wheel/sdist, preservation and structural checks, and independent
  process/lifetime/authority acceptance.

This protocol-only batch needs structural/source checks and independent
decision review. It claims no implementation or new application test.
