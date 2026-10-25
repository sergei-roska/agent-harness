# M1-05e4b2b fixture dispatch observation protocol

Status: independently accepted e4b2b decision on 2026-10-25; the [standalone implementation](DISPATCH_OBSERVATIONS.md) is independently accepted.
Prerequisite: the independently accepted [immutable intent backend](DISPATCH_INTENT_STORAGE.md).
This defines standalone retention of caller-reported runner returns. It does not
execute or inspect a runner, certify Task closure, settle an intent or authorize
recovery. e4b3 actual-fact integration and e4c owner/dispatch remain gated.

## Meaning and boundaries

An intent preserves its original owner/control/configuration claims forever.
A later observation names its observer separately and embeds the unchanged
StoredFixtureDispatchIntent, including its original receipt. Another owner may
report another visit without replacing that original. An observation ID is a
report identity, not a provider Attempt, Run, lease, claim or execution token.

The backend accepts invented internally consistent claims, as the intent store
does. It reads no intent/catalog/configuration/control/Task store or lease and
cannot prove the embedded original is retained anywhere. e4b3 must compare it
with the exact accepted original and revalidate catalog, source/preparation and
control facts. e4c must inspect actual Task/Run/invocation facts under the required
leases before every action. No report, including CLOSED, replaces that evidence.

This slice records returned observations only. A missing report is ambiguous:
the runner may never have been called, may still be running, may have raised,
or may have finished before reporting failed. No absence, BUSY, cancellation
label or exception grants retry permission or proves that no effect occurred.
Even repeated CLOSED reports are separate historical claims, not settlement.
No mutable terminal flag, consume API, error text, call-start marker or automatic
replay/reconciliation is introduced. Existing fixture runner behavior is intact.

## Pure models and interoperability

Add state/dispatch_observations.py with frozen ContractModel schema-v1 models,
strict existing IDs/digests/UTC timestamps, forbidden extras and direct-module
exports only. No package export/dependency or accepted model/schema change.
Import pure contracts, dispatch data and StorageError only; no core, provider,
control-plane, executable Runtime, filesystem or clock dependency on import or
construction. Do not move or import the existing executable runner model.

FixtureRunnerObservationClaim mirrors the existing FixtureTaskObservation JSON
fields: spec_digest (strict lowercase SHA-256), status (CLOSED,
WAITING_RECONCILIATION, CANCELLED_BEFORE_DISPATCH, BUSY), nullable task_state
(COMPLETED, FAILED, CANCELLED), and nullable task_storage_revision and
run_storage_revision. Revisions are strict ints 1..2**63-1. BUSY has no state or
revisions; every other status requires both revisions. Exactly CLOSED has a
terminal task_state. This is a reported return, not an independently checked
Task observation. Accepted real runner revisions fit these explicit bounds.
Required interoperability evidence converts real existing fixture runner
returns, including closed/reconciliation/busy cases, through the pure model
without changing the original schema or calling another provider.

FixtureDispatchObservation fields:

- test_only: literal boolean true with before-validation rejecting non-bools.
- observation_id: caller-supplied OpaqueId.
- original: complete StoredFixtureDispatchIntent, unchanged data and receipt.
- observer_identity: RuntimeOwnerIdentity with Runtime equal to original.
- control_revision: strict int 1..2**63-1, observer's control claim.
- start_command_id: OpaqueId, observer's START claim.
- observed_at: aware UTC caller claim, not backend time or eligibility.
- runner_observation: FixtureRunnerObservationClaim with spec_digest equal to
  original.intent.spec_sha256.

Observer generation/token/control/START need not equal the original owner;
their actual validity is deliberately not inferred or checked here. Even older
or invented positive observer generations remain representable claim data.
No comparison of claimed observed_at/requested_at/original receipt time to wall
clock grants authority. Only the backend's own registration times are monotonic.
The original nested owner's fields are never rewritten from the observer.

Expose observation_sha256 as a read-only property over the complete normalized
JSON dump, sorted compact ASCII JSON with ensure_ascii=True and allow_nan=False.
It is not an input/schema field or signature. Also expose original_sha256 over
the complete canonical embedded StoredFixtureDispatchIntent, including receipt.
These digests identify data only. Supported ingestion revalidates the complete
nested data; hashing or dumping a construct/copy escape hatch is not validation.

FixtureDispatchObservationReceipt: runtime_id, observation_id, intent_receipt
(the complete original FixtureDispatchIntentReceipt), observation_sha256,
sequence strict int 1..1024 and recorded_at aware UTC. Runtime must agree with
the nested receipt. StoredFixtureDispatchObservation contains observation and
receipt with exact Runtime, observation ID, full original intent receipt and
canonical observation digest agreement.

FixtureDispatchObservationSummary contains receipt, observer_generation (strict
1..2**63-1), observed_at and runner_observation. Omit the full observation,
original intent and both owner tokens. FixtureDispatchObservationCursor contains
runtime_id, nullable intent_id filter, strict after_sequence/through_sequence
0..1024 with after <= through. FixtureDispatchObservationPage contains runtime_id,
the same nullable filter, at most 64 summaries, through_sequence and nullable
next_cursor. Validate strict increasing unique sequences within watermark,
Runtime/filter agreement and cursor's last returned sequence. A cursor exists
only when another matching row remains within the pinned watermark.

## Standalone port and registration

SQLiteFixtureDispatchObservationStore(path: Path, runtime_id: str, *,
timeout=0.05, clock=explicit UTC clock) implements the synchronous
FixtureDispatchObservationStore Protocol:

- register(observation) -> StoredFixtureDispatchObservation
- get_observation(observation_id) -> stored original or None
- list_observations(*, intent_id=None, limit=64, cursor=None) -> page

Strict IDs, Runtime, finite positive timeout <=30, callable clock, limit 1..64
and fully revalidated Runtime/filter-bound cursor are checked before file IO.
Construction samples no clock, creates no parent and discovers no root. It may
initialize only its explicit new/empty SQLite file, not another owned format.
After a cursor is supplied, callers must repeat its exact nullable intent_id
filter; omitted intent_id means the unfiltered scan, not inferred selection.

Before IO, revalidate complete observations via warning-free Python validation
and canonical JSON validation so serializers cannot coerce escaped invalid
values into acceptable data. Canonical observation is at most 128 KiB, its
embedded canonical original at most 80 KiB, receipt at most 8 KiB. This does not
claim raw parser/host memory or CPU isolation from hostile Python objects.

A file retains at most 1024 immutable reports and at most 64 per intent. There
is no replacement, deletion, pruning, rotation or automatic retry. Exact ID
replay with canonical equality returns its original complete observation and
receipt before any clock, new-context/conflict or capacity work, even after
later reports, full capacity or wall-clock rollback. Changed ID data conflicts.

For a new observation ID, all reports of one intent must agree on the complete
canonical original, including original receipt. Project/Task and submission
must each map to only one original intent. A changed original receipt, digest,
scope, Run or intent ID cannot bypass this binding through a new observation
ID. Check these conflicts before either capacity bound. Different reports for
the same unchanged original, including identical return claims with different
observation IDs, are allowed until the bounds are reached.

Use BEGIN IMMEDIATE before all format/index/replay decisions. Sample the UTC
clock exactly once only for an eligible new registration; require an aware
datetime no earlier than the previous backend observation. Invalid/backward
time fails without a write. Atomically append report/receipt and next sequence
head. Concurrent identical IDs converge to one original; conflicting original
bindings cannot both enter. A failed/ambiguous commit is resolved only by exact
replay or retained read. This is local registration, never an external effect.

## Owned format and defensive reads

Proposed application ID 1096111182, format ID
agent-harness-fixture-dispatch-observations, version 1, Runtime-bound mode
FIXTURE_DISPATCH. Verify unique actual headers and extend the existing registry.
The independent observation database does not alter, migrate or auto-upgrade
the accepted version-1 intent format. Wrong Runtime/mode/version and foreign or
partial schema files fail closed without repair or adoption.

Use exactly observation_metadata (format_id, format_version, runtime_id, mode),
a singleton observation_head, and immutable dispatch_observations rows. Pin
exact DDL/constraints/indexes during implementation review. Require bounded
SQL type/range/not-null constraints for metadata/head/rows, unique observation
ID and consecutive sequences 1..head. Scope/context consistency across reports, including stable spec_digest for
one unchanged original, is checked over the complete bounded small index inside the same transaction;
it is not a SQL uniqueness constraint that would prohibit repeated reports.

Each operation, including reopen, begins its real transaction before complete
header/metadata/schema/index validation. Exclude SQLite internal objects using
a literal sqlite_ prefix; SQL LIKE's underscore wildcard must not hide legal
foreign objects. Read at most 1025 small index rows with type/byte bounds before
materializing values. Reject count/head/gap/key/checksum/context mapping drift,
invalid IDs/digests and noncanonical UTC index timestamps before any false
absence, replay, filtering or page decision. Backend recorded_at values must
not move backward across the sequence.

Index fields and index_sha256 payload use exactly:
format_version: 1, mode: FIXTURE_DISPATCH, runtime_id, sequence, observation_id,
intent_id, submission_id, project_id, task_id, run_id, intent_sha256,
intent_sequence, intent_recorded_at, original_sha256, observer_generation,
observed_at, spec_digest, status, task_state, task_storage_revision,
run_storage_revision, observation_sha256 and recorded_at. All fields are in
compact sorted ASCII JSON (ensure_ascii=True, allow_nan=False); timestamps are
the exact normalized strings from the validated model dumps. Integer/null
fields stay strict integers/null. The row additionally retains canonical
observation_json/receipt_json and index_sha256. Small index fields independently
validate the runner-claim shape and original-receipt projection. An index hash
is an integrity check, not authentication against a malicious same-user writer.

Selected rows receive independent size/type/canonical/digest/key/receipt/index
checks before return, including recomputed original_sha256. Never materialize
unselected large JSON. A new report sharing an existing intent/context also
loads one original selected report to compare full canonical embedded original,
not merely hashes. No report or summary proves the referenced intent store,
Task state, owner, source configuration or runner was inspected.

The first page pins through_sequence to the transaction head. Later appends are
excluded from that scan even with an intent filter. Future watermark is invalid
input; end/empty pages have no cursor. Discovery never consumes or settles work.
Future e4c must revisit actual unresolved submissions, rather than treating an
observation cursor or a reported terminal status as a completion marker.

## Errors, ownership and acceptance

DispatchObservationInvalidInput, DispatchObservationConflict and
DispatchObservationStoreFull extend StorageError. Use existing sanitized
UnsupportedStorageFormat, StorageCorruptionError and StorageUnavailable for
unknown identity, malformed owned state and busy/FULL/time/resource failures.
No SQL, payload, raw exception text or serializer warnings are emitted. SQLite
timeout bounds cooperative lock waiting, not filesystem or CPU stalls.

After independent decision acceptance, one worker owns new pure
state/dispatch_observations.py, sqlite_dispatch_observations.py, focused tests,
optional process helper, actual-header registry addition and implementation
reference. Lead owns protocol/Git/status docs. Existing intent/backend/runner,
other stores, dependencies, package exports, Runtime and operator are unchanged.

Required evidence: strict/escaped nested ingestion and digest/schema behavior;
real runner JSON interoperability and unchanged prior schemas/exports; distinct
original/observer ownership; exact replay after later/full/rollback cases;
same-original repeated reports and conflicting original/Task/submission mapping;
both capacities; filtered/unfiltered pinned paging; damaged global index false
absence; malformed/huge selected and unselected observation/receipt payloads;
format/mode/Runtime/schema refusal; deterministic sanitized busy/FULL/time
failure with rollback; concurrent first opens/identical and conflicting reports;
real pre/post initialization/registration commit exits; no other store writes,
executable imports, call/settlement or Task authority. Run focused/full tests,
locked tools and both mypy modes, wheel/sdist, isolated source-external exact-lock
report lifecycle/filtering/refusal/reopen smoke, structural and independent
persistence-risk acceptance. Protocol-only review claims no application tests.

Independent decision review approved the exact pure interoperability and
caller-report semantics, immutable original/separate observer binding, replay/
capacity/filtering/format boundaries and required failure evidence. ASCII,
local-link and diff checks passed. No application test or report persistence
is claimed by this protocol-only decision.
