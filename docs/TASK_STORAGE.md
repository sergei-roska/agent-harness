# Task journal storage

Status: the Task journal was accepted in the M1-04 milestone. Its current SQLite format is v2 with
an explicit v1 migration and bounded Project-scoped Task pagination; the M2 storage slice is
independently accepted in [MASTER_PLAN section 107](MASTER_PLAN.md#107-m2-taskstore-v2-migration-and-pagination-accepted-2026-11-06).
See the [TaskStore migration and pagination protocol](TASK_STORE_PAGINATION_PROTOCOL.md). TaskStore
remains separate from execution/configuration transactions and does not own processes or schedule
Tasks. The M1-04 acceptance is recorded in [M1_04_ACCEPTANCE.md](M1_04_ACCEPTANCE.md).

## API and identity

`TaskStore` provides explicit `get_task(TaskKey)`,
`get_task_revision(TaskKey, revision)`, `list_project_tasks(project_id, *, after, page_size)`,
and `write_task(TaskWriteRequest)` operations. Project pages contain at most 128 current Task
heads, ordered by immutable creation time and Task ID. Each returned head's full receipt chain is
validated in one read transaction; pages do not form a cross-page snapshot. A cursor is traversal
state only, and callers restart a full pass from the first page to find insertions behind a cursor.
`TaskWriteRequest` carries a write ID, complete current Task,
optional selected Run and evaluation plan digest, caller-sanitized reason, and
expected storage revision. The immutable receipt retains the request decision,
next revision, and commit timestamp. Replaying the exact request returns its
original receipt even after later writes; reusing the ID with changed content
conflicts.

`SQLiteTaskStore` requires an explicit `Path`, `ConfigurationStore`, and
`ExecutionStore`; optional keyword-only invocation-history and artifact-content
ports are needed only for chains that hold closure evidence
([TASK_CLOSURE.md](TASK_CLOSURE.md)). It owns application ID 1096111177, format ID
`agent-harness-task-store`, and schema version 2. New stores are initialized directly as v2;
ordinary construction refuses v1 and other identities, versions, schemas, or unexpected objects.
The explicit `migrate_task_store_v1_to_v2` function validates a closed canonical v1 database and
all scoped receipt chains under `BEGIN IMMEDIATE`, preserves every request/receipt JSON byte, and
commits the head-ordering index and version change atomically. Make a closed-database backup and
stop writers before an operational migration. The constructor does not create a store as part of
the offline bootstrap.

## Lifecycle and retained history

Creation is a clean PENDING Task without a Run or artifact references. A
configuration snapshot and project revision must resolve. Immutable Task
inputs and the optional policy digest remain fixed. PENDING can move to
RUNNING, FAILED, or CANCELLED. RUNNING can move to either waiting state or
RECOVERING. A waiting state can move to RUNNING or RECOVERING. RECOVERING can
move to RUNNING or either waiting state. FAILED and CANCELLED are immutable
pre-start terminal states and stay closure-free. COMPLETED and every terminal
write after Run attachment are accepted only with pinned closure evidence that
the journal verifies ([TASK_CLOSURE.md](TASK_CLOSURE.md)); without it they are
rejected, even if separate Run projections look settled. Terminal states are
immutable.

PENDING-to-RUNNING attaches one already-prepared same-Project/Task Run. Its
stored scope, snapshot, and immutable Task inputs must match. The selected Run
cannot later change. Per-Run Task state, timestamps, and references remain
historical projections and may lag Task authority. Same-state nonterminal
writes may only append references. Each result and validation category is
unique and append-only; references resolve to exact stored artifact IDs and
full producing scopes. The same reference may occur in both categories.

Every read, historical read, and replay validates the complete scoped receipt
chain, all transitions and retained facts, monotonic commit timestamps, and
the head link. Missing or corrupt older revisions block later reads. Request
and receipt JSON are bounded at 1 MiB UTF-8. Metadata keys and values are
bounded at 64 and 128 UTF-8 bytes. SQLite type and length metadata is checked
inside the transaction before payload reads. Busy, FULL, and I/O
failures use sanitized `StorageUnavailable` errors; persisted inconsistencies
use `StorageCorruptionError`.

## Limits

The journal does not authorize live actions, execute or evaluate work,
independently prove Run or process termination, or reconcile atomicity across
its three stores.
Prepared orphan Runs and lagging execution projections are possible. It makes
no exactly-once or power-loss guarantee. Post-start terminalization is limited
to the closure evidence of [TASK_CLOSURE.md](TASK_CLOSURE.md); the coordinator
that writes it and the reconciliation of UNKNOWN outcomes remain open.
