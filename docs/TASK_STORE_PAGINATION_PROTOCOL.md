# TaskStore v2 migration and project pagination protocol

Status: implemented and independently accepted as the M2 TaskStore v2 storage slice; see the
[acceptance record](MASTER_PLAN.md#107-m2-taskstore-v2-migration-and-pagination-accepted-2026-11-06).
The slice implements migration and bounded enumeration only. It does not implement a Runtime
owner, quota-wait reconciliation, dispatch, or Task scheduling. The accepted
[Task journal](TASK_STORAGE.md) remains authoritative for Task lifecycle and receipts.

## Scope and invariants

- `TaskStore` remains the authority for current Task heads and immutable write receipts. This
  protocol adds bounded read-only Project-scoped enumeration and the index needed to order pages.
- Task configuration, execution bundles, provider invocations, artifacts, quota-wait files, and
  Runtime control journals remain separate stores and authorities.
- Opening a v1 store never upgrades it. An explicit migration is required. Unknown or malformed
  formats fail closed; no repair, adoption, or implicit migration is allowed.
- The migration preserves every v1 request and receipt byte, write ID, storage revision, Task
  identity, and current head link. It adds only a validated immutable ordering key and its index.
- Enumeration returns at most the caller's validated page size, never exposes a cross-Project
  query, and validates each returned Task through the complete existing receipt chain.

## Version 2 storage format

The SQLite `application_id` remains `1096111177`; the format ID remains
`agent-harness-task-store`. Both SQLite `user_version` and the metadata `format_version` advance
from 1 to 2. The exact table set remains `metadata`, `write_receipts`, and `task_heads`. Version 2
adds one explicit index named `task_heads_project_created_task` and no other schema objects.

`metadata` and `write_receipts` keep the exact version 1 DDL. The version 2 `task_heads` DDL is:

```sql
CREATE TABLE task_heads (
  project_id TEXT NOT NULL,
  task_id TEXT NOT NULL,
  storage_revision INTEGER NOT NULL CHECK(storage_revision > 0),
  write_id TEXT NOT NULL,
  created_at_us INTEGER NOT NULL,
  PRIMARY KEY(project_id, task_id),
  FOREIGN KEY(project_id, task_id, storage_revision, write_id)
    REFERENCES write_receipts(project_id, task_id, storage_revision, write_id)
)
```

The exact added index DDL is:

```sql
CREATE INDEX task_heads_project_created_task
ON task_heads(project_id, created_at_us, task_id)
```

The v2 schema validator requires the exact application tables, index set, DDL, metadata values,
application ID, and user version. It rejects extra indexes, triggers, views, tables, or other
non-internal schema objects. New empty stores are initialized directly as v2.

`created_at_us` is signed UTC microseconds since the Unix epoch. Derive it from the normalized
aware `TaskRecord.created_at` using integer arithmetic only:

```text
utc = created_at.astimezone(UTC)
delta = utc - 1970-01-01T00:00:00+00:00
created_at_us = delta.days * 86400000000 + delta.seconds * 1000000 + delta.microseconds
```

Do not use floating-point timestamps, text ordering, or local time. The value is immutable for the
Task lifetime and must equal the value derived from every retained revision's Task input.

## Explicit v1-to-v2 migration

Expose one explicit migration entry point, `migrate_task_store_v1_to_v2`, taking the exact
absolute database path and the same configuration, execution, invocation-history, and
artifact-content ports needed to validate the store's full Task chains. It returns a bounded
receipt with source version, target version, migrated Task count, and migrated write-receipt
count only after commit. The operation refuses v2, unknown versions, foreign identities, and
noncanonical or unsafe paths; callers then open the result with `SQLiteTaskStore` normally.

Migration contract:

1. Acquire `BEGIN IMMEDIATE` before reading identity, schema, or rows. Validate the exact v1
   application ID, format ID, metadata, tables, DDL, and absence of extra objects while holding
   the write reservation. A competing writer or migrator cannot commit between validation and
   conversion.
2. Enumerate the union of scoped keys in `task_heads` and `write_receipts`. Each key must have
   exactly one current head and a complete receipt chain. Reject orphan receipt scopes, heads
   without receipts, missing heads, gaps, invalid request/receipt links, invalid timestamps,
   invalid Task transitions, or immutable-input drift. Use the same full-chain validation rules as
   normal v1 TaskStore reads; migration must not bypass closure or referenced-history checks.
3. Derive `created_at_us` from the latest validated Task head. Confirm every revision has the same
   immutable `created_at` value. Store rows in a transaction-local replacement table; do not
   rewrite `request_json` or `receipt_json`.
4. Replace `task_heads` with the exact v2 table, restore every head link and ordering key, create
   the exact index, update metadata format version and SQLite `user_version`, and preserve the
   application ID. Keep all operations in the same transaction.
5. Validate the exact v2 schema, foreign-key check, row count, Task keys, head links, and derived
   ordering keys before commit. Any error rolls back to the unchanged v1 schema and data. Busy,
   FULL, and I/O failures use the existing sanitized `StorageUnavailable` behavior; persisted
   inconsistency uses `StorageCorruptionError`; unsupported format uses
   `UnsupportedStorageFormat`.

The one-time migration may scan all Task scopes and receipt chains. It makes no power-loss or
cross-database atomicity claim. A caller must stop writers and make a closed-database backup
before an operational migration. The code does not silently create, select, or migrate the product
catalog or any other store.

## Bounded Project-scoped page API

Add immutable contract models `TaskPageCursor` and `TaskPage` and add
`TaskStore.list_project_tasks(project_id, *, after, page_size) -> TaskPage`.

- `page_size` is a strict integer from 1 through 128; booleans are invalid.
- `after` is `None` or a cursor containing the exact `project_id`, signed 64-bit `created_at_us`,
  and valid `task_id`. A cursor from another Project is refused.
- `TaskPage.items` contains at most `page_size` `StoredTaskRecord` values ordered strictly by
  `(created_at_us, task_id)`. Each indexed key must be recomputed from the validated current Task
  head before it is returned. A mismatch is corruption.
- `next_cursor` is the last returned key only when an additional row exists; otherwise it is
  `None`. Empty pages have no cursor. The cursor is traversal state, not a Task authority or
  durable checkpoint.
- Each page reads the selected heads and validates their complete receipt chains in one SQLite
  read transaction, so one returned page is internally consistent. Normal pagination uses the
  composite index and `LIMIT page_size + 1`; `EXPLAIN QUERY PLAN` must show no full Project scan
  or temporary sort.
- There is no global snapshot across pages. A stable set has no duplicate or missing entries.
  Task IDs and creation keys cannot change, and the store has no delete operation. A Task inserted
  behind the current cursor may appear only on the next pass; callers restart a complete pass from
  `after=None` and never persist a cursor as the sole recovery position. A returned head can become
  stale after its page read, so a caller must re-read through the authoritative store before any
  state-changing action.

The enumerator provides discovery only. It does not choose an Agent, inspect quota, schedule a
Task, rebuild a quota-wait record, claim a visit, dispatch a provider, or change Task state.

## Acceptance evidence

- Exact v1 and v2 schema, application ID, format metadata, user version, and extra-object refusal.
- Constructor refuses v1 without changing schema or stored bytes; new empty stores start at v2.
- Empty and populated migrations, multiple revisions, tied/fractional/negative-epoch timestamps,
  byte-for-byte request/receipt preservation, and correct index keys.
- Orphan receipt/head scopes, gaps, bad links, immutable-input drift, malformed JSON, missing
  external history, and injected DDL/index/metadata failures roll back to v1 without partial data.
- Concurrent writer and concurrent migrator behavior under the `BEGIN IMMEDIATE` boundary,
  reopen, exact replay, historical reads, foreign-key checks, and v1 refusal after a successful
  migration.
- Page sizes at both limits, invalid and cross-Project cursors, empty and final pages, stable
  ordering ties, negative epoch ordering, and no duplicates or gaps across a stable set.
- Concurrent insertion before and after the cursor is found on the next complete pass; each page
  remains internally consistent and the API never claims a global snapshot.
- Every item validates its full receipt chain; a corrupt head or index key fails closed. Query-plan
  evidence confirms use of `task_heads_project_created_task` without a temporary sort.
- Locked type/lint/format checks, focused migration and pagination failure-path tests, full offline
  suite, wheel/sdist and source-external installed-package checks, plus independent review of the
  durable format and migration protocol.

No Runtime owner lifecycle, product mode, WAKE/CANCEL command, cancellation closure, quota
reconciliation, UI, live provider, account mutation, or paid operation is included.
