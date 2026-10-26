# M1-05e4b fixture dispatch journal sequence and first intent contract

Status: independently accepted e4b1 decision on 2026-10-25. The accepted
[e4a journal mode](FIXTURE_RUNTIME_MODE.md) supplies immutable journal identity,
and [e3b preparation](FIXTURE_TASK_PREPARATION.md) supplies configuration only.
The [pure intent model](DISPATCH_INTENT_CONTRACTS.md) is independently accepted. Immutable intent retention exists; the standalone [observation journal](DISPATCH_OBSERVATIONS.md) is independently accepted. No fixture owner or Task consumer exists.

## Ordered boundary

Separate e4b into three checkable slices:

| Slice | Outcome | Gate |
| --- | --- | --- |
| e4b1 | Pure immutable dispatch-intent data | The exact contract below; no IO, clock, store, claim or permission |
| e4b2 | Standalone immutable intent retention and caller-reported runner-return history | Accepted e4b2a/e4b2b protocols: original identity/receipt replay, context binding, bounded discovery/capacity and process-crash evidence; no mutable attempt or settlement authority |
| e4b3 | Journal integration acceptance (complete) | Exact catalog/preparation/control binding and retained intent/observation facts tested with real accepted stores; no owner process or graph dispatch |

The accepted [e4b3a historical control-fact protocol](RUNTIME_CONTROL_HISTORY_PROTOCOL.md)
provides the missing global-cutoff read. The [e4b3b binding protocol](FIXTURE_INTENT_BINDING_PROTOCOL.md)
defines the accepted preparation/control/retention context. The
[e4b3c observation audit protocol](FIXTURE_OBSERVATION_AUDIT_PROTOCOL.md) defines
exact-revision and closure support without upgrading transient caller claims.
The [binding context](FIXTURE_INTENT_BINDING.md) is independently accepted;
the [read-only report audit](FIXTURE_OBSERVATION_AUDIT.md) is independently
accepted. Existing entity ordinals are not global control revisions. The
historical read, binding context and report audit exist; no fixture owner/dispatch
is implemented.

The first contract below approves e4b1 only. Separate e4b2a/e4b2b decisions
approve their bounded implementations. The e4b3 decisions and individual
implementations and [combined data-integration acceptance](M1_05_E4B3_ACCEPTANCE.md)
are accepted. e4c remains the
separate fixture-owner/controller and dispatch/draining gate. Its
[first e4c1 resource-binding protocol](FIXTURE_RUNTIME_RESOURCES_PROTOCOL.md) is
accepted without implementation; e4c2 owner/process and e4c3 dispatch/live-check/
drain need separate protocols. e4d remains
whole-path Runtime acceptance.
e5 operator transport and M1-05f cancellation/never-dispatched closure are open.
No product Role, live provider, external action, new process or command is added.

## e4b2 delivery refinement

The accepted [e4b2a retention protocol](DISPATCH_INTENT_STORAGE_PROTOCOL.md)
separates immutable original intent/receipt retention from e4b2b observations
and recovery semantics. It passed independent decision review; the [standalone backend](DISPATCH_INTENT_STORAGE.md)
is independently accepted. No retention record substitutes for actual catalog, source,
control or Task facts; e4b3/e4c must revalidate them before actions.


The [e4b2b observation protocol](DISPATCH_OBSERVATION_PROTOCOL.md)
is independently accepted. It separates original intent data from
later observer claims and specifies a standalone bounded report format without
Task settlement, retry authority or any runner call. The [pure models and standalone backend](DISPATCH_OBSERVATIONS.md) are independently accepted.

## e4b1 pure data model

Add state/dispatch.py with FixtureDispatchIntent, directly exported from that
module only. Do not change existing exports, models, protocols or dependencies.
Use frozen ContractModel, strict schema_version 1, forbidden extras and existing
strict ID/UTC timestamp rules. Import only pure contract and submission data;
never import core, a provider implementation, control-plane preparation or an
executable Runtime module. Import/construction must perform no IO or clock read.

| Field | Constraint and meaning |
| --- | --- |
| test_only | Literal boolean true with before-validation rejecting non-bool values |
| intent_id | Strict OpaqueId supplied by caller; identity for one future retained intent, not a provider Attempt ID or execution receipt |
| submission_receipt | Existing FixtureSubmissionReceipt; exact original catalog identity claim, including Runtime/submission/RunScope/request digest/sequence/time |
| owner_identity | Existing RuntimeOwnerIdentity; original intended owner generation/token claim, with runtime_id equal to receipt.runtime_id |
| control_revision | Strict int 1..2**63-1; observed global control revision claim, not an entity ordinal, lease or live fence |
| start_command_id | Strict OpaqueId identifying the intended owner's START claim |
| requested_at | Existing AwareUtcTimestamp; caller's claimed intent time, normalized to UTC, not a clock observation or deadline |
| spec_sha256 | Strict 64 lowercase hexadecimal SHA-256 claim for the full fixture spec |
| history_sha256 | Strict 64 lowercase hexadecimal SHA-256 claim for the exact ordered Project history |
| prepared_project_revision | Strict int 1..64 |
| snapshot_id | Strict OpaqueId |
| relative_task_root | Strict string exactly equal to the accepted mapping below; never an absolute path or caller-selected location |

The relative mapping is fixture-tasks-v1/<key>, where key is SHA-256 of compact
sorted ASCII JSON with exactly mapping_version: 1, runtime_id, project_id and
task_id from the receipt, ensure_ascii=True and allow_nan=False. It is the
existing preparation mapping, independent of Run/submission/intent/owner IDs.
Compute the same pure encoding locally without importing preparation/core.
Use a genuine existing preparation result as interoperability evidence.

Expose a read-only intent_sha256 property hashing canonical ASCII JSON of the
complete normalized model_dump(mode="json", warnings=False), with sorted keys,
compact separators, ensure_ascii=True and allow_nan=False. It is not a schema
field, generated ID, signature or durable receipt. Equivalent supported input
encodings yield the same normalized model/hash; any retained field change
changes the digest. No clock, random value or ambient configuration enters it.
Fields are individually bounded and contain no opaque spec payload. Do not
claim raw JSON parser memory isolation or use dump/hash of a model_construct
or model_copy escape-hatch object as a validation or execution boundary.

## Meaning and limits

The model checks strict syntax, schema version, Runtime agreement and mapping.
It cannot establish that a catalog receipt exists, the spec/history digests are
true, configuration was prepared, the control revision/START/owner is retained
or current, a process holds a lock, or an operation is allowed. It does not
read source configuration, inspect a clock/process, reserve queue capacity,
create a Task or report a Run outcome. A well-formed intent with invented but
consistent claims must remain representable as data, without being usable as
execution authority. Tests and reference documentation must state this limit.

The owner token is the existing internal coordination identity, not a login
credential or public projection. Future e5 must omit it from operator output.
No raw credentials, CLI homes, instructions, native paths, callback or executable
selection appears in this envelope. Saving a result/path is not a retained lease.

## Required e4b2/3 decisions before a journal

The e4b2a backend revalidates complete intent claims through warning-free
supported ingestion. The separately gated e4b3 integration must bind the exact retained catalog request/receipt,
matching scope/spec/request identities, immutable selected configuration/history
and original owner/control observations without claiming one cross-store
transaction. No registration or report may itself grant Runtime authority.

Define the distinction between an immutable journal intent, later observations,
a retry/reconciliation visit and the provider's Attempt. One submitted Task/Run
must not gain another Run or silently changed inputs by choosing another intent
ID. Preserve original intent/receipts across owner generations; any recovery
observation names its observer separately instead of rewriting the old owner.

An unreported intent does not prove that the runner was called or that an
invocation was absent. A caller-reported runner observation is not independently
verified Task acceptance or permission to replay. Decide exact report/terminal
journal semantics, chronology, compare-and-swap boundaries, per-Task/global
capacity, unknown outcomes and corruption checks at the appropriate standalone storage or integration boundary.
Do not fabricate provider receipts or infer Task outcome from file presence.

A discovery cursor is not a consumption marker. The existing catalog remains
immutable and bounded; later discovery must revisit unresolved entries and
new registrations rather than permanently skipping at a watermark. Define
original replay/conflict/capacity ordering and indexed false-absence integrity
with concrete byte/row/page bounds before backend work. A new owned database
requires a unique actual-header registry entry, reviewed schema and real
before/after commit process-exit/concurrency evidence. Reserve no format ID in
this pure slice.

e4c must still hold global Runtime -> retained preparation lease -> runner ->
bridge, recheck live mode/generation/START/STOP at the actual action boundary,
and drain every in-flight callback/offloaded write before releasing ownership.
Its installed child needs an explicit Harness-owned configuration source.
Neither this intent nor later journal persistence approves empty-only abandoned
recovery for Tasks, blind effect replay or cancellation-success shortcuts.

## Ownership and evidence

After decision acceptance, one worker owns only the new pure state/dispatch.py,
focused test module and contract reference. Lead owns Git/protocol/status docs;
independent critic reviews strict/canonical identity, dependency direction and
authority limits. No accepted source/store/runner/export changes are permitted.

Required evidence: strict fixture flag/version/IDs/integers/digests/aware time,
Runtime mismatch, exact mapping and independent Project/Task/Runtime mapping,
frozen nested data, supported Python/JSON/schema paths, equivalent encodings,
changed-field hashes, hash-field injection refusal, and genuine preparation
result interoperability without executing a graph. Demonstrate valid invented
claims remain data only, import/construction inactivity and no graph/provider/
preparer imports. Run locked sync, focused/full pytest, Ruff/format, both mypy
modes, wheel/sdist, source-external exact-lock intent/preparation interoperability
smoke, prior public-schema/export preservation, ASCII/local-link/diff and
independent shared-contract acceptance. The protocol-only decision needs
structural checks, not a claimed new application test or journal behavior.

Independent decision review approved the exact pure model, existing preparation
mapping/receipt interoperability, dependency direction and distinction between
internal identity claims and execution authority. ASCII/local-link/diff and
status consistency checks passed. No new application behavior, journal or
execution permission is claimed by this protocol-only decision.
