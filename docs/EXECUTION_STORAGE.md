# Execution storage boundary

Status: independently accepted M1-01b interface and validation slice. This document defines a synchronous per-Run bundle and artifact-history boundary. It does not implement a TaskStore/history backend or lifecycle engine.

## API

`agent_harness.state` exports the following frozen schema-v1 contracts:

- `StoredExecutionBundle(storage_revision, bundle)` holds one validated `ExecutionBundle`. `storage_revision` is a strict positive integer. The storage key is the scope in `bundle.run.scope`; callers must not supply ambient scope. Its embedded Task is a per-Run projection and does not represent the authoritative latest Task across Runs.
- `ExecutionWriteRequest(write_id, bundle, expected_revision)` requests an immutable Run-bundle write. The opaque `write_id` is scoped to that Run. `expected_revision=None` creates revision 1 only when the Run has no record; revision `n` compares and swaps from `n` to `n + 1`.
- `ExecutionWriteReceipt(write_id, stored, committed_at)` identifies the exact committed record and an aware storage timestamp. `validate_execution_write_receipt(request, receipt)` raises `ValueError` if the write ID, complete bundle content, or expected next revision differs. `committed_at` is a claimed storage fact; it does not authorize an operation or establish Task acceptance.
- `ExecutionStore` provides `get_run_bundle(scope)`, `write_run_bundle(request)`, and `get_artifact(reference)`. Missing reads return `None`. `ExecutionHistory` is the read-only artifact lookup port used by `resolve_task_artifacts(task, history)`.
- `resolve_task_artifacts` returns immutable, ordered `result_artifacts` and `validation_artifacts`. It checks each reference's Project/Task lineage, requires an exact artifact ID and complete producing `RunScope` match, and permits references from earlier Runs. It preserves category separation; one Artifact may occur in both categories. Missing or mismatched identity raises `ArtifactHistoryError`.

## Required backend behavior

These are obligations for any future backend, not behavior implemented by the Protocol or proven by these schemas:

- Commit the bundle revision, compare-and-swap decision, and write receipt atomically. A failed write must leave no partial record or receipt.
- An exact retry with the same Run-scoped `write_id` and same request must return its original receipt, even after later revisions. Reusing the ID with changed bundle content or expected revision must conflict.
- Compare the complete immutable bundle models. Do not add an implicit JSON canonicalization or hash format as a substitute for model equality.
- Require the pinned `ConfigurationSnapshot` to match the configuration repository before committing.
- Do not silently rewrite previously recorded action intents or known historical artifact identities during replay.
- Resolve artifacts by exact scope-qualified identity. Do not search other Projects or Tasks, infer a Run, substitute a current-Run artifact, or discard references.

Portable `ExecutionStoreConflict` and `ArtifactHistoryError` failures describe conflict and missing/mismatched history cases. There is no automatic retry, lock or ownership mechanism, artifact file/URL access, byte/digest check, live permission check, acceptance validator, Task transition authority, or current-Task index here. Snapshot pinning does not preserve revoked live permission.

## Evidence and boundaries

Tests validate schema strictness, immutability, JSON round trips, receipt matching, and exact artifact lookup behavior using a test-only in-memory lookup port. The port is a fixture, not a product Role, durable store, or persistence implementation. No backend conformance, atomicity, crash-recovery, or durability evidence exists yet. M1-01b closes only the interface and validation slice; actual TaskStore/history persistence and graph reconciliation remain M1-04 work.

Verification: 11 focused tests and 148 full-suite tests passed with locked sync, Ruff lint/format, strict typing, wheel/sdist and diff/ASCII checks. Independent shared-contract review passed. The installed wheel passed source-external import/schema and exact prior-Run artifact lookup checks. These results validate the declared schemas and resolver, not a persistence backend.
