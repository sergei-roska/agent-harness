# Product Task cancellation intent storage protocol

Status: Product-only storage, queue-only API integration, owner delivery, and journal-derived Task
outcome projection are implemented and independently accepted offline on 2026-11-10. The user
selected active Task interruption and visit drain on 2026-11-10; requests received during STOPPED
or STOPPING remain retained until the next START. This protocol implements the user-approved
cancellation identity defaults in
[the Product Task API contract](M2_PRODUCT_TASK_API_PROPOSAL.md).

## Scope and ownership

The store durably retains a user's cancellation intent for one exact Project-scoped Product Task.
It is separate from fixture cancellation storage, Task and Run journals, resume requests, and the
submission queue.

The public route body is limited to client_request_id; Project and Task IDs come from the route.
The normalized storage record binds all three values. The key is
(project_id, task_id, client_request_id). Reusing the same request ID for another Task or Project
creates an independent request. The store does not resolve Task existence or Product provenance;
the protected API handler resolves the exact current Project-scoped PRODUCT Task before registration.

The store accepts canonical bounded request JSON. Exact retries return the original immutable
record and timestamp. The full canonical JSON is compared after key lookup; SHA-256 is an index and
integrity check, not the sole equality authority. The current request schema contains only the
scope and request ID, so it has no caller-editable content to conflict. Future request fields must
be accepted only after defining their canonical comparison and changed-content conflict behavior.

## Request status and Task outcome

The storage receipt reports REQUESTED only. It acknowledges durable intent acceptance. It does not
mean the owner observed the request, the provider stopped, the Task changed state, or an external
effect was reversed. This store has no method for marking a request delivered or a Task cancelled.
The future owner path must record execution facts through the existing Task, Run, invocation and
action journals. The API must report those facts separately from the retained request receipt.

The store never signals a PID, calls ProductRunner.run() or recover(), mutates Task state,
creates a Task or Run, or grants owner admission. It has no interaction with START, STOP, STOPPING,
provider processes, cancellation tokens, or user credentials.

## Product-only SQLite format

The explicit file is product-task-cancellations.sqlite. initialize(path) is the only operation
that creates it. The constructor and all reads require an existing database with the exact Product
format identity, version, tables, index, triggers and metadata. ProductRuntimeResources includes it
as the tenth fixed database under digest v4. Setup must explicitly call
SQLiteProductTaskCancellationStore.initialize(paths.product_task_cancellations). Runtime and API
open paths, imports, route handling and reads must never create or repair the file.

The format contains:

- metadata, with the Product format ID and version;
- head, with the latest global sequence and immutable record digest;
- requests, with the canonical request, scoped identity, timestamp and record digest.

Request rows are append-only, retained without an independent TTL, and protected against update and
delete. A write uses one SQLite immediate transaction to serialize duplicate registrations, append
the immutable request and advance the head. The request and head commit together. A retry after a
response loss returns the retained record. Busy, corrupt, malformed, foreign-format, unsupported,
or uncertain storage fails closed; it never claims a newly accepted request.

Each operation validates the format, metadata, head, latest row and every row it returns. It does
not scan all historical rows or verify the entire record chain on each call. Out-of-band deletion,
re-keying or corruption of an older row that is not returned may remain undetected until that row
is read. Row digests are not a full-store audit.

Task-scoped reads use a Project/Task-bound cursor pinned to the accepted-request high-water sequence.
Each page is bounded to 64 rows and ordered by global acceptance sequence. A later request does not
enter an already-started page walk. Page traversal does not mutate request or Task state.

## Owner delivery and Task outcome

The immutable cancellation receipt remains `REQUESTED` after owner processing. It acknowledges
only acceptance of intent. It is never changed to `DELIVERED`, `CANCELLED`, or another execution
status. The owner reports the current Task state from TaskStore and verified Run, Attempt, invocation
and action journals. A requested cancellation is not evidence that a provider stopped, an external
effect was reversed, or a Task reached a terminal state.

The owner needs a Project-scoped page of retained cancellation requests so it can find requests for
Tasks that are not currently scheduled, including Tasks waiting for quota or review. Add
`list_for_project(project_id, limit, cursor)` with a Project cursor pinned to the global acceptance
high-water sequence. It uses the existing global request sequence primary key, scans at most 256
rows per storage call, validates each row before Project filtering, and returns at most 64 matching
requests. An empty page may carry `next_cursor` when the bounded scan has more rows to inspect. This
is a read API over the existing immutable format and does not change its version or the fixed
resource digest. The existing Task-scoped read remains available to the active-Task monitor.

Each owner generation keeps an in-memory high-water cursor per Project. Project scans rotate in a
round-robin order. The owner preserves uninspected requests returned in a page and advances its
logical request cursor only after inspecting each request; the storage cursor may advance across a
bounded slice containing no matching Project rows. It performs at most one mutating Task
cancellation action per owner turn. A partial page returns `SCANNING`; the owner coordinates
completion across all Project passes before starting a scheduler visit, so independently completed
Project scans cannot starve scheduling. A restart begins at a fresh high-water mark and
rechecks retained requests against authoritative Task state. The queue has no delivery marker, so a
crash cannot lose an uninspected request. When a Project pass reaches its pinned high-water mark,
the owner clears that Project's cursor and buffered page. Its next pass pins the then-current
global high-water mark, so requests accepted during the previous pass become visible without a
Runtime restart.

Terminal Tasks are inspected and left unchanged. If recovery leaves a Task unresolved, the owner
records a generation-local fingerprint of the verified cancellation basis: the Task and Run
revisions, retained Attempt invocation/receipt facts, live action journal facts, and any process
boundary observation used by recovery. It advances to later requests and does not repeat the same
cancellation recovery while that complete basis remains unchanged. A changed journal or process
observation, or a new owner generation, permits another attempt. This prevents an unresolved
request from starving later requests and scheduler work while allowing new recovery evidence to
resume reconciliation.

While a selected Task is running, the owner polls that exact Task's bounded cancellation page every
100 milliseconds. A matching retained request signals a Task-scoped event distinct from Runtime
STOP. The provider receives their combined cancellation signal; the runner also retains both causes
separately so it can honor STOP precedence. Provider cancellation is cooperative. The owner never
claims that a provider stopped until retained invocation and process facts establish the outcome.
It awaits visit cleanup and drain before reconciling cancellation under the same Task lock and
process-use lease path. The monitor exits when Runtime STOP begins. A request received while Runtime
is STOPPED or STOPPING is not applied in that generation; it remains in the store for the next
START. The monitor covers scheduler and resume visits. If a resume visit is interrupted by
cancellation, its retained claim is settled only after terminal Task closure is verified. A settled
forward visit is recorded as `DELIVERED/FORWARD_VISIT`; a terminal Task reached before dispatch is
recorded as `DELIVERED/NO_OP`; unresolved journal effects remain `UNRESOLVED`. Exact terminal resume
claim outcomes are idempotently observed if cancellation arrives after claim completion.

ProductRunner cancellation runs only through the active owner. The exact request and Task are
re-read under the Task lock. Every cancellation-specific Task or Run write uses validated short
generation admission through the process-use gate; a lifetime lease alone does not admit a write.
If STOP closes admission first, the operation stops making cancellation writes and the next
generation reconstructs progress from the retained request and journals. This applies even when a
prior write in the same cancellation operation already committed.

For a nonterminal Task with no selected Run, the existing PENDING-to-CANCELLED pre-start transition
applies. For an attached Run, interrupted Attempt facts are recovered before cancellation is
projected. `WAITING_FOR_QUOTA` and `WAITING_FOR_APPROVAL` Tasks first transition through the allowed
Task lifecycle path to `RUNNING` (or `RECOVERING` when facts remain unresolved). A retained review
decision takes precedence and is completed from its journal. A terminal Task is returned unchanged.

When the Run remains open, cancellation ends its final Step as `CANCELLED` without changing settled
Attempt, invocation, action, or artifact facts. Use `StepDecision(kind="CANCEL")` when the final Step
is still open and has a settled Attempt. A pending final Step with no Attempt requires a journal
projection that closes the Step without creating an Attempt or invocation. If the final Step is
already `COMPLETED` or `FAILED` while its Run and Task are still open, a dedicated cancellation
projection records the cancellation decision by transitioning that final Step to `CANCELLED`,
preserving all Attempt facts. This covers a cancellation accepted while the Task waits for review or
another owner turn. Once every Step and Attempt is settled, the owner ends the Run as `CANCELLED`
and closes the Task with existing closure evidence. A terminal Run is closed from its existing
facts instead of being rewritten; a `COMPLETED` Run requires its retained review decision.

If an invocation, process boundary, or authorized action has an unknown effect, cancellation does
not retry or reverse it and does not mark the Task `CANCELLED`. The Task stays `RECOVERING` until the
existing recovery or explicit reconciliation rules establish known outcomes. If STOP closes
admission before cancellation is verified, the active visit drains under STOP and the request
remains for the next generation. Crashes before or after any Task/Run write are reconciled from the
same journals; the request row alone never completes the operation.

## Crash boundaries

| Crash boundary | Durable facts | Safe next action |
| --- | --- | --- |
| Before registration commit | No accepted request is established | Retry the same normalized key |
| After commit, before HTTP response | One immutable REQUESTED record exists | Exact retry returns its retained receipt |
| After the API receipt | The request is retained; no owner or provider work is implied | The active owner scans it before scheduler discovery and checks the exact active Task while a visit runs |
| After the active-Task signal, before the provider settles | A cancellation signal was delivered; Task outcome is unknown | Drain the visit and inspect retained receipt, invocation, process and action journals before deciding Task state |
| After a Step cancellation projection, before Run ending | The final Step is CANCELLED; the Run may still be open | Re-read the bundle and end the Run from its settled Attempts and Steps |
| After Run ending, before Task closure | The Run is terminal and Task closure is incomplete | Recompute closure evidence from the current Run, invocation, action and artifact journals |
| During Runtime STOPPING | The generation is closing; cancellation intent remains retained | Stop cancellation writes when short admission closes, drain STOP, and reconsider the request after the next START |

## Acceptance boundary

Standalone storage acceptance covers explicit initialization and existing-only open, exact replay,
Project/Task-scoped identity, bounded high-water pagination, concurrent duplicate registration,
canonical JSON refusal, foreign-format refusal without mutation, integrity refusal for a returned
tampered row, and busy storage refusal. Owner delivery acceptance covers queued and active Task
cancellation, STOP precedence, short-admission refusal, pre-invocation retirement, retained review
precedence, settled action journal projection, unresolved Attempt parking, cancellation during
resume delivery, same-generation resume claim completion, and coordinated Project sweep fairness.
These checks do not establish full historical-chain verification or live-provider containment.

The Product database is pinned as the tenth fixed resource under digest v4 and opened existing-only.
Setup must explicitly call `SQLiteProductTaskCancellationStore.initialize`; Runtime and API opening
never create it. The protected `POST /api/v1/product/projects/{project_id}/tasks/{task_id}/cancel`
route accepts only `client_request_id`, resolves the exact Project-scoped PRODUCT Task, and returns
a 202 no-store receipt containing the request identity, sequence, `REQUESTED`, and timestamp.
An exact retry returns the retained receipt. The route does not change Task or Run state, invoke
`ProductRunner.run` or `recover`, dispatch, signal a provider, or report cancellation completion.
No test or receipt from this store establishes process containment, provider cancellation, a
terminal Task state, M2 acceptance, or authorization for a live provider, account action, model
turn or paid operation.

The owner implementation passed independent review after regressions for terminal-request
starvation, active resume interruption, late resume-claim completion, cancellation write admission,
and journal action projection. The cancellation storage, delivery, and resume reconciler suites
passed 34 focused tests; scoped Ruff lint and format, mypy, and `git diff --check` passed. No live
provider, model turn, account operation, or paid action ran. Full T1/M2, Product UI, P3 host recovery,
and provider-containment acceptance remain open.

A source-external installed-wheel offline regression now holds one fake Codex turn until the owner
sends `turn/interrupt`. It verifies CANCELLED Task, Run and Attempt records plus the terminal
invocation receipt, then verifies successful owner STOP. The selected wrapper is an exact private
test fixture. Its process-use records remain `OBSERVED`; this does not establish `PROVEN_EMPTY`, real
systemd/cgroup containment, or full P3 cancellation acceptance. No live provider or model turn ran.
See [MASTER_PLAN section 265](MASTER_PLAN.md#265-m2-t1-active-owner-cancellation-interrupts-installed-fake-codex-turn-offline-2026-11-10).
