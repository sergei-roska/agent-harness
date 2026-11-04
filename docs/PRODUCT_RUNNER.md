# PRODUCT runner core with the fake adapter (M2-03d3a)

Status: implemented and tested against disposable SQLite stores, a real local git repository and
fakes; awaiting independent review. It implements the library-level part of decision R5 of the
accepted [M2 runner design](M2_RUNNER_DESIGN.md) (revision 3) and decision D1, D2, D4 and D8 of the
[M2 integration design](M2_INTEGRATION_DESIGN.md), composing the accepted
[product catalog](PRODUCT_CATALOG.md) (d1), [PRODUCT projection and closure](PRODUCT_CLOSURE.md) (d2),
[task workspaces](TASK_WORKSPACES.md) (M2-03c) and the [live action journal](PROVIDER_INVOCATIONS.md).

It is a set of explicit calls for one PRODUCT Task: submit, run until the review, record the
review, close. There is no daemon, UI, timer, restart recovery or Codex wiring here; those are
M2-03d3b and later. Nothing in this slice starts a real provider, a model turn or a network call.

## Files

- `src/agent_harness/core/product_runner.py`: `ProductRunner` (the calls and the main loop).
- `src/agent_harness/core/product_runner_types.py`: settings, ports (`QuotaObserver`,
  `AdapterFactory`), `RunnerOutcome`, errors, eligibility rules.
- `src/agent_harness/core/product_runner_select.py`: Agent selection and the quota gate.
- `src/agent_harness/core/product_runner_rules.py`: instructions, the "not started" result,
  failure classes, limit counts.
- `src/agent_harness/core/product_runner_bundle.py`: the Run bundle edits the runner itself makes.
- Touched: `core/publication.py` (review report publisher, review carry-through, PRODUCT Attempt
  rule), `state/sqlite_tasks.py` (review head check at write), `contracts/providers.py` (one
  additive error kind).

## Calls

| Call | Does |
| --- | --- |
| `submit(task_id, goal, acceptance_criteria, snapshot_id, constraints)` | Creates the PRODUCT Task (at least one acceptance criterion; the user review plan is pinned in the same write), its workspace (`WorkspaceManager.create`) and its Run (RUNNING, no Step yet), then moves the Task to RUNNING. The snapshot comes from the d1 builder and its `workspace_ref` must be `task-workspace`. A repeat finishes whatever is missing; different inputs for an existing id are refused. |
| `run(key)` | Advances the Task until WAITING_FOR_APPROVAL, a terminal state, WAITING_FOR_QUOTA, RECOVERING or RECOVERY_REQUIRED. Also the resume call after a quota wait. |
| `record_review(key, decision, actor_id)` | Stores the user's decision (dispatch forbidden from then on), publishes the USER_REVIEW report, ends the Run and closes the Task. A repeat finishes the rest; a different decision is refused. |
| `reconcile_attempt(key, attempt_id, ...)` | Records the decision that resolves an UNKNOWN Attempt (see Carry-over). The Task stays RECOVERING. |

Each call takes a non-blocking kernel `flock` on `<state_root>/runner-locks/<task_id>.lock`; a
second concurrent call raises `RunnerBusy`. The stores are authoritative: every `run` iteration
re-derives the next transition from the Task head and the Run bundle, so any call can be repeated
after a failure.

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
   makes the Attempt UNKNOWN and the Task RECOVERING; the call returns RECOVERING. An exception
   from the adapter other than a configured non-provider error leaves the invocation DISPATCHED
   without a receipt and takes the same path; it is never retried.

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
(a hint is never proof of availability).

`QuotaObserver` takes a profile id and returns a `QuotaReading` (the contract `QuotaObservation`,
the highest used window percent and the account hash when known). For Codex the wiring will call
the scoped entry point `observe_codex_quota_scoped` (never the unscoped one) and map its snapshot;
that and the `CodexNonProviderError` registration (`ProductRunnerSettings.non_provider_errors`)
are d3b.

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
`flock`; there is no graph tracing to suppress. A graph can wrap `_advance` later if d3b wants a
resumable node model; the transition function is already a pure function of the stores plus one
in-memory hint (the Attempt that failed in this very call). The lead decides.

## Not covered (d3b and later)

- Restart recovery: a PENDING Attempt without a dispatched invocation returns RECOVERY_REQUIRED; a
  DISPATCHED one is only marked UNKNOWN (Task RECOVERING); no automatic reconciliation, no
  resuming a RECOVERING Task, no profile lock or leftover-unit handling at the runner level.
- The quota-wait timer: WAITING_FOR_QUOTA is resumed only by calling `run` again; the hint lives in
  the Task write reason and the returned outcome.
- Codex eligibility (the live-verified version table), the Codex observer and non-provider error
  wiring, systemd scope settings.
- User cancellation of a Task, the Reviewer/Tester Step, the follow-up Task on an existing branch.
- Open risks for d3b: an Attempt created but never dispatched has no accepted way to retire it;
  a Step opened by SWITCH whose Agent became ineligible before its first Attempt waits for that
  Agent instead of choosing another; `checkpoint` failures raise `RunnerBlocked` and need a
  decision (a repeat retries the checkpoint); `Task RECOVERING -> RUNNING` after a reconciliation
  is not written by this slice.

## Checks

```sh
uv run --locked pytest -q tests/unit/test_product_runner.py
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
