# M2 Product Task API proposal

Status: T1 API behavior contract accepted after independent read-only review and user approval on
2026-11-09. The user approved durable queueing until the next START for submissions received while
Runtime is STOPPED or STOPPING and for Task-scoped resume requests received while Runtime is STOPPED
or STOPPING. On 2026-11-10, the user selected active Task interruption and visit drain for
cancellation, with requests received during STOPPED or STOPPING retained until the next START.
Neither submission nor resume may dispatch in the stopping generation. The standalone SQLite
Product submission queue and one-record owner reconciler are implemented and independently accepted
offline; the existing-only queue is pinned as a fixed Product Runtime resource, and tracked owner-loop
submission delivery is implemented offline. The protected submission POST, bounded Task list GET,
read-only Task detail GET, verified artifact-byte GET, verified review-report GET, and queue-only
Task resume and cancellation POSTs are implemented.
`POST /api/v1/product/projects/{project_id}/tasks`
queues a request; `GET /api/v1/product/projects/{project_id}/tasks` reads current TaskStore heads;
`GET /api/v1/product/projects/{project_id}/tasks/{task_id}` reads one exact Product Task;
`GET /api/v1/product/projects/{project_id}/tasks/{task_id}/artifacts/{artifact_id}` reads a declared
artifact; `POST /api/v1/product/projects/{project_id}/tasks/{task_id}/resume` records a durable
Task-scoped resume request without dispatch. The cancel POST records a durable cancellation intent
without dispatch. The cancellation store is explicitly provisioned and pinned as the tenth fixed
Product resource under digest v4. The list
omits queued submissions without a Task record and does not expose goal text. Detail returns the
Task's pinned snapshot ID and exact journal inputs, state, revision and timestamps; it resolves a
current Run only by its exact scope and returns at most 128 Task-declared artifact metadata records found by exact
ArtifactReference history lookup. It returns no paths or bytes and does not claim byte verification.
A present but missing/mismatched Run or artifact history fails closed. The artifact route locates
the exact requested ID only among the Task's result and validation references. More than 128 total
references fails closed; repeated identical references collapse to one candidate, while the same ID
at multiple Run scopes returns a sanitized conflict. Missing declarations return the same not-found
response without route-level artifact-history/content lookup after the exact Task head is returned.
TaskStore may itself validate retained history while reading that head; the API tests do not claim
zero transitive TaskStore reads. The route calls `read_verified_artifact`, which checks exact
history identity, locator, byte count, the 16 MiB hard ceiling and SHA-256 before returning bytes.
Missing/corrupt content fails closed without partial bytes. Media types must be bounded ASCII
type/subtype tokens; absent media type becomes `application/octet-stream`. The response sets
Content-Type, Content-Length, X-Content-SHA256, no-store, nosniff, and a safe attachment filename.
It never exposes a path. Range headers are ignored and receive the complete response. These direct
ASGI artifact tests do not claim SQLite-through-HTTP integration; the resume route has a focused
SQLite-through-HTTP integration check. Foreign and fixture Tasks use the same
not-found response. Snapshot ID and journal revisions are limited evidence, not complete
configuration, review, or closure provenance. The routes are available only when an application is
explicitly composed with existing Product Runtime resources; POST also requires a server-owned
Project-revision snapshot selector. They do not create Product resources, Tasks or Runs, start
Runtime, or dispatch.
The launcher exposes them only through explicit Product flags and refuses missing resources or
invocation-store migration. Its default and fixture modes do not compose Product resources.
The fixed-resource resume database and queue-only Task resume route are implemented. The route
accepts only `client_request_id`, resolves the exact Project-scoped PRODUCT Task, stores the
request, and returns a `202` no-store receipt with the current delivery state. It never creates a
Task or Run, calls `ProductRunner.run` or `recover`, or dispatches. The standalone Product
cancellation intent store is pinned as a tenth fixed resource under digest v4. Its queue-only
`POST .../cancel` route accepts only `client_request_id`, resolves the exact Project-scoped PRODUCT
Task, and returns a `202` no-store receipt with request identity, sequence, `REQUESTED`, and
timestamp. Exact retry returns the retained receipt. It does not change Task or Run state or signal
a provider. Offline owner delivery and journal-derived cancellation outcome projection are implemented;
full end-to-end acceptance remains open. The Product review
POST is implemented offline: it accepts only a decision and the exact result artifact ID and
digest, derives `operator.local` as the actor, and returns a no-store receipt only after the stored
review, terminal Task, Run and closure evidence verify. It never dispatches. The Product UI can
submit an explicit decision after showing the exact report; full end-to-end acceptance remains open. The existing fixture API remains test-only and is not a Product Task interface. See
[MASTER_PLAN section 261](MASTER_PLAN.md#261-m2-t1-exact-result-product-task-review-post-implemented-offline-2026-11-10).

## Scope

Expose the existing Product catalog, Task journal, Run bundle, ProductRunner, recovery and review
capabilities through one explicit local operator/API path. The surface must preserve their current
ownership and durability rules. It does not activate a Role, admit a live provider, create an
ambient configuration, or make a fixture record look like a Product Task.

The existing loopback API protections remain required: bound loopback Host, same-origin writes,
`X-Agent-Harness: 1`, JSON-only request bodies, bounded body size, no CORS, fixed sanitized errors,
and `Cache-Control: no-store` on responses. The API accepts no paths, credentials, provider-native
commands, raw instruction hierarchy, or caller-selected runner implementation.

Composition opens only explicitly configured, existing Product resources. It does not create a
missing catalog, Task store, execution store, Runtime journal, owner lock or workspace root as a
side effect of API import, GET/list, or request handling.

Dispatch and recovery remain under the Product owner. An HTTP handler must not call
`ProductRunner.run` or `recover` as an independent background action. It records a request or
returns a read; the installed owner admits the exact Task visit while its generation gate is open,
holds the Task lock and process-use lease, and drains the visit before STOP completes. Submissions
accepted while Runtime is STOPPED or STOPPING and Task resume requests accepted while Runtime is
STOPPED or STOPPING remain durably queued for a later START. Neither request type dispatches on the
stopping generation. Concurrent scheduler, resume, cancellation and recovery visits must
converge through the same Task lock and owner admission path. Review writes serialize against the same
Task lock and may not start dispatch.

## Proposed routes

These additive routes live under `/api/v1/product/`; they do not reuse fixture route handlers.
The separate `GET /runtime/status` reads only the Product Runtime control journal. It does not
observe OS process liveness or authorize dispatch. The separate Product Runtime page displays these
recorded facts; see [MASTER_PLAN section 290](MASTER_PLAN.md#290-m2-product-runtime-journal-status-ui-2026-11-11).
The implemented protected `GET /projects` returns only the unique bound Product Project IDs, names
and current revisions, sorted by ID, with resource validation before and after the reads. Missing or
inconsistent bound configuration fails closed with a sanitized 503. Each Project is read separately;
the result is not an atomic cross-Project snapshot. It does not create resources or grant submission
or dispatch authority. The Product UI now uses this route with Task list, detail and queue-only
submission, cancellation and resume requests. Cancellation and resume receipts report request
handling, not Task outcome. The UI links eligible artifact metadata to the server-verified download;
metadata alone does not verify bytes. Task detail also exposes optional
`current_run_progress` when a current Run is retained. It identifies the same
Run and storage revision as `current_run` and projects the last 32 recorded
Steps and last 8 numbered Attempts per Step, with total counts. Role and Agent
names come from the pinned snapshot. Attempt provider and Profile IDs denote
assignment. This projection adds no store lookup and does not return
instructions, action arguments, raw output, or credentials.

A typed Product submission may carry an optional `display_title`. The
normalized title remains part of exact request identity and flows to the
immutable Task and current Run. Task list and detail include the title only
when supplied. The list excludes the private goal.

Task detail exposes `review_target` for the unambiguous last
result of the exact current Run while an unreviewed Task waits for approval; otherwise it is null.
The field contains Run ID, artifact ID, digest, size and media type from declared metadata. It is
not proof of content, current workspace HEAD, continued eligibility or review authorization. The
POST revalidates under the Task lock, and exact retry of a stored decision remains available even
when the field is null. The review-report GET requires exact Run, artifact ID and digest selectors;
it verifies and decodes canonical bytes and rechecks the target, journal revision and resources.
The returned report describes a published commit, not current workspace HEAD. The UI shows the
report on explicit request and discards results when the selected context changes. The UI can record
an explicit approval or rejection after the report is opened; exact retries retain the same body.
A verified receipt reports closure, while rejection closes the Task as FAILED. Runtime controls remain
unavailable. See [MASTER_PLAN section 288](MASTER_PLAN.md#288-m2-product-review-decision-ui-2026-11-11),
[MASTER_PLAN section 287](MASTER_PLAN.md#287-m2-product-review-report-viewer-2026-11-11),
[MASTER_PLAN section 286](MASTER_PLAN.md#286-m2-product-review-report-read-api-2026-11-11),
[MASTER_PLAN section 285](MASTER_PLAN.md#285-m2-product-review-target-metadata-2026-11-11),
[MASTER_PLAN section 284](MASTER_PLAN.md#284-m2-product-artifact-download-ui-2026-11-11),
[MASTER_PLAN section 283](MASTER_PLAN.md#283-m2-product-task-resume-ui-2026-11-11),
[MASTER_PLAN section 282](MASTER_PLAN.md#282-m2-product-task-cancellation-ui-2026-11-11),
[section 281](MASTER_PLAN.md#281-m2-product-task-submission-ui-2026-11-11),
[section 280](MASTER_PLAN.md#280-m2-product-task-read-only-ui-2026-11-11) and
[section 279](MASTER_PLAN.md#279-m2-t1-product-project-discovery-api-2026-11-10).

| Method and path | Purpose |
| --- | --- |
| `POST /projects/{project_id}/tasks` | Submit one Product Task and return its stable Task identity and initial durable status. |
| `GET /projects/{project_id}/tasks` | Return a bounded, cursor-paged Project-scoped Task list. |
| `GET /projects/{project_id}/tasks/{task_id}` | Return one Task's authoritative journal state, linked Run summary, available results and evidence provenance. |
| `GET /projects/{project_id}/tasks/{task_id}/artifacts/{artifact_id}` | Return bytes for one Task-declared, digest-verified result artifact. |
| `GET /projects/{project_id}/tasks/{task_id}/review-report` | Read a verified canonical report for the exact current review target. |
| `POST /projects/{project_id}/tasks/{task_id}/cancel` | Persist a cancellation request and report request status separately from Task outcome. |
| `POST /projects/{project_id}/tasks/{task_id}/review` | Record the user's decision over the exact published result, then allow existing Product closure to finish. |
| `POST /projects/{project_id}/tasks/{task_id}/resume` | Ask the existing owner path to recover or continue this Task; never retry an unresolved provider invocation. |

The Task-scoped resume route reflects the 2026-11-09 decisions about stopped-owner delivery.
The pure `ProductTaskResumeRequest` identity envelope and standalone SQLite request/claim store are
implemented and independently accepted offline. Its existing-only database is pinned by Product
fixed-resource digest v3. The queue-only HTTP request/response schemas and route are implemented and
covered by a direct SQLite-through-HTTP test; Product and fixture stores, responses and provenance
remain distinct.
The separate resume-store and crash-delivery design is independently reviewed and accepted as an
offline implementation protocol in [Task resume storage](PRODUCT_TASK_RESUME_STORAGE_PROTOCOL.md).
Its standalone SQLite store and v3 fixed-resource binding are implemented and independently
reviewed. The route stores requests received while Runtime is STOPPED or STOPPING for the next
START; it does not make them dispatchable in the stopping generation. A standalone
`ProductRunner.deliver_resume_request` facade now performs recovery-first delivery under the Task
lock and one process-use lease, with exact baseline evidence and bounded claim IDs.
`ProductRunner.reconcile_resume_claim` reconciles only the exact latest
`ADMITTED` claim from an earlier generation of the same Runtime. After recovery it compares
historical Task/Run revisions, Attempt lineage, invocation receipts and action facts, and records
only evidence-backed `NO_DISPATCH`, `DELIVERED`, or `UNRESOLVED` events. It never calls the forward
path; only a later owner turn may form a distinct claim after `NO_DISPATCH`. Both operations are now
integrated into the Runtime owner loop, which alternates submission/resume queue priority, rotates
Project order and processes at most one queue record per turn. A source-external installed-wheel
fake Codex owner test verified queued delivery, exact `ADMITTED`/`DELIVERED` claim history,
`WAITING_FOR_APPROVAL`, STOP/drain and interrupted-owner recovery. This closes the offline owner
integration slice only; full T1 and M2 acceptance remain open. See
[MASTER_PLAN section 262](MASTER_PLAN.md#262-m2-t1-resume-request-owner-loop-delivery-integrated-offline-2026-11-10).

The resume POST body contains only `client_request_id`; Project and Task IDs come from the path.
Before registration the API resolves the exact Project-scoped Task and refuses missing or fixture
Tasks with the same not-found response. The `202` no-store response contains the immutable request
identity, global queue sequence, current `delivery_state`, and record timestamp. An exact replay
returns the retained receipt, including its current delivery projection. These receipt fields do
not represent Task state or prove that a provider visit occurred.

## Submission and retry

The accepted body contract carries a stable caller request ID, an expected Project revision, a goal,
at least one non-blank acceptance criterion, and optional bounded constraints. It does not accept
`scenario`, `test_only`, arbitrary `snapshot_id`, Role/Agent overrides, profile selection, model
choice, Task state, Run IDs, workspace paths or provider parameters.

At the first accepted request, the Harness validates the Project revision, approved Product Role,
effective catalog snapshot and Product workspace binding, then pins the snapshot and Product Task
inputs. The current queue-only HTTP service requires its host to supply a server-owned selector for
one existing snapshot at the exact Project revision; it does not build or save snapshots. Profile
eligibility and live restrictions are checked again at each owner Attempt. The
durable submission identity must bind the normalized request digest and the selected Project. A
repeat with the same identity and digest returns the existing
Task. Reuse with different content returns a stable conflict and cannot create another Task or Run.
An unavailable catalog, stale revision, missing approved Role, unsafe workspace or failed durable
write returns an error without claiming submission.

The HTTP request persists a submission request and never performs the first provider visit inline.
When Runtime is stopped, the request waits for the next START. The owner, not the HTTP handler,
later reconciles the request into the Task and initial Run and admits its visit. A resume request
accepted while Runtime is STOPPED or STOPPING is durably queued until the next START and cannot
dispatch in the stopping generation. A new submission received while Runtime is STOPPING is queued
durably for a later START; refusal is not an alternative to the user-approved behavior.

The idempotency record and Task creation must have a defined crash/reconciliation protocol before
implementation. Separate Task and submission writes cannot be assumed atomic. Response loss after
commit is resolved by lookup/repeat with the same caller identity and validated field values. JSON
whitespace and object key order do not change the normalized request digest.

## Status and read semantics

Task state and observation state are separate. A response may expose the retained Task state,
Run/Attempt summary, cancellation fact, review fact, read provenance and freshness, but must not
derive `RUNNING`, `CANCELLED`, `COMPLETED`, or `safe to retry` from an unread or ambiguous store.
Unavailable, busy and unknown reads are explicit. A missing Task is distinct from an unreadable
Task. Product `COMPLETED` requires the existing journal-verified closure and its result/review
evidence; a provider final message or terminal Run alone is insufficient.

List pagination is scoped to one Project and follows the accepted TaskStore page order/cursor. It
does not scan every Project, Run, Artifact or filesystem workspace. Cross-Project identifiers are
refused without revealing foreign Task existence.

The implemented Task list accepts `limit` from 1 through 128 (default 50) and an opaque canonical
Project-scoped cursor. Each item contains Project ID, Task ID, exact Task state, Task journal
revision, current Run ID and Task timestamps; it omits goal and constraint text. It reads current
TaskStore heads only. A submission that is still queued without a Task record is not part of this
list; the accepted POST receipt remains its durable delivery observation until the Task exists.

## Cancellation

The implemented HTTP response acknowledges a durable cancellation request, not cancellation
completion. It keeps request identity/status separate from Task status and does not state a Task
outcome. The user selected prompt interruption and drain of an active Task visit. Requests received
while Runtime is STOPPED or STOPPING remain queued for the next START. The owner signals scheduler
and resume visits, drains them, and projects a Task outcome only from retained journals. The API does
not signal a provider, delete a workspace, clear an invocation, fabricate a terminal Task state, or
authorize replay of an unknown effect.

The standalone Product cancellation request identity and record format are implemented as a
separate existing-only SQLite store, included in the v4 fixed-resource digest, and exposed through
the queue-only Product route described above. Owner polling, active visit interruption and drain,
short-admission writes, journal-derived outcome projection, coordinated Project sweeps and resume
claim settlement are independently accepted offline. The accepted Task-scoped request identity,
replay behavior and separation from Task outcome must be preserved. Fixture cancellation storage is
not implicitly Product-compatible. See the
[Product cancellation storage protocol](PRODUCT_TASK_CANCELLATION_STORAGE_PROTOCOL.md).

## Review and result

The review request names an explicit `APPROVED` or `REJECTED` decision, the artifact ID and digest
shown to the user, and binds them to the exact workspace head commit. The actor comes from the
local operator identity boundary, not a caller-supplied actor string. It uses `record_user_review`
and Product closure requirements through `ProductRunner.record_review`, or an equivalent path that
holds the same per-Task lock and completes publication, Run ending and Task closure. Extend
`ProductRunner.record_review` or wrap it with a Task-locked facade that checks the caller's expected
artifact ID and digest against both the selected Task result and any stored review. On the first
decision, a moved head, undeclared artifact, mismatched digest, missing Run evidence or conflicting
Task state is refused. Once the exact decision is durably stored, a retry after response loss must
not re-read the live branch head or reject because closure advanced the Task revision; it finishes
the existing fixed-point close path. A repeated decision with a different artifact ID or digest,
or a different decision, conflicts. The response does not claim closure until the journal and
publication evidence verify it.

Review does not need a provider process-use lease if its implementation only holds the existing
per-Task lock, performs no dispatch or recovery, and serializes with owner visits. If closure work
cannot meet those conditions, route it through the owner operation coordinator instead.

Result access is scoped to the Task's declared artifacts and verified content records. The first
artifact response includes verified bytes with media type, content length and SHA-256 metadata; it
never returns a storage path. The existing artifact store's 16 MiB hard ceiling applies, and range
requests are omitted from the first API slice. Unknown or partial external effects stay visible as
unresolved evidence, not a successful review target.

## Approved defaults

These defaults were independently reviewed and approved by the user on 2026-11-09. They derive from
the accepted Task, Run, artifact, owner and loopback API contracts.

| Decision | Approved behavior | Basis and limit |
| --- | --- | --- |
| Request identity and retention | Scope the caller's request ID to one Project. Exact replay of the normalized request returns the same Task identity; reuse with different content conflicts. Retain the request index for at least the lifetime of its Task and history; do not expire retry identity independently. | Task keys are Project-scoped. Separate Task and request writes are not atomic, so the Product path needs its own durable idempotency index and reconciliation. The fixture submission catalog is not Product storage. |
| Request digest | Validate a typed bounded request, retain its complete normalized canonical JSON, and use SHA-256 as an index check. Ignore JSON whitespace and object key order when comparing equivalent accepted inputs. | Reuse the repository's established canonical JSON encoding; it is not a signature and equality must not rely on the digest alone. |
| Project revision and snapshot | Require the caller's expected Project revision. The server selects and pins the accepted snapshot for that exact revision. A stale revision conflicts; never silently choose the newest snapshot. | `ProductRunner.submit` requires a pinned snapshot, and accepted configuration revisions are immutable. |
| Durable submission delivery | Persist an immutable Product submission request and stable Task identity before acknowledging acceptance. The Product owner later reconciles that request into the Task and initial Run through an idempotent path. Keep the request delivery state separate from Task state until the Task journal exists. | User-approved retention until the next START for submissions received while Runtime is STOPPED or STOPPING. HTTP must not call `ProductRunner.run` or `recover`; fixture storage cannot be reused as Product authority. |
| Status projection | Once a Task record exists, report its exact TaskStore state. Before then, report a separate delivery state such as `QUEUED_FOR_START` and no synthesized Task state. Keep owner/process observations, freshness and read errors separate. | The current `TaskState` already represents Product lifecycle states. A final provider message or unread journal is not Task closure. |
| Cancellation | Use a stable cancellation request ID scoped to the Task. Exact retry returns the original request; changed content conflicts. Keep request status separate from Task state, and let the owner record any execution outcome. | The user selected active Task interruption and drain; requests received during STOPPED or STOPPING wait until the next START. Cancellation is an intent, not proof of a stopped provider or terminal Task. Standalone storage, v4 resource binding, queue-only API receipt, and offline owner delivery/outcome projection are implemented and independently accepted. |
| Review identity and replay | Derive the actor from the Harness-owned `operator.local` identity, never the request body. Bind the first decision to the exact artifact ID, digest and workspace head. Exact replay after commit resumes fixed-point closure; a changed decision or artifact conflicts. | The offline route passes the expected artifact ID and digest into `ProductRunner.record_review`, which checks them under the Task lock. The stored review pins the head commit from the verified change report. The route returns only after Task, Run and closure evidence verify. The single trusted loopback operator boundary adds no multi-user authentication or ACLs. |
| Result bytes | Return only Task-declared, digest-verified bytes with media type, content length and SHA-256 metadata. Apply the artifact store's 16 MiB hard ceiling and do not produce range responses. | The route uses the shared byte-verification function, validates media types before header construction, and never exposes its storage path. A missing media type defaults to `application/octet-stream`. |
| Project authorization | Preserve the current trusted local loopback model and HTTP write guards. Scope every route by Project and return the same not-found result for foreign Task identifiers. Do not accept caller-selected Role, profile, model or workspace values. | Approved scope is one trusted local operator. It adds no multi-user authentication or per-Project ACLs. |
| Resume while stopped | Durably queue the Task-scoped resume request until the next START. A request accepted during STOPPING cannot dispatch in that generation; delivery is through the next generation's admission and Task lock. | User decision on 2026-11-09. The separate resume store, queue-only route, recovery-first facade, prior-claim reconciler, and Runtime owner-loop delivery are implemented offline. One installed-wheel fake-owner regression covers queued delivery and recovery; broader T1 acceptance remains open. |

All defaults in this table are user-approved. Standalone submission, resume, and cancellation storage, bounded
owner reconciliation, tracked submission delivery, the fixed-resource resume binding, recovery-first
resume delivery through the Runtime owner loop, and the explicitly composed Product submission
POST, Task list GET, Task detail GET, verified artifact-byte GET, queue-only Task resume and
cancellation POST routes, and exact-result Task review POST are implemented offline. The launcher
can explicitly compose existing Product resources with fixed Project-revision snapshot bindings; the default and
fixture modes do not enable these routes. Cancellation owner delivery is implemented offline;
Product UI review decisions are implemented; complete T1 acceptance remains open.

## Acceptance gates

These are the complete T1 acceptance gates. The current POST and list slices establish bounded queue
submission, request replay/conflict handling, exact-revision snapshot validation, bounded
Project-scoped TaskStore paging, loopback protection, owner/fixture separation, and explicit
existing-resource launcher composition. The resume slice establishes a strict body and receipt
schema, exact Product Task lookup before persistence, idempotent Task-scoped SQLite registration,
sanitized storage failure, and no Task/Run creation or dispatch by the HTTP process. Offline owner
delivery is integrated and has one installed-wheel fake-owner regression, but complete T1 delivery
and START/STOPPING failure-matrix acceptance remain open. The detail slice establishes exact Task
identity and
immutable Run binding, bounded Task-declared artifact metadata lookup, and fail-closed history
handling. The artifact-byte slice verifies only exact declared references, refuses ambiguity, unsafe
headers, missing/corrupt content and over-bound records, and returns bytes only after digest
verification. Undeclared and ambiguous references trigger no additional route-level
artifact-history/content lookup after the exact Task head is returned; TaskStore may perform its own
transitive validation reads while producing that head. The installed-wheel fake-owner regression
establishes SQLite queue-to-owner resume delivery, but HTTP submission through complete Task
delivery and the broader T1 failure matrix remain unverified.

The review slice verifies the exact submitted artifact ID and digest under the ProductRunner Task
lock, derives the actor from `operator.local`, and binds the stored decision to the change report's
head commit. Exact replay completes fixed-point closure; a changed decision or result conflicts.
The route returns a no-store receipt only after the Task journal, terminal Run and closure evidence
verify. It does not dispatch. Direct ASGI tests use fake Product ports, and ProductRunner tests use
disposable local stores and a temporary Git workspace; they do not claim installed API/owner
integration or live-provider behavior.

Route implementation must durably queue a new submission received during STOPPING until the next
START; it cannot dispatch on the stopping generation. Implementation must preserve the accepted
request ID scope and retention, canonical request comparison, exact-revision snapshot selection,
durable request-before-Task ordering, separate
delivery and Task status, cancellation intent semantics, review identity/replay, verified result
bytes, local Project authorization, and durable submission and resume delivery while the owner is
stopped or stopping. Exercise how queued requests interact with START, STOPPING, STOP and a concurrent
scheduler visit. Preserve the owner's generation fence and drain rule for every path that can dispatch or
reconcile.

Implementation acceptance should cover same-key/same-normalized-request retry,
same-key/different-normalized-request refusal, cross-Project reads/writes, artifact digest and
Task-scope checks, stale configuration, missing approval, duplicate submission, commit
then response loss, read/list non-mutation, cancellation before/during/after dispatch, repeated
cancellation, unknown provider effects, changed workspace head before first review, response loss
after review commit and closure, conflicting review decisions, unavailable stores, and separation
from fixture routes. Exercise submission, cancellation, resume, review and STOP racing a scheduler
visit; no request may dispatch outside the active generation gate or let STOP return before its
visit drains. Use fake-backed disposable state. No live provider, account, model turn or paid
operation is part of the API contract.

## Existing sources

- [M2 T1 delivery gate](M2_DELIVERY_PLAN.md#m2-t1-expose-the-product-task-and-result-path)
- [Product submission queue storage protocol](PRODUCT_SUBMISSION_STORAGE_PROTOCOL.md)
- [Product runner design](M2_RUNNER_DESIGN.md)
- [Product Task and review closure](PRODUCT_CLOSURE.md)
- [Product owner and STOP protocol](PRODUCT_RUNTIME_OWNER_PROTOCOL.md)
- [Fixture application API](FIXTURE_APPLICATION_API.md), as a local HTTP protection and pagination
  reference only
- `core/product_runner.py`: `submit`, `run`, `recover`, `record_review` call path
- `control_plane/fixture_api.py`: fixture-only routes and HTTP guard; not a Product contract
