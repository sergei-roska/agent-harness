# M1-04j/k Task closure design

Status: lead design, approved in round 2 of independent decision review; Part A
implemented and accepted as M1-04j (`ea86c26`, `1210133`, `ee4a0df`)
(blocking B1-B3 and non-blocking N1-N5 resolved below). Part B implemented and accepted as M1-04k (`af78ae5`).
Delivery is split (N5): M1-04j is the state-layer journal change in this
document's Part A; M1-04k is the core coordinator in Part B and starts only
after M1-04j is accepted. Neither calls a provider, owns a process,
reconciles UNKNOWN outcomes, implements user cancellation, or exposes HTTP/UI
behavior. No accepted product Role or live model is involved.

## Background

The accepted Task journal (M1-04f) rejects COMPLETED and every terminal state
after Run attachment for three reasons: mutable terminal Run facts,
unresolved divergence between Run projections and the invocation journal,
and insufficient older-chain validation. It also states that completion must
not rest on schema-valid references or provider success alone. Accepted
slices now supply immutable facts to bind: exact historical Run receipts and
per-Attempt invocation lookup (M1-04g), recomputed and published evaluation
reports (M1-04h), and a terminal Run projection derived only from a settled
receipt (M1-04i). This design binds a terminal Task to those facts and has
the journal itself verify each deferral reason on write and on every read.

Closure-path order (fixed): bridge receipt and checkpoint projection, result
publication, evaluation, report publication, terminal Run projection, Task
closure.

## Part A (M1-04j): evaluation contracts and journal closure evidence

### A1. Evaluation report contracts move to the contracts layer

The journal must decode a bound report (B2), but `state` cannot import
`core`. Move, unchanged, the pure evaluation models and functions into a new
`agent_harness/contracts/evaluation.py`: `ArtifactExpectation`,
`FixtureEvaluationPlan`, `ArtifactCriterionResult`, `TaskEvaluationReport`,
`task_evaluation_input_sha256`, `encode_evaluation_report`,
`decode_evaluation_report` and `EvaluationValidationError` (raised by the
input digest and caught by publication; round-2 R2-1) with their private
helpers and limits. `core/publication.py` keeps the canonical JSON helper its
write IDs need, by import or an identical copy (R2-2). The evaluator function
stays in `core/evaluation.py`. `agent_harness.core`,
`core.evaluation` and `core.publication` keep re-exporting the same objects,
so existing imports, class identity, error types, the golden report bytes
and all existing tests are unchanged. This step changes no behavior; it is
committed separately before A2.

### A2. Closure evidence model

New frozen schema-v1 models in `state/tasks.py`:

- `TaskClosureEvaluation(report_ref: ArtifactReference, report_sha256,
  plan_sha256, outcome: "PASSED" | "FAILED")`.
- `TaskClosureEvidence(run_storage_revision: positive int, run_state:
  "COMPLETED" | "FAILED" | "CANCELLED", attempt_id, invocation_fingerprint,
  evaluation: TaskClosureEvaluation | None)`.

`StoredTaskRecord` and `TaskWriteRequest` gain `closure: TaskClosureEvidence
| None = None`; `validate_task_write_receipt` includes it. Records without
closure serialize byte-identically to today (the key is omitted when None),
so existing receipts, digests and content-addressed write IDs (including
M1-04h publication IDs) are unchanged; a test pins this.

The SQLite schema, application ID and format version are unchanged (N3). An
older build reading a closure receipt fails closed, but reports it as
corruption (unknown field) rather than an unsupported format; this is
accepted for the pre-release format and documented.

`SQLiteTaskStore` gains optional keyword-only ports `invocation_history:
ProviderInvocationHistory | None = None` and `content_store:
ArtifactContentStore | None = None`; its `execution_store` must also
implement `ExecutionRunHistory` for closure validation. Writing, reading,
history-reading or replaying any chain containing closure evidence without
the ports it needs raises a distinct typed error. Chains without closure
behave exactly as today and need no new port. Consequently, reading a closed
Task requires the invocation and content stores to be supplied and available
(R2-4); README and CONTRACTS state this.

### A3. Lifecycle rules

- New transitions: RUNNING or RECOVERING with an attached Run to COMPLETED,
  FAILED or CANCELLED, only with `closure` present. WAITING states must
  return to RUNNING or RECOVERING first. Pre-attachment PENDING to FAILED or
  CANCELLED is unchanged and requires `closure` None. Every nonterminal write
  requires `closure` None. Terminal states remain immutable.
- Outcome table; any other combination conflicts:
  - COMPLETED: `run_state` COMPLETED and evaluation outcome PASSED.
  - FAILED: `run_state` FAILED with no evaluation, or `run_state` COMPLETED
    with evaluation outcome FAILED.
  - CANCELLED: `run_state` CANCELLED with no evaluation.
- A closing write cannot change references; publication completes first.
- `finished_at == updated_at`, not before the previous Task `updated_at` and
  not before the pinned Run revision's `updated_at` (rechecked on read, N4).

### A4. Bindings, validated on write (reference/conflict errors) and on every current read, history read and replay (corruption)

1. Run revision: `get_run_revision(current_run, run_storage_revision)`
   returns a receipt for the selected Run whose Run state equals
   `run_state` (terminal, with `finished_at`). On write it must also be the
   current Run head revision.
2. Shape: that bundle has exactly one Step and exactly one Attempt (N4); the
   Attempt ID equals `attempt_id`; Step and Run states equal the state that
   `run_state` implies; the Attempt outcome maps to `run_state` (SUCCEEDED,
   FAILED, CANCELLED).
3. Invocation (B1): `get_invocation_for_attempt(current_run, attempt_id)` is
   RECEIVED; its receipt fingerprint equals `invocation_fingerprint`; the
   receipt exchange has a result whose outcome maps to `run_state`, whose
   `process_terminated` is True and whose effects are not UNKNOWN; and the
   pinned Attempt's `finished_at` equals the result `finished_at` (and its
   `started_at` equals the result `started_at`). This binds the terminal Run
   facts to the retained provider outcome independently of any execution
   writer.
4. Declared artifacts: every ArtifactRecord in the pinned bundle is declared
   by the Task in either category.
5. Evaluation (B2, N2): present exactly when the outcome table requires it.
   The Task pins `evaluation_plan_sha256` and it equals `plan_sha256`;
   `report_ref` is a validation reference of the Task whose exact
   ArtifactRecord is in the pinned bundle with `content_sha256 ==
   report_sha256`. The journal reads the bytes with `read_verified_artifact`
   through the execution history and content store, decodes them with
   `decode_evaluation_report`, and requires: report Project/Task/snapshot
   IDs equal the Task; `report.plan_sha256 == plan_sha256`;
   `report.task_input_sha256 == task_evaluation_input_sha256(task)`; and
   `report.outcome == outcome`. The caller cannot claim an outcome the bound
   report does not contain. Error classes (R2-3): `read_verified_artifact`
   failures propagate with their existing meaning on write and read alike
   (missing bytes are `StorageUnavailable`, invalid bytes are
   `StorageCorruptionError`); a missing or mismatched history record, an
   undecodable report or a claim mismatch is a reference/conflict error on
   write and corruption on read.

Trust boundary, stated explicitly: the journal verifies that the claimed
outcome is the outcome recorded in the bound, byte-verified report. It does
not recompute the comparison from result bytes on every read (up to 16 MiB
per read). Recomputation happens at publication (M1-04h) and again at
closure (M1-04k). A trusted in-process caller that bypasses both and inserts
fabricated report bytes directly into the stores is outside this boundary;
ports remain trusted capabilities, not a sandbox. This narrows, and
supersedes for closure records, the M1-04f sentence that completion must not
rest on schema-valid references: completion now rests on a bound, decoded,
verified report plus a receipt-consistent terminal Run.

### A5. M1-04j acceptance

Real SQLite stores; all existing tests pass unchanged.

- A1 refactor: identical public exports and class identity, golden report
  bytes unchanged, no behavior change.
- Every allowed and rejected combination of Task state, `run_state` and
  evaluation; closure on nonterminal or pre-attachment writes rejected;
  WAITING closure rejected; reference changes on a closing write rejected.
- Each binding (1-5) violated on write gives a typed error and no mutation,
  including a terminal Run revision whose Attempt says SUCCEEDED over a
  FAILED receipt (B1) and a claimed PASSED over a bound FAILED report (B2).
- Each binding violated in stored data (direct database edits of the
  execution, invocation, content or Task stores) gives corruption on current
  read, history read and replay.
- Missing ports for closure chains give the typed error; closure-free chains
  are unaffected; closure-free serialization is byte-identical (pinned).
- Exact replay of a closing write after reopen; terminal immutability.
- Required: locked sync, focused and full pytest, Ruff lint/format, strict
  mypy, wheel/sdist, diff/ASCII/local-link checks, a source-external
  installed-wheel smoke writing and reopening one closure record, and
  independent review.

## Part B (M1-04k): closure coordinator

Starts after M1-04j acceptance; details may be refined then, but these
decisions hold.

New module `agent_harness/core/task_closure.py`: `close_task(task_key, *,
task_store, execution_store, invocation_history, content_store,
fixture_test_only=False) -> TaskClosure`. The exact boolean opt-in is
required before any store call because it uses the fixture evaluator.
`TaskClosure` is a frozen observation (key, `CLOSED` or `ALREADY_CLOSED`,
Task state, Task storage revision, evidence). Typed ineligible,
inconsistent-evidence and conflict errors.

Check order, each rule evaluated again on the exact Task head that becomes
`expected_revision`, with the Run head equal to the pinned revision:

1. Fixed point (B3): if the Task head is terminal with closure, derive the
   non-evaluation evidence from current immutable facts (Run head revision,
   receipt fingerprint, deterministic report selection below applied to the
   Task revision before the closing one) and compare it with the stored
   closure, without calling the evaluator (which rejects terminal Tasks).
   Equal returns `ALREADY_CLOSED`; any other terminal head is ineligible.
2. Task head RUNNING or RECOVERING with an attached Run.
3. Run head terminal, and it is the M1-04i projection fixed point for its
   retained receipt, checked through a new read-only pure helper exported by
   `core/run_projection.py` (never by calling `project_terminal_run`, which
   may write). A nonterminal Run, including one whose projection returned
   NEEDS_RECONCILIATION, is ineligible; the Task stays open.
4. Every Run artifact declared by the Task.
5. Run COMPLETED: the Task must pin an evaluation plan. Select the last
   validation reference whose verified bytes decode to a report with
   `plan_sha256` equal to the pin and `task_input_sha256` equal to
   `task_evaluation_input_sha256(current task)`; none is ineligible.
   Recompute with `evaluate_fixture_task(current task, report.plan,
   execution_store, content_store, evaluated_at=max(report.evaluated_at,
   task.updated_at), fixture_test_only=True)`; every field except
   `evaluated_at` must equal the published report, else inconsistent
   evidence. The outcome selects COMPLETED or FAILED.
6. Run FAILED or CANCELLED: no evaluation; Task FAILED or CANCELLED.
7. Write the terminal Task: state, `updated_at = finished_at = max(task
   updated_at, pinned Run updated_at)`, references unchanged, closure
   evidence, fixed sanitized reason, content-addressed write ID (prefix at
   most eight characters), CAS on the checked head; only state, timestamps
   and closure may differ from the loaded head, verified before writing.

No clock is read. The per-Run Task projection in the execution bundle stays a
lagging nonterminal copy.

Explicit gap (N1): a COMPLETED Run whose Task has no plan pin, no report, or
only stale reports cannot be closed by M1-04k and stays open. A Task
abandonment or cancellation operation is later work; M1-04k tests pin this
ineligibility.

M1-04k acceptance: COMPLETED for a fake SUCCEEDED Run with a passing report;
FAILED for mismatching bytes, FAILED and CANCELLED for failed and cancelled
fake Runs; ineligibility without writes (fixture gate first, PENDING,
WAITING or terminal Task, nonterminal or reconciliation-pending Run, a
terminal Run that is not the projection fixed point, undeclared artifact,
the N1 cases, a stale report not selected while a fresh one is); fabricated
report bytes give inconsistent evidence; `ALREADY_CLOSED` after a crash
after commit; child exit before and after the actual Task commit; two
closers; closer versus a concurrent Task transition; after closure, bridge
replay is a no-op and publication and projection are refused or no-ops;
locked checks, installed-wheel smoke and independent review.

## Exclusions

UNKNOWN or NEEDS_RECONCILIATION resolution, user-requested cancellation or
abandonment of an attached Task, WAITING-state closure, retries or
multi-Run Tasks, report authentication beyond the stated boundary, product
evaluator policy or natural-language acceptance, per-Run Task projection
updates, Runtime ownership, HTTP/UI and live providers. Cross-store
atomicity is not claimed; every bound fact is immutable before the single
closing write.
