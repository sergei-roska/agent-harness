# ExecutionStore v1 to v2 migration protocol

Status: bounded migration direction independently reviewed on 2026-11-10, with the related
[Attempt history authority direction](M2_ATTEMPT_HISTORY_AUTHORITY_PROTOCOL.md) independently
reviewed on 2026-11-11. The maintenance authority, baseline, deployment enforcement and migration
are not implemented. Do not enable v2 writes, automatic observation rounds, or live dispatch on the
basis of these documents.
The related [maintenance authority direction](M2_MAINTENANCE_AUTHORITY_PROTOCOL.md) is reviewed
but not implemented; it does not establish that the current host can enforce the required fence.
The existing v1 writer now rechecks its format after acquiring `BEGIN IMMEDIATE`; v2 writer and
deployment fencing remain separate requirements. See [MASTER_PLAN section 276](MASTER_PLAN.md#276-m2-executionstore-post-lock-format-check-2026-11-10).

## Scope and current facts

This migration is for the proposed AccountBinding and per-Run quota-observation-round payloads in
the ExecutionBundle. It preserves every v1 request and receipt JSON value. It does not infer
historical account identity, synthesize an observation round, or modify TaskStore, invocation,
configuration, or control-store records.

`src/agent_harness/state/sqlite_execution.py` currently declares format ID
`agent-harness-execution-store`, format version `1`, application ID `1096111173`, and exactly three
tables: `metadata`, `write_receipts`, and `run_heads`. The DDL is:

```sql
CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)
CREATE TABLE write_receipts (
  project_id TEXT NOT NULL, task_id TEXT NOT NULL, run_id TEXT NOT NULL, write_id TEXT NOT NULL,
  storage_revision INTEGER NOT NULL CHECK(storage_revision > 0), request_json TEXT NOT NULL,
  receipt_json TEXT NOT NULL,
  PRIMARY KEY(project_id, task_id, run_id, write_id),
  UNIQUE(project_id, task_id, run_id, storage_revision),
  UNIQUE(project_id, task_id, run_id, storage_revision, write_id)
)
CREATE TABLE run_heads (
  project_id TEXT NOT NULL, task_id TEXT NOT NULL, run_id TEXT NOT NULL,
  storage_revision INTEGER NOT NULL CHECK(storage_revision > 0), write_id TEXT NOT NULL,
  PRIMARY KEY(project_id, task_id, run_id),
  FOREIGN KEY(project_id, task_id, run_id, storage_revision, write_id)
    REFERENCES write_receipts(project_id, task_id, run_id, storage_revision, write_id)
)
```

The existing validator requires application ID and `PRAGMA user_version` to match the code's
constants, exactly those three non-internal SQLite objects, exact normalized table DDL, and metadata
exactly `format_id=agent-harness-execution-store` and `format_version=1`. It rejects explicit
indexes, triggers, views, extra tables, and other non-internal objects. Primary-key and unique
indexes are implicit in the DDL. Open validates format but does not run `integrity_check`,
`foreign_key_check`, or a full scan of every Run history. The store transaction uses `BEGIN
IMMEDIATE`; payload receipts and the head are written together. Histories require contiguous
revisions, row keys and head to match decoded request/receipt values, receipts to validate against
their requests and bundles, and preserved facts across revisions. No payload checksum is stored in
v1. A migration can hash raw payload bytes for before/after equality, but cannot claim comparison to
a historical checksum.

The Product manifest format is currently `agent-harness-product-runtime-v1`; it lists Runtime and
Project/Role bindings, not store versions. Product preflight checks each SQLite header, application
ID, `user_version`, and metadata against the running code's `_STORE_FORMATS`. The fixed-resource
digest includes manifest identity/content and database device/inode identities, not database
contents or schema versions. Therefore this migration does not change the manifest bytes or claim
that the fixed-resource digest itself distinguishes v1 from v2. Format preflight is the schema gate;
owner generation identity and lock remain separate recovery gates. The current fixed-resource digest
may remain identical across this in-place format upgrade.

## Preconditions and owner fence

Note 2026-11-12: for R1 the proposed [ExecutionStore v2-lite protocol](M2_EXECUTION_STORE_V2_LITE_PROTOCOL.md) replaces this section's maintenance-state
requirement with a narrower offline upgrade: verified STOPPED control head, the owner lock held
non-blocking, recorded owner process absent, rollback journal mode and no nonterminal Run. It does
not claim to stop raw SQLite writers or already-open old API processes. This section remains the
reference for a future fence-protected migration.

Only a dedicated, explicit offline migration operation may write v2. Store construction, normal
startup, recovery, and open-existing resource paths must never migrate or repair the database. The
current owner flock is not a maintenance fence: it does not prevent unrelated API clients or
already-open store connections from writing, and it does not make an unfinished migration
unlaunchable after process death. No migration is safe until a durable maintenance state is
implemented and enforced by every API/store admission path and both Runtime parent and child
startup paths. It must deny ordinary admission while active, survive crashes, and clear only after
database postflight and deployment validation are durably complete. The authority, storage
location, transitions, and recovery operation are not established by current source and are
implementation gates.

Before opening the database for migration:

1. Stop Task admission and scheduling. Request the normal owner STOP and require a verified
   `STOPPED` receipt after the owner drained Task visits and store work. A free lock, dead PID,
   timeout, `RECOVERY_REQUIRED`, abandoned generation, or uncertain drain is not a clean stop.
2. Enter durable maintenance while holding the exact existing `runtime-owner.lock` nonblocking
   with the same no-follow and identity checks as Product ownership. Retain the lock throughout
   migration and manifest/resource revalidation. Confirm the control head still names the verified
   terminal STOPPED generation. Recheck immediately before the migration transaction. If the lock
   cannot be acquired or the control head changed, refuse without touching SQLite. The flock is an
   additional race check, not the maintenance authority.
3. Run the existing old-code recovery protocol first if any generation is nonterminal or
   recovery-fenced. Migration cannot bypass it. Legitimate RUNNING Attempts remain durable facts;
   they are not dispatched by the migration. After upgrade, recovery must settle or park them before
   forward progress. An Attempt lacking AccountBinding remains unbound, and an active Run lacking an
   authoritative observation-round marker cannot observe quota or dispatch until explicit,
   fact-based reconciliation commits the required marker.
4. Verify the state root and fixed resources exactly as existing Product preflight requires:
   canonical owner directory, owner-owned regular database with mode `0600` and link count one,
   no symlink, unchanged device/inode, safe manifest, exact owner lock and fixed directories, and
   owner-owned regular SQLite companions with link count one and no group/world write. Refuse
   identity changes and unsafe metadata. Never delete `-journal`, `-wal`, or `-shm` files manually.
5. Prove all old-process and API writer paths are stopped or denied by durable maintenance,
   including store objects opened before maintenance began. Current source has no global connection
   registry or API maintenance fence. If this cannot be established, refuse.

The current migration design has no durable cross-file upgrade journal or maintenance fence. It
cannot yet guarantee that v2 database and executable staging survives process death without an
ordinary API or owner reopening the data. Migration is gated until durable maintenance blocks
API/store admission and parent/child startup across the crash window, and an explicit resume
operation can verify and finish or safely refuse each phase. Old code must refuse a v2 header; new
code must refuse mixed or unsupported headers. A flock alone establishes neither guarantee.

## Validation under the migration transaction

Open the exact database path without following symlinks, verify its open descriptor and named path
still have the preflight identity, then use SQLite with foreign-key enforcement enabled. Do not
create a missing database. After durable maintenance has quiesced all writers, acquire
`BEGIN IMMEDIATE` before authoritative format, integrity, schema, and full-history validation. Hold
that lock continuously through the conditional marker update and commit. A preliminary read-only
scan may diagnose but cannot authorize the write because it races writers. Require all of the
following inside the held transaction before any update:

- SQLite format 3 header, application ID `1096111173`, `user_version=1`, and metadata exactly the
  two v1 entries above. A v2, future, partial, or unknown version is not silently normalized.
- Exactly the v1 tables and DDL above; no explicit index, trigger, view, or other non-internal
  object. Compare `sqlite_master` and table SQL against the implementation's exact v1 contract,
  not a reconstructed approximation.
- `PRAGMA integrity_check` returns exactly `ok`; `PRAGMA foreign_key_check` returns no rows.
  Refuse corruption, malformed pages, constraint violations, or SQLite errors.
- Enumerate the union of all distinct `(project_id, task_id, run_id)` keys in `write_receipts` and
  `run_heads`. Validate each entire history with the v1 decoder: nonempty scopes have a single head,
  revisions are contiguous from 1, every row key/write ID/revision matches decoded payloads, each
  receipt validates against its exact request and complete bundle, the head names the final
  revision and write ID, and preserved-fact rules hold. Include scopes with orphan receipt rows and
  heads without receipts so these fail validation. Validate referenced configuration snapshots
  using the existing ConfigurationStore. For a Product Run, require its revision-1 bundle to have
  no Steps or Attempts; refuse a noncanonical genesis without writes or automatic repair. Do not
  add an account binding to old Attempts.
- Capture row counts, sorted primary keys and SHA-256 of exact raw `request_json` and `receipt_json`
  bytes for every row, plus exact head rows. These hashes are not stored in v1. A transient capture
  cannot support lost-ack recovery after process death. Before commit is approved, a separate
  verified durable baseline must persist and authenticate this capture under durable maintenance,
  with crash-consistent ordering that leaves maintenance active until baseline and database phases
  are recoverable. No such mechanism exists today. Until designed and tested, the protocol cannot
  claim after-crash byte comparison, and migration remains disabled.

The existing store's `_load_scope` checks logical histories but is not by itself the entire
preflight: the migration must enumerate every scope, run SQLite integrity/foreign-key checks, and
reject additional schema objects. If any validator required for these checks is not exposed by the
implementation, migration remains gated until a separately reviewed migration utility can perform
the same checks without weakening normal store open.

After complete v1 validation and a durable v2 baseline, normal v2 current-head reads follow
`run_heads` to its exact receipt instead of replaying every Run revision. V2 writes read that exact
prior receipt inside `BEGIN IMMEDIATE` and apply the successor guard before appending. Exact-revision
reads validate the requested row; migration and explicit integrity inspection still validate the
complete receipt chain. These bounded access rules are part of the separately reviewed
[Attempt history authority direction](M2_ATTEMPT_HISTORY_AUTHORITY_PROTOCOL.md); they do not
authenticate coordinated raw database edits.

## Atomic database change

Note 2026-11-12: the statement below that v2 keeps the v1 DDL is superseded for R1. The proposed
[ExecutionStore v2-lite protocol](M2_EXECUTION_STORE_V2_LITE_PROTOCOL.md) adds the same-file tables `run_failover`, `attempt_bindings` and `write_companions` in the same single
transaction as the marker update and `user_version=2`. Payload rows are still never rewritten.

The v2 DDL remains exactly the v1 DDL in this proposal. AccountBinding and observation-round fields
are in serialized Run bundle payloads; no table, index, or receipt-row rewrite is needed. Version 2
changes only the format version markers:

- Keep `application_id=1096111173` and `format_id=agent-harness-execution-store` unchanged.
- In one `BEGIN IMMEDIATE` SQLite transaction, conditionally update exactly the metadata row
  `format_version` from `1` to `2` and set `PRAGMA user_version=2`.
- Require one metadata row changed and no other SQL changes. Commit both markers together. On any
  error, roll back. Never update request/receipt JSON, heads, IDs, timestamps, schema, or other
  metadata.

This transaction is atomic within SQLite, not with TaskStore or the external manifest. Every v2
writer must revalidate format markers after acquiring its write transaction lock and before applying
the write. Current `_connection` validates version before `_transaction` starts `BEGIN IMMEDIATE`,
so that invariant is not currently met. An old writer that validated v1 and paused before its write
transaction is another race; deployment and durable maintenance must prevent it from resuming
against v2. If either invariant is unproven, do not migrate. After commit,
reopen read-only and require application ID unchanged, `user_version=2`, exact v2 metadata, exact
unchanged DDL/object set, passing integrity and foreign-key checks, every v1 history still valid,
and byte-for-byte identical request/receipt payloads, primary keys, and heads to the preflight
capture. If a commit acknowledgment is lost, leave durable maintenance active. Resume may accept
only exact valid v1 matching the durable baseline, which may be retried, or exact valid v2 whose
every row key, payload byte, and head matches that baseline and passes full postflight. Any mixed
marker, missing/invalid baseline, changed payload, or other state is unsupported and must be
refused, not repaired. Since the baseline mechanism is not implemented, lost-ack recovery is an
unresolved gate, not an idempotence guarantee.

SQLite journal mode is not changed by this migration. SQLite must perform any hot-journal recovery
it requires; the migration must not unlink or edit sidecars directly. The current store does not
select or document journal mode, and WAL checkpoint/crash behavior has not been proven. Refuse WAL
mode until a separate implementation establishes safe checkpointing, durable baseline ordering,
and crash recovery on the supported filesystem. For supported rollback-journal mode, a busy
database, unexpected journal state, I/O error, or sidecar identity/permission change aborts before
marker update. Crash injection must establish transaction atomicity before approval.

## Manifest, executable, and restart order

The manifest has no store-version field, and its current format must not be edited merely to imply
one. The new executable's fixed `_STORE_FORMATS` must expect ExecutionStore version 2 and must open
only a valid v2 database. The old executable expects v1 and must refuse v2 before initializing any
resource. This is an explicit binary compatibility break, not a dual-version launch mode.

Required rollout order:

1. Prepare the v2 executable and migration utility without launching either against the live
   Runtime. Keep the old fixed resource set and exact manifest intact.
2. Stop admission; cleanly STOP and enter durable maintenance as above. Keep the owner lock through the
   full database migration and validation.
3. Run preflight, atomic header update, postflight byte comparison, and durable file/directory
   flushes. Revalidate manifest identity/content, all fixed database identities, and the stopped
   control head. The manifest itself is not rewritten. Do not run a v2 Task owner yet.
4. While maintenance and the owner lock remain active, install/select the v2 executable by the
   supported deployment mechanism and validate the selected executable and completed postflight.
   Durably complete maintenance only after those checks, then release the owner lock and start one
   v2 owner. Its ordinary preflight must accept the
   v2 store and reject every other format. Confirm a new owner generation uses the current fixed
   resource digest. No v1 executable may start after the v2 commit.
5. Before that owner observes quota or dispatches any active Task, reconcile active Tasks and
   Attempts from durable TaskStore, Run bundles, and invocation receipts. Existing unbound Attempts
   stay unbound; no account facts are inferred. A RUNNING Run without its required round context
   stays fenced until exact trigger facts support a committed marker. WAITING_FOR_QUOTA remains in
   that state during its explicit `WAIT_RESUME` observation protocol.

There is no in-place rollback after a v2 owner has opened or written the store. Old binaries must
refuse v2. A pre-migration backup/restore rollback is not approved by this protocol because backup
creation, consistency across the other stores, restored inode/resource digest handling, and
post-v2-write data loss behavior are not established. A separately reviewed rollback procedure is
required if rollback is a product requirement.

## Refusal and recovery rules

Refuse without mutation when the owner is not verified STOPPED, lock or resource identity is
uncertain, any TaskStore/ExecutionStore relationship is ambiguous, a database/sidecar is missing or
unsafe, format or schema is unknown, integrity or history validation fails, or the manifest/control
head changes. Do not infer that an absent receipt, Task, marker, account hash, or sidecar means
first-use or safe-to-reset. Do not repair, truncate, vacuum, rebuild indexes, renumber revisions,
delete sidecars, or silently migrate on open.

The migration cannot atomically commit changes in the ExecutionStore, TaskStore, and deployment
files. It therefore makes only the ExecutionStore version-marker change. It does not create
observation-round markers or project Task states. Cross-store creation and recovery ordering for
those facts remains governed by the reviewed Run-round protocol and must be implemented separately.
If any post-migration Task reconciliation is interrupted, v2 startup remains fenced from forward
observation/dispatch until it can read and reconcile the exact durable facts.

## Required acceptance evidence before implementation approval

Note 2026-11-12: for R1 the durable authenticated baseline, maintenance-persistence and
maintenance-admission cases below do not apply; the upgrade and refusal cases are specified by
slice a of the proposed [ExecutionStore v2-lite protocol](M2_EXECUTION_STORE_V2_LITE_PROTOCOL.md).

- Exact v1 and v2 header, metadata, DDL, object-set, application-ID and `user_version` tests;
  explicit refusal for empty, missing, v2, future, mixed, malformed and foreign databases.
- Clean STOPPED owner succeeds; running, missing, abandoned, recovery-required, uncertain drain,
  owner-lock contention, lock replacement, and control-head race all refuse before database write.
- Every API/store admission path and parent/child startup path refuses while durable maintenance
  is active; maintenance survives process death and is cleared only after verified completion.
  A pre-opened store, paused old writer, second process, or new API client cannot write during or
  after migration. Any path without this fence blocks migration.
- Symlink, hardlink, wrong owner/mode, replacement during read, unsafe companions, hot journal,
  WAL busy/checkpoint, disk full, read-only, I/O failure, and supported-filesystem crash tests.
- Integrity and foreign-key corruption; extra table/index/trigger/view; invalid metadata; malformed
  request/receipt JSON; missing/orphan head; duplicate/gapped revisions; row-key mismatch;
  invalid receipt; changed snapshot; changed preserved fact; and noncanonical Product genesis all
  refuse.
- A durable authenticated baseline is crash-consistent and survives crashes before transaction,
  during transaction, after SQLite commit before acknowledgment, and after postflight. Resume
  compares every payload byte, row key, revision, and head to that baseline; absent or invalid
  baseline leaves maintenance active and refuses recovery. No transient-only hash is accepted.
- Every v2 writer validates version after `BEGIN IMMEDIATE`; an old writer paused after v1
  prevalidation cannot write after migration. Any failed proof blocks rollout.
- Old installed binary refuses v2 without modifying it; new binary refuses v1 and mixed markers;
  manifest bytes remain unchanged; parent and child use the same v2 preflight and no process can
  launch during migration. Crashes before executable selection, after selection, and before durable
  maintenance completion retain the fence until the selected executable and postflight are verified.
- Active Tasks with PENDING or unresolved Attempts, legacy Attempts without binding, RUNNING Tasks
  without round markers, WAITING_FOR_QUOTA Tasks, cancellation, and recovery-fenced owners remain
  parked or follow their exact existing recovery path. No migration test uses a live provider,
  credentials, model turn, real account, network, or paid action.

## Open implementation gates

Note 2026-11-12: for R1, gates 1, 2 and 4 are not required by the proposed [ExecutionStore v2-lite protocol](M2_EXECUTION_STORE_V2_LITE_PROTOCOL.md); gate 3
(rollback-journal atomicity, WAL refused) is narrowed there: the current stores' journal mode is
recorded and crash atomicity is a slice a test; gate 5
(reconciling active Runs) is replaced by refusing the upgrade while any Run is nonterminal; gate 6
keeps its position (no rollback after v2 writes); gate 7 is split as stated in the history
protocol note.

1. The current code has no migration command, lock-held migration API, global all-scope validator,
   durable maintenance state, or cross-process/API admission fence. Those are required before
   implementation can expose this operation.
2. Implement and test a durable authenticated baseline whose persistence and phase markers are
   crash-consistent and remain protected by maintenance through v2 postflight and deployment
   validation. Without it, do not claim after-crash payload comparison or lost-ack idempotence.
3. Prove SQLite transaction atomicity for supported rollback-journal mode and the target filesystem.
   WAL mode is refused until separately verified.
4. Decide the supported installation/deployment mechanism that guarantees no old parent or child
   launches after v2 commit. The manifest and current resource digest do not encode executable or
   store schema version.
5. Define explicit reconciliation for existing active Runs that have no AccountBinding or quota
   observation-round marker. Migration preserves those facts and cannot safely invent them.
6. Decide whether a separately verified backup and rollback procedure is required; do not treat
   SQLite rollback of the marker transaction as an application rollback after v2 writes.
7. Implement the reviewed bounded Attempt history rules only after the migration baseline and
   maintenance fence are complete: canonical Product genesis, current-head/exact-revision reads,
   exact settled receipt matching, and separate explicit-reconciliation authority.
