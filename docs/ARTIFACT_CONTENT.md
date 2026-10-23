# Artifact content storage

Status: M1-04d passed independent persistence-risk acceptance; source commit
`ed2978c`. It adds a standalone provider-neutral byte store. Artifact records
remain owned by execution history; this store does not publish records into that
history or decide whether a Task result is accepted.

## API

`ArtifactContentStore` is a synchronous Protocol:

```python
save_artifact(record: ArtifactRecord, content: bytes) -> SaveResult
read_artifact(record: ArtifactRecord) -> bytes | None
```

`SQLiteArtifactContentStore(path, *, timeout=1.0,
max_content_bytes=1048576)` owns one explicit SQLite path, resolved at
construction. The parent directory must already exist. Timeout must be finite
and in `(0, 30]`. The content bound must be an actual integer from 1 through
16 MiB; booleans are rejected. The default read and write bound is 1 MiB.

The locator is `harness-artifact:sha256:<lowercase-sha256>`. Use
`artifact_locator(digest)` to construct it. It is an opaque Harness identifier;
the store never interprets it as a path, URL, or provider input. Each stored row
contains complete `ArtifactRecord` JSON and bytes under the composite
Project/Task/Run/Artifact key. The two values commit together in one immutable
row. Exact replay returns `SaveResult.UNCHANGED`; changed metadata or bytes
under the same scoped key raises `ArtifactContentConflict`. Equal labels in
different scopes are independent.

`read_verified_artifact(reference, history, content_store)` looks up the exact
record in `ExecutionHistory`, requires its Artifact ID and full RunScope to
match the reference, reads content through the supplied port, and independently
checks locator, hard size bound, byte count, and SHA-256 before returning bytes.
Earlier Run records are supported. Missing or mismatched history raises
`ArtifactHistoryError`; missing content raises `StorageUnavailable`; invalid
returned bytes raise `StorageCorruptionError`. The history and byte store are
separate databases and are not atomically updated together.

## Format and failure behavior

Schema v1 has application ID `1096111176`, format ID
`agent-harness-artifact-content-store`, and SQLite `user_version=1`. It uses
`metadata` and `artifact_contents` tables. Metadata JSON is limited to 16 KiB;
content is limited to 16 MiB by the format regardless of the per-store bound.
F02, source commit `a616e32`, corrected the initial pre-release application ID
`1096111175`, which collided with the offline graph. Files with that former ID
are rejected without migration or repair. Other store identities are unchanged.
Reads check stored metadata and BLOB types and lengths before fetching either
value, then validate the complete record, key, byte count, locator, and digest
inside one SQLite read transaction. Stored content beyond the configured read
bound raises `ArtifactContentSizeError`, never a missing result.

Only a genuinely empty SQLite database is initialized, after acquiring a write
transaction. Foreign, newer, modified, or unexpected schemas are rejected
without repair or migration. Busy, unavailable, and FULL errors are sanitized
as `StorageUnavailable`. Malformed stored values raise
`StorageCorruptionError`; unsupported database identities raise
`UnsupportedStorageFormat`. Caller type, locator, identity, digest, length, and
configured-bound errors are rejected before mutation.

## Evidence and boundaries

Focused tests cover binary and empty content, reopen, exact retry, metadata and
byte conflicts, Project/Task/Run scope isolation, input validation including
equal-length digest mismatches, corrupt type/hash/length/key data, read-bound
and hard-ceiling enforcement before metadata or BLOB retrieval, prior-Run lookup
through SQLite execution history, mismatched history and dishonest content
ports, foreign and modified formats, concurrent initialization and writers,
busy/FULL classification, and child exits around the actual commit call. Run
`uv run --locked pytest -q tests/unit/test_sqlite_artifacts.py` (22 passed).
F02 adds five actual-header/cross-format tests; the combined identity, artifact
and offline graph suite passed 70 tests and the full suite passed 294.
The delivery record and repository-wide verification are tracked in the
[M1-04d master plan entry](MASTER_PLAN.md#22-m1-04d-standalone-artifact-content).

This is a trusted local SQLite boundary, not security isolation from a hostile
in-process caller or file writer. SQLite transaction tests do not establish
power-loss durability, hardware guarantees, or exactly-once external effects.
Cross-store atomicity, publication into execution history, Task completion or
acceptance, locator dereferencing, deletion, and garbage collection are out of
scope. Orphaned byte rows are safe. No live provider or model is involved.
