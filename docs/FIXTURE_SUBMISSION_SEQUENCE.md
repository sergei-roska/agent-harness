# M1-05e fixture submission and dispatch sequence

Status: independently accepted sequence and first pure e1 request contract on 2026-10-25. The [e1 pure request implementation](SUBMISSION_CONTRACTS.md) is subsequently independently accepted. No submission store, queue, Task Runtime or command is implemented by this sequence. The accepted
[Runtime control design](RUNTIME_CONTROL_DESIGN.md) remains authoritative.

## Why this needs a separate boundary

The accepted local service and operator expose configuration and EMPTY_OWNER_ONLY
control. The empty owner cannot run Tasks. Its journal's mode, process entry and
recovery rules must not silently acquire dispatch authority through a flag or a
new operator command. A queue record, owner row or inspection is not that
authority. Product Roles, live providers and UI remain separately gated.

The fixture Task graph already supplies one re-entrant offline execution path,
but it accepts an explicit directory and has no global discovery/owner. M1-05e
must bridge durable submission, owned state mapping and process execution while
preserving the Runtime -> fixture-runner -> offline-bridge lock order and
draining every outstanding callback/write before the Runtime lock is released.
No HTTP handler or operator process directly runs the fixture graph.

## Ordered delivery

| Slice | Outcome | Gate before implementation |
| --- | --- | --- |
| M1-05e1 | Pure immutable fixture submission request envelope | Independent review of the exact data contract below; no persistence or execution |
| M1-05e2 | Standalone owned submission catalog and bounded discovery | Separate concrete storage protocol, format identity, exact retry/conflict, receipt and pagination semantics; no Task creation or dispatch |
| M1-05e3 | Explicit fixture submission/preparation facade | Separate cross-store protocol, pinned configuration validation, owned per-Task mapping and configuration-history preparation; no execution-bearing owner |
| M1-05e4 | Fixture-only Runtime owner and dispatch gate | Separate process/mode/ownership/recovery protocol and actual drain/fencing evidence before any Task execution |
| M1-05e5 | Explicit submission/status operator commands | Separate bounded transport/public projection protocol over accepted e2-e4; no direct runner call |

These are bounded delivery gates, not independent product features or accepted
workarounds. M1-05e remains incomplete until real submission while stopped,
discovery after start, exact repeat, one global dispatcher, status and recovery
work together. M1-05f still owns cancellation and never-dispatched attached-Run
closure. No new Task state or cancellation-success shortcut is approved here.

## M1-05e3 delivery split

The [e3a facade protocol](FIXTURE_SUBMISSION_SERVICE_PROTOCOL.md) separates full
fixture-spec and selected-configuration validation plus catalog registration
from e3b per-Task configuration-history preparation. e3a records only e2 facts;
no receipt certifies that all entries passed this facade, since direct opaque
e2 registration remains supported. Preparation must revalidate complete source
and history prerequisites at its own boundary. The accepted e3b protocol
defines owned mapping, partial-root recovery and locking; e4/e5 remain gated.
The e3a protocol passed independent decision review for its bounded facade
implementation only. The [facade](FIXTURE_SUBMISSION_SERVICE.md) subsequently
passed independent acceptance. It approves no e3b preparation or e4/e5 behavior. The
[e3b protocol](FIXTURE_TASK_PREPARATION_PROTOCOL.md) is independently accepted
for configuration-only preparation and retained per-Task ownership; the
[implementation](FIXTURE_TASK_PREPARATION.md) is independently accepted.
e4/e5 remain gated.

## M1-05e4 delivery split

The accepted [e4a mode protocol](FIXTURE_RUNTIME_MODE_PROTOCOL.md) separates
immutable standalone journal mode support from e4b dispatch retention, e4c a
separate fixture-owner process and e4d whole-path acceptance. It passed
independent decision review and approves assigning e4a implementation only. Existing
EMPTY_OWNER_ONLY roots and entries cannot gain dispatch through a flag.

## M1-05e1 pure envelope

Add `agent_harness.contracts.submission.FixtureSubmissionRequest`, with additive
exports from contracts. Use the existing frozen ContractModel, schema_version 1,
forbidden extras and supported Pydantic Python/JSON validation paths. No import
may open state, inspect a clock/path/process, instantiate a provider or import
the executable fake provider/fixture graph. Keep contracts and state free of a
dependency on core orchestration. Registered definitions remain distinct from
per-execution requests.

| Field | Rule |
| --- | --- |
| test_only | Literal boolean true; reject 1, strings and every non-bool before coercion |
| submission_id | Existing strict OpaqueId; immutable retry identity, not an automatic Task ID |
| runtime_id | Existing strict OpaqueId; explicit future catalog/owner scope |
| actor_ref | Existing strict OpaqueId; audit claim, not authenticated authorization |
| requested_at | Existing AwareUtcTimestamp; normalize to UTC, reject naive/numeric time; historical/future times remain representable without reading the clock |
| scope | Existing RunScope: exact project_id, task_id and run_id claims |
| spec_json | Strict string containing a bounded canonical JSON object as described below |
| spec_sha256 | Strict 64 lowercase hexadecimal characters, matching the canonical spec_json ASCII bytes |

spec_json reuses the existing CanonicalJsonObject encoding and its duplicate,
nonfinite, decimal-precision, surrogate and 256-container nesting rules. Before
normalization, reject strings whose UTF-8 representation exceeds 1,048,576 bytes;
reject surrogate encoding errors as validation failures. After normalization,
also cap the ASCII bytes at 1,048,576. This prevents Unicode escaping from
silently exceeding the retained payload bound. Reject non-string inputs rather
than converting a dict to text. Normalize whitespace/key order exactly through
the accepted encoding, then verify spec_sha256 against those canonical bytes.
This is project encoding, not RFC 8785 or an authenticated signature.

The envelope claims that these bytes describe the stated fixture scope. It does
not decode/validate FixtureTaskSpec or authenticate those claims, pin a real
configuration, authorize an action, reserve a Task, create state or permit
dispatch. Even an empty JSON object with its matching digest is valid opaque
payload at this pure layer. The later submission and dispatch boundaries must
decode/revalidate the complete FixtureTaskSpec, require its strict fixture gate,
match its scope and digest, and enforce the live requirements before any state
or execution action. Do not treat successful envelope validation as Task
validation. Tests and docs must make this limitation explicit.

Expose a read-only `request_sha256` property derived from canonical ASCII JSON
of the complete validated envelope model_dump(mode="json"), with sorted keys,
compact separators and allow_nan=False, then SHA-256. It is not a persisted
field, generated ID or proof of an effect. It includes the normalized schema
version, test_only, scope, runtime_id, submission_id, actor_ref, requested_at,
spec_json and spec_sha256. Equivalent input encodings normalize to the same
validated request and hash; changing any retained field changes the request
identity for future exact-retry checks. No clock or randomness enters it.

The payload digest deliberately matches the accepted fixture graph's digest
when spec_json is the canonical JSON of a fully validated FixtureTaskSpec JSON
dump. Do not import a private core function into contracts to compute it.
Existing contracts/schemas/exports keep their current behavior; the new model
and property add no persistence format or existing-model field.

## Configuration and state mapping gates

Submission must validate the complete fixture spec and match the exact Project
revision and snapshot in the shared configuration store. Native homes,
repository instructions, extensions, profiles or credentials are never imported.
The immutable spec pins its selected configuration and fixture outputs; a later
head revision does not silently change it. Future live restrictions remain
authoritative. A retained receipt is required before discovery can dispatch;
separate catalog, configuration and Task stores are not one transaction.

The existing runner constructs a per-directory configuration.sqlite and cannot
currently consume the independent service's shared configuration store. Its
preflight needs a predecessor for a missing Project revision above 1, and the
configuration backend requires first revision 1 and consecutive CAS saves.
Therefore copying only the selected Project/snapshot into a virgin Task root
cannot support a selected revision above 1. e3 must separately approve either
bounded explicit immutable history preparation with recoverable ordering, or
a reviewed configuration-port change. Do not renumber the pinned Project,
silently select revision 1, bypass backend validation, or copy a SQLite file as
a substitute for that protocol. Missing/foreign/busy prerequisites must leave
honest unresolved preparation, without dispatch or a fabricated terminal Task.

Future Task roots are derived beneath one explicit owned Runtime root using
the exact scoped identity and a fixed versioned mapping. Caller-selected paths
in fixture records are data, never state-root authority. Pin/revalidate local
UID, safe write bits, path types and stable identities at actual boundaries;
define provisioning/partial-root recovery and collision/conflict handling before
implementation. Never reuse developer worktrees as product isolation.

## Discovery and owner gates

The submission catalog is immutable request retention, not TaskStore or proof
that a Task already exists. e2 must name that distinction in its receipts and
status. Discovery is bounded explicit catalog pagination; TaskStore exact-key
reads and the unbounded configuration list port cannot substitute for it.
Define catalog identity, duplicate submission versus conflicting scoped Task,
retained request/receipt equality, byte/row/page bounds, stable cursor behavior,
concurrent registration and foreign/corrupt/busy/crash handling before e2 work.
Any consumption/claim/settlement state needs its own semantic authority and
recovery protocol; it is not implied by storing a request.

e4 must define a separate dispatch-capable mode/entry and its relationship to
existing EMPTY_OWNER_ONLY roots, journal formats and generation ownership. No
existing empty owner may adopt Task state or run recovery using empty-only
absence rules. The actual Runtime lease is held across async graph work and
all offloaded writes, with fresh generation/command/deadline checks at dispatch
boundaries. Journal CAS alone cannot fence writes into existing independent
stores. STOP must prevent new dispatch and join in-flight work before releasing
ownership, preserving ambiguity and resumable facts if bounded cleanup fails.
Default tests use disposable local roots and explicit fake-only scenarios,
never providers, accepted product Roles, models or external effects.

## Acceptance and ownership

Lead owns this sequence, Git and status docs; an independent critic reviews the
dependency direction, opaque-payload limitation and ownership/configuration
gates. A worker may implement only e1 after decision acceptance. It owns a new
pure contract module, additive exports, focused tests and a contract reference.
No backend, facade, operator, process, queue, runner or existing schema changes
belong in that first implementation.

e1 checks include strict types/version/fixture bool, IDs and time handling,
UTF-8 and canonical byte caps, duplicate/nonfinite/precision/surrogate/depth
failures, digest mismatches, equivalent normalization, changed-field request
hashes, nested immutability and both Pydantic JSON round-trip paths. Demonstrate
that a matching opaque object is accepted without being a valid fixture spec.
Use a genuine already-defined fixture spec to verify the documented digest
compatibility, without executing the fixture graph. Import inactivity needs
actual evidence. Run locked sync, focused tests, Ruff lint/format, both mypy
modes, full pytest, wheel/sdist, source-external exact-lock installed-wheel
contract smoke, prior public-schema preservation and ASCII/link/diff checks.

The sequence-only change requires independent decision review and structural
checks; it proves no application behavior. Later e2-e5 protocols and their
failure-path acceptance are deliberately not approved by e1 model validation.

Independent decision review approved the sequence for assigning e1 only. The
reviewer verified the actual canonical encoding/fixture digest and per-Task
configuration revision prerequisites. ASCII/local-link/diff checks passed; no
application test or catalog/dispatch behavior is claimed by this design.
