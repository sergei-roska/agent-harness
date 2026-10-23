# M1-04h artifact and evaluation-report publication design

Status: lead design, amended after independent decision review (findings F1,
F2 and N1-N5 resolved below). Implemented and independently accepted in
source commit `ba1f466`; see [Artifact Publication](ARTIFACT_PUBLICATION.md).
This slice is local, provider-neutral store coordination. It does not complete
or accept a Task, terminalize a Run, execute a provider, own a process, or
expose HTTP/UI behavior. No accepted product Role or live model is involved.

## Goal

Publish caller-supplied bytes as an immutable artifact of a Task's selected Run
and declare it as a Task reference, in one fixed recoverable order across three
separate existing stores:

1. bytes and complete metadata into the `ArtifactContentStore`;
2. the `ArtifactRecord` into the Run bundle through `ExecutionStore` CAS;
3. the `ArtifactReference` into the current Task through `TaskStore` CAS.

Also serialize a `TaskEvaluationReport` deterministically and publish it as the
Task's validation artifact through the same path. This produces the durable
evidence the later post-Run closure protocol will check. Closure itself remains
a separate slice.

No new database, schema or dependency is introduced. Existing store protocols
and formats are unchanged. The encoded evaluation report is a new durable
artifact byte format and is versioned and pinned as described below.

## Public API

New core module `agent_harness/core/publication.py`; exports follow the
existing `agent_harness.core` pattern. Names may improve during implementation;
semantics may not.

- `publish_result_artifact(record, content, *, task_key, task_store,
  execution_store, content_store, invocation_history) -> ArtifactPublication`.
  Publishes one RESULT reference. There is no public way to publish arbitrary
  bytes as a VALIDATION reference.
- `encode_evaluation_report(report) -> bytes` and
  `decode_evaluation_report(content) -> TaskEvaluationReport`. Encoding is UTF-8
  of compact JSON with sorted keys, ASCII escapes and non-finite values
  forbidden, over `report.model_dump(mode="json")` (the same project encoding
  as the evaluator digests; not RFC 8785). `decode(encode(r)) == r` and
  `encode` is deterministic. Decoding accepts at most 1 MiB, parses through
  the JSON-mode model boundary (`model_validate_json` or equivalent), and
  rejects non-UTF-8, duplicate keys and any value that does not re-encode to
  the identical bytes. The format is versioned by the report's
  `schema_version`, `evaluator_id` and `evaluator_version`; a test pins the
  exact bytes of one fixture report so a dependency upgrade that changes the
  rendering fails visibly instead of making retained reports undecodable.
- `publish_evaluation_report(report, *, artifact_id, created_at, task_key,
  task_store, execution_store, content_store, invocation_history,
  fixture_test_only=False) -> ArtifactPublication`. Requires the exact boolean
  opt-in before any store call, because the report is fixture evaluator
  output. Builds the record itself: selected Run scope, media type
  `application/json`, byte count, SHA-256 and `artifact_locator(digest)`.
- `ArtifactPublication`: frozen schema-v1 model with the reference, category
  (`RESULT` or `VALIDATION`), complete record, the Run storage revision and the
  Task storage revision at which the artifact and reference were observed
  after publication.
- Typed errors: a portable `ArtifactPublicationError` base with distinct
  ineligible-state and conflict subclasses. Existing `StorageUnavailable`,
  `StorageCorruptionError`, `ArtifactContentConflict`, `ArtifactHistoryError`
  and caller `TypeError`/`ValueError` keep their meaning. Lost CAS races from
  the execution or Task store are reported as the publication conflict with
  the original cause chained.

All stores are trusted in-process capabilities supplied explicitly by the
caller. The execution store, the Task store's execution store and the
invocation history must refer to the same execution history; a mismatch
surfaces as an existing history/reference error, not a silent fork.

## Eligibility

All rules below are checked before the first write, so an ineligible request
writes nothing. They are checked again, authoritatively, on the exact
`StoredExecutionBundle` whose revision becomes the Run write's
`expected_revision` and on the exact Task head whose revision becomes the Task
write's `expected_revision` (F1). A head that changed in between is re-checked
in full; failure then stops before that store's write and leaves at most safe
orphan bytes or an undeclared Run artifact. The CAS on that same revision is
the fence against a concurrent writer.

- Inputs: exact types; `record` is a valid `ArtifactRecord`; `content` is
  `bytes`; byte count, SHA-256 and locator `artifact_locator(sha)` match the
  bytes; the content store bound applies. `record.created_at` must not be
  later than one clock observation taken before the first write (N1). The
  clock is an injectable callable returning an aware UTC time, defaulting to
  the system clock; it bounds the input only and is not used to derive any
  stored timestamp.
- Task: the current journal Task for `task_key` exists, is RUNNING,
  WAITING_FOR_QUOTA, WAITING_FOR_APPROVAL or RECOVERING, and its
  `current_run` equals `record.scope`. PENDING and terminal Tasks are
  ineligible.
- Run: the bundle for that scope exists and its Run state is nonterminal. A
  terminal Run is closed to publication in this slice; the closure protocol
  decides later whether to relax this. `record.created_at` must not precede
  `run.created_at`.
- Settled execution: the offline graph bridge fences the Run head revision it
  pinned. A Run write between that pin and checkpoint projection would leave
  the bridge permanently INCONSISTENT. Publication therefore requires (F2):
  if the bundle has Attempts, every Attempt has a retained invocation record
  in phase RECEIVED (via
  `ProviderInvocationHistory.get_invocation_for_attempt`) and
  `run.checkpoint_ref` is non-null; if the bundle has no Attempts,
  `run.checkpoint_ref` must be null and no invocation check applies. Missing,
  PLANNED or DISPATCHED invocations and a missing checkpoint projection are
  ineligible. UNKNOWN or incomplete responses do not block publication;
  publication makes no outcome claim.
- Categories (N2): a reference is identified by its exact `ArtifactReference`
  (Artifact ID plus full scope). A reference already present in the other
  category is rejected in both directions, so one artifact is never both a
  result and a validation reference through this API.
- Report only:
  - The Task is RUNNING or RECOVERING (the evaluator's accepted states).
  - The report's Project, Task and snapshot IDs equal the current Task;
    `report.task_input_sha256 == task_evaluation_input_sha256(task)`; the
    Task's pinned `evaluation_plan_sha256` exists and equals
    `report.plan_sha256`; `created_at >= report.evaluated_at`.
  - The report is recomputed (N3): `evaluate_fixture_task(current task,
    report.plan, execution_store, content_store,
    evaluated_at=report.evaluated_at, fixture_test_only=True)` must return a
    report equal to the supplied one. A hand-built or stale report is
    rejected without writes. This binds the published bytes to verified
    evidence at publication time; it is not authentication, and closure must
    still recompute rather than trust a stored report.
  - A report published before a later result publication becomes stale: its
    input digest no longer matches. It stays in the append-only validation
    list; closure must select only a report whose digest matches the final
    Task inputs.
- Already published (N5): before any report-specific or derived-state check,
  if the exact reference is already in the target category of the current
  Task, the Run history holds the identical record and the verified read
  succeeds, return the verified no-op observation. This keeps re-invocation of
  a completed publication successful even after later Task updates.
- The complete new Run bundle and Task request are built and model-validated
  in memory before saving bytes.

## Ordering, idempotency and timestamps

1. Save bytes and record. Exact retry returns `UNCHANGED`; changed bytes or
   metadata under the scoped key is `ArtifactContentConflict`.
2. Reload the Run head. If the artifact ID is already present with an identical
   record, skip. A different record under that ID is a conflict. Otherwise
   append the record after existing artifacts and write with
   `expected_revision` equal to the loaded head.
3. Reload the Task head. If the reference is already present in the target
   category, skip. Otherwise append it at the end of that category in a
   same-state write with `expected_revision` equal to the loaded head and a
   fixed sanitized reason.
4. Verify: `read_verified_artifact(reference, execution_store, content_store)`
   succeeds and the current Task contains the reference. Return the
   observation.

No new clock is read. Derived timestamps are deterministic functions of the
inputs and loaded state:

- `run.updated_at = max(run.updated_at, record.created_at)`;
- the per-Run Task projection `updated_at = max(its updated_at,
  run.updated_at)` so the bundle invariant holds; its state and references are
  otherwise unchanged (it remains a lagging historical projection);
- journal `Task.updated_at = max(task.updated_at, record.created_at)`.

Only the artifact list and these timestamps may differ from the loaded bundle,
and only one category list and `updated_at` may differ from the loaded Task.
The implementation verifies this before writing, in the style of the offline
bridge's checkpoint-only projection check.

Write IDs are content-addressed: a short prefix plus lowercase unpadded
base32 of SHA-256 over canonical JSON of an encoding tag, the scope or Task
key, the expected revision and the complete requested bundle or Task request
without its write ID. A write ID is never reused with a different expected
revision or content. An exact re-request replays the original receipt; a lost
race produces a CAS conflict, never a changed-content reuse.

Re-invoking with identical inputs after any crash or conflict completes the
publication or reports the same skip. There is no internal retry loop and no
lock. Concurrent publishers are serialized only by each store's CAS.

The caller must retain the exact inputs for recovery (N5): the complete record
including `created_at` and the bytes, or the report, artifact ID and
`created_at`. The content store binds the complete record under its scoped
key, so a retry with a regenerated timestamp or different bytes is a permanent
`ArtifactContentConflict`, never a silent replacement. Write-ID prefixes are
at most eight characters so the full ID fits `OpaqueId`.

## Failure behavior

- Crash after step 1: orphan bytes are safe and unreferenced.
- Crash after step 2: the artifact is in Run history but not declared by the
  Task; evaluation cannot see it. Re-invocation appends the reference.
- Crash after step 3: complete; re-invocation is a verified no-op.
- Ineligible state or invalid inputs: no write to any store.
- Conflicting existing record, bytes or ID: no further step runs; nothing is
  repaired or overwritten.

Publication never changes a Task state, never writes COMPLETED or a terminal
state, never changes a Run state, Step, Attempt, Action, approval or checkpoint
reference, and never calls a provider. After publication, re-running the
offline driver for the settled invocation remains a no-op without an adapter
call or Run write.

## Acceptance

Focused tests with real disposable SQLite configuration, execution, invocation,
Task and artifact-content stores:

- result publication end to end: verified read, Run history record, Task
  reference order, unchanged state and non-artifact bundle fields, derived
  timestamps;
- publication only into the Task's one selected Run; colliding labels in
  other scopes stay independent;
- every ineligibility case, with database bytes and row counts unchanged:
  missing/PENDING/terminal Task, wrong Run, terminal Run, early or future
  `created_at`, each unsettled invocation phase, missing checkpoint
  projection, a zero-Attempt Run with a checkpoint reference, invalid
  record/bytes, over-bound content, report pin mismatches, a fabricated or
  stale report, a WAITING Task for a report, and the fixture gate before any
  store call;
- the F1 window: eligibility passes on a zero-Attempt head, an Attempt is
  appended and the bridge pins that revision before the publication write;
  publication refuses or loses its CAS, and the bridge still projects;
- conflicts: same artifact ID with different record or bytes, a reference
  already present in the other category (both directions), lost CAS races in
  both stores;
- re-invocation of a completed report publication after a later Task
  transition returns the verified no-op;
- idempotency: exact re-invocation after success; child-process exit
  immediately before and after each of the three actual commits followed by
  successful re-invocation with exactly one record, one reference and no
  extra revisions;
- concurrency: two processes publishing the same artifact and two publishing
  different artifacts to one Run; no duplicate or lost reference after
  re-invocation;
- report encoding: deterministic bytes, a pinned golden byte fixture, exact
  round trip, strict decode rejection cases including the 1 MiB bound;
- integration: offline bridge with the fake adapter, result publication,
  `evaluate_fixture_task` on the current journal Task, report publication,
  Task still nonterminal with the validation reference; driver replay after
  publication is a no-op with zero adapter calls and no Run write (its
  observation reports the new head revision, which is expected).

Required: locked sync, focused and full pytest, Ruff lint/format, strict mypy,
wheel/sdist, diff/ASCII/local-link checks, a source-external installed-wheel
publication smoke and independent review.

## Exclusions

Task COMPLETED/FAILED after Run attachment, Run/Step/Attempt/Action terminal
projection, evaluation-report authority or authentication, natural-language
acceptance, product evaluator policy, workspace or file import, locator
dereferencing, deletion or garbage collection, multi-Run publication, Runtime
ownership, HTTP/UI and live providers. Cross-store atomicity is not claimed;
the fixed order and idempotent re-invocation are the recovery mechanism.
