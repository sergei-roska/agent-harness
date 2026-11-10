# Product Task cancellation intent storage protocol

Status: standalone Product-only storage and queue-only API integration implemented offline on
2026-11-10. This protocol implements the user-approved cancellation identity defaults in
[the Product Task API contract](M2_PRODUCT_TASK_API_PROPOSAL.md).
It does not implement owner polling, cancellation delivery, or Task outcome recording.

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

## Crash boundaries

| Crash boundary | Durable facts | Safe next action |
| --- | --- | --- |
| Before registration commit | No accepted request is established | Retry the same normalized key |
| After commit, before HTTP response | One immutable REQUESTED record exists | Exact retry returns its retained receipt |
| After the API receipt | The request is retained; no owner or provider work is implied | A future owner integration must inspect Task and execution journals before acting |
| During owner handling | This store has no owner delivery marker | Recover from authoritative Task, Run, invocation and action facts; never infer cancellation completion from this request |

## Acceptance boundary

Standalone acceptance covers explicit initialization and existing-only open, exact replay,
Project/Task-scoped identity, bounded high-water pagination, concurrent duplicate registration,
canonical JSON refusal, foreign-format refusal without mutation, integrity refusal for a returned
tampered row, and busy storage refusal. These checks establish only durable intent storage; they do
not establish full historical-chain verification.

The Product database is pinned as the tenth fixed resource under digest v4 and opened existing-only.
Setup must explicitly call `SQLiteProductTaskCancellationStore.initialize`; Runtime and API opening
never create it. The protected `POST /api/v1/product/projects/{project_id}/tasks/{task_id}/cancel`
route accepts only `client_request_id`, resolves the exact Project-scoped PRODUCT Task, and returns
a 202 no-store receipt containing the request identity, sequence, `REQUESTED`, and timestamp.
An exact retry returns the retained receipt. The route does not change Task or Run state, invoke
`ProductRunner.run` or `recover`, dispatch, signal a provider, or establish cancellation delivery
timing. STOPPED/STOPPING handling and owner delivery are outside this slice. No test or receipt from
this store establishes process
containment, provider cancellation, a terminal Task state, M2 acceptance, or authorization for a
live provider, account action, model turn or paid operation.
