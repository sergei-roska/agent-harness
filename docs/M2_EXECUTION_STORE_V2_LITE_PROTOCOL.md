# ExecutionStore v2-lite protocol for M2-R1

Status: Proposed 2026-11-12; pending independent review. Grants no implementation or migration authority until accepted.

This protocol specifies the smallest durable-storage change that lets M2-R1 persist an Attempt account binding and a per-Run failover round with the same atomicity as the Run bundle. It does not require the OS-level maintenance fence of the [maintenance authority direction](M2_MAINTENANCE_AUTHORITY_PROTOCOL.md). It replaces the reviewed v1-to-v2 plan in [the migration protocol](M2_EXECUTION_STORE_V2_MIGRATION_PROTOCOL.md) for R1 only, and it narrows the claims of the other reviewed directions as recorded in their dated notes. Nothing here is implemented. All behavior is offline and fake-provider only.

## Problem

R1 needs two durable facts before it may schedule a RUNNING quota observation or a cross-profile Attempt:

- the account bucket evidence of each Attempt ([AccountBinding protocol](M2_ATTEMPT_ACCOUNT_BINDING_PROTOCOL.md)); and
- the Run's failover round, including a genesis marker that distinguishes "no failure yet" from "marker lost" ([RUNNING observation protocol](M2_RUNNING_QUOTA_OBSERVATION_PROTOCOL.md)).

The reviewed directions placed both inside `ExecutionBundle` JSON and made the format change depend on a maintenance authority that needs an administrative deployment key, a service manager and a MAC/namespace boundary. None of that exists. Two further facts of the current code make the in-bundle placement costly:

- `ContractModel` is `extra="forbid"` (`contracts/common.py:55`), so any serialized new field makes every old consumer reject the bundle, and an optional field changes the digest of every bundle that carries it.
- The first receipt of a Run is accepted if it is locally valid; nothing states that a Run was created under the new rules (`docs/EXECUTION_STORAGE.md`, "any valid bundle can be the initial receipt").

## Decisive invariant

Every fact that can authorize automatic cross-profile failover (the Attempt binding and the Run failover round) lives in the same SQLite file as the bundle revision it describes and is written in the same SQLite transaction. A reader that cannot find matching companion rows bound to the exact current head treats failover authority as absent and blocks. Absence is never first use. A store whose format number says "companion rows exist" cannot be opened, written or preflighted by any supported binary that does not enforce that rule.

The rest of this document is the mechanism and its limits.

## Verified code facts

These two facts were unverified when the design was proposed. Both were checked against the code on 2026-11-12.

1. Journal mode. No Product store sets `journal_mode`. A repository search finds `PRAGMA journal_mode=WAL` only in two tests (`tests/test_recovery_prototype.py:81`, `tests/unit/test_runtime_control_history.py:546`). `SQLiteExecutionStore._connection` (`state/sqlite_execution.py:577-597`) sets only `foreign_keys=ON` and `busy_timeout`. A freshly initialized store was opened with a separate connection and reported `journal_mode=delete` and `synchronous=2` (FULL). The Product ExecutionStore therefore uses SQLite's default rollback journal (DELETE) with the default FULL synchronization. WAL is persistent in the database header, so a file converted by an outside tool could be WAL; the upgrade command refuses it (see Upgrade command). Transactional behavior of `CREATE TABLE` plus `PRAGMA user_version` inside `BEGIN IMMEDIATE` was confirmed on SQLite 3.50.4: a `ROLLBACK` restores both the object set and `user_version`; the existing initializer already relies on this (`sqlite_execution.py:522-548`).
2. Run creation order. `ProductRunner.submit` (`core/product_runner.py:453-516`) writes in this order: the PENDING Task without `current_run` to TaskStore (`:507`); the workspace; then, only if `get_run_bundle(scope)` is `None`, the `initial_bundle` as ExecutionStore revision 1 with `expected_revision=None` (`:511-513`); and last the TaskStore transition to RUNNING that publishes `current_run` (`:514-515`). This is the only call site that passes `expected_revision=None` for a Product Run, and the Run ID is the fixed `run.1` (`:233`). So the ExecutionStore genesis is written before the publication that makes the Run discoverable, but after a Task row already exists. `_run_locked` refuses a Task with no `current_run` ("the Task has not been submitted"), so a crash between genesis and publication leaves an undiscoverable PENDING Task and an orphan genesis bundle that a repeated `submit()` completes. `ProductSubmissionReconciler._verify_initial_run` (`runtime/product_submission_reconciliation.py:250-293`) already requires the genesis bundle to hold no Steps, Attempts, Actions, Approvals or Artifacts. The "create Run and marker first, then publish" order required by the observation protocol therefore already holds and needs no reordering.

## Schema

The store file is `execution.sqlite`. The three v1 tables and their DDL are unchanged (see the migration protocol for the exact text). Format 2 adds exactly two tables. Normalized comparison is the same as v1 (whitespace collapsed, case-insensitive, `_validate_schema`).

```sql
CREATE TABLE run_failover (
  project_id TEXT NOT NULL, task_id TEXT NOT NULL, run_id TEXT NOT NULL,
  head_revision INTEGER NOT NULL CHECK(head_revision > 0), head_write_id TEXT NOT NULL,
  round_version INTEGER NOT NULL CHECK(round_version > 0), round_json TEXT NOT NULL,
  last_resolved_json TEXT,
  PRIMARY KEY(project_id, task_id, run_id),
  FOREIGN KEY(project_id, task_id, run_id) REFERENCES run_heads(project_id, task_id, run_id),
  FOREIGN KEY(project_id, task_id, run_id, head_revision, head_write_id)
    REFERENCES write_receipts(project_id, task_id, run_id, storage_revision, write_id)
)
CREATE TABLE attempt_bindings (
  project_id TEXT NOT NULL, task_id TEXT NOT NULL, run_id TEXT NOT NULL,
  attempt_id TEXT NOT NULL,
  introduced_revision INTEGER NOT NULL CHECK(introduced_revision > 1),
  introduced_write_id TEXT NOT NULL, binding_json TEXT NOT NULL,
  PRIMARY KEY(project_id, task_id, run_id, attempt_id),
  UNIQUE(project_id, task_id, run_id, introduced_revision),
  FOREIGN KEY(project_id, task_id, run_id) REFERENCES run_failover(project_id, task_id, run_id),
  FOREIGN KEY(project_id, task_id, run_id, introduced_revision, introduced_write_id)
    REFERENCES write_receipts(project_id, task_id, run_id, storage_revision, write_id)
)
```

Column meaning:

- `run_failover` has one row per v2 Run. Its existence is the v2 genesis marker. `head_revision` and `head_write_id` name the bundle head the row was last bound to. `round_version` is a strictly increasing integer that is the compare-and-swap token for the round. `round_json` is the canonical JSON of the current `QuotaObservationRound`; `last_resolved_json` is the `RESOLVED` tombstone or `NULL`. The round model (fields listed in the observation protocol) is a separate reviewed contract added in slice c. This protocol fixes only the storage-visible rules: the JSON must carry the same `round_version`, the exact `scope` and `snapshot_id`, and an `installed_by` field naming the bundle `write_id` or round-update reservation ID that installed it.
- `attempt_bindings` has one INSERT-only row per Attempt of a v2 Run. `binding_json` is the canonical `AttemptAccountBinding` ([`contracts/attempt_account_binding.py`](../src/agent_harness/contracts/attempt_account_binding.py)). `introduced_revision` and `introduced_write_id` tie the row to the exact receipt whose bundle first contained the Attempt; `introduced_revision > 1` because a genesis has no Attempts, and the unique constraint encodes the existing rule of at most one new Attempt per revision. These two provenance columns extend the minimal column list of the design direction: without them the lost-ack replay rule cannot find the binding of a given `write_id` except by diffing two stored receipts.

Header and metadata values:

| Item | v1 (unchanged) | v2 |
| --- | --- | --- |
| `PRAGMA application_id` | 1096111173 | 1096111173 |
| `PRAGMA user_version` | 1 | 2 |
| `metadata.format_id` | `agent-harness-execution-store` | `agent-harness-execution-store` |
| `metadata.format_version` | `1` | `2` |
| Non-internal objects | exactly `metadata`, `write_receipts`, `run_heads` | those three plus `run_failover`, `attempt_bindings` |
| Indexes, triggers, views | none | none |

Payload rows in `write_receipts` and `run_heads` are never rewritten by the upgrade. No trigger is added: the schema validator rejects triggers, and INSERT-only is a writer rule, not an enforced database property (see Unclaimed).

## Format identity and refusal points

### Old binaries against a v2 file

Every one of these refuses before any v2 write is possible. All paths named exist in the current code.

1. Product resource preflight. `ProductRuntimeResourceFactory.open_existing` (`runtime/product_resources.py:1239`) calls `_preflight_sqlite` (`:830`) for every store (`:1261`) before constructing anything. `_preflight_sqlite` compares header bytes 60..64 (`user_version`, `:863`), header bytes 68..72 (application ID, `:865`) and `PRAGMA user_version` (`:886-890`) with the `_StoreFormat` pinned in `_STORE_FORMATS` (`:766-771`, built from `_FORMAT_VERSION`, `:73`), and requires `metadata.format_version == str(version)` (`:894-896`). A v2 file fails `ProductResourceStoreError`. Both Product entry points go through it: owner start after the owner lock (`runtime/product_startup.py:75-80`) and API composition (`control_plane/product_api.py:1380-1386`). The parent controller (`runtime/product_control.py:246-253`) checks file identity only and is not a format refusal point; the format is refused by the child and the API.
2. Store construction. `SQLiteExecutionStore._initialize_or_validate` (`state/sqlite_execution.py:519-559`): a matching application ID with `user_version != 1` skips the validation branch and falls into `app_id != 0 or version != 0 or objects`, which raises `UnsupportedStorageFormat` (`:532-538`).
3. Every operation. `_connection` (`:577-597`) compares `user_version` on each new connection (`:585-588`).
4. Post-lock write check. `_transaction` (`:599-610`) runs `_validate_write_format` (`:612-620`) after `BEGIN IMMEDIATE`: application ID, `user_version` and exact metadata. This closes the race of an old writer that validated v1 and paused before its write transaction.
5. `_validate_schema` (`:561-575`) would additionally reject the two extra tables and the metadata value `2`.

### New binaries against a v1 file

- `_STORE_FORMATS` is changed so the execution entry expects the new Product constant (version 2). Preflight refuses v1 at the same points as above.
- `SQLiteExecutionStore` takes a `format_version` argument, as `SQLiteProviderInvocationStore` already does (`state/sqlite_invocations.py:258-266`). A store built for version 2 accepts only version 2 at construction, per connection and post-lock. A store built for version 1 accepts only version 1 and keeps today's behavior byte for byte.
- No open path migrates, repairs or initializes a non-empty database. A genuinely empty file is initialized at the constructor's version, as today (`:539-548`).

### Constants stay version-1 for non-Product consumers (resolved design gap)

`_FORMAT_VERSION`, `_TABLES` and `_DDL` are imported by the offline run preflight (`core/offline_run.py:1230-1247`) and the fixture Task resources (`runtime/fixture_task_resources.py:31,44`), and the Product factory (`product_resources.py:73,771`). Bumping the module constants would make every fixture and offline state root unopenable with no upgrade path. Therefore:

- the existing names keep their v1 values; new names (for example `_PRODUCT_FORMAT_VERSION = 2`, `_V2_TABLES`, `_V2_DDL`) carry v2;
- the default of the new constructor argument is 1, so existing fixture, offline and test construction is unchanged;
- only the Product factory, the upgrade command and Product test support pass 2;
- a v2 store refuses to create a Run whose Task is not `runner_kind == "PRODUCT"` (writer rule W9), so a v2 file never mixes in fixture Runs.

The fixed-resource digest and the manifest do not encode store versions (migration protocol, "Scope and current facts") and remain unchanged.

## Upgrade command

An explicit offline operation, added in slice a, converts a v1 Product `execution.sqlite` to v2. It is not reachable from store construction, owner start, recovery or the API.

### Preconditions

All must hold, in this order. Any failure refuses with no write to SQLite.

1. Fixed resources preflight as for Product startup (canonical owner-owned state root, regular owner-only database with link count one, no symlink, owner-owned regular companions with link count one and no group or world write). This command alone accepts a v1 execution header. Do not delete `-journal`, `-wal` or `-shm`.
2. `LocalOwnerLock(state_root, existing_only=True).acquire()` (`runtime/local.py:99-120`; non-blocking, no-follow, identity checked). `LocalOwnerLockContended` refuses. The lock is held through the commit, the directory fsync and the postflight.
3. Under the lock, the Runtime control head names a verified stopped owner: `owner.state == "STOPPED"`, `owner.identity.runtime_id` equals the Runtime ID, `recovery_only` false, no `start_command`, no `stop_command` (the same conditions `product_process_controller.py:480-505` and `:675-692` already use to decide a clean stop). A `FAILED`, `RECOVERY_REQUIRED`, absent, abandoned or nonterminal owner refuses; running the existing recovery protocol is a separate prior step.
4. `observe_process(owner.process)` (`runtime/local.py:340`) returns `ABSENT` or `DIFFERENT_IDENTITY`. These are the two statuses the existing START admission treats as "the recorded owner is gone" (`product_process_controller.py:496,691`). `MATCH` or `UNKNOWN` refuses.
5. The control head is read again immediately before `BEGIN IMMEDIATE` and must be unchanged (same revision and owner identity). A changed head refuses.
6. The database journal mode is rollback. `PRAGMA journal_mode` (query form, no argument) must return `delete`, and header bytes 18 and 19 must both be 1. WAL (header value 2) refuses: WAL checkpoint and crash behavior is not established.
7. No active Run. After `BEGIN IMMEDIATE`, every Run whose head bundle has a nonterminal `run.state` (anything other than `COMPLETED`, `FAILED`, `CANCELLED`) refuses the upgrade. Note that a Run stays `RUNNING` in the ExecutionStore while its Task is `WAITING_FOR_QUOTA`, `WAITING_FOR_APPROVAL` or `RECOVERING`, so those Tasks also block the upgrade. A read-only TaskStore scan adds a second refusal: any PRODUCT Task with a `current_run` whose state is not terminal. A PENDING Task with no `current_run` is allowed; a repeated `submit()` gives it a v2 genesis. Legacy active Run reconciliation is a separate, later slice; until it exists, such a Run is never upgraded.

### Transaction

Inside one held `BEGIN IMMEDIATE`, in order:

1. Verify exactly v1: application ID, `user_version=1`, metadata exactly the two v1 entries, the exact v1 object set and DDL, no explicit index, trigger or view.
2. `PRAGMA integrity_check` returns exactly `ok` and `PRAGMA foreign_key_check` returns no rows.
3. Enumerate the union of `(project_id, task_id, run_id)` keys in `write_receipts` and `run_heads`, and validate every history with the existing v1 loader (`_load_scope`): single head, contiguous revisions, row keys against decoded payloads, receipts against requests, preserved-fact rules, referenced configuration snapshots. For every PRODUCT Run, require the revision-1 bundle to hold no Steps or Attempts. Orphan receipts, heads without receipts, and a nonempty PRODUCT genesis refuse. Do not add bindings or markers to any existing Run.
4. Capture, in memory, the row counts and the SHA-256 of the raw `request_json` and `receipt_json` bytes of every row and every head row.
5. `CREATE TABLE run_failover`, `CREATE TABLE attempt_bindings`, `UPDATE metadata SET value='2' WHERE key='format_version' AND value='1'` (exactly one row changed), `PRAGMA user_version=2`.
6. `COMMIT`.

The command takes a finite caller-supplied deadline. It checks the deadline between scopes and before the DDL; on expiry it rolls back. The write lock is held for the whole validation, so concurrent writers see a busy error and fail closed; the cost grows with retained history and is an offline cost, never part of a visit.

### After the commit

1. `fsync` the database's parent directory (opened no-follow, `O_DIRECTORY`). The database file itself is already synchronized by SQLite's default FULL mode.
2. Reopen read-only and require: application ID unchanged, `user_version=2`, exact v2 metadata, the exact v2 object set and DDL, passing integrity and foreign-key checks, and row counts, keys, heads and payload byte hashes identical to the in-memory capture from step 4.
3. Release the owner lock. The manifest is not rewritten and no deployment file is touched.

### Crash and lost-ack outcomes

| Crash point | Durable state | Result of re-running the command |
| --- | --- | --- |
| Before `BEGIN IMMEDIATE` | v1 | Normal upgrade. |
| Inside the transaction, before `COMMIT` | v1, possibly with a hot `-journal` | SQLite rolls the journal back on the next read-write open. The command opens read-write and so performs the recovery itself, then re-checks v1 exactly. The read-only Product preflight must not be assumed to recover a hot journal; slice a tests what it does. |
| After `COMMIT`, before directory fsync or postflight | v2 | `ALREADY_V2`, see below. The in-memory payload comparison is lost with the process; it is not re-established (see Unclaimed). |
| After directory fsync | v2 | `ALREADY_V2`. |

A crash never leaves a mixed state: tables, metadata and `user_version` commit or roll back together, which is the atomicity SQLite provides in rollback-journal mode on a local filesystem. Power-loss durability on network filesystems or hardware that ignores fsync is not claimed.

Idempotence: on an exact v2 file (identity, metadata, object set, DDL, `user_version=2`) the command writes nothing, reports `ALREADY_V2` and still requires the owner-lock and stopped-owner preconditions. Any other state (v2 header with v1 metadata, unknown version, extra objects) refuses and is never repaired.

### Rollout and rollback

Rollout is: stop the owner cleanly, run the upgrade with the v2-capable executable, then start only the v2-capable executable. There is no maintenance state. Fail-closed refusal in both directions is the fence between supported binaries: a v1 binary started after the upgrade refuses at Product preflight and never writes; a v2 binary started before the upgrade refuses v1. The command cannot stop an already-running old API process; such a process fails closed on its next store operation (`_connection` version check) and must be restarted by the operator. There is no in-place rollback after any v2 owner write, and no backup-restore rollback is approved (same position as the migration protocol).

## Writer rules and lost-ack replay

A v2 store exposes an extension of the `ExecutionStore` port; the base `ExecutionStore` protocol and the `ExecutionWriteRequest` model are unchanged, so existing request JSON, `write_id` digests (`product_runner_bundle.write_request`) and fixture bytes are unaffected. The extension adds a separate companion argument:

- `write_run_bundle(request, companion=None)`, where `ExecutionWriteCompanion` holds at most one `AttemptAccountBinding` and at most one round transition `(expected_round_version, new_round, new_last_resolved)`.
- A v2 store called through the base one-argument method behaves as `companion=None`.

Rules, all evaluated after `BEGIN IMMEDIATE` and the post-lock format check, in the same transaction as the receipt and head writes:

- W1. The format is exactly 2 (constructor, per connection, post-lock).
- W2. Genesis (`expected_revision=None`): the bundle must belong to a PRODUCT Task, contain no Steps and no Attempts, and carry no companion. The store itself inserts the `run_failover` row: `head_revision=1`, `head_write_id` of the receipt, `round_version=1`, and a `round_json` that is a pure function of the genesis bundle (`INITIAL_SELECTION`, phase `NEEDED`, no trigger Attempt, no timestamps beyond the Run's `created_at`), `last_resolved_json` NULL. The caller cannot omit or vary it. This makes the row the v2 genesis marker.
- W3. Successor writes require an existing `run_failover` row bound to the exact prior head (`head_revision` and `head_write_id` equal the `run_heads` row). A Run with receipts but no `run_failover` row is a legacy Run; a new revision for it is refused with `ExecutionStoreConflict`. Legacy Runs are terminal by the upgrade precondition and no supported flow writes to a terminal Run.
- W4. A write that appends an Attempt requires a companion binding for exactly that Attempt: `attempt_id` equal to the new Attempt, `validate_attempt_account_binding(binding, request.bundle)` passing, and the INSERT into `attempt_bindings` with `introduced_revision` and `introduced_write_id` of this write. A write that appends an Attempt without a binding is refused. A binding with no new Attempt, or for an existing Attempt, is refused (the primary key also rejects it). An existing Attempt's binding is never updated or deleted.
- W5. Every successful bundle write rebinds `run_failover.head_revision` and `head_write_id` to the new receipt. Without this every ordinary bundle write would leave the row bound to a stale head and fail-closed reads would block forever. The round columns change only when the companion carries a round transition, checked as a compare-and-swap on `expected_round_version` (the round advances by exactly one). The rebinding is performed by the store; callers cannot skip it.
- W6. Receipt insert, head upsert, binding insert and `run_failover` update commit together or not at all.
- W7. `ExecutionStoreConflict`, `StorageCorruptionError` and `StorageUnavailable` keep their current meanings.
- W8. The existing preserved-fact rules, successor-append limits and snapshot checks are unchanged.
- W9. A v2 store refuses to create a Run for a non-PRODUCT Task.

Only two write sites need companions: `_start_attempt` (`core/product_runner.py:2896-2900`), which supplies the binding with the PENDING Attempt, and the Attempt settlement and projection commit (`core/product_projection.py:283-306`), which supplies the round transition that settles an Attempt and installs the successor round. All other callers (Step creation, end of Run, publication) keep calling `write_run_bundle(request)` and receive W5 rebinding automatically.

### Lost-ack replay

The existing path (`sqlite_execution.py:82-98`) finds a receipt row by `write_id` and compares the stored request. For a v2 Run the same lookup additionally compares companion payloads before returning the stored receipt:

- Binding: if the replayed request introduces an Attempt, load the `attempt_bindings` row with this `introduced_write_id` and compare canonical `binding_json` to the supplied binding. Equal returns the stored receipt; different, or a supplied binding with no stored row, or a stored row with no supplied binding, raises `ExecutionStoreConflict`.
- Round transition: round state is mutable, so it cannot be compared forever. If the current round's `installed_by` equals this `write_id`, compare `round_json` to the supplied new round (equal returns the receipt; different raises `ExecutionStoreConflict`). If the round has since been superseded, the supplied transition is not compared; the bundle and binding matches suffice and the caller must treat the current round, read through the fail-closed read, as the only authority. This is a deliberately stated limit: a caller that replays a different transition after supersession gets the original receipt.
- No companion is applied on replay; the original transaction already did.

## Round compare-and-swap

A round-only update is its own write that creates no bundle revision and no receipt.

```text
update_failover_round(
  scope, expected_round_version, expected_head_revision, expected_head_write_id,
  reservation_id, new_round, new_last_resolved
) -> receipt(scope, round_version, head_revision, head_write_id)
```

In one `BEGIN IMMEDIATE`, after the post-lock format check:

1. Load the `run_failover` row and the `run_heads` row. Require that the row exists and that `head_revision` and `head_write_id` equal both `run_heads` and the `expected_head_*` arguments. Otherwise `ExecutionStoreConflict` (or `StorageCorruptionError` if the row and `run_heads` disagree).
2. Idempotent replay: if `round_version == expected_round_version + 1` and the stored `round_json` and `last_resolved_json` equal the supplied values and the stored round's `reservation_id` equals `reservation_id`, return the receipt without writing.
3. If `round_version != expected_round_version`, raise `ExecutionStoreConflict`. Because the version only increases there is no ABA.
4. Validate the transition with the round model's transition validator (slice c): monotone failure count, legal phase moves, trigger identity and `trigger_attempt_id` unchanged, `RESOLVED` plus successor `NEEDED` only as the model allows, and `installed_by == reservation_id`. A transition that settles or creates an Attempt is not a round-only update; it must ride a bundle write.
5. `UPDATE run_failover SET round_version=?, round_json=?, last_resolved_json=? WHERE` primary key and `round_version`, `head_revision`, `head_write_id` equal the expected values; require exactly one row changed.

The head equality in step 1 applies the repository rule that every eligibility decision is evaluated on the exact head that becomes the CAS base ([pitfalls](../.claude/pitfalls.md)): a round update computed from a stale read of the bundle cannot commit after another writer advanced the head. A round-only update does not rebind the head columns, because it does not change the head.

TaskStore projection remains a separate transaction, as the observation protocol already requires; the CAS makes no cross-store claim.

## Fail-closed read rules

Failover decisions use a dedicated read, `read_failover_context(scope)`, inside one read transaction. Ordinary reads (`get_run_bundle`, `get_run_revision`, `get_artifact`) are unchanged in v2 and ignore the companion tables, so UI and history reads are not blocked by a failover defect.

The read performs the existing fully validated Run load (`_load_scope`), then checks, in order. The first failing check yields a non-authoritative result with that reason:

| Check | Reason if it fails |
| --- | --- |
| The store is exactly format 2 | `UNSUPPORTED_FORMAT` (raised) |
| A head exists for the scope | `RUN_MISSING` |
| A `run_failover` row exists | `LEGACY_RUN` (a Run created before the upgrade; terminal only) |
| `head_revision` and `head_write_id` equal the `run_heads` row exactly | `HEAD_MISMATCH` |
| The revision-1 receipt has no Steps or Attempts | `GENESIS_INVALID` |
| `round_json` and `last_resolved_json` decode with the round model, bind to the scope and snapshot, and carry `round_version` equal to the column | `ROUND_INVALID` |
| The set of `attempt_bindings.attempt_id` equals the set of head Attempt IDs, `introduced_revision` equals the first revision whose receipt contains the Attempt, and each binding passes `validate_attempt_account_binding(binding, head.bundle)` | `BINDING_MISSING` or `BINDING_MISMATCH` |

An authoritative result carries the stored head, the round, the tombstone and the bindings by Attempt ID.

Consequences, all required by the observation protocol: a non-authoritative result yields no observer call, no back-off reset, no marker creation, no QuotaWait and no dispatch. The runner reports `RunnerBlocked` for `LEGACY_RUN`, `HEAD_MISMATCH`, `GENESIS_INVALID`, `ROUND_INVALID` and `BINDING_*`, and bounded `OBSERVATION_FAILED` only for transient `StorageUnavailable`. Recovery of an open Attempt, cancellation, STOP and approval paths do not depend on this read and keep their current behavior. Missing evidence is never read as first use or as a distinct account.

The head-binding check detects a writer that advanced `run_heads` without the v2 rules. Every supported writer rebinds in the same transaction (W5), so under the supported APIs it only fires on defects or on raw database edits; it does not authenticate a database writer.

## Settled-invocation classifier

A new pure function classifies one FAILED trigger Attempt. It never touches a store and never calls the quota observer. Inputs: the authoritative `RunFailoverContext`, the invocation record from `get_invocation_for_attempt(scope, attempt_id)` (at most one row per Attempt by the primary key at `sqlite_invocations.py:131`), and the round. `failure_class()` (`core/product_runner_rules.py:157-167`) is unchanged; the classifier calls it only after every settlement check below has passed.

Results: `QUOTA`, `PROVIDER`, `NOT_STARTED`, `UNRESOLVED`. The first failing row below decides.

| Condition | Result |
| --- | --- |
| The round has no `trigger_attempt_id`, or it does not equal the Attempt's ID | `UNRESOLVED` |
| The Attempt is absent from the head bundle, belongs to another Run, or its `outcome` is not `FAILED` | `UNRESOLVED` |
| The Attempt has a `reconciliation` (the `RECONCILED` basis stays closed to automatic failover) | `UNRESOLVED` |
| No invocation record | `UNRESOLVED` |
| Phase is `PLANNED` or `DISPATCHED` | `UNRESOLVED` |
| Phase is `RECEIVED` but there is no receipt, or `receipt_is_settled()` (`state/tasks.py:601`) is false (unknown effects, open process boundary, unsettled action, partial effects without a succeeded action) | `UNRESOLVED` |
| The plan's scope or Attempt ID differs, or `validate_request_lineage(plan.request, bundle.snapshot, attempt)` fails | `UNRESOLVED` |
| The receipt result outcome is not `FAILED`, or differs from the Attempt outcome, or `started_at` or `finished_at` differs from the Attempt's | `UNRESOLVED` |
| The Attempt has no binding in the context (needed for `QUOTA`) or its binding does not match the round's bound profile and account | `UNRESOLVED` for a `QUOTA`-class result; a `PROVIDER` or `NOT_STARTED` class does not need the account |
| `failure_class()` returns `QUOTA` and the round trigger kind is `VERIFIED_QUOTA` | `QUOTA` |
| `failure_class()` returns `PROVIDER` and the round trigger kind is `PROVIDER_RETRY` | `PROVIDER` |
| `failure_class()` returns `NOT_STARTED` | `NOT_STARTED` (no accepted round trigger kind maps to it; see Open items) |
| Any other combination, including a class that disagrees with the round trigger kind | `UNRESOLVED` |

`UNRESOLVED` increments no retry counter and calls no observer. The owner fences forward observation and dispatch and uses the existing recovery or explicit reconciliation route. The Attempt is never rewritten to fit a receipt.

Cost. One visit performs one `read_failover_context` (a fully validated Run load) and one `get_invocation_for_attempt`. That second call itself reloads the Run through `get_run_bundle` (`sqlite_invocations.py:1020,1240`). A visit therefore costs two full-history Run loads plus one invocation row, growing with the Run's revision count. This is not bounded, and bounded current-head access is explicitly not claimed here (see Unclaimed).

## Crash and lost-ack matrix

TaskStore, ExecutionStore, invocation store and the v1 wait files remain separate stores. "Ack lost" means the commit happened and the caller did not learn it.

| Write boundary | Durable state | Recovery result |
| --- | --- | --- |
| Run creation: crash before the genesis commit | PENDING Task, no bundle | Repeated `submit()` writes a v2 genesis (row inserted by the store). |
| Genesis committed, ack lost or crash before RUNNING publication | Bundle revision 1, `run_failover` round 1 `NEEDED`, Task PENDING without `current_run` | `submit()` sees the bundle and skips it, then publishes RUNNING. The Run is undiscoverable until then (fact 2). A mismatched or missing row blocks; no replacement marker is created. |
| Step append | Receipt n+1, head rebound, round unchanged | Replay by `write_id` returns the receipt; no companion compared. |
| Attempt PENDING append: crash before commit | No Attempt, no binding | Reselect; no dispatch happened. |
| Attempt PENDING append committed, ack lost | Receipt, binding row and rebound head | Replay compares the binding by `introduced_write_id`; equal returns the receipt, different conflicts. |
| Attempt PENDING committed, before invocation registration | PENDING Attempt with binding | Recovered as an undispatched Attempt per the binding protocol; the binding is never rewritten. |
| Attempt settlement plus successor round (one bundle write): crash before commit | Open Attempt, old round | Recover the open Attempt first. |
| Same, committed, ack lost | Settled Attempt, successor round `NEEDED`, `installed_by` this write | Replay returns the receipt; the round is compared while still installed by this write. |
| Round-only update, crash before commit | Old round | Retry from the same expected values. |
| Round-only update committed, ack lost | New round version and reservation | Retry with the same `reservation_id` returns the receipt; a stale caller conflicts on `round_version`. |
| Two owners race a round update | One commit | The loser sees the changed `round_version` or head and re-reads; it never reuses the old reading. |
| TaskStore RUNNING or WAITING projection after a round or bundle commit | Per the observation protocol | The round stays `RESOLVED` until projection is confirmed; no cross-store atomicity is claimed. |
| Upgrade | See Upgrade command | v1 or v2, never mixed. |

## Unclaimed

This protocol does not claim, and its tests must not imply:

- Protection against a non-cooperating same-UID process that writes `execution.sqlite` through raw SQLite. INSERT-only bindings, head binding and format identity are properties of supported writers. A raw writer can rewrite receipts, heads, companion rows and markers coherently. There is no OS-level maintenance fence, MAC boundary or admission gate.
- Bounded current-head reads. `read_failover_context` and the exact-revision lookup keep today's full-history validation; the bounded read model of the [history authority protocol](M2_ATTEMPT_HISTORY_AUTHORITY_PROTOCOL.md) is not enabled by v2-lite.
- An authenticated historical baseline. The upgrade compares payload hashes only within one process; after a crash there is no durable baseline to compare against. Coordinated rewriting of v1 payloads before the upgrade is not detected.
- Atomicity between TaskStore and ExecutionStore, or with the invocation store, owner process or provider process.
- A child-side provider account-identity check at `thread/start` and `turn/start`. It remains a separate gate that must pass before any cross-profile dispatch; a stored binding is evidence of what the selector saw, not proof of the account a provider process uses.
- Failover for legacy Runs, `RECONCILED` Attempts, or Runs without genesis. They block.
- Stopping already-running old API or tool processes, power-loss durability on unsupported filesystems, rollback after v2 writes, or live-provider behavior.

## Implementation slices

Each slice is a separate branch and independent review. None enables dispatch.

### a. Schema and upgrade command

Add the v2 constants and DDL, the `format_version` constructor argument, version-parameterized construction/connection/post-lock checks, the new Product format constant, and the upgrade command with its preconditions. Update Product test support to provision v2. Tests:

- exact v1 and v2 header, metadata, object-set, DDL and `user_version` assertions; empty, missing, foreign, future and mixed-marker refusal (v2 header with v1 metadata, extra objects);
- a v1-pinned store and a v1-pinned Product `_StoreFormat` refuse a v2 file at construction, per operation and post-lock (including a writer paused after v1 prevalidation), and Product preflight refuses v2 before any store is built; a v2-pinned store and the new preflight refuse v1;
- fixture, offline and existing store tests still pass unchanged with default version 1;
- upgrade refusals with no write: owner not STOPPED, FAILED, recovery-only, abandoned, lock contended, control head changed between the two reads, process `MATCH` or `UNKNOWN`, WAL, a nonterminal Run, a nonterminal PRODUCT Task, nonempty PRODUCT genesis, orphan or gapped receipts, integrity or foreign-key failure, extra objects, unsafe companions, deadline expiry (database byte-identical afterwards);
- crash injection by child exit before BEGIN, after the DDL before COMMIT, after COMMIT before directory fsync, and after fsync, each leaving exactly v1 or complete v2, and a re-run that upgrades or reports `ALREADY_V2` with no write; a hot-journal case showing what the read-only preflight does;
- row counts, keys, heads and payload byte hashes preserved by a successful upgrade; idempotent second run.

### b. attempt_bindings in the PENDING compare-and-swap

Companion argument, W4, replay comparison, the `_start_attempt` change that passes the binding with the PENDING Attempt, and the read-side binding checks. Tests: Attempt without binding refused; binding validated by the existing validator; INSERT-only (second binding, binding for an old Attempt, and delete are refused); crash before CAS, after CAS and ack lost around the PENDING write; replay equal and replay with a changed binding; legacy Run write refused; no hashes in `repr`, logs or exceptions; existing binding model and fixture digest tests unchanged.

### c. run_failover genesis and round compare-and-swap

The round model and its transition validator (separate reviewed contract), the store-built genesis row in W2, rebinding in W5, `update_failover_round`, the projection-commit companion, and the TaskStore-publication crash windows. Tests: genesis row present for every new PRODUCT Run and absent for refused ones; each ordinary bundle write rebinds and `read_failover_context` stays authoritative; two-writer CAS races; lost-ack idempotence by `reservation_id`; stale head or stale `round_version` conflicts; round-only update cannot change the trigger; a settlement-plus-successor write is atomic; crash and ack-loss on both sides of the TaskStore publication, with no replacement marker ever created.

### d. Settled-invocation classifier

The pure classifier and its use of the authoritative context. Tests: one case per row of the table, including missing, PLANNED, DISPATCHED, RECEIVED but unsettled, unknown effects, mismatched key, plan, outcome and timestamps, wrong trigger Attempt, reconciled Attempt, class and trigger-kind disagreement, settled QUOTA, PROVIDER and NOT_STARTED; every `UNRESOLVED` case leaves the retry counter unchanged and the quota observer uncalled; `failure_class()` outputs and the existing runner tests are unchanged; cost assertion of exactly two Run loads and one invocation lookup per visit.

### e. Task-locked scheduled RUNNING visit and installed-wheel matrix

The scheduled visit from the observation protocol over slices a to d, and the source-external installed-wheel fake-owner matrix, with no live provider, credential, model turn or paid action. The matrix includes:

- state created by a wheel built from the pre-upgrade code (v1), a Task driven to a terminal state, a clean STOP, the upgrade command from the new wheel, then a v2 owner starting and running a new Task with genesis, bindings and rounds;
- the old wheel started after the upgrade refusing at Product preflight with `execution.sqlite` unchanged byte for byte;
- the upgrade refusing while a nonterminal Run exists, and while the owner is running or not cleanly stopped;
- restart, lost-ack and crash cases across the matrix above, an unresolved invocation blocking the visit without an observer call, and `LEGACY_RUN` blocking a visit.

## Relation to the reviewed directions

Dated notes in each document scope their earlier statements:

- The observation protocol's in-bundle round field, genesis marker and open questions are answered by the `run_failover` table, the store-built genesis row and the v2 format; its write ordering and acceptance cases remain in force with these storage mechanics.
- The AccountBinding protocol's persisted placement is the `attempt_bindings` companion row, not an `AttemptRecord` field.
- The history authority protocol's canonical genesis rule is enforced at write time (W2); its bounded-read model and authenticated baseline are not part of v2-lite.
- The migration protocol's three-table DDL, maintenance preconditions and durable baseline gates do not apply to R1; its refusal rules, rollback position and manifest observations still do.
- The maintenance authority direction is not required by R1 and is not weakened; v2-lite simply does not rely on it.

## Open items for review

- Which round trigger kind, if any, represents a `NOT_STARTED` failure. The runner today excludes the failed profile for any non-`PROVIDER` class when the failure is fresh (`core/product_runner.py:2609-2611`); the classifier reports `NOT_STARTED` but grants no cross-visit authority for it.
- Whether a legacy terminal Run that later needs a post-terminal writer (none exists today) should be allowed a narrow exception to W3.
- Whether the upgrade should require `ALREADY_V2` to re-run full-history validation (slower) or keep the exact-schema check only.
- Whether `read_failover_context` should expose a result object or raise typed errors; the reasons above are required either way.
