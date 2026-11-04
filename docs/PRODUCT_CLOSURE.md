# PRODUCT runner kind, projection, user review and closure (M2-03d2)

Status: implemented and tested against disposable SQLite stores; awaiting independent review. It
implements decisions R2a, R3 and R4 of the accepted [M2 runner design](M2_RUNNER_DESIGN.md)
(revision 3). No runner, graph, adapter, quota gate or live provider uses it yet (M2-03d3 and
later); nothing here executes a Task. The fixture projection (`core/run_projection.py`), the fixture
closure coordinator (`core/task_closure.py`) and the fixture evaluator are unchanged and fixture-only.

## Runner kind (R2a)

`TaskRecord.runner_kind` is `FIXTURE` (default) or `PRODUCT`. It is omitted from every
serialization while `FIXTURE`, so existing Task records, evaluation input digests, bundles, journal
requests and receipts are byte-identical; `tests/unit/test_product_contracts.py` pins ten
digests produced on develop 09eac48 before the field existed. It is an immutable Task input: the
Task journal rejects a change, and a bundle must carry the same kind as the Task head. Closure,
projection and the stored review fact select their rules from it, never from identifiers.

Additive optional fields, all omitted while absent (same pins): `StepRecord.end_reason` and
`RunRecord.end_reason` (`QUOTA` or `LIMIT_REACHED`, only on FAILED), and
`AttemptRecord.reconciliation` (see below).

## Projection (`core/product_projection.py`)

Three public functions, each one compare-and-swap Run bundle write, assessed twice (the second time
on the exact head that becomes the CAS base). No clock is read: stamps come from retained facts or
from the explicit decision. `Run.checkpoint_ref` is never consulted (the one-Attempt bridge
assumption of the fixture path does not apply). Errors: `ProductProjectionIneligible` (state or
request does not permit the write), `ProductProjectionInconsistentEvidence` (evidence contradicts
the Run or itself) and `ProductProjectionConflict` (lost CAS, cause chained).

- `project_product_attempt(scope, attempt_id, decision, ...)`. A settled retained receipt (process
  terminated, effects known, every response action SUCCEEDED/FAILED/CANCELLED, PARTIAL backed by a
  SUCCEEDED action; the M1-04i rules) sets the Attempt SUCCEEDED, FAILED or CANCELLED and merges
  its Actions. Live actions are checked with `validate_response_actions` against the journal rows
  read through the live-action history port, and must already be in the Run bundle; the
  invocation itself is loaded through the verifying store. An unsettled receipt, or a DISPATCHED
  invocation without one, sets the Attempt UNKNOWN and then moves the Task to RECOVERING in a
  second idempotent write (a crash between the two is completed by re-invocation). A PLANNED
  invocation is ineligible.
- `StepDecision`: `CONTINUE` (the Step stays open for a retry), `END` (the Step takes the state of
  the Attempt outcome, optional reason on FAILED), `CANCEL` (the Step becomes CANCELLED after any
  known outcome) and `SWITCH` (after a FAILED Attempt: the Step ends FAILED with reason QUOTA and
  a PENDING Step opens at `decided_at` for another Agent of the same Role and revision). END,
  CANCEL and SWITCH need the final Attempt of the Step, every other Attempt of the Step
  terminal and, when first applied, the Step to be the last one. A decision may be applied on top
  of an already projected Attempt; the same decision again is a fixed point, a different one is
  refused. An unsettled Attempt allows only `CONTINUE`.
- `reconcile_product_attempt(scope, attempt_id, record, decision, ...)` resolves an UNKNOWN
  Attempt (project it first) as FAILED with `AttemptReconciliation` (actor RUNNER or USER, actor
  id, `decided_at` = the Attempt's finish time, reason, workspace commit id taken after the crash,
  effects UNKNOWN, confining rules). Unsettled Actions of the Attempt become UNKNOWN. A settled
  receipt cannot be reconciled. A RUNNER record is accepted only when every journaled ALLOW of the
  Attempt that the retained receipt does not settle is named by a confining rule the caller
  supplies (rule identity is caller data; the journal carries none); a rule for any other action
  is inconsistent; otherwise the user must record the decision. Authorized actions are the
  journaled live ALLOWs and the planned actions of the invocation. The Task journal repeats this
  check at closure (`unknown_outcome_action_ids`, journal rows read from the invocation store). The Task stays RECOVERING; resuming it is the runner's separate step.
- `end_product_run(scope, decision, ...)` ends the Run in the state of its last Step (a Run without
  Steps may end only FAILED or CANCELLED) once every Step and Attempt is terminal (UNKNOWN is not
  terminal), the Task is open and selects the Run, and every Run artifact is declared by the Task
  (publication refuses a terminal Run). Step and Run therefore become terminal only by an explicit
  runner decision; the receipt alone never ends them.

## User review (R4)

`contracts/evaluation.py` adds `UserReviewPlan` (evaluator kind `USER_REVIEW`, the product input
digest) and `UserReviewReport` (kind, version 1, Task identity, plan, decision APPROVED or REJECTED,
actor, decision time, reviewed result artifact reference and sha256, head commit id), with canonical
bytes (`encode_review_report`, `decode_review_report`; golden digest pinned). The product input
digest (`product_task_input_sha256`) excludes artifact references, because the plan is pinned when
the Task is created, before any result exists; `REVIEWER_ROLE` is a later additive kind. The
fixture plan, report and decoder reject review bytes and vice versa.

The Task journal gains `review: TaskReviewDecision | None` on `StoredTaskRecord` and
`TaskWriteRequest` (omitted while absent): the stored fact "dispatch forbidden"
(`dispatch_forbidden` is always true). Rules, enforced on write and on every read:

- Only a PRODUCT Task with a selected Run carries it; the reviewed result is a declared Task result
  and its digest equals the Run artifact record's.
- It judges completed work (independent review round 1, B1): it is accepted only while the Run is
  open, every Step and Attempt is terminal and the last Step is COMPLETED (on a read, the Run may
  since have COMPLETED). While it is stored the projection refuses Step END, CANCEL and SWITCH (even
  as replays) and any reconciliation, and `end_product_run` allows only COMPLETED, so the stored
  decision can always close the Task: APPROVED gives a PASSED report and COMPLETED, REJECTED gives
  a FAILED report and FAILED (Run COMPLETED). Cancelling a Task that waits for review is done
  without a review fact.
- It can be introduced only by a WAITING_FOR_APPROVAL to WAITING_FOR_APPROVAL write (the
  existing same-state append rule now also accepts a write that adds the decision), so it is stored
  before the transition to RUNNING; the RUNNING write cannot introduce it. Afterwards it cannot
  change or be removed. The transition table is unchanged.
- A restart that finds it closes the Task from the decision and dispatches nothing.

The generic publication writer builds Task writes without a `review` and would therefore be
rejected while a decision is stored (see open items).

## Closure (`core/product_closure.py` and the journal)

`TaskClosureEvidence` now has two forms: the fixture form (`attempt_id`, `invocation_fingerprint`;
serialization unchanged) and the PRODUCT form (`product`: one `ProductAttemptEvidence` per Attempt
in bundle order, basis RECEIPT with the receipt fingerprint or RECONCILED with the fingerprint when a
receipt exists). The journal requires the form to match the Task's runner kind.

The shared pure rules (`state/tasks.py: derive_product_attempt_evidence`), used by both the
coordinator and the journal, require: the Run terminal with a finish time; every Step and Attempt
terminal and in creation order; the Run state equal to the last Step's (no Steps only for FAILED or
CANCELLED); every Attempt either settled by its own retained receipt (RECEIVED, settled, outcome,
start and finish equal to the Attempt's) or carrying a reconciliation record over a dispatched
invocation whose receipt is not settled; and, for COMPLETED, a SUCCEEDED final Attempt (the highest
number of the last Step) settled by its receipt. Binding 4 (every Run artifact declared by the
Task) applies unchanged. The pinned Run revision, the claimed Attempt list and the review are
verified against the stored facts on write and on every read.

`close_product_task(key, ...)`: COMPLETED needs the stored review, the published review report
bytes (selected by plan pin and product input digest, equal to the stored decision) and the
reviewed result bytes: a canonical `ProductChangeReport` (branch, base and head commit ids, diff
stat, final message) whose head commit equals the review's pinned head commit. Closure uses stored
facts only and has no branch input; the live head is checked once, by `record_user_review`, which
refuses a review when the head moved after the result (a later commit invalidates the pending
review) and otherwise stores the decision (a WAITING_FOR_APPROVAL write that pins the result digest
and the result's head). A manual commit after the decision therefore cannot block closure. A REJECTED review closes FAILED
(Run COMPLETED with a FAILED evaluation). A FAILED or CANCELLED Run closes without a review (a
stored review with such a Run is refused) and accepts a reconciliation record for any Attempt,
including the final one. Evaluation and review go together. Closure is a fixed point when the
current facts derive the stored evidence (the head commit is not consulted then).
`close_task_for_runner_kind` reads the Task head and applies the PRODUCT rules, or the unchanged
fixture `close_task` with its test-only gate, by runner kind. The fixture `close_task` cannot close
a PRODUCT Task: the journal refuses the evidence form.

## Open items for the following slices

- `core/publication.py` is generic for RESULT artifacts but has no product review-report publisher;
  its Task write must also carry the stored `review`. It also refuses a Run holding an Attempt
  whose invocation is not RECEIVED, so a reconciled crash Attempt (DISPATCHED, no receipt) blocks
  later publication until the runner slice relaxes it (pinned by a test).
- The fixture `project_terminal_run` accepts a one-Attempt PRODUCT Run and would end its Step and Run
  from the first receipt; the runner must never call it for PRODUCT Tasks.
- Exports from `agent_harness.core` and `agent_harness.state` were not extended; import from the
  submodules.
- No Task-level transition writer exists for the review flow (WAITING_FOR_APPROVAL, the decision
  write, RUNNING); tests drive the journal directly.

## Checks

`tests/unit/test_product_contracts.py` (cross-version digest pins of existing records, runner kind,
review plan and report bytes, the review fact, closure evidence forms, new record fields),
`tests/unit/test_product_projection.py` and `tests/unit/test_product_closure.py` (real SQLite
stores; every rule above with its failure path and unchanged-store assertions, races, restart,
journal bindings, tampered rows) and the shared `tests/unit/product_support.py`. Locked setup
and checks are in the [README](../README.md).
