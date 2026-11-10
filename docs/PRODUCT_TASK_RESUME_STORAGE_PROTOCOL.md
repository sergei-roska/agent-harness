# Product Task resume storage and delivery protocol

Status: storage/delivery design independently reviewed and accepted on 2026-11-09. The pure
`ProductTaskResumeRequest` envelope and standalone SQLite request/claim store are implemented and
independently accepted offline. Fixed Product Runtime resource v3 binding is implemented and
independently accepted offline. The Task-scoped resume POST and recovery-first owner delivery are
implemented offline; bounded owner queue scanning and STOP/drain race repairs passed independent
review on 2026-11-10. The user-approved API behavior remains in
[M2_PRODUCT_TASK_API_PROPOSAL.md](M2_PRODUCT_TASK_API_PROPOSAL.md): a Task-scoped resume accepted
while Runtime is STOPPED or STOPPING is durably retained until the next START, and it cannot be
dispatched in the stopping generation. This status does not establish live-provider use, host
recovery acceptance, or overall M2 acceptance.

## Scope and invariants

This protocol adds durable Product-only Task-resume requests. It does not reuse fixture
cancellation storage or the Product submission queue. An HTTP handler records a request and returns
its receipt; only the installed Product owner may recover or continue a Task. The handler never
calls `ProductRunner.recover()` or `ProductRunner.run()`.

The store accepts a stable caller request ID scoped to `(project_id, task_id)`. The first route body
contains only that request ID; an exact replay returns the retained receipt, and a new request ID
represents a new explicit resume request. The request row and identity index are retained at least
as long as the Task and its history. If a later contract adds request fields, canonical content
equality and changed-content conflict must be defined before those fields are accepted.

The implemented route is `POST /api/v1/product/projects/{project_id}/tasks/{task_id}/resume`. It
resolves the exact Project-scoped PRODUCT Task before registration, persists the canonical request
through the existing-only resume store, and returns HTTP 202 with `Cache-Control: no-store`. The
receipt contains Project, Task and caller request IDs, the queue sequence, current delivery state,
and record timestamp. Replays return the retained receipt. The route does not create Task/Run data,
call `ProductRunner.run()` or `recover()`, or dispatch. Requests received while Runtime is STOPPED
or STOPPING remain queued until the next START; the route itself does not deliver them.

The queue is separate from Task and Run journals. Its delivery marker does not establish Task
state, provider outcome, review, closure, or safe retry. Task, Run, invocation, action, authorization,
workspace, owner-generation and live restriction facts remain authoritative at their existing
boundaries. Unknown effects are never retried by this protocol.

## Product-only storage and resource binding

Provision a new `product-task-resumes.sqlite` file explicitly as a Product Runtime resource. The
standalone `SQLiteProductTaskResumeStore` is implemented with a separate initializer and an
existing-file-only constructor, canonical bounded request JSON, SHA-256 consistency checks, a
monotone signed-64-bit sequence, immutable request and claim rows, append-only claim events, and
bounded Project-scoped ordered pages. Claim-event append and the corresponding request state
projection use one SQLite transaction with compare-and-set checks. Duplicate registration and
uncertain commit lookup are transactional and idempotent. Recovery-only `RECOVERING` delivery is
stored as one direct `DELIVERED/RECOVERY_PARKED` claim event without an `ADMITTED` forward claim.
`product-task-resumes.sqlite` is now a v3 fixed Product Runtime resource with parent/child identity
binding. Setup still provisions it explicitly through its initializer. Runtime opening, GET, route
composition and Runtime startup must not create, migrate, repair, or initialize this file.

The bounded Project cursor pins the acceptance high-water mark and advances over at most 256
request-index rows per read, including terminal rows validated before queue filtering. A page may
contain no queued items and still return a cursor so the next bounded read can continue. The request
Project/sequence index bounds this scan and avoids a temporary sort.

Do not add resume rows or delivery markers to `product-submissions.sqlite`. The two queues have
different request identities, authoritative facts, crash points, and recovery rules. Do not reuse
fixture cancellation records as resume authority.

The new file changes the complete fixed Product resource set. Bump the Product fixed-resource
binding from v2 to v3 and include the exact `product-task-resumes.sqlite` identity in the canonical
digest and parent/child validation. Keep the Runtime control-store schema unchanged. Provisioning
and existing-only opening must agree on the exact ninth database. A cleanly STOPPED v2 owner may
move to v3 only after explicit provisioning. An abandoned, nonterminal, or recovery-fenced v2 owner
must first be recovered or cleanly stopped using the v2 implementation while its original eight
databases remain intact. Once the new file is provisioned, the changed v3 digest must refuse
recovery under the old v2 binding; do not infer, migrate, or reconstruct a legacy digest.

This is a separate upgrade boundary from the earlier v1-to-v2 submission-store addition. A v1
owner must first satisfy the already documented v1-to-v2 transition before it can reach v3.

## Request and receipt records

The request is immutable and contains only the accepted request identity and the exact Task scope.
The first route body contains a stable `client_request_id`; it must not accept a Task state,
Run ID, Attempt ID, workspace path, provider command, Role, profile, model, credentials, or retry
policy. The API resolves the exact Project-scoped PRODUCT Task before registration and does not
create a Task or Run.

The request row uses these states:

| State | Meaning |
| --- | --- |
| `QUEUED` | Durably accepted and eligible for an owner generation, subject to the retained generation boundary. |
| `DELIVERED` | The owner performed the requested recovery/forward visit or established a durable no-op outcome. This is not a Task outcome. |
| `UNRESOLVED` | Store or journal evidence cannot safely establish whether the requested visit may be repeated. The same request is not automatically replayed. |

Keep each delivery attempt in an immutable claim row with append-only events: `ADMITTED`,
`NO_DISPATCH`, `DELIVERED`, or `UNRESOLVED`. A forward visit begins with `ADMITTED`; the
recovery-only `RECOVERING` case records a single direct `DELIVERED/RECOVERY_PARKED` event and must
not fabricate forward admission. One request may have only one claim whose latest event is
`ADMITTED`. A later claim is allowed only when the prior claim's latest event is `NO_DISPATCH`; the
request remains `QUEUED` across that proven-safe retry. The request state projection moves only from
`QUEUED` to `DELIVERED` or `UNRESOLVED` and never regresses. A new caller request ID is required for
a later explicit resume after an unresolved request and safe Task reconciliation.

| Current request / claim | Evidence and event | Next request / claim |
| --- | --- | --- |
| `QUEUED`, no open claim | Owner recovery returns `RECOVERING` with exact Task/Run evidence | `DELIVERED`; retain the recovery result and Task/Run revision. Do not call `run()`. |
| `QUEUED`, no open claim | Recovery is `READY`; owner records the exact post-recovery baseline | `QUEUED` / `ADMITTED`; begin one forward visit. |
| `QUEUED`, `ADMITTED` | A later generation proves no invocation crossed dispatch | `QUEUED` / `NO_DISPATCH`; a later owner turn may create a new claim. |
| `QUEUED`, `ADMITTED` | Exact forward visit or durable no-op is verified | `DELIVERED` / `DELIVERED`. |
| `QUEUED`, `ADMITTED` | Recovery, scope, or marker evidence remains ambiguous | `UNRESOLVED` / `UNRESOLVED`; never replay automatically. |
| `DELIVERED` or `UNRESOLVED` | Exact retry or later read | No state change; return retained request and claim history. |

An `ADMITTED` claim pins the owning Runtime ID and generation, exact Project/Task key, current
Task journal revision, current Run scope and storage revision when present, the exact ordered
Attempt IDs in that Run, and each baseline Attempt's exact invocation key plus either a successful
absent lookup or its observed invocation/receipt identity. The receipt digest binds every field.
The baseline is captured only after the owner has recovered and verified the exact Task and Run
under the normal Task lock. A missing Task, foreign Task, fixture Task, missing Run for a state that
requires one, or mismatched Project binding fails closed.

Receipt status and any outcome detail are bounded and sanitized. Do not persist exception text,
provider output, credentials, paths, or caller goal text in this store.

## Owner delivery

Every active owner turn checks bounded resume pages fairly across configured Projects before
scheduler discovery, after validating the exact generation, owner lock, fixed resources, manifest,
provider configuration, and that the generation is still active. It processes at most one resume
request per turn. A deferred or uncertain queue read admits no scheduler visit. The HTTP process
never polls or drains the queue.

For one request, the owner:

1. Reads a bounded queue page without acquiring or retaining a process-use lease. A read-only queue
   read is not dispatch authority. It validates the exact Product Task and workspace binding.
2. Passes the candidate to one ProductRunner-owned Task-locked resume facade. That facade acquires
   the ordinary Task lock first, then exactly one process-use lifetime lease, matching the existing
   `run()` and `recover()` lock order. It calls the internal recovery and forward paths while
   retaining those same capabilities. It must not call the public `recover()` or `run()` methods
   from inside the facade because both acquire their own lifetime lease and the process-use gate is
   non-reentrant.
3. The facade calls recovery first. If recovery returns `RECOVERING`, it records the exact
   recovery-only delivery result and does not enter the forward path. If recovery returns `READY`,
   it reads the exact post-recovery Task/Run/Attempt baseline and records an `ADMITTED` claim before
   entering the forward path.
4. It runs the existing internal forward path under the same Task lock and lifetime lease. Queue
   claim and delivery writes use short `lease.admission()` sections. Provider launch, action, proof
   consumption, and nested owner-operation paths keep their existing short admission sections; no
   outer admission section spans the Task visit. After `run` settles, the facade verifies exact
   Task/Run facts and records `DELIVERED` with a bounded outcome and exact revisions. It does not
   infer success from a provider final message or queue marker.
5. STOP closes admission before its durable `STOPPING` transition and drains already admitted short
   sections. A request committed after that transition cannot enter the old generation's closed
   admission section and remains `QUEUED` for the next START. A request committed while Runtime is
   STOPPED is likewise not visible to an active owner. If STOP closes admission before a claim or
   delivery marker is written, that write is deferred; the active Task visit drains under its
   lifetime lease, and the next generation reconciles any retained `ADMITTED` claim.

The queue check precedes scheduler discovery so a pending explicit resume is not hidden by an
in-memory scheduler cursor or quota-wait due filter. Once a resume receipt is `DELIVERED`, the
normal scheduler remains responsible for later automatic progress under its existing recovery,
quota, authorization and Task-lock rules.

## Crash recovery and dispatch ambiguity

TaskStore, Run bundles, invocation records and the resume queue are separate durable writes. No
cross-store atomicity or exactly-once provider effect is claimed.

| Crash boundary | Required next-generation action |
| --- | --- |
| Before request commit | No accepted request exists; exact caller retry can register it. |
| After request commit before HTTP response | Exact replay returns the same queued receipt. |
| Before an `ADMITTED` claim commit | No forward visit was authorized by this request. Keep it `QUEUED`; recovery on the next owner is idempotent and can begin a fresh claim. |
| `ADMITTED` claim commit result is uncertain | Read the exact request and claim keys. Continue only if the stored claim matches the generation and exact Task, Run and Attempt baseline. Otherwise mark `UNRESOLVED` or fail closed. |
| After `ADMITTED`, before any Attempt or invocation was added | After abandoned-generation recovery, compare the exact baseline and all invocation identities. Append `NO_DISPATCH` only when successful exact reads prove no provider handoff occurred; leave the request `QUEUED`. |
| After a new Attempt but before an invocation exists | A successful exact invocation lookup returning absent is pre-dispatch under existing runner ordering. Existing recovery may retire the Attempt through its `NOT_STARTED` path. Append `NO_DISPATCH` only after exact Task/Run lineage verification; unreadable or malformed lookup is not absence. |
| After an invocation is `PLANNED` | Phase alone is insufficient. Exact plan identity, Attempt lineage, empty action/journal facts and the existing recovery result must establish that dispatch did not occur before appending `NO_DISPATCH`. |
| After an invocation is `DISPATCHED` | The marker alone does not prove the adapter accepted a provider handoff or that no effect occurred. Require existing exact recovery evidence. A fully settled runner-owned `NOT_STARTED` receipt with its matching plan and no action effects may establish `NO_DISPATCH`; an unresolved or ambiguous result becomes `UNRESOLVED`. |
| After a provider invocation settled or `run()` reached a durable wait/no-op before the delivery marker | Recover first. Record the claim and request `DELIVERED` without repeating the forward visit. Ordinary scheduler policy may later continue the Task. |
| After delivery marker commit | Exact replay returns the same `DELIVERED` receipt. Missing or mismatched Task/Run evidence is an integrity failure, never a reason to requeue. |

The proof for a `NO_DISPATCH` claim is not a free Task lock, a prior owner exit, a queue state, or an
invocation phase alone. It requires the exact prior claim, full Task/Run/Attempt identity, fresh
existing Product recovery, and successful exact reads of invocation and action facts. Compare only
invocations belonging to Attempts added after that claim's baseline; a previously settled baseline
invocation is not evidence that the claim performed a forward visit. A successful lookup that
returns no invocation for a newly persisted Attempt is distinct from an unreadable lookup. An
invocation still at `PLANNED` requires matching plan lineage and empty action/journal facts. A
`DISPATCHED` record can be classified as no-dispatch only through a settled runner-owned
`NOT_STARTED` receipt and its exact evidence; an unknown response, missing receipt, malformed record,
or uncertain process boundary remains `UNRESOLVED`. Never infer provider handoff or its absence
from `phase` alone.

Abandoned-generation startup recovery remains the existing recovery protocol: it completes the
full Task scan and process-boundary reconciliation before a new generation can deliver resumes.
The resume store never substitutes for Task, Run, invocation, action, authorization, workspace, or
process-boundary facts and never grants START authority.

## Read, retention and failure behavior

Provide exact lookup by `(project_id, task_id, client_request_id)` and bounded Project-scoped pages
in acceptance order. Cursors are opaque, Project-bound, and pinned to an acceptance high-water
sequence. Repeated request IDs across different Tasks are distinct. Cross-Project lookup returns
the same sanitized not-found result as an absent Task or request. Retain request identity and
receipts without an independent TTL; deletion is outside this API.

Malformed schema, digest mismatch, sequence-head mismatch, unreadable queue, ambiguous Task/Run
scope, missing workspace evidence, task-lock uncertainty, or owner-admission uncertainty fails
closed. A queue failure prevents scheduler discovery for that owner turn. Queue state never changes
Task state. Store initialization and format migration remain explicit provisioning operations.

## Acceptance evidence

Standalone SQLite acceptance covers exact request/claim retry, Project and Task scope, recovery-only
delivery, bounded queue and history pages, corruption and busy storage, concurrent registration,
and subprocess exits before and after request, claim, and terminal-event commits. Route tests also
cover direct SQLite-through-HTTP persistence and replay, exact Task scoping, fixture/missing Task
refusal, strict body schema, sanitized store failures, and absence of Run reads or submission writes.
These tests do not verify owner-supplied Task/provider evidence or dispatch.

Offline owner-loop delivery was integrated on 2026-11-10. Each owner turn checks the submission and
resume queues in alternating priority order before scheduler discovery, rotates Project start
positions, and reconciles at most one request. An `ADMITTED` claim is recovery-reconciled alone;
the next owner turn may deliver only after the retained claim is `NO_DISPATCH`. The owner treats
queue uncertainty or process-use closure as a fenced turn, so no scheduler visit follows it. This
integration uses the existing runner Task lock, workspace validation, recovery, process-use lease,
and admission sections. A source-external installed-wheel fake Codex owner regression passed with a
queued resume request present before START. It verified exact `ADMITTED`/`DELIVERED` claim history,
the resulting `WAITING_FOR_APPROVAL` Task state, STOP/drain, and recovery of a later interrupted
generation. The test ran outside the managed sandbox with `UV_OFFLINE=1` and the local fake AppServer.
It does not close P3 host recovery acceptance or establish live Codex use.
See [MASTER_PLAN section 262](MASTER_PLAN.md#262-m2-t1-resume-request-owner-loop-delivery-integrated-offline-2026-11-10).

Full implementation acceptance still requires the existing focused pure-contract, SQLite and owner-loop suites. Cover exact retry,
stable request identity, Task and Project scoping, bounded pagination, retention, malformed schema
and digests, store busy/unavailable behavior, every crash boundary above, START/STOPPING races,
queue-before-scheduler ordering, admission closure, same-Task scheduler/review serialization,
abandoned-generation recovery before resume delivery, no-dispatch proof, ambiguous invocation
parking, and no additional Attempt after an unresolved external effect. Use disposable fake-backed
state only. No live provider, model turn, account mutation, paid action, or external write is part
of default acceptance.

The Product resource-format v3 upgrade tests must prove the clean STOPPED v2 upgrade after explicit
queue provisioning, refusal of abandoned v2 owners after provisioning, and unchanged EMPTY_OWNER_ONLY
and FIXTURE_DISPATCH bytes and behavior. Route tests must verify loopback guards, sanitized errors,
exact Task scope, and that request handling never calls `ProductRunner.run()` or `recover()`.
