# ExecutionStore v2-lite protocol for M2-R1

STATUS: SUPERSEDED 2026-11-24 by R1-lite (MASTER_PLAN section 331); slices a-e are not implemented and grant no authority. The text below is kept for history.

Status: Accepted 2026-11-12 after independent review and recheck. Grants implementation authority for slices a-e in order; no runtime dispatch or migration of real roots before slice c.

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

The store file is `execution.sqlite`. The three v1 tables and their DDL are unchanged (see the migration protocol for the exact text). Format 2 adds exactly three tables. Normalized comparison is the same as v1 (whitespace collapsed, case-insensitive, `_validate_schema`).

```sql
CREATE TABLE run_failover (
  project_id TEXT NOT NULL, task_id TEXT NOT NULL, run_id TEXT NOT NULL,
  head_revision INTEGER NOT NULL CHECK(head_revision > 0), head_write_id TEXT NOT NULL,
  round_version INTEGER NOT NULL CHECK(round_version > 0), round_json TEXT NOT NULL,
  round_installed_revision INTEGER NOT NULL CHECK(round_installed_revision > 0),
  last_resolved_json TEXT,
  PRIMARY KEY(project_id, task_id, run_id),
  CHECK(round_installed_revision <= head_revision),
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
CREATE TABLE write_companions (
  project_id TEXT NOT NULL, task_id TEXT NOT NULL, run_id TEXT NOT NULL, write_id TEXT NOT NULL,
  companion_sha256 TEXT NOT NULL CHECK(length(companion_sha256) = 64),
  PRIMARY KEY(project_id, task_id, run_id, write_id),
  FOREIGN KEY(project_id, task_id, run_id) REFERENCES run_failover(project_id, task_id, run_id),
  FOREIGN KEY(project_id, task_id, run_id, write_id)
    REFERENCES write_receipts(project_id, task_id, run_id, write_id)
)
```

Column meaning:

- `run_failover` has one row per v2 Run. Its existence is the v2 genesis marker. `head_revision` and `head_write_id` name the bundle head the row was last bound to. `round_version` is a strictly increasing integer that is the compare-and-swap token for the round. `round_json` is the canonical JSON of the current `QuotaObservationRound`; `last_resolved_json` is the `RESOLVED` tombstone or `NULL`. `round_installed_revision` is the head storage revision at the moment the current round was installed or last advanced (1 for the genesis round; the new revision for a round installed by a bundle write; the unchanged head revision for a round-only update). The check `round_installed_revision <= head_revision` is structural; the currency rule below uses it. The full round model (fields listed in the observation protocol) is a separate reviewed contract added in slice c. This protocol fixes the storage-visible round envelope, which the store validates itself and which any full model must extend without weakening: `schema_version`; `kind` in `INITIAL_SELECTION`, `VERIFIED_QUOTA`, `PROVIDER_RETRY`, `NOT_STARTED_RETRY`, `WAIT_RESUME`; `phase` in `NEEDED`, `IN_PROGRESS`, `SCHEDULED`, `RESOLVED`; `round_version` equal to the column; the exact `scope` and `snapshot_id`; `trigger_attempt_id` (non-null for `VERIFIED_QUOTA`, `PROVIDER_RETRY` and `NOT_STARTED_RETRY`; null for `INITIAL_SELECTION`; for `WAIT_RESUME` the latest settled Attempt when one exists); and `installed_by`, the bundle `write_id` or round-update reservation ID that installed it. `NOT_STARTED_RETRY` is a fifth trigger kind beyond the four of the observation protocol; its contract is fixed in slice c (see Open items).
- Round currency. A round whose phase is not `RESOLVED` is current only if: for `VERIFIED_QUOTA`, `PROVIDER_RETRY` and `NOT_STARTED_RETRY`, `trigger_attempt_id` is the ID of the latest Attempt of the head bundle (last in tuple order); for `INITIAL_SELECTION` and `WAIT_RESUME`, no Attempt has `introduced_revision` greater than `round_installed_revision`; and a `WAIT_RESUME` or a non-genesis `INITIAL_SELECTION` round additionally requires that no Attempt is newer than the settled Attempt bound by the `WAIT_RESUME` round (the latest Attempt of the head is that Attempt, or the Run has none when none is bound). A `RESOLVED` round is a tombstone and grants no selection authority, so it needs no currency. Writers (W4, W10) and the fail-closed read both apply this predicate.
- `attempt_bindings` has one INSERT-only row per Attempt of a v2 Run. `binding_json` is the canonical `AttemptAccountBinding` ([`contracts/attempt_account_binding.py`](../src/agent_harness/contracts/attempt_account_binding.py)). `introduced_revision` and `introduced_write_id` tie the row to the exact receipt whose bundle first contained the Attempt; `introduced_revision > 1` because a genesis has no Attempts, and the unique constraint encodes the existing rule of at most one new Attempt per revision. These two provenance columns extend the minimal column list of the design direction; the read rules use them to tie each binding to the revision that introduced its Attempt.
- `write_companions` has one INSERT-only row per bundle write of a v2 Run, written in the same transaction as the receipt. `companion_sha256` is the SHA-256 of the canonical ASCII JSON (sorted keys, no whitespace) of `{"binding": <binding_json or null>, "round_transition": <canonical transition or null>}` as supplied by the caller; a write with no companion records the digest of the empty value. It lets every lost-ack replay compare the full companion exactly, including a round transition that a later round update has since overwritten. `write_id` digests and receipts are unchanged (the digest covers the bundle only), and legacy receipts written before the upgrade have no row.

Header and metadata values:

| Item | v1 (unchanged) | v2 |
| --- | --- | --- |
| `PRAGMA application_id` | 1096111173 | 1096111173 |
| `PRAGMA user_version` | 1 | 2 |
| `metadata.format_id` | `agent-harness-execution-store` | `agent-harness-execution-store` |
| `metadata.format_version` | `1` | `2` |
| Non-internal objects | exactly `metadata`, `write_receipts`, `run_heads` | those three plus `run_failover`, `attempt_bindings`, `write_companions` |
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

An explicit offline operation, added in slice a as library code that only tests can reach (no console script, CLI or operator entry point exists before slice c; the operator entry point and the `recover` route land in slice c together with the Product `_STORE_FORMATS` switch), converts a v1 Product `execution.sqlite` to v2. It is not reachable from store construction, owner start, recovery or the API.

### Preconditions

All must hold, in this order. Any failure refuses with no logical write to SQLite. The one permitted exception is step 5, which lets SQLite roll back its own hot journal and changes no logical content.

1. File safety only, without opening SQLite: canonical owner-owned state root, regular owner-only `execution.sqlite` with link count one and no symlink, owner-owned regular companions with link count one and no group or world write. Do not delete `-journal`, `-wal` or `-shm`.
2. `LocalOwnerLock(state_root, existing_only=True).acquire()` (`runtime/local.py:99-120`; non-blocking, no-follow, identity checked). `LocalOwnerLockContended` refuses. The lock is held through the commit, the directory fsync and the postflight.
3. Under the lock, the Runtime control head names a verified stopped owner: `owner.state == "STOPPED"`, `owner.identity.runtime_id` equals the Runtime ID, `recovery_only` false, no `start_command`, no `stop_command` (the same conditions `product_process_controller.py:480-505` and `:675-692` already use to decide a clean stop). A `FAILED`, `RECOVERY_REQUIRED`, abandoned or nonterminal owner refuses; running the existing recovery protocol is a separate prior step. A never-started root (`head.owner is None`) is also refused: there is no owner history to verify as stopped. Such a root is not upgraded in place. Fresh Product provisioning initializes an empty `execution.sqlite` directly at version 2 (the constructor initializes at its own version), and replacing an existing empty v1 file is a provisioning operation outside this command, subject to the fixed-resource identity pins.
4. `observe_process(owner.process)` (`runtime/local.py:340`) returns `ABSENT` or `DIFFERENT_IDENTITY`. These are the two statuses the existing START admission treats as "the recorded owner is gone" (`product_process_controller.py:496,691`). `MATCH` or `UNKNOWN` refuses.
5. Hot-journal recovery open. Open the exact pinned file read-write without creating it (URI `mode=rw`), run `BEGIN IMMEDIATE`, then `ROLLBACK`, and close. Acquiring the lock makes SQLite roll back a hot rollback journal left by a crash in the middle of a commit. This must happen before any format check because the Product preflight opens the file with `mode=ro` (`product_resources.py:_preflight_sqlite`, around `:870-910`): a read-only connection to a database with an unresolved hot journal raises `SQLITE_READONLY_ROLLBACK`, which `_preflight_sqlite` turns into `ProductResourceStoreError` (`:908-910`) and so would refuse forever. For the same reason the raw header can read `user_version=2` while the database is still logically v1 until the journal is rolled back, so no header or `PRAGMA` check precedes this step. Consequence stated explicitly: after a crash in the middle of the upgrade commit, Product owner startup and the API composition refuse (read-only preflight cannot recover the journal). The recovery route is this command (or a documented `recover` subcommand that performs steps 1 to 5 and reports `V1`, `V2` or `REFUSED`); the operator runs it, then re-runs the upgrade if the result is `V1`.
6. Format preflight, now that no hot journal remains: the command alone accepts a v1 execution header (`user_version=1`, v1 metadata, exact v1 object set). A v2 header continues to the `ALREADY_V2` path below.
7. The control head is read again immediately before `BEGIN IMMEDIATE` and must be unchanged (same revision and owner identity). A changed head refuses.
8. The database journal mode is rollback. `PRAGMA journal_mode` (query form, no argument) must return `delete`, and header bytes 18 and 19 must both be 1. WAL (header value 2) refuses: WAL checkpoint and crash behavior is not established.
9. No active Run. After `BEGIN IMMEDIATE`, every Run whose head bundle has a nonterminal `run.state` (anything other than `COMPLETED`, `FAILED`, `CANCELLED`) refuses the upgrade. Note that a Run stays `RUNNING` in the ExecutionStore while its Task is `WAITING_FOR_QUOTA`, `WAITING_FOR_APPROVAL` or `RECOVERING`, so those Tasks also block the upgrade. A read-only TaskStore scan adds a second refusal: any PRODUCT Task with a `current_run` whose state is not terminal. A PENDING Task with no `current_run` and no ExecutionStore bundle is allowed; a repeated `submit()` gives it a v2 genesis. An orphan genesis (the bundle exists, the Task is still PENDING without `current_run`) has a `RUNNING` Run, so it is refused: it must first be finished on v1 by repeating `submit()` with the v1 executable and running or cancelling the Task to a terminal state. Legacy active Run reconciliation is a separate, later slice; until it exists, such a Run is never upgraded.

### Transaction

Inside one held `BEGIN IMMEDIATE`, in order:

1. Verify exactly v1: application ID, `user_version=1`, metadata exactly the two v1 entries, the exact v1 object set and DDL, no explicit index, trigger or view.
2. `PRAGMA integrity_check` returns exactly `ok` and `PRAGMA foreign_key_check` returns no rows.
3. Enumerate the union of `(project_id, task_id, run_id)` keys in `write_receipts` and `run_heads`, and validate every history with the existing v1 loader (`_load_scope`): single head, contiguous revisions, row keys against decoded payloads, receipts against requests, preserved-fact rules, referenced configuration snapshots. For every PRODUCT Run, require the revision-1 bundle to hold no Steps or Attempts. Orphan receipts, heads without receipts, and a nonempty PRODUCT genesis refuse. Do not add bindings or markers to any existing Run.
4. Capture, in memory, the row counts and the SHA-256 of the raw `request_json` and `receipt_json` bytes of every row and every head row.
5. `CREATE TABLE run_failover`, `CREATE TABLE attempt_bindings`, `CREATE TABLE write_companions`, `UPDATE metadata SET value='2' WHERE key='format_version' AND value='1'` (exactly one row changed), `PRAGMA user_version=2`.
6. `COMMIT`.

The command takes a finite caller-supplied deadline. It checks the deadline between scopes and before the DDL; on expiry it rolls back. The write lock is held for the whole validation, so concurrent writers see a busy error and fail closed; the cost grows with retained history and is an offline cost, never part of a visit.

### After the commit

1. `fsync` the database's parent directory (opened no-follow, `O_DIRECTORY`). The database file itself is already synchronized by SQLite's default FULL mode.
2. Reopen and require: application ID unchanged, `user_version=2`, exact v2 metadata, the exact v2 object set and DDL, passing integrity and foreign-key checks, and row counts, keys, heads and payload byte hashes identical to the in-memory capture from step 4.
3. Release the owner lock. The manifest is not rewritten and no deployment file is touched.

### Crash and lost-ack outcomes

| Crash point | Durable state | Result of re-running the command |
| --- | --- | --- |
| Before `BEGIN IMMEDIATE` | v1 | Normal upgrade. |
| Inside the transaction before `COMMIT`, including in the middle of the commit | v1, possibly with a hot `-journal` | Product owner startup and the API refuse until the journal is rolled back (read-only preflight cannot recover it). The command's step 5 rolls it back under the owner lock before any format check, then re-checks v1 exactly and upgrades. |
| After `COMMIT`, before directory fsync or postflight | v2 | `ALREADY_V2`, see below. The in-memory payload comparison is lost with the process; it is not re-established (see Unclaimed). |
| After directory fsync | v2 | `ALREADY_V2`. |

A crash never leaves a mixed state: tables, metadata and `user_version` commit or roll back together, which is the atomicity SQLite provides in rollback-journal mode on a local filesystem. Power-loss durability on network filesystems or hardware that ignores fsync is not claimed.

Idempotence: on an exact v2 file the command writes nothing, reports `ALREADY_V2`, and still requires preconditions 1 to 5. It repeats the postflight structural checks (exact v2 identity, metadata, object set and DDL, `user_version=2`, `integrity_check` returning `ok`, `foreign_key_check` returning no rows). It does not repeat full-history validation, which the successful upgrade already performed and which ordinary reads perform per Run. Any other state (v2 header with v1 metadata, unknown version, extra objects) refuses and is never repaired.

### Rollout and rollback

Rollout is: stop the owner cleanly, run the upgrade with the v2-capable executable, then start only the v2-capable executable. There is no maintenance state. Fail-closed refusal in both directions is the fence between supported binaries: a v1 binary started after the upgrade refuses at Product preflight and never writes; a v2 binary started before the upgrade refuses v1. The command cannot stop an already-running old API process; such a process fails closed on its next store operation (`_connection` version check) and must be restarted by the operator. There is no in-place rollback after any v2 owner write, and no backup-restore rollback is approved (same position as the migration protocol).

## Writer rules and lost-ack replay

A v2 store exposes an extension of the `ExecutionStore` port; the base `ExecutionStore` protocol and the `ExecutionWriteRequest` model are unchanged, so existing request JSON, `write_id` digests (`product_runner_bundle.write_request`) and fixture bytes are unaffected. The extension adds a separate companion argument:

- `write_run_bundle(request, companion=None)`, where `ExecutionWriteCompanion` holds at most one `AttemptAccountBinding` and at most one round transition `(expected_round_version, new_round, new_last_resolved)`.
- A v2 store called through the base one-argument method behaves as `companion=None`.

Rules, all evaluated after `BEGIN IMMEDIATE` and the post-lock format check, in the same transaction as the receipt and head writes. Definitions: an Attempt is open when its `outcome` is not one of `SUCCEEDED`, `FAILED`, `CANCELLED` (so `PENDING`, `RUNNING` and `UNKNOWN` are open) and terminal otherwise.

- W1. The format is exactly 2 (constructor, per connection, post-lock).
- W2. Genesis (`expected_revision=None`): the bundle must belong to a PRODUCT Task, contain no Steps and no Attempts, and carry no companion. The store itself inserts the `run_failover` row: `head_revision=1`, `head_write_id` of the receipt, `round_version=1`, `round_installed_revision=1`, and a `round_json` that is a pure function of the genesis bundle (`INITIAL_SELECTION`, phase `NEEDED`, no trigger Attempt, `installed_by` the genesis `write_id`, no timestamps beyond the Run's `created_at`), `last_resolved_json` NULL, plus its `write_companions` row. The caller cannot omit or vary it. This makes the row the v2 genesis marker.
- W3. Successor writes require an existing `run_failover` row bound to the exact prior head (`head_revision` and `head_write_id` equal the `run_heads` row). A Run with receipts but no `run_failover` row is a legacy Run; a new revision for it is refused with `ExecutionStoreConflict`. Legacy Runs are terminal by the upgrade precondition and no supported flow writes to a terminal Run.
- W4. A write that appends an Attempt requires both companion parts, evaluated together:
  - a binding for exactly that Attempt: `attempt_id` equal to the new Attempt, `validate_attempt_account_binding(binding, request.bundle)` passing, inserted into `attempt_bindings` with `introduced_revision` and `introduced_write_id` of this write; and
  - a round transition with `expected_round_version` equal to the stored `round_version`, consuming a selection-permitting round: the stored current round has phase `IN_PROGRESS` (the reservation committed before the observation that produced this selection; slice c may only narrow this) and passes round currency on the prior head. The write is also refused while any other Attempt of the Run is open (`PENDING`, `RUNNING` or `UNKNOWN`). The existing store already enforces this: `_validate_preserved_facts` raises "a new Attempt requires every previous Attempt to be settled" for any previous Attempt outside `SUCCEEDED`, `FAILED`, `CANCELLED` (`state/sqlite_execution.py:352-357`), and it runs both when writing and when loading history (`:187-260` region, called from `write_run_bundle` and `_load_scope`). The v2 writer adds no new rule for this and inherits it; slice b pins it with tests. The new current round has the same kind and trigger, phase `RESOLVED`, `round_version` plus one, and `installed_by` this `write_id`; the consumed round is not retained as a selection authority.
  A write that appends an Attempt without a binding or without such a transition is refused. A binding with no new Attempt, or for an existing Attempt, is refused (the primary key also rejects it). An existing Attempt's binding is never updated or deleted. The selection and observation that justify the Attempt must be evaluated on the exact head whose revision becomes `expected_revision`: the implementation must obtain the head bundle, the round and `round_version` from one `read_failover_context` and derive the target bundle from that same stored bundle. The current `_start_attempt` derives `target` from the caller's earlier `bundle` argument (`core/product_runner.py:2897-2900`) but takes the expected revision from a fresh `await self._revision(scope)` at the write (`:2900`), so the two can name different heads; slice b/c must instead pass the revision and `round_version` of the very read the target was derived from (and verify that read is authoritative and unchanged), so the store's CAS on `expected_revision` and `expected_round_version` rejects any intervening change.
- W5. Every successful bundle write rebinds `run_failover.head_revision` and `head_write_id` to the new receipt. Without this every ordinary bundle write would leave the row bound to a stale head and fail-closed reads would block forever. The round columns change only through a companion round transition, checked as a compare-and-swap on `expected_round_version` (the round advances by exactly one) and setting `round_installed_revision` to the new revision. The rebinding is performed by the store; callers cannot skip it.
- W6. Receipt insert, head upsert, `write_companions` insert, binding insert and `run_failover` update commit together or not at all.
- W7. `ExecutionStoreConflict`, `StorageCorruptionError` and `StorageUnavailable` keep their current meanings.
- W8. The existing preserved-fact rules, successor-append limits and snapshot checks are unchanged.
- W9. A v2 store refuses to create a Run for a non-PRODUCT Task.
- W10. A write that moves any Attempt from open to terminal must carry a round transition, or the store refuses it. This covers every route: the normal receipt projection, crash recovery (the runner's `with_unknown_attempt` write at `core/product_runner.py:3426-3428` only moves an Attempt to `UNKNOWN`, which is open, so it needs no transition, but the `_project` call that follows it moves it to terminal and does), explicit reconciliation, cancellation settlement (`_settle_cancellation_attempts`, `_retire_undispatched`) and any other `write_run_bundle` caller. At most one Attempt may move open to terminal per write; a write that terminalizes more than one is refused (no current runner route produces one). The transition has `expected_round_version` equal to the stored value and the new round is either (a) the settled round with phase `RESOLVED` and no successor, or (b) a successor with phase `NEEDED` whose `trigger_attempt_id` is exactly the terminalized Attempt (the consumed round moves to `last_resolved_json` as `RESOLVED`) and which passes round currency on the new head. The successor kind that a given outcome or recovery route requires, including routes that must not claim quota exclusion such as a reconciled or recovered Attempt, is decided by the slice c round contract; the store enforces presence, CAS and currency only.

Write sites that need companions: `_start_attempt` (binding plus consuming transition), the Attempt settlement, reconciliation and projection commit (`core/product_projection.py:283-306`, used by `project_product_attempt`, `reconcile_product_attempt`), the crash-recovery and cancellation-settlement paths that reach it, and `_retire_undispatched`. Writes that move no Attempt to terminal and introduce no Attempt (Step creation, Step end, end of Run, publication) call `write_run_bundle(request)` unchanged and receive W5 rebinding automatically; a v2 store called through the base one-argument method behaves as `companion=None`, so it refuses any Attempt-introducing or terminalizing write made without a companion.

### Lost-ack replay

The existing path (`sqlite_execution.py:80-98`) finds a receipt row by `write_id` and compares the stored request. For a v2 Run it additionally requires a `write_companions` row for that `write_id` (a missing row for a v2 Run is `StorageCorruptionError`) and compares `companion_sha256` with the digest of the supplied companion (a caller supplying none digests the empty value). Equal returns the stored receipt; different raises `ExecutionStoreConflict`. This compares the binding and the round transition exactly for every replay, including after later round updates have overwritten the round, because the digest of what the original transaction applied is retained. No companion is applied on replay; the original transaction already did. A legacy Run (no `run_failover` row) keeps the v1 replay path unchanged. A caller whose replay conflicts re-reads through `read_failover_context` and never concludes "not recorded" from the conflict.

## Round compare-and-swap

A round-only update is its own write that creates no bundle revision and no receipt.

```text
update_failover_round(
  scope, expected_round_version, expected_head_revision, expected_head_write_id,
  reservation_id, new_round, new_last_resolved
) -> receipt(scope, round_version, head_revision, head_write_id)
```

In one `BEGIN IMMEDIATE`, after the post-lock format check:

1. Load the `run_failover` row and the `run_heads` row. A missing row is `ExecutionStoreConflict` (legacy or unknown Run); disagreement between the row's head columns and `run_heads` is `StorageCorruptionError`.
2. Idempotent replay, checked first: if `round_version == expected_round_version + 1` and the stored `round_json` and `last_resolved_json` equal the supplied values and the stored round carries `reservation_id`, return the receipt without writing. This does not depend on the head, which may have advanced since the original commit.
3. Otherwise require `head_revision` and `head_write_id` to equal the `expected_head_*` arguments, else `ExecutionStoreConflict`.
4. If `round_version != expected_round_version`, raise `ExecutionStoreConflict`. Because the version only increases there is no ABA.
5. Validate the transition. (i) A round-only update may install a non-`RESOLVED` round only if the head has no open Attempt (every Attempt `SUCCEEDED`, `FAILED` or `CANCELLED`; `PENDING`, `RUNNING` and `UNKNOWN` are open); while an Attempt is open only `RESOLVED` rounds or the unchanged current round may result. (ii) The new round passes the envelope checks and round currency on the exact head. It keeps the current kind and trigger identity, or installs a successor of kind `INITIAL_SELECTION` only when it resolves the current `WAIT_RESUME` round (as the observation protocol describes), or of kind `WAIT_RESUME` from a `RESOLVED` round. An `INITIAL_SELECTION` successor additionally requires that no Attempt is newer than the settled Attempt bound by the `WAIT_RESUME` round it resolves. A round-only update can never install `INITIAL_SELECTION` over a `RESOLVED` `VERIFIED_QUOTA`, `PROVIDER_RETRY` or `NOT_STARTED_RETRY` round, which would otherwise give W4 an exclusion-free round to consume. Residual, stated honestly: the store cannot see TaskStore or QuotaWait state, so it cannot prove that a `WAIT_RESUME` round is installed only for a Task that is `WAITING_FOR_QUOTA`; the runner must verify that under the Task lock before installing it, and the cross-store gap is not atomic. The envelope guarantees only that the round names the latest Attempt and that no Attempt is open. a round whose trigger names an Attempt (`VERIFIED_QUOTA`, `PROVIDER_RETRY`, `NOT_STARTED_RETRY`) can only be installed by a bundle write that terminalizes that Attempt (W10). Transitions that consume a round for a new Attempt (W4) or follow an Attempt's terminalization (W10) are never round-only updates and are refused here. Within these limits the slice c transition validator (monotone failure count, legal phase moves, `installed_by == reservation_id`) decides legality.
6. `UPDATE run_failover SET round_version=?, round_json=?, last_resolved_json=? WHERE` primary key and `round_version`, `head_revision`, `head_write_id` equal the expected values; set `round_installed_revision` to the current `head_revision`; require exactly one row changed.

A remaining `ExecutionStoreConflict` means "re-read through `read_failover_context`", never "not recorded": the caller must not treat a conflict as evidence that its update did not commit. The head equality in step 3 applies the repository rule that every eligibility decision is evaluated on the exact head that becomes the CAS base ([pitfalls](../.claude/pitfalls.md)): a round update computed from a stale read of the bundle cannot commit after another writer advanced the head. A round-only update does not rebind the head columns, because it does not change the head.

TaskStore projection remains a separate transaction, as the observation protocol already requires; the CAS makes no cross-store claim.

## Fail-closed read rules

Failover decisions use a dedicated read, `read_failover_context(scope)`, inside one read transaction. Ordinary reads (`get_run_bundle`, `get_run_revision`, `get_artifact`) are unchanged in v2 and ignore the companion tables, so UI and history reads are not blocked by a failover defect.

The result is a closed discriminated union, never `None`: an `Authoritative` variant, which alone exposes the stored head, the round, the tombstone and the bindings by Attempt ID, or a `NonAuthoritative(reason)` variant that exposes only the reason. Typed raises are limited to `UnsupportedStorageFormat` (format is not exactly 2), `StorageUnavailable` and `StorageCorruptionError` (a malformed or inconsistent Run history from the full validation). The read performs the existing fully validated Run load (`_load_scope`), then checks, in order. The first failing check yields `NonAuthoritative` with that reason:

| Check | Reason if it fails |
| --- | --- |
| The store is exactly format 2 | raises `UnsupportedStorageFormat` |
| A head exists for the scope | `RUN_MISSING` |
| A `run_failover` row exists | `LEGACY_RUN` (a Run created before the upgrade; terminal only) |
| `head_revision` and `head_write_id` equal the `run_heads` row exactly | `HEAD_MISMATCH` |
| The revision-1 receipt has no Steps or Attempts | `GENESIS_INVALID` |
| `round_json` and `last_resolved_json` decode, validate against the envelope (and the full round model once slice c lands), bind to the scope and snapshot, and carry `round_version` equal to the column; `round_installed_revision` is at most `head_revision`; and a non-`RESOLVED` round passes round currency (trigger is the latest Attempt, or for `INITIAL_SELECTION` and `WAIT_RESUME` no Attempt was introduced after `round_installed_revision`) | `ROUND_INVALID` |
| The set of `attempt_bindings.attempt_id` equals the set of head Attempt IDs, `introduced_revision` equals the first revision whose receipt contains the Attempt, and each binding passes `validate_attempt_account_binding(binding, head.bundle)` | `BINDING_MISSING` or `BINDING_MISMATCH` |

Consequences, all required by the observation protocol: a non-authoritative result yields no observer call, no back-off reset, no marker creation, no QuotaWait and no dispatch. The runner reports `RunnerBlocked` for `LEGACY_RUN`, `HEAD_MISMATCH`, `GENESIS_INVALID`, `ROUND_INVALID`, `RUN_MISSING` and `BINDING_*`, and bounded `OBSERVATION_FAILED` only for transient `StorageUnavailable`. Recovery of an open Attempt, cancellation, STOP and approval paths do not depend on this read and keep their current behavior. Missing evidence is never read as first use or as a distinct account.

The head-binding check detects a writer that advanced `run_heads` without the v2 rules. Every supported writer rebinds in the same transaction (W5), so under the supported APIs it only fires on defects or on raw database edits; it does not authenticate a database writer.

## Settled-invocation classifier

A new pure function classifies one FAILED trigger Attempt. It never touches a store and never calls the quota observer. Inputs: the authoritative `RunFailoverContext`, the invocation record from `get_invocation_for_attempt(scope, attempt_id)` (at most one row per Attempt by the primary key at `sqlite_invocations.py:131`), and the round. `failure_class()` (`core/product_runner_rules.py:157-167`) is unchanged; the classifier calls it only after every settlement check below has passed.

Results: `QUOTA`, `PROVIDER`, `NOT_STARTED`, `UNRESOLVED`. The first failing row below decides.

| Condition | Result |
| --- | --- |
| The round has phase `RESOLVED` (a tombstone), has no `trigger_attempt_id`, or its `trigger_attempt_id` does not equal the Attempt's ID | `UNRESOLVED` |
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
| `failure_class()` returns `NOT_STARTED` and the round trigger kind is `NOT_STARTED_RETRY` | `NOT_STARTED` (the kind is defined by the slice c round contract; until that contract is accepted a classified `NOT_STARTED` grants no cross-visit authority and the scheduler treats it as `UNRESOLVED`) |
| Any other combination, including a class that disagrees with the round trigger kind | `UNRESOLVED` |

`UNRESOLVED` increments no retry counter and calls no observer. The owner fences forward observation and dispatch and uses the existing recovery or explicit reconciliation route. The Attempt is never rewritten to fit a receipt.

Cost. One visit performs one `read_failover_context` (a fully validated Run load) and one `get_invocation_for_attempt`. That second call itself reloads the Run through `get_run_bundle` (`sqlite_invocations.py:1020,1240`). A visit therefore costs two full-history Run loads plus one invocation row, growing with the Run's revision count. This is not bounded, and bounded current-head access is explicitly not claimed here (see Unclaimed).

## Crash and lost-ack matrix

TaskStore, ExecutionStore, invocation store and the v1 wait files remain separate stores. "Ack lost" means the commit happened and the caller did not learn it.

| Write boundary | Durable state | Recovery result |
| --- | --- | --- |
| Run creation: crash before the genesis commit | PENDING Task, no bundle | Repeated `submit()` writes a v2 genesis (row inserted by the store). |
| Genesis committed, ack lost or crash before RUNNING publication | Bundle revision 1, `run_failover` round 1 `NEEDED`, Task PENDING without `current_run` | `submit()` sees the bundle and skips it, then publishes RUNNING. The Run is undiscoverable until then (fact 2). A mismatched or missing row blocks; no replacement marker is created. Such an orphan genesis blocks the upgrade (it is a `RUNNING` Run) until finished on v1. |
| Step append | Receipt n+1, head rebound, round unchanged, empty companion digest | Replay by `write_id` compares the empty companion digest and returns the receipt. |
| Attempt PENDING append: crash before commit | No Attempt, no binding, round still `IN_PROGRESS` | Reselect from the current round; no dispatch happened. |
| Attempt PENDING append committed, ack lost | Receipt, binding row, round `RESOLVED` (consumed), rebound head, companion digest | Replay compares `companion_sha256`; equal returns the receipt, different conflicts. A stale round, or a target derived from an older head, conflicts on `expected_revision` or `expected_round_version`. |
| Attempt PENDING committed, before invocation registration | PENDING Attempt with binding | Recovered as an undispatched Attempt per the binding protocol; the binding is never rewritten. |
| Attempt settlement (projection, recovery, reconciliation or cancellation settlement) with its round transition: crash before commit | Open Attempt, old round | Recover the open Attempt first. |
| Same, committed, ack lost | Terminal Attempt, successor `NEEDED` or `RESOLVED` round, `installed_by` this write, companion digest | Replay compares `companion_sha256`, even after later round updates. A settlement written without a transition is refused, so no terminal Attempt exists with a round that still points at an older Attempt. |
| Round-only update, crash before commit | Old round | Retry from the same expected values. |
| Round-only update committed, ack lost | New round version and reservation | Retry with the same `reservation_id` returns the receipt even if the head has since advanced; a stale caller conflicts on `round_version` and re-reads. |
| Two owners race a round update | One commit | The loser sees the changed `round_version` or head and re-reads; it never reuses the old reading. |
| TaskStore RUNNING or WAITING projection after a round or bundle commit | Per the observation protocol | The round stays `RESOLVED` until projection is confirmed; no cross-store atomicity is claimed. |
| Upgrade | See Upgrade command | v1 or v2, never mixed; a hot journal is rolled back by the command's step 5. |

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

Sequencing note: the v2 writer core (genesis row, rebinding, companions) is needed by every write to a v2 store, and the binding rows reference the genesis row, so it cannot wait for the round contract. It therefore lands in slice b with the storage envelope of the Schema section; slice c adds the full round model and the runner integration. The Product runtime keeps expecting version 1 (`_STORE_FORMATS` unchanged) until slice c, so develop stays runnable between slices. Until slice c the upgrade command and its `recover` route are reachable only from tests; the operator entry point lands in slice c with the `_STORE_FORMATS` switch, and no real root is migrated before then.

### a. Schema and upgrade command

Add the v2 constants and DDL (three tables), the `format_version` constructor argument, version-parameterized construction, connection and post-lock checks (a v2 store can be constructed and opened but not yet written), the upgrade command with its nine preconditions, and the hot-journal recovery open with its `recover` route, as test-reachable library code without an operator entry point. Tests:

- exact v1 and v2 header, metadata, object-set, DDL and `user_version` assertions; empty, missing, foreign, future and mixed-marker refusal (v2 header with v1 metadata, extra objects, a v2 file with only two of the three tables);
- a v1-pinned store and a v1-pinned Product `_StoreFormat` refuse a v2 file at construction, per operation and post-lock (including a writer paused after v1 prevalidation), and the Product preflight refuses v2 before any store is built; a v2-pinned store refuses v1;
- fixture, offline and existing store tests still pass unchanged with default version 1;
- upgrade refusals with no write: owner not STOPPED, FAILED, recovery-only, abandoned, never-started (owner None), lock contended, control head changed between the two reads, process `MATCH` or `UNKNOWN`, WAL, a nonterminal Run, an orphan genesis, a nonterminal PRODUCT Task, nonempty PRODUCT genesis, orphan or gapped receipts, integrity or foreign-key failure, extra objects, unsafe companions, deadline expiry (database byte-identical afterwards);
- crash injection by child exit before BEGIN, after the DDL before COMMIT, in the middle of the commit (hot journal left behind), after COMMIT before directory fsync, and after fsync; each leaves exactly v1 or complete v2. With a hot journal present: the read-only Product preflight refuses with `ProductResourceStoreError`, owner startup is blocked, the command's step 5 recovers, and the re-run upgrades; a `mode=ro` open of that file raises `SQLITE_READONLY_ROLLBACK`;
- row counts, keys, heads and payload byte hashes preserved by a successful upgrade; `ALREADY_V2` repeats the structural checks and writes nothing.

### b. v2 writer core and attempt_bindings

The companion argument, W1 to W10, the store-built genesis row, `write_companions`, replay by `companion_sha256`, the binding insert, and `read_failover_context` with the envelope and currency checks. Test support gains a v2 provisioner. Tests: genesis row present for every new PRODUCT Run, nonempty genesis and non-PRODUCT genesis refused; each ordinary bundle write rebinds and the read stays authoritative; an Attempt without a binding, or without a consuming transition from an `IN_PROGRESS` round, is refused; a stale `expected_round_version` or a target derived from an older head conflicts; an Attempt append is refused while a previous Attempt is `PENDING`, `RUNNING` or `UNKNOWN` (pins the inherited `_validate_preserved_facts` rule); a target built from a stale bundle with a fresh revision is rejected; binding validated by the existing validator and INSERT-only (second binding, binding for an old Attempt, and delete are refused); every open-to-terminal route (projection, recovery after `UNKNOWN`, reconciliation, cancellation settlement, retire-undispatched) is refused without a transition, and a write terminalizing two Attempts is refused; round currency violations (trigger not the latest Attempt, an Attempt introduced after an `INITIAL_SELECTION` round) read as `ROUND_INVALID`; replay with an equal, changed, or missing companion, including after the round was overwritten; legacy Run write refused; crash before CAS, after CAS and ack lost around the PENDING write; no account hashes in `repr`, logs or exceptions; existing binding model and fixture digest tests unchanged.

### c. Round model, round compare-and-swap and runner integration

The full `QuotaObservationRound` model and transition validator as a separate reviewed contract, including the `NOT_STARTED_RETRY` kind; `update_failover_round`; the runner changes (exact-head read and CAS values in `_start_attempt`, companions on the projection, recovery, reconciliation, cancellation and retire paths); the switch of the Product `_STORE_FORMATS` and Product test support to version 2, and the operator entry points for the upgrade command and `recover`. Tests: a round-only update installing a non-`RESOLVED` round while an Attempt is `PENDING`, `RUNNING` or `UNKNOWN` is refused; a round-only `INITIAL_SELECTION` over a `RESOLVED` `VERIFIED_QUOTA`, `PROVIDER_RETRY` or `NOT_STARTED_RETRY` round is refused (so W4 cannot consume an exclusion-free round), while the legal `WAIT_RESUME` to `INITIAL_SELECTION` resolution succeeds and is refused if an Attempt is newer than the bound settled Attempt; the entry points refuse every upgrade precondition and are absent before this slice; two-writer CAS races; lost-ack idempotence by `reservation_id`, including after the head advanced; stale head or stale `round_version` conflicts; a round-only update cannot change trigger identity or install an Attempt-bound successor; every runner route carries a legal transition; crash and ack-loss on both sides of the TaskStore publication, with no replacement marker ever created; the existing runner behavior, including `fresh` same-visit exclusion, is unchanged.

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

- The observation protocol's in-bundle round field, genesis marker and open questions are answered by the `run_failover` table, the store-built genesis row and the v2 format, and its four trigger kinds gain a fifth, `NOT_STARTED_RETRY`; its write ordering and acceptance cases remain in force with these storage mechanics.
- The AccountBinding protocol's persisted placement is the `attempt_bindings` companion row, not an `AttemptRecord` field.
- The history authority protocol's canonical genesis rule is enforced at write time (W2); its bounded-read model and authenticated baseline are not part of v2-lite.
- The migration protocol's three-table DDL, maintenance preconditions and durable baseline gates do not apply to R1; its refusal rules, rollback position and manifest observations still do.
- The maintenance authority direction is not required by R1 and is not weakened; v2-lite simply does not rely on it.

## Decisions and open items

Decided after independent review:

- `NOT_STARTED` failures get an explicit `NOT_STARTED_RETRY` trigger kind in the slice c round contract: no quota claim, no cross-visit account exclusion, same-visit profile exclusion only as the runner does today, and its own bound separate from `max_unverified_failure_retries`. Until slice c is accepted a classified `NOT_STARTED` grants no cross-visit authority and the scheduler treats it as `UNRESOLVED`.
- `ALREADY_V2` repeats the postflight structural checks, not full-history validation.
- The fail-closed read returns a closed discriminated result; typed raises only for `UnsupportedStorageFormat`, `StorageUnavailable` and `StorageCorruptionError`.

Still open:

- The successor round kind for a settlement reached through recovery, reconciliation or cancellation (slice c must pick kinds that claim no quota exclusion and are not `RECONCILED` authority).
- Whether a legacy terminal Run that later needs a post-terminal writer (none exists today) should be allowed a narrow exception to W3.
