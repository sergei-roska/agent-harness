# Artifact and evaluation-report publication

Status: M1-04h passed independent acceptance; source commit `ba1f466`. The accepted
design is [ARTIFACT_PUBLICATION_DESIGN.md](ARTIFACT_PUBLICATION_DESIGN.md); this
document records what the code does. It is local, provider-neutral coordination
of three existing stores. It does not complete or accept a Task, terminalize a
Run, call a provider, own a process, or expose HTTP/UI behavior. No accepted
product Role or live model is involved.

## API

Module `agent_harness.core.publication`, exported from `agent_harness.core`:

```python
publish_result_artifact(record, content, *, task_key, task_store,
    execution_store, content_store, invocation_history, clock=None)
    -> ArtifactPublication
publish_evaluation_report(report, *, artifact_id, created_at, task_key,
    task_store, execution_store, content_store, invocation_history,
    fixture_test_only=False, clock=None) -> ArtifactPublication
encode_evaluation_report(report) -> bytes
decode_evaluation_report(content) -> TaskEvaluationReport
```

`publish_result_artifact` appends one RESULT reference. There is no public way
to publish caller bytes as a VALIDATION reference. `publish_evaluation_report`
requires the exact boolean `fixture_test_only=True` before any store call
(`EvaluationValidationError` otherwise), encodes the report, builds the record
itself (selected Run scope, media type `application/json`, byte count, SHA-256,
`artifact_locator(digest)`) and appends one VALIDATION reference.

`ArtifactPublication` is a frozen schema-v1 model: `reference`, `category`
(`RESULT` or `VALIDATION`), the complete `record`, and the Run and Task storage
revisions observed after verification. Errors: `ArtifactPublicationError` base,
`ArtifactPublicationIneligible` (request or stored state does not permit
publication) and `ArtifactPublicationConflict` (existing history conflicts, or
a compare-and-swap was lost; the store error is chained as `__cause__`).
Existing `StorageUnavailable`, `StorageCorruptionError`, `ArtifactContentConflict`,
`ArtifactHistoryError` and caller `TypeError`/`ValueError` keep their meaning.
Stores are trusted in-process capabilities supplied by the caller. The optional
`clock` is a callable returning an aware datetime, used only to bound
`record.created_at` (it may not be later than one observation taken before the
first write); it never derives a stored timestamp.

## Order and recovery

1. Save bytes and complete metadata in the `ArtifactContentStore`.
2. Reload the Run head, re-check Run eligibility on that exact bundle, append
   the `ArtifactRecord` and write with `expected_revision` equal to the loaded
   head. An identical record already present is skipped.
3. Reload the Task head, re-check on that exact head, append the
   `ArtifactReference` at the end of its category in a same-state write with
   `expected_revision` equal to the loaded head and a fixed reason
   (`Result artifact reference published.` or `Validation artifact reference
   published.`). A reference already present is skipped.
4. Verify with `read_verified_artifact` and the current Task head, then return
   the observation.

All eligibility rules run before the first write, so an ineligible request
changes no database. Orphan bytes after step 1 and an undeclared Run artifact
after step 2 are safe and unreferenced by the Task. There is no lock and no
internal retry; re-invoking with identical inputs after any crash or conflict
completes the publication or reports the same skip. The caller must retain the
exact inputs (the full record including `created_at` and bytes, or the report,
artifact ID and `created_at`): the content store binds the whole record under
its scoped key, so regenerated timestamps or different bytes raise
`ArtifactContentConflict`.

If the exact reference is already in the target category of the current Task,
the call first verifies the identical Run record and the byte read and returns
without any write, even after later Task transitions (for example into a
WAITING state that would otherwise make a report ineligible).

Derived timestamps are deterministic and no new clock is read:
`run.updated_at = max(run.updated_at, record.created_at)`; the per-Run Task
projection `updated_at = max(its updated_at, run.updated_at)`; journal
`Task.updated_at = max(task.updated_at, record.created_at)`. Only the artifact
list and these timestamps may differ in the Run write, and only one category list
and `updated_at` in the Task write; both are verified before writing. Write IDs
are `pa.` (Run) and `pt.` (Task) plus lowercase unpadded base32 SHA-256 over
canonical JSON of an encoding tag, the scope or Task key, the expected revision
and the complete request without its write ID, so an exact concurrent re-request
replays the original receipt and a lost race is a CAS conflict.

## Eligibility

- Task: exists, is RUNNING, WAITING_FOR_QUOTA, WAITING_FOR_APPROVAL or
  RECOVERING, and `current_run` equals the record scope. PENDING and terminal
  Tasks are ineligible.
- Run: the bundle exists and its state is nonterminal; `record.created_at` does
  not precede `run.created_at` and is not later than the clock observation.
- Settled execution: the offline bridge fences the Run head revision it pinned,
  so a Run write between that pin and checkpoint projection would leave it
  permanently INCONSISTENT. With Attempts, every Attempt needs a retained
  invocation in phase RECEIVED and `run.checkpoint_ref` must be set; without
  Attempts the checkpoint reference must be null. UNKNOWN or incomplete
  responses do not block. This is re-checked on the bundle that becomes the CAS
  base (the F1 window).
- Category: a reference present in the other category is a conflict in both
  directions; the same artifact ID with a different Run record or different
  bytes under the scoped content key is a conflict.
- Report only: the Task is RUNNING or RECOVERING; Project, Task and snapshot IDs
  match; `task_input_sha256` equals `task_evaluation_input_sha256(task)`; the
  Task's pinned `evaluation_plan_sha256` exists and equals `report.plan_sha256`;
  `created_at >= report.evaluated_at`; and `evaluate_fixture_task` recomputed
  at `report.evaluated_at` on the current Task equals the supplied report. This
  binds the bytes to verified evidence at publication time; it is not
  authentication. A report published before a later result publication is
  stale (its input digest changes) and stays in the append-only validation
  list; closure must select only a report whose digest matches the final
  inputs.

## Report byte format

`encode_evaluation_report` is UTF-8 (ASCII) compact JSON, sorted keys, ASCII
escapes, `allow_nan=False`, over `report.model_dump(mode="json")` (computed
properties `passed`, `outcome` and `plan_sha256` are not part of the bytes; the
project convention, not RFC 8785). `decode_evaluation_report` accepts at most
1 MiB, decodes strict UTF-8, rejects duplicate keys and non-finite numbers,
validates through `model_validate_json`, and rejects any input that does not
re-encode to the identical bytes (pretty-printing, key order, escapes, BOM,
trailing data, unknown fields). The format is versioned by the report's
`schema_version`, `evaluator_id` and `evaluator_version`; a test pins the exact
bytes of one fixture report so a dependency upgrade that changes the rendering
fails visibly.

## Evidence

`uv run --locked pytest -q tests/unit/test_artifact_publication.py` uses real
disposable SQLite configuration, execution, invocation, Task and artifact-content
stores and covers: end-to-end result and report publication with unchanged
Task/Run states and non-artifact bundle fields; Run-scope isolation; every
ineligible case with database file digests and row counts unchanged; the F1
window (an Attempt appended after the eligibility check is refused, and one
appended after the reload loses the CAS; the real offline bridge then projects
its checkpoint); conflicts and lost CAS races in both stores; report pin,
fabricated and stale rejection; the verified no-op after a later Task
transition; the offline bridge replay after publication (zero adapter calls, no
Run write); the golden report bytes and strict decode cases; child-process exit
before and after each of the three real commits followed by successful
re-invocation with one record, one reference and no extra revisions; and two
real processes publishing the same artifact (idempotent replay) and different
artifacts (one CAS loss, then completion) to one Run. The crash and concurrency
helper is `tests/artifact_publication_crash_worker.py`.

## Limits

Cross-store atomicity is not claimed; the fixed order and idempotent
re-invocation are the recovery mechanism. A terminal Run is closed to
publication in this slice. Not implemented: Task COMPLETED/FAILED after Run
attachment or Run terminal projection, evaluation-report authority or
authentication, natural-language acceptance, product evaluator policy, file or
workspace import, locator dereferencing, deletion or garbage collection,
multi-Run publication, Runtime ownership, HTTP/UI and live providers. SQLite
transaction tests do not establish power-loss durability or exactly-once
external effects.
