# Task journal closure evidence (M1-04j)

Status: M1-04j passed independent acceptance; source commits `ea86c26`,
`1210133` and `ee4a0df`. The accepted design is
[TASK_CLOSURE_DESIGN.md](TASK_CLOSURE_DESIGN.md) Part A; this document records
what the code does. It extends the [Task journal](TASK_STORAGE.md) so that
COMPLETED, FAILED and CANCELLED are accepted after Run attachment, but only
with pinned closure evidence that the journal itself verifies on every write,
current read, history read and replay. It does not coordinate the closure
(see the accepted [closure coordinator](TASK_CLOSURE_COORDINATOR.md), M1-04k), call a provider, own a process, reconcile UNKNOWN
outcomes, cancel on user request, or expose HTTP/UI behavior. No accepted
product Role or live model is involved.

## Contracts moved (behavior-neutral)

The evaluation plan, report, input digest, canonical report bytes and
`EvaluationValidationError` now live in `agent_harness.contracts.evaluation` so
that the `state` layer can decode a bound report: `ArtifactExpectation`,
`FixtureEvaluationPlan`, `ArtifactCriterionResult`, `TaskEvaluationReport`,
`task_evaluation_input_sha256`, `encode_evaluation_report`,
`decode_evaluation_report`. `agent_harness.core`, `core.evaluation` and
`core.publication` re-export the same objects (same class identity, same
canonical bytes, same errors). `evaluate_fixture_task` stays in
`core/evaluation.py`; `core/publication.py` keeps its own canonical-JSON helper
for write IDs.

## Models and store ports

`agent_harness.state` exports:

- `TaskClosureEvaluation(report_ref, report_sha256, plan_sha256, outcome)` with
  outcome `PASSED` or `FAILED`.
- `TaskClosureEvidence(run_storage_revision, run_state, attempt_id,
  invocation_fingerprint, evaluation)` with `run_state` COMPLETED, FAILED or
  CANCELLED and `evaluation` optional.
- `TaskClosurePortsMissing(StorageError)`.

`StoredTaskRecord` and `TaskWriteRequest` gain `closure: TaskClosureEvidence |
None = None`; `validate_task_write_receipt` compares it. The key is omitted from
JSON when `None`, so closure-free requests, receipts and digests are
byte-identical to M1-04f (pinned by a literal-bytes test). The SQLite schema,
application ID and format version are unchanged. A build older than M1-04j
reading a closure receipt fails closed and reports corruption (unknown field),
not an unsupported format; this is accepted for the pre-release format.

`SQLiteTaskStore(path, configuration_store, execution_store, *,
invocation_history=None, content_store=None, timeout=1.0)`. Closure validation
needs all three: the execution store must also provide
`get_run_revision` (`ExecutionRunHistory`), plus the invocation history and the
artifact content store. Writing, reading, history-reading or replaying any
chain that contains closure evidence without them raises
`TaskClosurePortsMissing`. Chains without closure behave as before and need no
new port. Reading a closed Task therefore requires the invocation and content
stores to be supplied and available.

## Lifecycle

- RUNNING or RECOVERING with an attached Run can move to COMPLETED, FAILED or
  CANCELLED only with `closure`. WAITING states must resume first. PENDING to
  FAILED or CANCELLED stays unattached and requires `closure` None. Every
  nonterminal write requires `closure` None. Terminal states are immutable
  (exact replay still returns the original receipt).
- Outcome table; any other combination is a `TaskStoreConflict`: COMPLETED needs
  `run_state` COMPLETED and evaluation PASSED; FAILED needs `run_state` FAILED
  with no evaluation, or `run_state` COMPLETED with evaluation FAILED;
  CANCELLED needs `run_state` CANCELLED with no evaluation.
- A closing write cannot change artifact references; `finished_at ==
  updated_at`, not before the previous Task `updated_at` and not before the
  pinned Run revision's `updated_at` (also rechecked on read).
- With an evaluation, the Task pins `evaluation_plan_sha256` equal to
  `plan_sha256` and `report_ref` is one of its validation references.

## Bindings

Verified on write (reference or conflict errors, nothing stored) and on every
read, history read and replay (corruption):

1. Run revision: `get_run_revision` returns the selected Run's receipt at
   `run_storage_revision` whose Run state equals `run_state`; on a new write it
   is also the current Run head.
2. Shape: exactly one Step and one Attempt; Attempt ID equals `attempt_id`;
   Step and Run states equal `run_state`; the Attempt outcome maps to
   `run_state` (SUCCEEDED, FAILED, CANCELLED).
3. Invocation: the retained invocation of the Attempt is RECEIVED, its receipt
   fingerprint equals `invocation_fingerprint`, its result outcome maps to
   `run_state`, `process_terminated` is true, effects are not UNKNOWN, and the
   Attempt's `started_at` and `finished_at` equal the result's. This binds the
   terminal Run facts to the retained provider outcome independently of any
   execution writer (an Attempt that says SUCCEEDED over a FAILED receipt is
   rejected).
4. Every artifact in the pinned bundle is declared by the Task in either
   category.
5. Evaluation, present exactly when the table requires it: the report record is
   in the pinned bundle with `content_sha256 == report_sha256`; its bytes are
   read with `read_verified_artifact` (1 MiB bound), decoded with
   `decode_evaluation_report`, and must carry the Task's Project, Task and
   snapshot IDs, `plan_sha256`, `task_input_sha256 ==
   task_evaluation_input_sha256(task)` and the claimed outcome. A claimed PASSED
   over a bound FAILED report is a `TaskStoreConflict` on write.

Error classes for the report bytes: `read_verified_artifact` failures keep their
meaning on write and read alike (missing bytes `StorageUnavailable`, invalid
bytes `StorageCorruptionError`). A missing or mismatched history record, an
undecodable report or a claim mismatch is `TaskReferenceError` (or
`TaskStoreConflict` for outcome and plan claims) on write and
`StorageCorruptionError` on read.

## Trust boundary

The journal verifies that the claimed outcome is the outcome recorded in the
bound, byte-verified report. It does not recompute the comparison from result
bytes on every read; recomputation belongs to publication (M1-04h) and the
closure coordinator (M1-04k). A trusted in-process caller that inserts
fabricated report bytes directly into the stores is outside this boundary:
ports are trusted capabilities, not a sandbox. Completion now rests on a bound,
decoded, verified report plus a receipt-consistent terminal Run, not on
schema-valid references or provider success alone. Cross-store atomicity is not
claimed; every bound fact is immutable before the single closing write.

## Checks

`tests/unit/test_task_closure_evidence.py` uses real SQLite stores and builds
valid closure facts through the offline bridge, the M1-04h publisher and the
M1-04i projector. It covers the A1 export identity, closure-free serialization
bytes, the full outcome table, lifecycle and chronology rules, every binding
violated on write (typed error, no mutation) and in stored data (corruption on
current read, history read and replay) through direct database edits and
delegating store views, the report byte error classes, missing ports, exact
replay after reopen, and terminal immutability. Locked setup and checks are in
the [README](../README.md).
