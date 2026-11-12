# PRODUCT runner core with the fake adapter and restart recovery (M2-03d3b)

Status: implemented and tested against disposable SQLite stores, a real local git repository and
fakes. M2-03d3a is accepted, and M2-03d3b (restart recovery and quota waits, below) passed
independent review including containment, deduplication and caller-cancellation repairs.
The combined offline verification passed (3140 tests, 12 skipped); see [MASTER_PLAN](MASTER_PLAN.md)
section 103 for the shared evidence and separate live/owner gates. It implements the library-level part of decision R5 of the
accepted [M2 runner design](M2_RUNNER_DESIGN.md) (revision 3) and decision D1, D2, D4 and D8 of the
[M2 integration design](M2_INTEGRATION_DESIGN.md), composing the accepted
[product catalog](PRODUCT_CATALOG.md) (d1), [PRODUCT projection and closure](PRODUCT_CLOSURE.md) (d2),
[task workspaces](TASK_WORKSPACES.md) (M2-03c) and the [live action journal](PROVIDER_INVOCATIONS.md).

It is a set of explicit calls for one PRODUCT Task: submit, run until the review, record the
review, close. There is no daemon, UI or timer here; the Runtime owner will call `run` and
`due_quota_waits`. The provider-neutral core uses injected ports; the separate [Codex composition](CODEX_RUNNER.md)
(d3c) binds its scoped adapter, quota observer and process-boundary implementation. Whole-path
integration uses a fake app-server and disposable scopes. This is not live Task acceptance or
authorization for a model turn. Restart recovery and the quota-wait record are part of M2-03d3b,
see below.

## Files

- `src/agent_harness/core/product_runner.py`: `ProductRunner` (the calls and the main loop).
- `src/agent_harness/core/product_dispatch.py`: generation-scoped split-phase dispatch fence shared
  by request submission and the owner's durable STOP transition.
- `src/agent_harness/core/product_runner_types.py`: settings, ports (`QuotaObserver`,
  `AdapterFactory`), `RunnerOutcome`, errors, eligibility rules.
- `src/agent_harness/core/product_runner_select.py`: Agent selection and the quota gate.
- `src/agent_harness/core/product_runner_rules.py`: instructions, the "not started" result,
  failure classes, limit counts.
- `src/agent_harness/core/product_runner_bundle.py`: the Run bundle edits the runner itself makes
  (including the UNKNOWN close with the copied journal rows and the retirement of an empty Step).
- `src/agent_harness/core/product_runner_waits.py`: the queryable quota-wait records.
- Touched: `core/publication.py` (review report publisher, review carry-through, PRODUCT Attempt
  rule), `state/sqlite_tasks.py` (review head check at write), `contracts/providers.py` (one
  additive error kind).

## Calls

| Call | Does |
| --- | --- |
| `submit(task_id, goal, acceptance_criteria, snapshot_id, constraints)` | Creates the PRODUCT Task (at least one acceptance criterion; the user review plan is pinned in the same write), its workspace (`WorkspaceManager.create`) and its Run (RUNNING, no Step yet), then moves the Task to RUNNING. The snapshot comes from the d1 builder and its `workspace_ref` must be `task-workspace`. A repeat finishes whatever is missing; different inputs for an existing id are refused. |
| `run(key)` | Advances the Task until WAITING_FOR_APPROVAL, a terminal state, WAITING_FOR_QUOTA or RECOVERING. Also the resume call after a quota wait and the restart-recovery call (see Restart recovery). |
| `recover(key)` | Reconciles only existing interrupted facts and returns READY or RECOVERING. It never advances into a new Attempt and never executes an adapter. |
| `due_quota_waits(now, after=None, page_size=128)` | Reconciles exactly one TaskStore page and returns due `task_keys` plus the exact `next_cursor`. No timer: the Runtime owner retains the cursor for a pass, then restarts at `None`. |
| `visit_due_quota_wait(key)` | Revalidates a discovered candidate under its Project/Task lock. Returns without provider activity when it no longer waits or its current hint is not due; otherwise advances through the normal locked run path. |
| `quota_wait(key)` | The recorded wait of a Task (earliest reset hint, next check time, back-off count) or None. |
| `record_review(key, decision, actor_id)` | Stores the user's decision (dispatch forbidden from then on), publishes the USER_REVIEW report, ends the Run and closes the Task. A repeat finishes the rest; a different decision is refused. |
| `reconcile_attempt(key, attempt_id, ...)` | Records the decision that resolves an UNKNOWN Attempt (see Carry-over). When a process-boundary port is configured, it must prove the profile empty first. Without a port, the caller must ensure the provider process has already stopped. The Task stays RECOVERING until the next `run`, which moves it back to RUNNING. |

Each state-changing call takes a non-blocking kernel `flock` on
`<state_root>/runner-locks/<project_id>/<task_id>.lock`; a second concurrent call for that exact
Task raises `RunnerBusy`. The stores are authoritative: every `run` iteration
re-derives the next transition from the Task head and the Run bundle, so any call can be repeated
after a failure.

## Owner recovery and dispatch handoff

`recover(key)` is the owner-facing recovery-only operation. READY means there are no unresolved
Attempt facts and a later owner visit may call `run`; RECOVERING means existing uncertainty still
needs evidence. Recovery keeps the synthetic NOT_STARTED retirement path separate from provider
dispatch. It never constructs an adapter or calls the dispatch callback. If an interrupted Attempt
has no invocation record, the register-before-dispatch ordering proves it never reached the
provider boundary. Recovery-only returns READY without changing the Task or constructing an
adapter; a separate `run` call uses the existing side-effect-free adapter factory to obtain
identity and retire the Attempt as synthetic NOT_STARTED. The factory must not start a provider or
submit work during construction. PLANNED and DISPATCHED invocations still require their usual
receipt or process-boundary reconciliation before recovery can return READY.

When configured with both `dispatch_handoff` and `dispatch_generation`, ProductRunner passes a
split-phase callback to an adapter that supports it. The adapter invokes that callback exactly
around its actual request submission and bounded acknowledgment. For Codex, the callback encloses
`turn/start`; the Fake adapter encloses its exchange boundary. `GenerationDispatchHandoff` serializes
generation validation, the durable invocation DISPATCHED write, and that send/ack against
`stop(generation, durable_stop_commit)`. It releases the fence after acknowledgment or a definite
not-started result, not after the full provider turn. A timed-out send is cancelled and drained
while fenced; failure to drain blocks future dispatch and STOP acknowledgment. An ambiguous result
returns the Task to RECOVERING immediately, without scheduling another Attempt in the same runner
call. The owning Runtime and its durable control format are not implemented here, and this seam
does not enable live-provider execution.

## Attempt

1. Select an Agent (quota gate below), build one adapter instance for the Attempt through the
   injected `AdapterFactory`, whose `workspace_resolver` maps the fixed reference `task-workspace`
   to `WorkspaceManager.resolve(workspace_ref(task_id))` (R2). Any other reference raises.
2. Guard: for every adapter that is not `FakeProviderAdapter` the runner calls
   `require_product_snapshot(catalog, snapshot)`; a TEST_ONLY Role or Agent, or a missing
   provenance record, refuses it. The guard runs before any Step or Attempt record exists, so a
   refusal leaves nothing behind. The adapter's provider id must equal the Agent's.
3. Write the PENDING Attempt (and move a PENDING Step to RUNNING), register the invocation plan
   with `live_actions = PROVIDER_REQUESTED`, mark it dispatched, call the adapter (with an
   `InvocationActionJournal` when `execute` accepts `action_journal`), record the response. The
   Attempt stays PENDING until the projection sets its outcome and times from the receipt.
4. Copy journaled live intents missing from the Run bundle into it (the journal wins; the bundle
   Action keeps the adapter's creation time), checkpoint-commit the workspace, then project with
   `project_product_attempt`. The fixture `project_terminal_run` and fixture `close_task` are
   never called; the runner refuses a FIXTURE Task, and a test asserts the sources never name them.
5. An unsettled receipt (including a typed non-provider failure whose containment is not proven)
   enters recovery before live Actions are synchronized, the workspace is checkpointed, or the
   Run is projected. With no boundary port it is parked UNKNOWN without a checkpoint. With a
   configured port, no Run, Task, or workspace mutation occurs unless the profile boundary is
   proven empty; after proof, the missing journal rows and UNKNOWN Attempt are written together.
   An exception from the adapter other than a configured non-provider error leaves the invocation
   DISPATCHED without a receipt and takes the same path; it is never retried.

Ids are deterministic (`step.N`, `attempt.N.M`, `request.N.M`, `run.1`), so a repeated call lands
on the same records. The instructions are the layers (global, Project, Role, overrides, Agent)
concatenated in that order plus the Task text, constraints and acceptance criteria; a later
Attempt or Step adds the bounded workspace state (commits and diff stat since the base) and the
previous Attempt's final message (D9). A layer is not interpreted beyond concatenation; that
belongs to the Role slice.

## Agent selection and the quota gate (D8)

Candidates are the pinned Agents of the runner's Role in priority order (lower `priority` value
first, then Agent id; the contract does not define a direction, this choice matches the d1 test
fixtures), deduplicated by account identity (catalog `account_id_sha256`, else the pinned
`shared_quota_id`, else the profile; the observed account hash is also honoured). For each
candidate the runner re-reads the live restrictions from the catalog
(`get_live_restrictions`, which `permits_attempt` must allow), takes a fresh observation through
the injected `QuotaObserver`, and reads the restrictions once more. The first eligible Agent wins,
so later profiles are not observed. Eligible means AVAILABLE with SUBSCRIPTION_INCLUDED billing;
METERED and UNKNOWN billing are ineligible whatever `allow_credit_use` says (M2-08b does not
exist). An observer that raises makes the profile ineligible (fail closed). No eligible Agent puts
the Task in WAITING_FOR_QUOTA with the earliest reset hint in the outcome and in the write reason
(a hint is never proof of availability). The wait is recorded as described under Quota wait record.

`QuotaObserver` takes a profile id and returns a `QuotaReading` (the contract `QuotaObservation`,
the highest used window percent and the account hash when known). For Codex the wiring will call
the scoped entry point `observe_codex_quota_scoped` (never the unscoped one) and map its snapshot;
that and the `CodexNonProviderError` registration (`ProductRunnerSettings.non_provider_errors`)
are d3c.

## Restart recovery (M2-03d3b)

`run` classifies an unfinished Attempt (outcome PENDING, RUNNING or UNKNOWN) from the invocation
phase and the journal. A call is repeatable at every point; the stores stay authoritative. The
`process_boundary` constructor port (`ProcessBoundary`, returns `BoundaryProof(empty, detail)`)
is what lets the runner act on an interrupted Attempt: for Codex the d3c wiring acquires the
profile lock first, then stops and proves empty every leftover unit of that profile (M2-03b
order, decision D5). A raised exception, a busy lock or `empty=False` all mean "not proven".

| Window (what survived) | What `run` does |
| --- | --- |
| Attempt in the Run, no invocation registered | Registers the deterministic plan, then as below. |
| Invocation PLANNED (Task-turn handoff not marked) | The accepted stores have no "retire a planned invocation" path, so the runner uses the accepted ones in order: mark dispatched, record a runner "not started" response (FAILED, effects NONE, no start time, not a Task turn, kind `NOT_STARTED`, code `NEVER_DISPATCHED`), then the normal projection. This synthetic receipt authorizes retirement of the Task Attempt only. |
| Marker written, response not (only reachable inside the retirement above) | The crash gap is indistinguishable from a real dispatch. The runner takes the UNKNOWN path below, fails closed and never retries; it pessimistically counts the Attempt as a model turn even if retirement had not reached a provider. |
| Invocation DISPATCHED without a receipt (also an unsettled receipt) | Needs the port. With no port: the Attempt is parked UNKNOWN (Task RECOVERING) without a workspace checkpoint. With the port: (1) prove the boundary empty, writing nothing when it is not proven (the call returns RECOVERING with the Task state unchanged); (2) in ONE bundle write close the Attempt UNKNOWN and copy all present but unbundled journal rows as Actions with outcome UNKNOWN (update stamp the restart time, no finish stamp); (3) Task RECOVERING; (4) checkpoint-commit the workspace; (5) record the RUNNER reconciliation, pinning the checkpoint head, only when no authorized action (journaled ALLOW or planned) has an unknown outcome, otherwise stop in RECOVERING for `reconcile_attempt` with actor USER; the runner passes no confining rules until M2-02 defines them. An invocation that reached DISPATCHED is never dispatched again. |
| Attempt reconciled (by the runner or the user), Task RECOVERING | `run` moves the Task to RUNNING (table: RECOVERING to RUNNING) and the normal rules decide: the reconciled Attempt is a FAILED Attempt of its Step (class from its receipt, or a provider failure when it has none), so a retry follows the one-retry rule and the quota gate, a SWITCH or the Step end. Step decisions for a reconciled Attempt go through its stored reconciliation record, because the projection refuses a receipt projection of a reconciled Attempt. A public manual reconciliation also proves the boundary first when a port is configured; without a port, its caller has the explicit precondition that the provider process has already stopped. |
| Any Run Action of an Attempt that is neither planned nor journaled | A conflict that blocks the Task (D3): every call raises `RunnerConflict` and nothing advances, whatever the Attempt phase (checked before the retirement, in the recovery and before each live-action sync). |

For the owner-mediated Codex path, the adapter starts the provider process and sends setup RPCs,
including `thread/start`, before the `turn/start` dispatch handoff records `DISPATCHED`. A retained
`PLANNED` Invocation therefore proves that the Task-turn handoff was not recorded; it does not prove
that the adapter did not run or that the provider received no setup request. If the provider receives
`thread/start` and its acknowledgement is lost, a provider-side session may exist without a retained
session ID. The synthetic `NOT_STARTED` receipt and `effects=NONE` describe the absence of a
submitted Task turn and tracked Task-action effects, not the absence of provider session, resource or
billing effects. Offline fake recovery tests cannot establish those real-provider semantics.

Other fail-closed behaviour: a checkpoint failure raises `RunnerBlocked` (a repeat retries it).
Re-publication after a crash rebuilds the identical artifact record (the stored `created_at` is
kept), so a crash between the Run write and the Task declaration of a result or review report
converges on repeat (a defect of d3a found by the crash matrix).

Crash tests (`tests/unit/test_product_runner_recovery.py`): the helper wraps every durable write
(Run bundle, Task, invocation register, dispatch marker, response, checkpoint) and raises right
after call n returned, so a committed write is seen as failed; n runs over every write of the
first run before the adapter dies (4), of the recovery that follows (15), of a plain run (10), of
submit (3) and of the review (6). Each restart is a fresh runner over the same stores and must end
with the Task completable (closure rules hold), no invocation executed twice and the interrupted
Attempt either retired as "not started" or reconciled by the RUNNER. One window ends elsewhere on
purpose: when the recovery's own Attempt is dispatched and lost too, a second provider-class
failure in one Step ends the Step, Run and Task FAILED (the bounded-retry rule), never a third
turn.

## Quota wait record

The Task store has no reset-hint field; bounded listing is provided by its Project page API. The
runner keeps one file per waiting Task in
`<state_root>/runner-quota-waits/projects/<project_id>/<task_id>.json` (mode 0600, atomic
replace, fsync). The reserved `projects` component keeps valid Project ids from colliding with
legacy flat filenames.
It is an index: the Task head stays authoritative, `run` always takes a fresh observation, and a
lost, stale or unreadable file never changes a decision. It holds the earliest reset hint, the
observation time, the next check time and a count of consecutive unknown observations. New writes
are Project-qualified and happen before the Task moves to WAITING_FOR_QUOTA. A matching legacy
flat record is read-only fallback; malformed or other-Project records are never overwritten or
removed. The record is removed when its Task leaves the wait.

- Next check time: a usable hint in the future gives hint plus `quota_check_delay_seconds` (60);
  no hint, or a hint that already passed while nobody was eligible, is an unknown observation and
  backs off from `quota_backoff_seconds` (300), doubling per consecutive unknown up to
  `quota_backoff_max_seconds` (3600). A usable hint resets the count.
- `due_quota_waits` validates aware `now`, page size 1 through 128, and a Project cursor before
  reading exactly one TaskStore page. It returns due PRODUCT Tasks in TaskStore order and the
  page's exact next cursor, including a cursor when the page has no due Tasks. It never scans wait
  filenames or calls a provider. Only current PRODUCT/WAITING_FOR_QUOTA heads are considered.
  A missing, unreadable, malformed or identity-mismatched wait record counts as due now.
- `visit_due_quota_wait(key)` rereads the head and wait record under the composite Task lock and
  compares against a fresh aware clock. It skips a changed Task or a future qualified or matching
  legacy hint. Generic `run` remains an explicit resume and is not gated by the hint.
- `run` for a waiting Task takes one fresh observation round: at most one observation per profile
  (account) in priority order, none repeated. `run` does not refuse a Task that is not due: due-ness
  is the Runtime owner's scheduling filter, not a gate on an explicit resume. There is no timer.

## Empty SWITCH Step

A Step opened by a SWITCH (or interrupted right after its first Step write) has no Attempt until
its Agent starts one. `run` prefers the Step's own Agent; when that Agent is no longer eligible it
re-chooses among the other eligible Agents (one observation per profile), or waits when there are
none (the Step stays open for its Agent). Replacing an empty Step ends it FAILED with reason QUOTA
(LIMIT_REACHED at the Steps-per-Run limit, which then ends the Run FAILED) and opens the new Step in
the same bundle write. This is a runner write (`with_retired_empty_step`) because the projection
decides a Step only from an Attempt; an Attempt must belong to its Step's Agent, so no other
mechanism can run another Agent.

## Decisions after an Attempt (R3, R5)

The projection first records the Attempt (SUCCEEDED with END, FAILED with CONTINUE, CANCELLED with
END). Further decisions are derived from the stores on the next loop iteration and applied on top
of the projected Attempt.

- SUCCEEDED: the Step ends COMPLETED, the change report is published as the RESULT artifact and
  the Task enters WAITING_FOR_APPROVAL.
- CANCELLED: the Step, Run and Task end CANCELLED.
- FAILED, classed from the receipt: quota evidence (error kind VERIFIED_QUOTA or an EXHAUSTED
  observation) and "not started" exclude the failed profile for the selection round that follows
  in the same call; later calls select afresh. Any other provider failure takes the quota-aware
  rule: the profile is observed right after the failure; only when it is AVAILABLE with
  SUBSCRIPTION_INCLUDED billing and a known window below the margin (90 percent) is it retried,
  at most once per Step (`max_unverified_failure_retries`), with the live restrictions re-read
  from the catalog before and after that observation (a disabled profile or a revoked Role gets
  no retry), because usage-limit and auth signals
  are not live-verified; otherwise it is treated as quota. A second provider failure in a Step
  ends the Step, Run and Task FAILED.
- After a quota-class failure another eligible Agent gets a SWITCH (the Step ends FAILED with
  reason QUOTA and a new Step opens for that Agent); with none the Step stays open (CONTINUE) and
  the Task waits for quota. A resumed call with the same Agent eligible adds an Attempt to the same
  Step. The SWITCH reason is QUOTA for every profile-unusable case (also "not started"), because
  the accepted projection offers no other reason.
- Limits (catalog `ProjectRunnerLimits`; defaults 3 Attempts per Step, 4 Steps per Run, 8 model
  turns per Task): the next Attempt or Step is not started past a limit; the last Attempt's Step
  ends FAILED with LIMIT_REACHED, the Run ends FAILED with LIMIT_REACHED, and the Task closes
  FAILED. Every Attempt counts as a model turn except one whose receipt is a "not started" result.
  Every Attempt, started or not, counts toward its Step's Attempts and the Run's Steps.

## "Not started" outcome

A configured non-provider exception (`ProductRunnerSettings.non_provider_errors`, for Codex
`CodexNonProviderError`) raised after the invocation was marked DISPATCHED is recorded as a
definite response: FAILED, effects NONE, no start time, error kind `NOT_STARTED` (a new additive
`ProviderErrorKind` value; existing kinds, results and receipt fingerprints are unchanged, pinned
by a test produced on develop 2a69531), native code from the exception's `code`.
`process_terminated` is True only when containment is proven (`contained` is not False and no
leftover `units`); otherwise it is unknown and the Attempt takes the UNKNOWN path. A not-started
Attempt does not count as a model turn and its profile is not eligible for the same call's
selection round.
Only the runner's own record counts: before `record_response` the runner normalizes an
adapter-returned result whose error kind is `NOT_STARTED` into an ordinary `PROVIDER_FAILURE` (the
adapter's message kept, a fixed reason appended), so the kind in a stored receipt can only come from
the runner's non-provider-exception path; the normalized failure uses its model turn.

## Result and review (R4)

The RESULT artifact is the canonical `ProductChangeReport` (branch, base and head commit ids, diff
stat, final message), published with `publish_result_artifact` after the last checkpoint, then the
Task moves to WAITING_FOR_APPROVAL. The d2 report contract has no Task text field; the Task text is
pinned through the Task id and its input digest, not copied into the report. The final message is
the last progress message of the retained exchange (best effort: the provider contract has no
distinct final-message channel).

`record_review` reads the branch head from the workspace, calls `record_user_review` (the only
place the live head matters), then moves the Task back to RUNNING, publishes the USER_REVIEW
report with the new `publish_review_report` (pinned to the result sha256 and head commit and
required to repeat the stored decision), ends the Run COMPLETED and closes with
`close_task_for_runner_kind`: approve gives PASSED and COMPLETED, reject gives FAILED and FAILED.
A stored decision forbids dispatch: `run` routes a Task with a stored review to the same
completion path and never adds a Step or an Attempt.

## Carry-over from the d2 acceptance review

- (a) `state/sqlite_tasks.py`: when a review is first written, the journal decodes the reviewed
  result as a `ProductChangeReport` and requires its head commit to equal the review's pinned
  head (and needs the content port), on write and on read of an introducing revision. Two d2 tests
  that wrote a mismatched review directly now assert the write-time refusal.
- (b) The runner adds no Step or Attempt after a review is stored (tested with a failed review
  publication followed by `run`).
- (c) The review is recorded only through `record_user_review`, with the head read from the
  workspace.
- (d) The runner refuses non-PRODUCT Tasks and never imports or calls the fixture projection or
  closure (guard tests).
- (e) `reconcile_attempt` accepts confining rule ids only when the Attempt's Agent or Role
  declares them in `permission_ids` of the Run's pinned snapshot; until Developer rules exist
  (M2-02) callers pass none, so a RUNNER record is accepted only when the Attempt has no journaled
  ALLOW with an unknown outcome and every other case needs a USER record. The record pins the
  workspace head after a fresh checkpoint.
- (f) `publish_result_artifact` for a PRODUCT Run no longer requires the offline checkpoint or a
  RECEIVED invocation for every Attempt; an Attempt carrying a reconciliation record over a
  dispatched invocation is accepted. FIXTURE Runs keep the old rules. Review carry-through:
  Task writes of the publication writer now pass the stored review (the write id changes only when
  a review exists).

## LangGraph verdict

The runner does not use LangGraph in this slice. In the explicit-call shape the stores are
authoritative and every call re-derives the next transition from them; a checkpoint would be an
extra projection written and never read (restart reconciliation is d3b), it would need its own
format, validation and a crash matrix like the offline bridge, and it adds no ordering that the
single-writer lock and the journal order do not already give. The single writer is the per-Task
`flock`; there is no graph tracing to suppress. LangGraph is not planned before M2-09. The
transition function is already a pure function of the stores plus one in-memory hint (the Attempt
that failed in this very call).

## Not covered (d3c and later)

- Codex composition is implemented separately in [d3c](CODEX_RUNNER.md); the Runtime owner and
  UI do not consume it yet. Live Task acceptance and current scoped/hardened model-turn
  verification remain open.
- The quota-wait timer, bounded owner integration, scheduler fairness, dispatch limits and restart
  behavior. The owner must use paged discovery and locked due visits; it is not implemented here.
- User cancellation of a Task, the Reviewer/Tester Step, the follow-up Task on an existing branch.
- Open limits: the synthetic `NEVER_DISPATCHED` receipt records runner authorization to retire a
  never-marked Attempt; the crash after writing the marker but before that receipt remains
  pessimistic because it cannot prove whether retirement or provider work followed. The RUNNER
  reconciliation applies to an unsettled receipt too, so a result that
  reported SUCCEEDED without proven containment becomes a FAILED Attempt with effects UNKNOWN (its
  workspace changes are checkpointed and the next Attempt inspects them); `RunnerOutcome` for an
  unproven boundary reports RECOVERING with the Task state still RUNNING (nothing was written).
  Observer exceptions can still follow the pre-existing no-eligible-Agent path; reliable automatic
  switching and resumption remain gated on separately distinguishing observation failure from a
  confirmed quota block during owner acceptance.

## Checks

```sh
uv run --locked pytest -q tests/unit/test_product_runner.py tests/unit/test_product_runner_recovery.py
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy src tests
uv run --locked pytest -q
```

`tests/unit/test_product_runner.py` with `tests/unit/product_runner_support.py` covers: approve to
COMPLETED and reject to FAILED, the pinned review plan, repeatable submission, the runner lock,
quota switch, all-exhausted wait and resume, METERED and UNKNOWN billing, lazy priority order,
revoked profiles, shared accounts, observation failure, the provider-failure rule (retry once,
margin, unknown percent, exhausted, unknown), the three limits, not-started (counted and not
counted, containment unproven), unexpected adapter exceptions, UNKNOWN outcomes, the TEST_ONLY
guard and its call count, the fixture-path guards, journaled approvals (allowed and declined)
accepted at closure, a moved branch head, a stored review that never dispatches, a failed
checkpoint and its repeat, reconciliation (RUNNER, USER, undeclared rules), publication after a
reconciled Attempt, review carry-through, the review report publisher, the change report content
and cancellation, plus the cross-version digest pin and the `NOT_STARTED` kind.

`tests/unit/test_product_runner_recovery.py` with `tests/unit/recovery_support.py` covers the
recovery windows above (no invocation, PLANNED, a crash inside the retirement, DISPATCHED with a
declined and with an allowed approval, the single-write UNKNOWN close, an unproven boundary
(busy, raising, then proven), an unsettled receipt, the user path and the crash between the user
reconciliation and the resume, the three orphan-action conflicts), the crash-after-every-write
matrices, the quota-wait record (earliest hint, due listing, one observation per profile, back-off
and its cap, unreadable and stale files, the crash between the record and the Task write) and the
empty SWITCH Step (replaced, waits, Step limit).
