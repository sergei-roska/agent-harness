# Product Task submission queue storage protocol

Status: accepted after independent read-only review on 2026-11-09. It refines the user-approved T1
behavior in [M2_PRODUCT_TASK_API_PROPOSAL.md](M2_PRODUCT_TASK_API_PROPOSAL.md). A separate standalone
Product SQLite queue implementation is independently accepted offline. Tracked Product owner-loop
delivery is implemented offline: the owner checks queues before scheduler discovery and reconciles at
most one request per owner turn. A protected queue-only Product submission POST and bounded Task
list GET are implemented for an explicitly composed FastAPI app; they require existing Product
Runtime resources, and POST also requires a server-owned exact-revision snapshot selector. GET reads
current TaskStore heads only and omits queued submissions without a Task record. The launcher
exposes both only with explicit Product flags; its default and fixture modes do not compose Product
resources. Task detail/status projections, artifact access, cancellation/review persistence and
end-to-end owner delivery through HTTP remain open. Product mode requires an existing state root,
Runtime ID and exact-revision snapshot bindings. Startup refuses missing resources and invocation-store
migration.
The fixture submission catalog remains separate and is not a Product authority.

## Scope and ownership

The store durably accepts validated Product submission requests and gives each one a stable Task ID
before the API acknowledges acceptance. It retains the normalized request, selected immutable
configuration snapshot ID, and delivery state until the Product owner reconciles it with a Task and
initial Run.

The store does not validate Project authorization, select a snapshot, approve a Role, create a Task
or Run, admit a provider visit, recover a Task, or start a Runtime. The API service validates a new
request against the exact Project revision and approved Role before registration. The installed
Product owner alone reconciles queued requests and admits Task visits through its existing
generation gate, Task lock, process-use lease, and STOP drain.

Product submission storage uses a dedicated Product format and explicitly configured path. It does
not extend or reuse the fixture submission database or payload. Runtime/API composition opens only
an existing configured store. Missing-store creation belongs to a future explicit Product setup
operation; import, health, GET/list, and request handling never create it.

The fixed Product Runtime path is `product-submissions.sqlite` beneath the configured Runtime state
root. Runtime resource composition includes its device/inode in the versioned Product fixed-resource
digest and opens it only after supported-format preflight. Provisioning remains an explicit setup
operation using `SQLiteProductSubmissionStore.initialize(path)`; Runtime open does not initialize or
consume the queue.

## Immutable request identity

The request key is `(project_id, client_request_id)`. Persist the complete normalized canonical JSON
and its SHA-256 index digest. Canonical JSON uses the approved `ProductTaskSubmissionRequest`
encoding: sorted keys, compact ASCII JSON, no non-finite values, and a maximum of 131072 encoded
bytes. Every equality check compares the complete canonical JSON as well as the key; the digest is
not a signature or sole equality authority.

The server selects the immutable snapshot for the request's exact `expected_project_revision` and
stores its opaque `snapshot_id` beside the request. The snapshot ID is server-selected provenance,
not caller input and not part of the normalized request equality. Exact replay returns the original
snapshot ID and Task ID even if a caller's retry races a later Project revision. A different request
under the same key conflicts and cannot replace either value.

Generate a Task ID inside the successful registration transaction using a random opaque ID with a
Product submission namespace. Persist it with the request. A retry returns that stored ID. If an
owner later finds that the Project-scoped Task key is occupied by data that does not match this exact
request and selected snapshot, it refuses reconciliation and does not overwrite the Task.

## Registration transaction

1. Accept the original bounded JSON request text at the storage boundary and parse it with
   `ProductTaskSubmissionRequest.model_validate_json`; reject unknown fields and invalid values even
   if a caller previously constructed an unchecked Python model instance.
2. Validate the server-selected `snapshot_id` as an opaque identifier.
3. Begin a SQLite write transaction that serializes competing registrations.
4. Look up the scoped request key. If present, compare canonical request JSON. Return the immutable
   stored record on exact equality, including its original Task ID and snapshot. Raise a stable
   conflict for changed request content.
5. If absent, generate an unused Project-scoped Task ID and atomically insert the immutable request,
   request digest, snapshot ID, Task ID, acceptance sequence, and initial `QUEUED` delivery state.
6. Commit before the API acknowledges acceptance. A failed or uncertain commit produces no claimed
   acceptance; the caller may retry with the same key to resolve an ambiguous response.

The uniqueness constraints cover `(project_id, client_request_id)` and `(project_id, task_id)`.
Concurrent same-key/same-request submissions converge on one record. Concurrent same-key/different-
request submissions have one winner and a stable conflict for the other. SQLite busy, corruption,
unsupported format, invalid input, and failed integrity checks fail closed; none returns a new Task
identity.

## Durable record shape

The format has `metadata`, `head`, `submissions`, and `deliveries` tables. `metadata` pins the
Product format ID and version. `head` stores the latest acceptance sequence and its record digest.
`submissions` is append-only and stores sequence, Project ID, caller request ID, generated Task ID,
selected snapshot ID, canonical request JSON, request SHA-256, acceptance time, and a row digest. Its
primary key is the sequence; the scoped request key and Project/Task key are unique. `deliveries` has
one row per submission and stores `QUEUED` or `RECONCILED`, optional Task revision, initial Run ID,
reconciliation time, and a digest over its current delivery facts. It has no delete path.

`ProductSubmissionReceipt` exposes the request identity, stable Task ID, selected snapshot ID,
acceptance sequence and time, request digest, delivery state, and reconciliation references when
present. A `QUEUED` receipt has no Task revision, Run ID or reconciliation time. A `RECONCILED`
receipt has all three. The state moves once from `QUEUED` to `RECONCILED`; it never regresses.
The stored Task revision is the revision verified when initial Task/Run reconciliation completed;
it is historical evidence, not a permanently fixed current head. Status reads use the current
TaskStore head.

The row digest covers the immutable request identity, canonical request JSON, selected snapshot,
acceptance sequence and time. The delivery digest covers the state and all reconciliation fields.
The head digest must match the row at its sequence. The schema uses constraints and triggers to
prevent application-level update or deletion of submission rows and deletion of delivery rows. The
store validates exact schema objects on open and recomputes the digests for selected rows. It does
not scan unbounded history on each write or read.

The dedicated format has an exact format ID and version, a monotone signed-64-bit acceptance
sequence, and a unique request row per scoped identity. Opening an existing store validates the
SQLite application ID, user version, exact tables/indexes, metadata and head. Each selected row
validates storage types and byte limits, canonical request JSON, its SHA-256, the receipt-to-request
field links, and the row index digest. The global sequence head must match the latest retained
sequence. Reads validate the rows they return; they do not scan unbounded submission history.
Delivery state and reconciliation evidence are checked against the exact immutable request identity
and are monotone. These checks detect malformed or inconsistent local state; they are not a
cryptographic signature against an actor able to rewrite the database and all checksums.

The store constructor opens an existing file only. A separate explicit initializer creates the
format during Product provisioning. Unsupported, empty, malformed, or mismatched files are never
silently initialized or migrated by a request path.

For a replay, the API checks the durable request key before resolving current Project/catalog state.
The store repeats the key check transactionally when registering a new candidate, closing the race
between lookup and insert. The API may acknowledge an exact already-accepted request without
creating a second Task. Current live restrictions are still checked at every later action boundary.

## Queue reconciliation and crash ordering

The initial delivery state is `QUEUED`. A bounded Project-scoped page API returns queued records in
acceptance order, at most 64 per page. Its cursor contains `project_id`, `after_sequence` and
`through_sequence`. The first request captures the current global head as `through_sequence`; later
pages keep that high-water value and advance `after_sequence` to the last returned record. The cursor
freezes appended records out of that page walk but does not freeze mutable QUEUED membership. A new
walk discovers appends and any records still queued. The owner asks for the next page only while its
active-generation admission is open. The HTTP handler never drains this queue.

For each admitted record, the owner calls the existing idempotent `ProductRunner.submit` with the
persisted Task ID, selected snapshot ID, goal, criteria, and constraints. It then verifies the exact
Project-scoped Task and initial Run through their authoritative stores. Only after both exist and
match the retained request may the owner transition delivery from `QUEUED` to `RECONCILED`, retaining
the exact Task revision, initial Run ID, and reconciliation time. The transition is compare-and-set,
monotone, and idempotent for the same evidence. Conflicting evidence is an integrity error.

The separate Task/Run and submission-store writes are never assumed atomic:

| Crash boundary | Durable facts | Safe next action |
| --- | --- | --- |
| Before queue commit | No accepted request record | Retry the same request key; no acceptance was acknowledged |
| After queue commit, before HTTP response | Immutable queued record exists | Exact retry returns the same Task ID and snapshot |
| Before Task creation | Queued request only | Owner retries the idempotent submission path under the active generation |
| After Task creation, before initial Run | Queued request and partial Task | Owner repeats `ProductRunner.submit` with the same Task ID and exact inputs; refusal or mismatch remains visible |
| After initial Run, before reconciliation marker | Task and initial Run exist; request remains queued | Owner verifies both, repeats idempotent submission if needed, then marks reconciled |
| After reconciliation marker | Request is reconciled to the exact Task revision and Run | Owner verifies the retained references; missing or mismatched Task/Run is refused, not requeued or recreated |
| After reconciliation, before provider visit | Reconciled Task and initial Run exist | The normal owner Task enumeration and admission path discovers the Task; STOP still drains admitted work |

## Owner delivery and abandoned-generation recovery

Each tracked owner turn visits the configured Project queues in bounded fair rotation before
scheduler discovery, after validating the exact active generation, owner lock, fixed-resource
identity, manifest, and provider configuration. Failed validation returns FENCED before queue access.
It reconciles at most one queued record. The reconciler holds the generation lifetime lease and
admission section from queue read through Task/Run verification and the durable marker. After
writing the marker, it returns without visiting the Task; a later tracked turn may let the scheduler
discover it. A deferred admission or reconciliation failure fails the owner closed for that turn
and does not run the scheduler, except that a failure whose explicit cause chain ends in
`StorageUnavailable` (a busy store) leaves the request queued and is retried on a later visit with a
bounded backoff; five consecutive busy failures fail the owner closed. Resume and cancellation
delivery stay fail-closed. No detached queue worker is created.

Abandoned-generation recovery queries the Product queue for every current Task before normal Task
recovery. A QUEUED row is excluded from recovery only when it exactly matches a pristine
`ProductRunner.submit` crash point: PENDING with no current Run and either no `run.1` bundle or the
exact initial bundle, or RUNNING with `current_run=run.1` and that same exact initial bundle. The
Task inputs, snapshot and Project revision, evaluation-plan digest, Task journal revision and
timestamps, and empty Run contents are checked. Any advanced, cross-kind, malformed, or unreadable
evidence yields `GLOBAL_UNSAFE`; it is never recovered or dispatched. Missing queue rows and exact
RECONCILED rows follow normal abandoned Task recovery.

Submissions received during STOPPING remain queued for the next START. The owner closes new
admission and drains an already admitted submission reconciliation before confirming STOP. The
user-approved policy also queues Task-scoped resumes received during STOPPING until the next START,
but resume request storage and delivery are not implemented by this submission queue. Neither
request type dispatches on the stopping generation.

Never mark a request reconciled before verifying its Task and initial Run. Never clear a provider
invocation, replay an unresolved effect, signal a PID, or dispatch outside the active generation.
Submissions accepted while Runtime is STOPPED or STOPPING remain queued for the next START and
cannot dispatch in the stopping generation. The user selected this durable STOPPING behavior on
2026-11-09. Task-scoped resume requests accepted while Runtime is STOPPED or STOPPING also queue for
the next START as the user decided.

## Reads, retention, and status

Provide exact lookup by Project/request key and Project/Task key, plus bounded Project-scoped pages
for `QUEUED` records. Reads and page traversal do not mutate queue state. Cursors are opaque,
validated, and pinned to a high-water sequence so concurrent appends do not reorder an existing
page walk. Cross-Project reads return the same not-found result as a missing key.

Retain the request key and canonical request at least as long as its Task and history. The first
format has no TTL or independent idempotency expiry. Deletion is not part of the API. Before a Task
exists, status projection reports delivery state only and never synthesizes a Task state. Once a Task
exists, status reads its exact TaskStore state and keeps owner/process observations and read errors
separate.

## Acceptance evidence

Focused storage tests cover exact replay, changed-content conflict, cross-Project key scope, snapshot
pinning across replay, ordered pagination and high-water behavior, concurrent duplicate registration,
canonical byte boundary, schema/index corruption, unsupported format, unavailable and busy storage,
and process exit before/after registration and reconciliation commits. Owner recovery and tracked-loop
tests inject the accepted partial Task/Run crash states, refuse mismatched or advanced queue evidence,
establish queue-before-scheduler delivery, and verify that STOP drains a real generation-gated
reconciliation. Remaining API integration must exercise requests racing START, STOPPING, STOP,
cancellation and a scheduler visit through the active-generation gate.

Use fake-backed disposable local state. These tests do not run a live provider, account operation,
model turn, paid action, or external write. Passing them does not close P3 host containment/recovery,
enable ordinary Product startup, implement the API, or authorize Role activation.
