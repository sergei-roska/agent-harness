# Configuration storage

Status: independently accepted M1-01a/M1-02 slice. `SQLiteConfigurationStore` implements synchronous persistence for immutable `ProjectDefinition` revisions and `ConfigurationSnapshot` records. It does not implement TaskStore/history, Runtime startup, action authorization, secret storage, graph reconciliation, or provider feasibility.

## API

Construct `SQLiteConfigurationStore(path: pathlib.Path, timeout: float = 1.0)` with an explicit caller-selected path. The path is resolved to an absolute location at construction, and its parent directory must already exist. The implementation does not discover a database, create a Runtime, or read credentials. All methods are synchronous; asynchronous callers must offload them from the event loop.

The `ConfigurationStore` Protocol provides:

- `save_project_revision(project, expected_previous_revision) -> SaveResult`, where results are `CREATED` or `UNCHANGED`.
- `get_project_revision(project_id, revision)`, `get_latest_project(project_id)`, and `list_projects()`. Listing returns latest definitions sorted by project ID.
- `save_snapshot(snapshot) -> SaveResult` and `get_snapshot(project_id, snapshot_id)`.

Missing reads return `None`. Saving a snapshot whose embedded project revision is absent raises `ProjectRevisionMissing`. A project revision conflict, snapshot-key conflict, unsupported format, corrupt data, or unavailable/busy database has a distinct `StorageError` subclass. Error text is fixed and sanitized; SQL and payload content are not included. Invalid API scalar types/IDs raise `ValueError` or `TypeError` before SQL is run.

## Immutable and concurrent writes

A project's first saved revision is exactly 1 and expects `None`. Each new revision must be current revision + 1 and supply the exact current revision as its expected value. Existing identical revision content is idempotent and returns `UNCHANGED`, including after the head has advanced; it never moves the head. Reusing an immutable key for different data, stale expectations, and gaps raise `ProjectRevisionConflict` without changing rows or the head.

Each write takes a short `BEGIN IMMEDIATE` transaction. Inserting a revision and advancing its head commit atomically, serializing competing writers across independent SQLite connections. Snapshots are keyed by `(project_id, snapshot_id)` and revisions by `(project_id, revision)`. The full embedded project model must equal the already stored revision. Exact retry returns `UNCHANGED`; differing content for a used snapshot key raises `SnapshotConflict`. A snapshot may bind any stored historical revision. Rollback is represented by saving a new revision with earlier values; existing revision and snapshot payloads are never rewritten.

Transactions and connections are operation-scoped and explicitly committed or rolled back. Foreign keys are enabled for every connection. The default journal mode is SQLite DELETE. The configurable SQLite timeout must be finite and in `(0, 30]` seconds; lock waits are bounded and report `StorageUnavailable`. Open, permission, read-only write, disk-I/O, full-disk capacity, and busy failures report `StorageUnavailable`. This design does not guarantee coordination or durability on network filesystems, across machines, or after hardware/power failure.

## Format and recovery

Schema version 1 is identified by SQLite `application_id`, `user_version`, and a `metadata` format ID/version pair. It contains exactly four application tables:

- `metadata(key, value)` stores the format identity.
- `project_revisions(project_id, revision, payload)` stores validated model JSON under a composite primary key.
- `project_heads(project_id, revision)` points to a stored revision with a composite foreign key.
- `snapshots(project_id, snapshot_id, revision, payload)` stores immutable JSON with a composite key and project-revision foreign key.

Opening acquires `BEGIN IMMEDIATE` before reading any format identity or schema object, so simultaneous first constructors decide ownership from one locked snapshot. A recognized schema is validated and the read/initialization lock is released; only an empty SQLite database is initialized. Opening therefore requires an available write lock; a read-only database mode is not offered. A foreign/nonempty database, unknown identity, newer/unsupported version, unexpected tables/columns, or incompatible relationships is rejected before schema changes. There is no migration, repair, or implicit adoption. Back up a closed database before any external file-level maintenance. If stored JSON, model data, key columns, heads, or references are broken, reads fail with `StorageCorruptionError`; missing user-requested keys remain `None`. The implementation does not silently repair damaged data.

## Verification evidence

Run with the repository's locked Python 3.13.12 toolchain:

```sh
uv sync --locked
uv run --locked pytest -q tests/unit/test_configuration_store.py
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy src tests
uv run --locked pytest -q
uv build --wheel --sdist --out-dir dist
git diff --check
```

The focused tests cover close/reopen round trips and Unicode, project-scoped colliding snapshot IDs, immutable retries/conflicts and rollback-as-new-revision, historical snapshots, exact project binding, two-connection stale-writer races, failed-write atomicity, bounded busy errors, child-process exit before/after the actual store commit, unsupported database formats, and malformed or mismatched stored data. Process exit tests demonstrate process-crash transaction visibility only; they do not establish power-loss durability or exactly-once effects.

Accepted evidence: 15 focused tests and 137 full-suite tests passed with locked sync, Ruff lint/format, strict typing, wheel/sdist and diff checks. Independent review reproduced and verified the repaired concurrent-initialization case; the synchronized lock-order regression and 20 concurrent first-open rounds passed. The built wheel also passed a source-external Python 3.13.12 install/import and real store save/reopen smoke check.

F01 capacity-error evidence: six shared regressions cover real SQLite FULL from a tiny page-count limit, the exact message-only fallback, sanitized unavailable failures and retained corruption/foreign-format errors across configuration, execution and invocation stores. The combined 224-test suite passed; no real disk was filled and no persistence format changed.
