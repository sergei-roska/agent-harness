# M1-04h offline fixture evaluation publication

Status: independently accepted design; implementation is tracked separately in M1-04h. Depends on accepted M1-04e evaluator, M1-04g exact history and accepted M1-04f Task journal. Scope is durable evidence publication, not Task completion, provider dispatch, Runtime ownership, product evaluator policy or cross-store atomicity.

## Goal and capability boundary

An explicitly opted-in synchronous core operation publishes a deterministic fixture evaluation report as owned artifact bytes, records its ArtifactRecord in the selected Run, and appends the exact validation reference to the current Task journal. It changes no Task business state. A mismatch report can also be published truthfully. A serialized report remains data, not authenticated authority or proof of product acceptance. Caller ports are trusted Python capabilities; no locator/file/provider/environment discovery.

The Task's evaluation_plan_sha256 must already equal the complete fixture plan digest, pinned at Task creation. The helper cannot choose expected criteria from provider output or install a new policy. A fixture caller can precompute the plan for declared future result IDs, then create PENDING Task with that policy digest; the evaluated Task input includes the actual matching result refs later. COMPLETED and post-Run Task terminalization remain rejected by TaskStore.

## Public shape

New strict frozen schema-v1 PublicationRequest: publication_id (OpaqueId), TaskKey, expected_task_revision and expected_run_revision (actual positive integers), FixtureEvaluationPlan and aware evaluated_at. Opt-in remains an exact fixture_test_only=True function argument, checked before port I/O. Proposed publish_fixture_evaluation(request, task_store, execution_store, content_store, *, fixture_test_only=False) returns a frozen observation with the request, computed TaskEvaluationReport, report ArtifactRecord and exact execution/Task write receipts. Its result means those retained facts were published, not that their revisions remain the current heads.

TaskStore provides current/revision reads; the execution argument is a provider-neutral combination of ExecutionStore and ExecutionRunHistory ports. Content port is existing ArtifactContentStore. No new database/schema, generic action callback, retry loop, provider call or graph changes.

## Stable target and preflight

1. Revalidate request/plan/time via supported Pydantic paths. Read the exact original Task receipt at expected_task_revision and Run receipt at expected_run_revision. Missing exact bases fail; no fallback to newer heads.
2. The Task base must be RUNNING or RECOVERING with its single selected Run. Exact Task/Run scope, snapshot and immutable Task inputs must match. The selected Run base must be nonterminal with finished_at=None; appending a report after a Run finish is unsupported in this slice. Check full execution receipt and fresh bundle model. Require the Task's immutable policy digest equals request.plan.plan_sha256. Task input pin and exact result/criterion coverage are checked by evaluate_fixture_task.
3. evaluated_at must be >= original Task.updated_at, Run.updated_at and per-Run Task.updated_at, as well as actual result artifact times through evaluation. Its stable explicit value is reused on retries; do not recalculate now or expected revisions.
4. Read each current head once for eligibility: allow the expected base or an exact already-retained publication successor at base+1 (matching publication write ID and intended request), optionally followed by later revisions when that exact successor exists. If a head advanced without this publication's exact retained successor, fail before owned writes. An unrelated concurrent change after preflight may still cause a later CAS conflict; it never grants overwrite permission.

## Deterministic report and writes

Evaluate using the original Task inputs and explicit plan against exact historical metadata and verified bytes. The report and complete PublicationContent JSON are deterministic from those inputs, the original request and fixed evaluated_at. Encode a strict versioned PublicationContent envelope containing the complete original PublicationRequest and computed TaskEvaluationReport as supported JSON UTF-8; hash those actual bytes. Its validators require request/report plan, input, Task identity and evaluated_at agreement. Construct its ArtifactRecord with a deterministic derived ID, selected Run scope, owned artifact_locator, actual count/digest, media_type application/json and created_at=evaluated_at.

Publication identity is scoped to Project/Task/publication_id. The report Artifact ID is derived only from that scoped identity (not timestamp, revision, plan or other mutable request fields): canonical domain-separated JSON SHA-256, lowercase unpadded base32 (52characters), prefixed evaluation. (63characters total, within OpaqueId). It is not a caller-settable field. The accepted Task journal pins one selected Run for the Task, so that derived artifact row scope is also stable across supported retries. The complete request inside content binds every request field, including both original revisions, at the first owned commit. Thus a content-only commit is already an immutable full-request intent/report binding under the stable scoped publication identity. Changing a request field cannot move to another artifact ID or silently take over the publication before the Run receipt exists.

Construct target Task by retaining state/immutable fields/result refs, appending that exact validation reference once and setting updated_at=evaluated_at. Preserve prior validation refs/order; a same reference already present in the base is a conflict, since a fresh publication must append evidence. Existing per-Run Task result/validation refs must be ordered prefixes of the intended projected Task refs; never erase orphan or retained projection evidence. Preserve every bundled Step/Attempt/Action/Approval and all existing ArtifactRecords. Append the report record exactly once, or require an exact existing record if the ID is present. Preserve Run business state and created_at; set Run.updated_at=evaluated_at and keep finished_at=None. Revalidate the complete projected ExecutionBundle before writes.

Use publication_id as the immutable write ID in both scoped stores, with the original expected revisions in the request. A collision with another write is a conflict; do not derive a new ID, timestamp or expected revision. Fixed sanitized Task reason: Published fixture evaluation artifact.

Commit order:
1. ArtifactContentStore.save_artifact(report_record, report_bytes).
2. ExecutionStore.write_run_bundle(exact projected bundle and original expected_run_revision).
3. TaskStore.write_task(exact Task append and original expected_task_revision, same Run/policy pin).

Validate returned execution and Task write receipts against the complete requests using existing helpers. Read/revalidate exact retained receipts after writes if necessary to establish the reported observation; hostile in-process ports are not isolated/authenticated by this check.

## Crash gaps and retry semantics

All writes affect owned disposable/local persistence only, not external systems or provider turns. Writes are not atomic together. A failure can leave orphan report bytes, or a Run report record without a Task validation reference. Never roll back/delete retained evidence or silently overwrite a later Task state. Return the underlying typed conflict/storage error, with documented partial-write possibility and no success observation.

The caller retries the exact original PublicationRequest. Recompute the same report and requests from exact original Task/Run revision receipts. Existing content/Run/Task exact replay returns original facts even after newer heads. A crash after all three commits but before return yields that same observation on retry. A changed plan, timestamp or base under the same scoped publication identity must conflict against retained complete content/requests; an injected artifact ID is rejected as an extra field; it must not silently create a second report or rebind policy.

If Task advanced before its append and no exact successor exists, stop with a conflict. Orphan bytes/Run evidence remain inspectable; resolving unrelated progression is a separate coordinator decision. No automatic provider replay, deadline extension, current-state completion, live authorization claim or exactly-once external effect claim. Cross-database races are detected by original CAS where possible, not presented as atomicity.

## Acceptance

Successful/mismatching report publication with real Task/config/Run/content stores; exact policy/input/Run binding, bytes and reference identity; strict request/time/fixture gate; complete projection retention and prefix conflicts; missing/changed/dishonest evidence errors; stable timestamp/ID/CAS and original receipts; one validation append; exact retry after each owned write boundary and after later Task/Run heads; changed request identity conflicts; actual child exits before/after content, execution and Task commits with visible allowed partial states; no Task state/provider/graph mutation; required locked focused/full/tooling/build/installed-wheel and independent recovery review. Tests use fixture Roles only when needed and no live provider/model/network.

## Decision review delta

The first review found that a content-only commit did not bind publication_id, allowing a changed request with another artifact ID before Run/Task receipts existed. The revised identity is scoped to the Task and deterministically derives one non-overridable artifact ID. Its first atomic content row retains the complete request plus report, so all request fields are already pinned before Run publication. No new store or separate intent transaction is needed; evaluation before that first write is read-only. Concurrent differing requests under the same scoped ID compete for that same immutable content row.
