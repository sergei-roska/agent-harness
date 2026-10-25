# M1-05e2 standalone fixture submission catalog protocol

Status: independently accepted storage/recovery protocol on 2026-10-25. The
[e1 request implementation](SUBMISSION_CONTRACTS.md) is independently accepted;
the [standalone catalog backend](FIXTURE_SUBMISSION_CATALOG.md) and the global
index-integrity refinement below are independently accepted.
The [e1-e5 sequence](FIXTURE_SUBMISSION_SEQUENCE.md) remains authoritative.

## Scope and authority

Retain immutable FixtureSubmissionRequest envelopes in one owned local SQLite
catalog, with original registration receipts and bounded explicit discovery.
This is opaque request retention only. A stored envelope is not a validated
FixtureTaskSpec, a TaskStore record, accepted configuration, queue claim or
dispatch permission. No Task, Run, artifact, graph, provider, Runtime owner or
process is created/read/changed. Do not import core, the executable fake adapter
or existing execution-bearing code from the catalog modules.

The catalog has no consumption/claim/settlement state, cancellation or deletion.
All retained entries remain discoverable. Later e3/e4 must validate the complete
spec and configuration and reconcile actual Task facts before dispatch; a scan
cursor does not mean work finished. They must revisit unresolved retained work,
including after restart. Do not let an end cursor permanently skip unfinished
requests. No Task state is inferred from catalog registration.

## Models and synchronous port

Add models and a Protocol in state/submissions.py and implementation
state/sqlite_submissions.py, with additive lazy state exports. All data models
use frozen ContractModel, schema_version 1 and existing strict ID/time rules.
No existing schema/export behavior or database format changes.

| Type | Fields/rules |
| --- | --- |
| FixtureSubmissionReceipt | runtime_id, submission_id, scope: RunScope, sequence: strict int 1..1024, request_sha256: strict lowercase SHA-256, recorded_at: AwareUtcTimestamp |
| StoredFixtureSubmission | request: FixtureSubmissionRequest, receipt: FixtureSubmissionReceipt; exact Runtime/submission/scope/digest agreement |
| FixtureSubmissionSummary | receipt plus actor_ref, requested_at, spec_sha256; agree with the decoded request on every backend read |
| FixtureSubmissionCursor | runtime_id, after_sequence: strict int 0..1024, through_sequence: strict int 0..1024; after <= through |
| FixtureSubmissionPage | runtime_id, summaries tuple with at most 64 entries, through_sequence: strict int 0..1024, next_cursor or null; strictly increasing unique sequences <= watermark, Runtime agreement and cursor rules |

The first slice has a permanent 1024-entry capacity per catalog. No pruning,
reset, rotation or receipt loss is implicit when it fills. This intentionally
bounded offline catalog needs a separate decision before broader retention.
Sequence is an append-only index, not a Task/Run revision or owner generation.
recorded_at is the backend's UTC registration observation, not the caller's
claimed requested_at or proof of authorization. They are distinct facts; no
ordering between the caller's claim and this observation is asserted here.
The future real submission facade must define its own live time eligibility.

Construct SQLiteFixtureSubmissionStore(path: Path, runtime_id: str, *,
timeout: float = 0.05). Use an explicit existing parent directory and one
caller-selected database path for the standalone backend. Strict Runtime ID
and finite supported timeout are validated before file access. Do not discover
roots, native homes or environment settings, create parent directories, or
adopt another Runtime's catalog. A valid owned catalog bound to another Runtime
raises SubmissionConflict without mutation; a wrong format/version remains
UnsupportedStorageFormat. The e3 facade will separately own a fixed
submissions.sqlite mapping and safe UID/mode/root provisioning. This standalone
backend does not promise that trust boundary or safe arbitrary caller paths.

Exact operations:

- register(request) -> StoredFixtureSubmission. Revalidate the envelope through
  its dump/validation boundary, including escape-hatch objects, before any write.
  Runtime ID must equal the constructor's pinned ID.
- get_submission(submission_id) -> StoredFixtureSubmission or None. Validate
  strict ID before IO. Missing means exact key absence, never malformed data.
- list_submissions(*, limit=64, cursor=None) -> FixtureSubmissionPage. Strict
  limit 1..64; revalidate cursor and Runtime binding before IO. No implicit poll,
  claim, replay, submission retry or Task lookup occurs.

All calls are synchronous; future async facades must offload them. The timeout
bounds SQLite lock waits, not arbitrary disk/CPU stalls. Return typed sanitized
StorageError subtypes with chained original causes; never emit raw SQL/data.
Use SubmissionConflict for changed submission identity or occupied Task scope,
SubmissionCatalogFull for a new entry beyond capacity, existing StorageUnavailable
for busy/I/O/full/unavailable resources, UnsupportedStorageFormat for foreign
formats and StorageCorruptionError for malformed owned state. Invalid arguments
use SubmissionInvalidInput. No automatic repair, delete, migration or retry.

## Registration, exact retry and scope uniqueness

Use BEGIN IMMEDIATE and one transaction for row insertion and head update.
After defensive format/index checks, first look up submission_id. An existing
row with the exact normalized request returns its original complete stored
request and receipt, without reading a new clock, changing a sequence or writing
anything. Hash equality alone is insufficient; compare complete canonical
request JSON and all retained identities. Equivalent raw JSON encodings normalize
through e1 to the same request. Changed actor/time/identity/spec/scope conflicts.

For a new ID, a unique Project/Task pair already retained in this Runtime
conflicts even if the Run differs or its spec is otherwise identical. This
bounded fixture slice supports one immutable submitted Run per scoped Task;
future continuation is not permitted by choosing another submission ID.
Same Task ID in different Projects remains distinct. No duplicate alias receipt
is created. Check existing-ID retry and scope conflicts before capacity, so a
full catalog still returns exact originals and truthful conflict categories.

For an eligible new request, allocate head_sequence + 1, observe recorded_at
once, construct/validate the exact receipt, insert its row, and advance the head
in the same transaction. Return only after actual commit. Before-commit failure
leaves neither fact; after-commit output loss leaves both facts and exact retry
returns the original. No unrelated ConfigurationStore or TaskStore transaction
is opened. Concurrent same requests converge to one original; conflicting
requests/scopes have one winner and a typed conflict, never two registrations.

## Bounded discovery

A first page samples head_sequence in its read transaction as through_sequence
and selects sequence > 0 and <= that watermark, ordered ascending, up to limit.
A subsequent cursor preserves that Runtime/watermark and selects sequence >
after_sequence and <= through_sequence. A supplied watermark above the actual
head is invalid input. Inserts after the watermark are excluded from that scan;
a new cursor=None scan explicitly captures a later head. Empty catalogs return
an empty tuple, through_sequence 0 and no cursor.

Every page carries the pinned runtime_id, including an empty page; every
summary receipt and next cursor must match it. Return next_cursor only when
another retained sequence exists within the watermark; it uses the last returned sequence and the same watermark. A finished
page has no cursor. Cursor after == through is a valid empty finished read.
No mutable database handle, caller path or arbitrary SQL is in a cursor.

Decode and fully validate each selected envelope/receipt one row at a time,
then construct its small summary. Never return spec_json in a page. A page
may read up to 64 bounded payloads to verify its summaries; do not describe this
as a constant-time metadata-only query. Exact reads and register replay validate
their selected row too. Corrupt selected data raises a typed error; it must not
look absent, empty, unchanged or safe to execute. Unselected payloads are not
claimed validated by that page; every later exact dispatch read must validate
its own row again. Global index/head checks apply on every public operation.

## Owned format and defensive IO

Reserve application_id 1096111180, format_id
agent-harness-fixture-submissions, format_version 1. It is distinct from the
accepted configuration/execution/invocation/bridge/artifact/Task/Task-graph and
Runtime control formats, including Runtime application_id 1096111179. Extend
the actual-header identity registry tests when implementing this format.

Owned schema:

- submission_metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL): exactly
  format_id, format_version and runtime_id, with strict bounded values.
- submission_head(singleton INTEGER PRIMARY KEY, sequence INTEGER NOT NULL):
  exactly singleton 1 and sequence 0..1024.
- submissions(sequence INTEGER PRIMARY KEY, submission_id TEXT NOT NULL UNIQUE,
  project_id TEXT NOT NULL, task_id TEXT NOT NULL, request_sha256 TEXT NOT NULL,
  request_json TEXT NOT NULL, receipt_json TEXT NOT NULL, index_sha256 TEXT NOT NULL),
  with UNIQUE(project_id, task_id). Runtime identity is pinned by metadata and rechecked in every row.

Use exact expected tables/columns/index constraints and owned header/version
validation. Refuse foreign nonempty files, wrong application/header/version,
extra schema objects or malformed owned metadata without mutation. Only a
genuinely empty unowned SQLite file may be initialized, atomically under the
same owned-format discipline as accepted stores; do not adopt application_id 0
with arbitrary tables. Preserve existing bytes/header on foreign refusal.
Constructor races must converge on one valid format/Runtime or return typed
contention/conflict without partial adoption.

Canonical request_json is the full normalized envelope JSON with sorted keys,
compact separators and ASCII escaping, bounded at 2,101,248 bytes (2 MiB plus
4 KiB). e1 bounds the nested canonical payload at 1 MiB; outer JSON escaping
may double it. receipt_json is bounded at 4096 ASCII bytes. Validate SQLite
storage types and byte lengths before fetching large TEXT/BLOB values into
Python; do not retrieve a corrupt unbounded payload merely to measure it.
Validate JSON schema/version, exact canonical serialization, payload/request
digests, receipt/key/sequence/scope agreement, and duplicated index columns.
No checksum authenticates against malicious same-UID modification.

At every operation, read at most 1025 ordered small index records plus bounded
head and metadata. Each record includes sequence, submission_id, project_id,
task_id, request_sha256 and index_sha256, with SQLite types/byte lengths checked
before Python materialization. Strictly validate all small identities/digests
and compare index_sha256 against SHA-256 of canonical ASCII JSON containing
exactly sequence, runtime_id (the pinned catalog ID), submission_id, project_id,
task_id and request_sha256, with sorted keys, compact separators and
allow_nan=False. Compute this checksum once for each registration and retain
it in the same atomic row/head transaction. It is an integrity check, not
protection against malicious same-UID synchronized rewrites.

Global index validation, including this binding, precedes every exact lookup,
registration duplicate/scope/capacity decision and page selection. Otherwise
validly corrupted duplicated IDs could hide an existing request from lookup
and permit duplicate registration before its opaque payload is selected. Do
not substitute a sequence-only scan or wait until a mismatched row happens to
be selected. Selected full payload/receipt validation remains separately
required; unselected large payloads need not be scanned merely for lookup.
Refuse overcapacity, duplicate/invalid/gapped keys or disagreement
between head and exact retained sequence 1..head; deletion is corruption.
This is not a recursive Task/command history scan. Bound metadata/schema reads
and selected row reads before materialization as well. Do not use unbounded
fetchall on an attacker-enlarged owned table. Definite storage capacity errors
retain StorageUnavailable rather than being relabeled corruption.

## Implementation ownership and acceptance

After e1 implementation and independent protocol acceptance, worker owns the
new state contracts/backend, additive lazy exports, focused new tests and actual
header registry extension, and an implementation reference. Lead owns Git,
README/plan/design/status docs. No accepted store, service, owner, operator,
fixture runner, dependency or existing public-model behavior changes.

Required evidence: exact save/reopen/replay/original receipt; normalized input
equivalence and changed immutable inputs; scoped duplicates across Projects and
Runs; full-capacity original retry/conflict precedence; fixed-watermark pages
with limits 1 and 64 and concurrent insertion; no payloads in summaries; escaped
input validation before writes; corrupt/oversized/type-shifted rows and indexes,
head gaps/deletions, foreign formats/runtime/header refusal; real initialization
and registration races, SQLite busy/capacity failures, and actual before/after
commit process crashes with retained receipt recovery. No Task/model/provider
call may occur, including on retry or corruption.

Run focused tests, locked sync, Ruff lint/format, both mypy modes, full pytest,
wheel/sdist, source-external exact-lock catalog register/reopen/replay/page smoke,
prior public-schema preservation, ASCII/link/diff checks and independent risk
review. Add a challenger only for a concrete residual failure hypothesis.
This protocol-only change requires structural checks and decision review,
not an application test. It approves no e3-e5 behavior.

Independent decision review approved exact replay/capacity precedence, bounded
fixed-watermark pages and defensive IO/format rules. The explicit page Runtime
identity clarification passed delta review. ASCII/link/diff checks passed. No
application test, catalog behavior or e3-e5 authority is claimed by this design.

During implementation review, a disposable SQLite probe reproduced duplicated
ID drift causing a false missing read and a duplicate registration. Before
backend acceptance, the protocol was amended to bind every small global index
record with index_sha256 and validate it before lookup/registration/page choice.
The existing bounded selected-payload rule remains. This is a pre-acceptance
format clarification, not migration or adoption of an accepted deployed format.
The final backend and this refinement passed independent persistence/recovery
acceptance with 54 focused catalog/header tests, 955 full-suite tests and the
required tool/build/installed-wheel/schema/structural evidence.
