# Fixture retained-history restart and abandoned-owner recovery

Status: independently accepted e4c4 decision on 2026-10-29, baseline develop `18bc171`. The accepted
[e4c3c implementation](FIXTURE_OWNER_DISPATCH.md) is its prerequisite.
Independent decision review approved the exact protocol; implementation remains open.
e4d whole-path acceptance still follows e4c4.

## Outcome and limits

Permit a new fixture owner generation when every retained original has a
journal-verified terminal Task bound to its exact original spec. Also permit
reconciliation of an absent prior owner before claiming that new generation.
Never execute a prior-generation original, mint a replacement, infer a result
from an observation alone, or replay an uncertain invocation.

Unresolved originals continue to block START. This includes missing Task files,
nonterminal Tasks, never-dispatched attached Runs and DISPATCHED-without-receipt
invocations. General Task cancellation and settlement of these cases remain
M1-05f or a later explicitly reviewed reconciliation change. Recovery here
means auditing settled work and reconciling control ownership, not converting
an unknown effect into success or cancellation.

No new durable format, public schema/export, dependency, command, controller
method, launch argument, signal escalation or live provider is introduced.
EMPTY_OWNER_ONLY is unchanged. Direct fixture START is the explicit request
that authorizes its candidate to reconcile the previous absent fixture owner.

## Existing mechanisms

- `FixtureOwnerController.start` already retains an immutable START and launches
  the isolated candidate. The candidate acquires the Runtime lease before any
  owner mutation. Current START/READY guards reject all intent/report history.
- `RecoverAbandoned` already records a distinct observer process, the expected
  previous identity and a terminal or RECOVERY_REQUIRED state. The backend
  marks active old commands UNKNOWN, clears active bindings for terminal
  recovery, and sets `recovery_only`. `ClaimStart` already permits that fence
  when the previous owner is terminal, then clears it for the new generation.
- Binder reads exact retained originals and historical START facts, and
  retains the accepted preparation lease. Historical binding does not require
  the original owner to remain current. Existing Task resources open only
  existing business stores. Task reads independently verify retained closure
  against exact Run, invocation and report bytes.
- Observation audit independently checks spec/configuration/history and exact
  retained revisions. A report is a caller claim; it is not itself settlement.

## History assessment API

Add direct-module `runtime/fixture_restart.py`, imported only by fixture_owner.
Use ordinary internal frozen dataclasses, not new persisted/Pydantic schemas.
Define `assess_fixture_restart(resources, lease, *, fixture_test_only=False)`
returning a `FixtureRestartAssessment` containing Runtime ID, exact intent and
observation watermarks, sorted settled submission IDs, and selected exact
Task/Run head revisions per original. The value records observations, not
reusable execution or ownership authority. Reject invalid opt-in, resource or
lease objects before IO. Successful calls require explicitly supplied boolean
True; the default refuses, matching other fixture entry points. Validate the
actual retained lease belongs to the
same root; keep it held for the whole assessment.

Define typed direct-module errors for unresolved retained work and conflicting
facts; propagate storage/resource/preparation errors, including BUSY, rather
than classifying them as empty or settled. No clock, provider, runner, graph
saver, Task/Run write, observation registration or additional Runtime lock is
allowed in this helper.

Assessment is synchronous in the candidate before it starts a lane. It may
enter the accepted binder/preparer context and repeat configuration-only
preparation under its child lease. It must never initialize missing business
stores; use `open_existing_fixture_task_resources`. All context work finishes
before returning or propagating an error. Lock order remains Runtime ->
preparation; no runner/bridge lock is acquired. The candidate must not hold
`control_lock` across assessment, because the binder itself reads control.

### Complete bounded inventory

1. Validate resources and lease. Enumerate all intents and all observations in
   ascending sequence with pages of 64, at most 16 pages each (both existing
   stores cap at 1024). Use one fixed watermark per inventory. A cursor is not
   consumption. Refuse malformed, duplicate or incomplete pagination.
2. Read exact originals by both intent and submission indexes and match each
   summary/receipt and Runtime. Every observation must name the identical
   retained original; orphan or mismatched observations refuse the assessment.
3. For each original, bind that original and validate the bound preparation.
   Open existing Task resources; missing business files mean unresolved work,
   not absence of execution. Read current Task, Task revision 1, current Run,
   Run revision 1 and the exact invocation for the pinned Attempt.
4. Require initial Task equal to `spec.task`, its evaluation-plan pin equal to
   `spec.evaluation_plan.plan_sha256`, and initial Run equal to `spec.run`.
   Current Task immutable inputs and evaluation-plan pin must still match
   spec; its current Run must equal `spec.scope`. Its state must be COMPLETED,
   FAILED or CANCELLED, with independently verified closure. Current Run must
   be exactly the closure-pinned revision, scope and terminal state, use the
   exact spec snapshot and preserve spec Run/Step/Attempt identity pins as in
   the existing observation audit. Invocation must equal `spec.invocation_plan`,
   be RECEIVED, and have the closure's exact receipt fingerprint/Attempt ID.
   No observation is required when these direct journal facts establish
   closure, including a crash after Task closure before report registration.
5. Audit every retained observation for that original through the accepted
   audit API and the same bound resources. Transient historical reports may
   remain CALLER_REPORT_ONLY/SCOPED_REVISIONS; they do not override the current
   independently verified closure. Any audit conflict/missing fact refuses
   startup. The helper does not claim fresh evaluator execution or product
   acceptance; it uses the same JOURNAL_CLOSURE evidence boundary as e4c3b.
6. Validate Task resources, bound handle, Runtime resources and lease again.
   Re-read each current Task/Run head and require the selected revisions to
   remain unchanged. For multiple originals, rebind each original in a final
   pass and perform its head/identity checks within that live context; never
   read an expired handle or omit the final pass. Re-read the inventory heads and require both watermarks
   unchanged; otherwise fail this assessment and retry from the beginning.
   Return only after every context has exited.

No all-store atomic snapshot is claimed. Immutable exact history plus final
revision/watermark/identity rechecks establish checkpointed evidence. A direct
same-UID writer can race a later instruction; existing namespace/independent
store limits remain. Re-run the assessment at the actual control transitions.

## Candidate START and recovery ordering

Amend the e4c3c empty-journal rule only after this implementation is accepted.
The controller API and existing START/STOP deadlines stay unchanged.

1. Acquire the existing Runtime lease, sample own process identity and validate
   resources. Read the exact requested pending unbound START. Expire it using
   the existing path if already expired. Require its target equal to the last
   allocated generation; reject stale requests without recovery side effects.
   This requested new START is distinct from any old bound START/STOP; their
   presence must not cause the current blanket return before recovery.
2. Inspect previous owner process. Only ABSENT or DIFFERENT_IDENTITY permits
   progress, for terminal and nonterminal states alike. MATCH or UNKNOWN
   refuses without recovery or a new claim. Never signal or kill that PID.
3. Perform complete history assessment. Unresolved/conflicting work rejects
   this unbound START with a sanitized reason and leaves the previous owner,
   old commands and all execution facts unchanged. BUSY/resource failure exits
   without rejection, recovery or claim so exact pending START can be retried.
4. If the previous owner is STARTING/RUNNING/STOPPING/RECOVERY_REQUIRED, perform
   `RecoverAbandoned(state="FAILED")` with that exact identity and this
   candidate's actual process identity. Its reason states that the process is
   absent and retained work passed the closure gate, without claiming prior
   STOP succeeded. Old bound commands retain the backend's UNKNOWN outcome.
   Before each CAS attempt: validate lease/resources/process identity, require
   requested START still pending/unbound/unexpired/targeting last generation,
   re-observe previous process as ABSENT/DIFFERENT_IDENTITY, re-assess history,
   and require unchanged prior owner identity. Recovery writes use the existing
   finite error budget. Signal or deadline before recovery prevents that write.
5. A terminal previous owner with `recovery_only=True` may proceed only through
   the same gate; remove the current unconditional fence rejection. A missing
   previous owner with a recovery fence remains an inconsistent refusal.
6. Claim the next generation using existing `ClaimStart`. Its guard repeats
   live process/lease/request/target checks and complete history assessment;
   permits recovery_only only with a terminal previous owner, as the backend
   already does. No old generation is impersonated. A crash between abandoned
   recovery and claim leaves a terminal fenced predecessor that the next exact
   request/candidate can assess again; no extra generation was allocated.
7. READY repeats complete history assessment in place of `_empty_dispatch_journal`.
   After claim the original request is now bound, so use the existing exact
   own-generation START guard and deadline. An assessment failure takes the
   existing drained failure/recovery path; it never acknowledges RUNNING.
8. Start the accepted dispatch lane only after READY. Existing settled foreign
   originals are parked by its unchanged discovery logic and never visited;
   new submissions can execute under this generation. New submissions without
   an original are not unresolved execution facts and do not block restart.

`_mutate` retains CAS retries and finite control budgets. A long assessment may
outlast a command or operation budget: recheck deadline, signal and remaining
budget immediately after assessment and before `apply`. Timeout is not startup
permission. Rejecting incompatible START must use a guard that re-establishes
its exact refusal; do not reuse an earlier unverified reason after facts change.

## Required implementation evidence

- Existing no-history owner behavior preserved; full accepted owner, visit and
  lane tests pass, with retained-history refusal tests updated only where this
  reviewed protocol intentionally changes behavior.
- Installed exact-lock child: execute tasks at Project revisions 1/2, STOP,
  START next generation with retained history, execute a newly submitted Task,
  STOP; no old adapter invocation/intent/report rewritten or duplicated.
- Crash after closure before report: direct journal closure admits restart
  without inventing a runner report; actual prior invocation count unchanged.
- Dead nonterminal owner with no history and with all history settled:
  RECOVER_ABANDONED records a distinct observer, old pending commands UNKNOWN,
  then exactly one new generation; crash after recovery before claim is safe.
- Real crash after intent but before visit and DISPATCHED without receipt:
  START refused, no takeover/invocation/new generation/terminal Task invented.
- Missing/corrupt/wrong-spec stores, orphan report, mismatched fingerprints,
  mutated pins, forged CLOSED claim and nonterminal Task all refuse. Terminal
  FAILED/CANCELLED Tasks with verified closure pass, not only COMPLETED.
- Before claim, BUSY in discovery, binder or closure read causes no
  claim/recovery/rejection; exact pending retry proceeds later. After claim,
  a READY assessment failure follows the existing recovery path in step 7.
  Unresolved work remains visible, never deleted.
- MATCH/UNKNOWN process, held Runtime/preparation lease, expired/stale START,
  signal and identity changes at every recovery/claim/READY boundary refuse.
- Inventory growth, selected Task/Run revision change or path replacement
  during assessment is detected; assessment re-runs for each actual mutation.
- No runner/adapter/Task/Run/observation write occurs in assessment; no old-owner
  acknowledgment is fabricated. Real contexts/leases remain held through IO.
- Frozen focused/full tests, locked sync/Ruff/both mypy modes/build, external
  exact-lock smoke, schemas/exports/formats preservation, ASCII/local-link/diff
  checks and independent process/recovery/authority acceptance.
