# M1-05e4b2a immutable dispatch-intent retention protocol

Status: independently accepted e4b2a decision on 2026-10-25; the [standalone backend](DISPATCH_INTENT_STORAGE.md) is independently accepted. This refines the accepted e4b2 journal gate into
immutable intent retention first and separately reviewed observations later.
The [pure intent contract](DISPATCH_INTENT_CONTRACTS.md) is independently accepted.
This protocol approves no runner call, queue claim, Task outcome or fixture-owner process.

## Bounded scope

Persist the complete validated FixtureDispatchIntent with its original receipt
and bounded discovery. This backend retains internal claims, including invented
consistent claims accepted by the pure model. It does not read or certify a
catalog, source configuration, control journal, owner lease or Task history.
e4b3 and e4c must revalidate actual exact facts before any action. Registration
is neither consumption nor dispatch; the catalog remains the source of retained
submission requests. No observation/settlement/recovery API exists in this slice.

Preserve one original intent per Runtime/Project/Task and one per submission.
No later owner replaces the original owner/control identity. Future observation
records must name their observer separately and need their own reviewed schema,
format/version compatibility and reconciliation semantics. A new intent ID
cannot produce another Run or bypass the existing one-Run-per-Task boundary.

## Models and exact port

Extend the pure state/dispatch.py with frozen schema-v1 data and a synchronous
FixtureDispatchIntentStore Protocol. Existing FixtureDispatchIntent behavior,
schema and direct export remain unchanged. Additional names are direct-module
exports only; no package-level export or dependency change.

- FixtureDispatchIntentReceipt: runtime_id, intent_id, submission_id and scope:
  RunScope, intent_sha256, sequence strict int 1..1024, recorded_at aware UTC.
  IDs/digest use existing strict rules. recorded_at is the journal observation,
  not the intent's requested_at, execution time or permission.
- StoredFixtureDispatchIntent: intent and receipt; exact Runtime, intent,
  submission, scope and canonical full intent digest agreement.
- FixtureDispatchIntentSummary: receipt plus original owner_generation, claimed
  requested_at, spec_sha256 and history_sha256. Omit the owner token/full intent.
- FixtureDispatchIntentCursor: runtime_id, after_sequence and through_sequence,
  strict ints 0..1024 with after <= through.
- FixtureDispatchIntentPage: runtime_id, at most 64 summaries, through_sequence
  and nullable cursor; strictly increasing unique sequences within watermark,
  exact Runtime agreement and cursor matching the last returned sequence.

SQLiteFixtureDispatchIntentStore(path: Path, runtime_id: str, *, timeout=0.05,
clock=explicit UTC clock) implements register(intent), get_intent(intent_id),
get_submission_intent(submission_id), and list_intents(*, limit=64, cursor=None). Register returns the complete stored
original. Strict IDs for both exact lookup keys, limit/cursor, Runtime and finite positive timeout <=30 seconds are
checked before file access. Construction does not sample the clock or discover
roots/create parents. No process, provider, core or control-plane import.

Register must revalidate the complete intent through warning-free JSON dump/
validation, not trust a frozen or escape-hatch instance or a digest alone.
The normalized canonical intent payload is at most 64 KiB; receipt is at most
8 KiB. list summaries expose no full intent or owner token. Limit is strict
1..64, and cursors are revalidated and bound to the selected Runtime.

## Original registration and capacity

A journal holds at most 1024 immutable intents. Exact intent-ID replay with
complete canonical equality returns its original request and receipt before
clock sampling, uniqueness/capacity or new writes, even after later entries or
clock rollback. Changed content under that ID conflicts. For a new ID, occupied
Project/Task or submission_id conflicts before capacity. There is no alias,
replacement, deletion, pruning, rotation or implicit retry.

New registration uses BEGIN IMMEDIATE before all format/index/replay decisions.
After original/conflict/capacity checks, sample UTC exactly once, require a
valid aware clock value no earlier than the previous registration observation,
allocate exactly the next sequence, and atomically insert intent/receipt plus
head. The caller's requested_at is historical claim data and has no clock
eligibility check here. Invalid/backward backend time fails without a write.
Concurrent identical registration returns one original; conflicting IDs or
scope cannot both register. A failed/ambiguous commit is reconciled only through
explicit exact request replay or retained read, never blind effect retry.

## Owned format and defensive reads

Proposed application ID 1096111181, format_id
agent-harness-fixture-dispatch-intents, format_version 1, pinned runtime_id and
mode FIXTURE_DISPATCH. Verify actual-header uniqueness before implementation;
mode is this file's identity and does not prove the separate control journal's
mode, generation or availability. Add the owned format to the existing actual
header/cross-format registry. Existing formats, schemas and data remain intact.

Use metadata with exactly format_id, format_version, runtime_id and mode; a
singleton sequence head; and immutable intent rows with sequence, intent_id,
submission_id, project_id/task_id/run_id, original owner_generation,
requested_at, recorded_at, spec/history/intent digests, canonical intent_json/receipt_json
and index_sha256. Require unique intent_id, submission_id and Project/Task,
consecutive sequence 1..head and explicit SQL type/range/not-null constraints.
The implementation's exact tables/indexes/DDL are part of owned-format review;
foreign, partial, wrong-mode/version/Runtime and malformed files fail closed.
Do not adopt a fixture control journal or migrate another file.

Each operation begins its actual SQLite read/write transaction before checking
complete format/metadata and the bounded global small index. Metadata has exact
bounded keys/values. Inspect at most 1025 small index rows with type/byte bounds
before decoding values; reject count/head/key/uniqueness/sequence drift, invalid
canonical index timestamps and bad index_sha256. index_sha256 is SHA-256 of canonical compact sorted ASCII JSON with exactly
format_version: 1, mode: "FIXTURE_DISPATCH", runtime_id, sequence, intent_id,
submission_id, project_id, task_id, run_id, owner_generation, requested_at,
recorded_at, spec_sha256, history_sha256 and intent_sha256. String timestamps
are the exact normalized UTC JSON strings from the corresponding validated
intent and receipt dumps; numeric fields remain strict integers. Use
ensure_ascii=True, allow_nan=False, sorted keys and compact separators.
The original receipt identity must exactly match this indexed projection.
Selected intent/receipt rows are independently type/size/canonical/digest/key
checked after size metadata and before use. Never materialize unselected large
payloads or return false absence after damaged index identity. These hashes
provide integrity checks, not authentication against a malicious same-UID writer.

The first page pins its watermark to the transaction head. A cursor watermark
above the current head raises DispatchIntentInvalidInput without mutation.
Return next_cursor only when another row within the pinned watermark remains;
it carries the last returned sequence. At the tail return null, including an
empty page. Discovery pages retain the initial sequence watermark. Later registrations
require a new scan; an end cursor never means work was consumed or finished.
Future e4c must revisit unresolved submissions/intent records and recheck actual
Task facts rather than using these summaries as dispatch or settlement proof.

## Errors and evidence before implementation

Use DispatchIntentInvalidInput, DispatchIntentConflict and DispatchIntentStoreFull
under StorageError for invalid public arguments, changed/occupied identity and
new-entry capacity respectively. Existing UnsupportedStorageFormat,
StorageCorruptionError and StorageUnavailable preserve sanitized causes.
Malformed owned payload/index is corruption; unknown format/mode/Runtime is
unsupported. Busy/locked/FULL, invalid/backward clock and other unavailable
resources fail closed without truncation or repair. No payload/SQL/warnings
are emitted. SQLite timeout bounds cooperative lock waiting, not disk/CPU stalls.

After independent decision acceptance, worker owns the pure dispatch additions,
new sqlite_dispatch_intents.py, focused tests/optional process helper, actual
header registry addition and implementation reference. Lead owns Git/status/
protocol docs. No accepted model behavior, other store/controller/runner,
dependency, package-level exports or Runtime action changes.

Required evidence: strict/escape-hatch input and unchanged pure schema; original
replay after later writes/full capacity/clock rollback; ID/Task/submission
conflicts and independent scopes; bounded watermark paging; damaged small index
that would otherwise create false absence; huge/corrupt selected and unselected
payloads; foreign/cross-mode/header formats; sanitized busy/FULL/clock failures;
actual concurrent first opens/registers and pre/post initialization/registration
commit child exits; no Task/source/control/catalog/provider writes; no executable
imports; and original owner facts preserved for future observer semantics.
Run focused/full tests, required locked tools and both mypy modes, wheel/sdist,
source-external exact-lock lifecycle/pagination/refusal/reopen smoke, prior
schemas/exports, ASCII/local-link/diff and independent persistence-risk acceptance.
Independent decision review approved the immutable claim/receipt boundary,
original replay, scoped uniqueness, bounded index/payload integrity and owned
format/crash requirements. Pagination explicitly follows the accepted catalog
precedent. ASCII/local-link/diff and status checks passed. No implementation
or new application test is claimed by this protocol-only decision.
