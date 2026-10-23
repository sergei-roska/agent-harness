# Execution storage boundary

Status: M1-01b interfaces and validation plus the bounded M1-04a SQLite per-Run backend are implemented. This is not the full M1-04 TaskStore, a lifecycle engine, or a product Runtime.

## API

`agent_harness.state` exports the following frozen schema-v1 contracts:

- `StoredExecutionBundle(storage_revision, bundle)` holds one validated `ExecutionBundle`. `storage_revision` is a strict positive integer. The storage key is the scope in `bundle.run.scope`; callers must not supply ambient scope. Its embedded Task is a per-Run projection and does not represent the authoritative latest Task across Runs.
- `ExecutionWriteRequest(write_id, bundle, expected_revision)` requests an immutable Run-bundle write. The opaque `write_id` is scoped to that Run. `expected_revision=None` creates revision 1 only when the Run has no record; revision `n` compares and swaps from `n` to `n + 1`.
- `ExecutionWriteReceipt(write_id, stored, committed_at)` identifies the exact committed record and an aware storage timestamp. `validate_execution_write_receipt(request, receipt)` raises `ValueError` if the write ID, complete bundle content, or expected next revision differs. `committed_at` is a claimed storage fact; it does not authorize an operation or establish Task acceptance.
- `ExecutionStore` provides `get_run_bundle(scope)`, `write_run_bundle(request)`, and `get_artifact(reference)`. Missing reads return `None`. `ExecutionHistory` is the read-only artifact lookup port used by `resolve_task_artifacts(task, history)`.
- `resolve_task_artifacts` returns immutable, ordered `result_artifacts` and `validation_artifacts`. It checks each reference's Project/Task lineage, requires an exact artifact ID and complete producing `RunScope` match, and permits references from earlier Runs. It preserves category separation; one Artifact may occur in both categories. Missing or mismatched identity raises `ArtifactHistoryError`.

## SQLite per-Run backend

`SQLiteExecutionStore(path, configuration_store, timeout=1.0)` implements the synchronous `ExecutionStore` Protocol. The caller supplies an explicit `Path` and the exact configuration store; the resolved path is pinned at construction. Timeout must be finite and in `(0, 30]` seconds. It does not discover paths, credentials, or Runtime state. Connections are operation-scoped, enable foreign keys, and writes use short `BEGIN IMMEDIATE` transactions.

The owned database has a separate application ID, format ID and version from configuration and graph checkpoint databases. Version 1 has `metadata`, immutable `write_receipts`, and mutable `run_heads`. Receipts are scoped by the composite `(project_id, task_id, run_id, write_id)` key; storage revisions are unique within that Run. The head has a composite foreign key to its receipt. Initialization acquires `BEGIN IMMEDIATE` before reading identity and schema, so concurrent first opens decide from one locked snapshot. Only a genuinely empty database is initialized. Foreign, newer, or incompatible formats are rejected without migration or repair.

The request and receipt are fully validated on write and read. Every persisted revision is also checked against the exact snapshot in the supplied configuration store, so missing or changed configuration history fails closed as corruption. Exact request replay returns its original stored receipt after later revisions. Reusing a scoped write ID with changed content or expected revision conflicts. `expected_revision=None` creates revision 1 only for an absent Run; an integer must match the current head and creates its successor. Receipt insertion and head advancement commit atomically. A new request must match the complete snapshot returned by the supplied configuration store. Replay returns its stored facts without treating them as current authority.

Within a Run, the pinned snapshot cannot change. Previously recorded action intents and artifact records must remain under their IDs with exact identity/content. Known dispatch and finish timestamps and action artifact IDs cannot be erased or changed. A known terminal action outcome (`SUCCEEDED`, `FAILED`, or `CANCELLED`) cannot be rewritten; an `UNKNOWN` action may later resolve to an outcome while retaining its known facts. A successful action retains its exact result artifact IDs. This preserves recorded facts; it does not define a general Task or Run transition engine. Before a new write, Task artifact references to other Runs must resolve by exact artifact ID and complete scope in stored history for the same Project and Task. Reads and replay also validate these persisted prior-Run references against their exact producing history. Current-Run references are validated by `ExecutionBundle`. `get_artifact` reads only the exact producing Run and never searches another scope.

Open, permission, read-only write, disk, busy and timeout failures use sanitized `StorageUnavailable`; damaged payloads, key/head mismatches, history gaps and invalid stored references use `StorageCorruptionError`. Conflicting requests, CAS values, pinned snapshots, or removed facts use `ExecutionStoreConflict`; missing prior-Run artifacts use `ArtifactHistoryError`.

## Remaining boundaries

Portable `ExecutionStoreConflict` and `ArtifactHistoryError` failures describe conflict and missing/mismatched history cases. There is no automatic retry, lock or ownership mechanism, artifact file/URL access, byte/digest check, live permission check, acceptance validator, Task transition authority, or current-Task index here. Snapshot pinning does not preserve revoked live permission.

The backend persists a per-Run Task projection only. It does not select a global current Task across Runs. It is not integrated with graph checkpoints and defines no startup ownership, scheduler, lease, reconciliation, or restart protocol. Cross-database writes are not atomic. SQLite coordination/durability is not guaranteed across network filesystems, machines, or hardware/power loss. Artifact locator data is metadata only: files and URLs are not read, bytes/digests are not checked, and no artifact is declared truthful or accepted. Full M1-04 remains open.

## Evidence and boundaries

Focused SQLite tests cover close/reopen, project/task scope isolation with colliding labels, exact artifact lookup, prior-Run reference enforcement and atomic rejection, exact replay after a later version, changed-ID/CAS conflicts, a two-writer expected-head race, busy errors, foreign schema refusal, malformed stored payloads, configuration snapshot drift, retained dispatch and terminal action facts, valid resolution of unknown action outcomes, and child exit immediately before and after the actual SQLite commit. The commit-boundary process test demonstrates transaction visibility: both receipt and head are absent before commit or coherent after commit. It does not establish power-loss durability, exactly-once external effects, or Runtime recovery. Interface tests continue to cover schema strictness, immutability, JSON round trips, receipt matching and the reference resolver.

Focused command: `uv run --locked pytest -q tests/unit/test_sqlite_execution_store.py`. Full verification commands and observed counts are recorded in the change handoff; suite results do not establish Runtime, graph, provider, authorization, artifact-truth, or full M1-04 behavior.
