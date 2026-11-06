# M1-04f bounded Task journal design

Status: independently accepted bounded design; implementation and its acceptance are tracked in M1-04f. The initial decision review findings and their accepted resolution are recorded below. This is a standalone local persistence/lifecycle slice, not Runtime, process ownership, authorization, Task completion, HTTP/UI, or provider integration. Existing per-Run TaskRecords remain historical projections. No accepted product Role or live model/provider is involved.

## Goal and interfaces

Provide one authoritative current Task record per explicit Project/Task key with immutable revision receipts and CAS, independently of execution Run heads. Existing ExecutionStore persists per-Run history only. A caller explicitly supplies configuration/execution stores and a separate SQLite path. The bootstrap creates none of these databases. Trusted local Python callers and stores are capabilities, not a sandbox or proof of live enforcement.

New state contracts (names may improve, all frozen strict schema-v1 JSON models):
- TaskKey(project_id, task_id).
- StoredTaskRecord(storage_revision, task, current_run: RunScope|None, evaluation_plan_sha256: digest|None).
- TaskWriteRequest(write_id, task, current_run=None, evaluation_plan_sha256=None, reason, expected_revision=None). Reason is bounded nonblank caller-sanitized text, at most1024characters; diagnostics never echo raw content.
- TaskWriteReceipt(write_id, stored, reason, committed_at). The request can be reconstructed exactly: expected_revision is None for revision1, else stored revision minus1. validate_task_write_receipt checks full Task/current Run/policy pin/reason/write ID and expected next revision.
- TaskStore.get_task(TaskKey)->StoredTaskRecord|None, get_task_revision(TaskKey, positive revision)->TaskWriteReceipt|None, write_task(TaskWriteRequest)->TaskWriteReceipt. Reads are explicit and synchronous.
- Portable TaskStoreConflict(StorageError) for identity/CAS/transition conflicts and existing common unavailable/corruption/unsupported errors. Invalid caller types/models raise TypeError/ValueError before mutation. Missing referenced history on a new write raises a portable Task reference error; invalid persisted references are corruption.

## Identity and creation

Initial revision must be a PENDING Task with no current Run, no result/validation references and no finish time. Project/snapshot must resolve in the supplied ConfigurationStore. The complete snapshot is not copied into the Task row; its immutable scoped identity and required definition checks remain supplied-store responsibilities. Configuration history is rechecked on reads/replay.

Task project/task/snapshot IDs, created_at, goal, constraints and acceptance_criteria are immutable across revisions. An optional evaluation_plan_sha256 is pinned at creation and cannot later change, including None->digest. It is a recorded policy identity for future completion integration, not approval, live authority or an authenticated evaluator. A fixture caller can precompute a plan for declared future output IDs; the journal itself does not evaluate it. COMPLETED writes are unsupported in this slice even when a pin exists.

Once current_run is attached it is immutable in this bounded slice. Attachment occurs only on PENDING->RUNNING and must be exact same Project/Task. It must resolve through ExecutionStore.get_run_bundle. Stored Run scope/snapshot and immutable Task inputs must match this Task and the supplied configuration snapshot. A selected Run may remain PENDING while the Task journal has advanced: execution projection can lag its business authority. The Run is selected/prepared before attachment, not created by the journal. Do not require historical per-Run Task status/timestamps/references to equal the current Task.

Single selected Run per Task is the supported boundary; multiple Run continuation/switching is rejected until separately implemented. Referenced artifacts may still come from earlier recorded Runs of the same Task through exact history lookup.

## Lifecycle rules

New state transitions:
- PENDING -> RUNNING, FAILED, CANCELLED.
- RUNNING -> WAITING_FOR_QUOTA, WAITING_FOR_APPROVAL, RECOVERING.
- Each WAITING state -> RUNNING, RECOVERING.
- RECOVERING -> RUNNING or either WAITING state.
- FAILED/CANCELLED are terminal; no new write may change them. Exact prior request replay still returns its original receipt after later revisions.
- COMPLETED is always rejected; later completion requires a separately accepted evaluator/publication integration. This slice cannot be used to mark a Task accepted from schema-valid references or provider success.

Any started/non-PENDING nonterminal Task requires the selected Run. Pre-start PENDING->FAILED/CANCELLED retains current_run=None and no artifact references. PENDING cannot gain refs via a same-state write. Same-state nonterminal writes are allowed only to append result/validation references, not as empty revisions. References are unique within each category (the same reference may occur in both categories), retain prior order as a prefix, match the Task Project/Task, and resolve to exact ArtifactRecord ID and full producing scope through ExecutionHistory. Bytes and result truth are not checked by this journal.

Task.updated_at never moves backward. A terminal business finish cannot precede the previous Task.updated_at. FAILED/CANCELLED are supported only before any Run is attached, with no artifact references. All terminalization after Run attachment is unsupported in this slice, even when the bundle currently appears terminal. Separate execution/invocation journals and mutable Run projections cannot prove durable closure through this store alone. A future accepted integration must pin/reconcile complete Run and invocation evidence under compatible ownership before enabling post-start terminal states. This store does not inspect invocation status or claim process-tree containment; a Task with a selected Run remains one of the supported nonterminal states.

## Persistence, reads and recovery

The M1 SQLiteTaskStore baseline used schema v1 under application ID 1096111177 and format ID agent-harness-task-store. The current v2 schema and explicit v1 migration are specified in [TASK_STORE_PAGINATION_PROTOCOL.md](TASK_STORE_PAGINATION_PROTOCOL.md); ordinary construction still refuses v1 and other unsupported formats. Other database schemas/IDs remain unchanged. Explicit Path is resolved; finite timeout (0,30], bool rejected, no ambient paths/files/auth.

Tables metadata, immutable write_receipts and mutable task_heads; scoped write ID primary key and unique revision key, composite head foreign key. Complete receipts are bounded to1MiB UTF-8 JSON in format and API. Fetch type/length before payload under one coherent read transaction. Initialize only an empty database after BEGIN IMMEDIATE and before schema/identity reads; reject foreign/newer/unexpected DDL objects/triggers. Bound record metadata reads, use sanitized busy/FULL/I/O errors, no raw JSON/Task goal in errors.

One short BEGIN IMMEDIATE transaction checks existing exact receipt first, then expected current head, validates transition/retained facts and inserts receipt+advances head atomically. Expected None creates revision1 only when absent; expected n creates n+1. Exact request replay returns the original receipt without moving the head backward, even after a later revision. Reused write ID with changed request conflicts.

Read/decode checks row key/write ID/revision, model validity, pinned configuration, selected Run identity and exact artifact references. Validate the full scoped receipt chain on current/revision reads and replay: contiguous revisions starting at1, creation rules, every transition and retained input/reference/policy fact, monotonic commit timestamps, row keys and exactly linked head. Corruption/removal of any earlier revision must block a later head and historical read. Keep each receipt prefetch bounded; never load an unchecked large payload. A clock rollback before a new commit is rejected without mutation. A historical Task receipt need not equal a later Run projection state. Do not reevaluate current live eligibility/permissions to return original facts. Persisted unsupported COMPLETED or invalid lifecycle records are corruption, not adopted state.

Configuration, execution and Task databases are separate transactions. The task journal does not drive projection or reconcile crashes across those stores. The caller prepares a Run, journals its Task decision, then a future coordinator projects execution state. Post-start Task terminalization and its Run/invocation ordering are explicitly deferred. Orphan prepared Runs or lagging Task/Run projections are possible and are not silently repaired by this store. No exactly-once or power-loss claim.

## Acceptance

Strict immutable models/JSON/schemas/receipt validation; independent Task scopes; configuration and Run binding; all allowed/rejected transitions; rejection of completion and all post-attachment terminalization; monotonic chronology and terminal immutability; exact reference append/retention and missing/mismatched history; immutable policy pin; same-state artifact appends and empty-write refusal; original receipt replay after later states; concurrent first open/CAS writers; no partial mutation on rejected requests; foreign/corrupt/gapped/oversized state; bounded reads and FULL/busy classification; child exit immediately before/after actual initial and later commit with coherent Task receipt/head. Required locked sync/focused/full/tooling/build/installed-wheel checks and independent review. No live execution or product Task acceptance.

## Decision review delta

The initial proposal was rejected for mutable terminal Run evidence, unresolved invocation divergence, and incomplete older-chain validation. The revision chooses the bounded alternative: no terminal Task with a selected Run is supported until a separate closure protocol exists. It requires full scoped chain validation, including corruption before the immediate predecessor. No invocation port or post-start closure authority is claimed.
