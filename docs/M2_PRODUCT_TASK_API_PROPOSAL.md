# M2 Product Task API proposal

Status: draft for user review. Independent read-only contract review passed on 2026-11-09 for the
original route and storage boundary. The recommended defaults added below have not yet had separate
independent contract review. User decision on 2026-11-09: persist accepted submissions while
Runtime is stopped and wait for the next START; include a Task-scoped `POST .../resume` route. Other
contract decisions remain open. No Product HTTP route or UI action is implemented by this document.
The existing fixture API remains test-only and is not a Product Task interface.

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
holds the Task lock and process-use lease, and drains the visit before STOP completes. A request
arriving while STOPPING is either durably retained for a later owner or refused with a stable
retryable response; it cannot dispatch on the stopping generation. Concurrent scheduler, resume,
cancellation and recovery visits must converge through the same Task lock and owner admission
path. Review writes serialize against the same Task lock and may not start dispatch.

## Proposed routes

These additive routes live under `/api/v1/product/`; they do not reuse fixture route handlers.

| Method and path | Purpose |
| --- | --- |
| `POST /projects/{project_id}/tasks` | Submit one Product Task and return its stable Task identity and initial durable status. |
| `GET /projects/{project_id}/tasks` | Return a bounded, cursor-paged Project-scoped Task list. |
| `GET /projects/{project_id}/tasks/{task_id}` | Return one Task's authoritative journal state, linked Run summary, available results and evidence provenance. |
| `GET /projects/{project_id}/tasks/{task_id}/artifacts/{artifact_id}` | Return bytes for one Task-declared, digest-verified result artifact. |
| `POST /projects/{project_id}/tasks/{task_id}/cancel` | Persist a cancellation request and report request status separately from Task outcome. |
| `POST /projects/{project_id}/tasks/{task_id}/review` | Record the user's decision over the exact published result, then allow existing Product closure to finish. |
| `POST /projects/{project_id}/tasks/{task_id}/resume` | Ask the existing owner path to recover or continue this Task; never retry an unresolved provider invocation. |

The Task-scoped resume route reflects the 2026-11-09 user decision. Its exact path, request and
response contract, and delivery behavior when Runtime is stopped or STOPPING remain open review
points. Other paths remain proposals. Product and fixture stores, responses and provenance remain
distinct.

## Submission and retry

The proposed body carries a stable caller request ID, an expected Project revision, goal, at least
one non-blank acceptance criterion, and optional bounded constraints. It does not accept
`scenario`, `test_only`, arbitrary `snapshot_id`, Role/Agent overrides, profile selection, model
choice, Task state, Run IDs, workspace paths or provider parameters.

At the first accepted request, the Harness validates the Project revision, approved Product Role,
effective catalog snapshot and Product workspace binding, then pins the snapshot and Product Task
inputs. Profile eligibility and live restrictions are checked again at each owner Attempt. The
durable submission identity must bind the normalized request digest and the selected Project. A
repeat with the same identity and digest returns the existing
Task. Reuse with different content returns a stable conflict and cannot create another Task or Run.
An unavailable catalog, stale revision, missing approved Role, unsafe workspace or failed durable
write returns an error without claiming submission.

Submission may persist a Task and initial Run before owner dispatch. The HTTP request never performs
the first provider visit inline. User decision: when Runtime is stopped, persist the accepted
submission and wait for the next START. The owner, not the HTTP handler, later admits its visit.
Delivery of a resume request while Runtime is stopped or STOPPING remains open.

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

## Cancellation

The HTTP response acknowledges a durable cancellation request, not cancellation completion. The
response keeps request creation/replay status separate from Task status. The owner observes the
request during its admitted Task visit and uses the existing drain and reconciliation rules. STOP
must close admission and drain the current visit before releasing its generation resources. A
request that arrives before dispatch may prove `NOT_DISPATCHED`; an active or interrupted provider
action can remain `REQUESTED` or `UNRESOLVED`. The API never signals an arbitrary PID, deletes a
workspace, clears an invocation, fabricates a terminal Task state, or authorizes replay of an
unknown effect.

The Product cancellation record format, owner polling/notification boundary, idempotency key and
exact response-loss protocol are open contracts. Fixture cancellation storage is not implicitly
Product-compatible.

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

Result access is scoped to the Task's declared artifacts and verified content records. The proposed
artifact read returns an explicit metadata envelope or an attachment with its verified digest; it
never returns a storage path. Content type, maximum response bytes, disposition, and whether range
requests are needed remain review points. Unknown or partial external effects stay visible as
unresolved evidence, not a successful review target.

## Recommended defaults for user review

These are recommendations derived from the accepted Task, Run, artifact, owner and loopback API
contracts. They are not accepted Product API behavior. The user must review them and the remaining
product choices before implementation.

| Decision | Recommended default | Basis and limit |
| --- | --- | --- |
| Request identity and retention | Scope the caller's request ID to one Project. Exact replay of the normalized request returns the same Task identity; reuse with different content conflicts. Retain the request index for at least the lifetime of its Task and history; do not expire retry identity independently. | Task keys are Project-scoped. Separate Task and request writes are not atomic, so the Product path needs its own durable idempotency index and reconciliation. The fixture submission catalog is not Product storage. |
| Request digest | Validate a typed bounded request, retain its complete normalized canonical JSON, and use SHA-256 as an index check. Ignore JSON whitespace and object key order when comparing equivalent accepted inputs. | Reuse the repository's established canonical JSON encoding; it is not a signature and equality must not rely on the digest alone. |
| Project revision and snapshot | Require the caller's expected Project revision. The server selects and pins the accepted snapshot for that exact revision. A stale revision conflicts; never silently choose the newest snapshot. | `ProductRunner.submit` requires a pinned snapshot, and accepted configuration revisions are immutable. |
| Durable submission delivery | Persist an immutable Product submission request and stable Task identity before acknowledging acceptance. The Product owner later reconciles that request into the Task and initial Run through an idempotent path. Keep the request delivery state separate from Task state until the Task journal exists. | The user selected retention until the next START for stopped Runtime submissions. HTTP must not call `ProductRunner.run` or `recover`; the fixture catalog/store cannot be reused as Product authority. |
| Status projection | Once a Task record exists, report its exact TaskStore state. Before then, report a separate delivery state such as `QUEUED_FOR_START` and no synthesized Task state. Keep owner/process observations, freshness and read errors separate. | The current `TaskState` already represents Product lifecycle states. A final provider message or unread journal is not Task closure. |
| Cancellation | Use a stable cancellation request ID scoped to the Task. Exact retry returns the original request; changed content conflicts. Keep request status separate from Task state, and let the owner record any execution outcome. | Cancellation is an intent, not proof of a stopped provider or terminal Task. Product cancellation needs its own accepted storage and owner-delivery contract; fixture cancellation data is not reused. |
| Review identity and replay | Derive the actor from a Harness-owned local operator identity, never the request body. Bind the first decision to the exact artifact ID, digest and workspace head. Exact replay after commit resumes fixed-point closure; a changed decision or artifact conflicts. | `ProductRunner.record_review` already serializes review and Task closure. If the API cannot obtain an authenticated local operator identity, keep review writes unavailable until that boundary is defined. |
| Result bytes | Return only Task-declared, digest-verified bytes with media type, content length and SHA-256 metadata. Apply the artifact store's 16 MiB hard ceiling and omit range requests in the first API slice. | The content store verifies byte identity and never exposes its storage path. The response envelope and HTTP disposition still need user review. |
| Project authorization | Preserve the current trusted local loopback model and HTTP write guards. Scope every route by Project and return the same not-found result for foreign Task identifiers. Do not accept caller-selected Role, profile, model or workspace values. | This proposes the existing single-local-operator trust boundary; it does not add multi-user authentication or per-Project ACLs. If either is required, define that before route implementation. |
| Resume while stopped | Recommended: durably queue the Task-scoped resume request until the next START. A request accepted during STOPPING cannot dispatch in that generation; it is delivered through the next generation's admission and Task lock. | The owner generation fence and STOP drain remain authoritative. This recommendation is still awaiting the user's answer to the separate resume-delivery question. |

The user has already decided to retain accepted submissions while Runtime is stopped until the next
START and to include a Task-scoped resume route. That decision does not decide resume delivery while
STOPPED or STOPPING, request identity, cancellation, status, review actor, result response, or
authorization.

## Acceptance gates

Before implementation, decide and independently review: request ID scope and retention; request
digest canonicalization; snapshot selection and stale-revision behavior; submission commit/recovery
ordering; cancellation storage and owner delivery; status vocabulary and partial-read projection;
review actor identity and replay rules; result-byte access; exact Project authorization; and whether
the Task-scoped resume request is delivered when the owner is stopped or STOPPING, and how queued
control requests interact with START, STOPPING, STOP and a concurrent scheduler visit. Runtime-stopped
submission retention until START is already decided. Preserve the owner's generation fence and drain
rule for every path that can dispatch or reconcile.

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
- [Product runner design](M2_RUNNER_DESIGN.md)
- [Product Task and review closure](PRODUCT_CLOSURE.md)
- [Product owner and STOP protocol](PRODUCT_RUNTIME_OWNER_PROTOCOL.md)
- [Fixture application API](FIXTURE_APPLICATION_API.md), as a local HTTP protection and pagination
  reference only
- `core/product_runner.py`: `submit`, `run`, `recover`, `record_review` call path
- `control_plane/fixture_api.py`: fixture-only routes and HTTP guard; not a Product contract
