# Fixture dispatch-intent storage

Status: standalone M1-05e4b2a intent retention implementation independently accepted on 2026-10-25. This is durable
retention of internally consistent claims, not dispatch authority or evidence
that a claim matches the catalog, current control journal, owner lease,
configuration or Task history. No runner, Task creation, observation, settlement
or provider API is provided.

`SQLiteFixtureDispatchIntentStore` is implemented in
`agent_harness.state.sqlite_dispatch_intents`. The synchronous protocol and
frozen schema-v1 receipt, summary, cursor and page models are in
`agent_harness.state.dispatch`; those added symbols are module-level exports
only. The store has no package-level export. It uses only an explicit existing
parent directory and owns one SQLite file per Runtime.

## Retained data and limits

The store retains at most 1024 complete canonical `FixtureDispatchIntent`
payloads and their original receipts. Each intent is limited to 64 KiB and each
receipt to 8 KiB. Registration returns the original stored record on exact
canonical replay, before clock sampling, conflict checks and capacity checks.
A changed intent under an existing ID conflicts. Project/Task and submission
identities each admit only one original intent. No replacement, deletion,
pruning or rotation exists.

New registrations use `BEGIN IMMEDIATE`, check the complete bounded index,
then sample the configured UTC clock exactly once. The observation must be
aware and no earlier than the last receipt observation. A clock failure is
reported as `StorageUnavailable` and makes no write. The caller's `requested_at`
remains claim data and does not determine registration eligibility. Reads and
reopen validate a maximum of 1024 small index records before making a lookup or
page decision. Selected payload rows get independent type, byte-size,
canonical-JSON, digest and index agreement checks. Unselected large JSON
payloads are not decoded.

Pages contain at most 64 summaries and pin the initial sequence watermark.
Summaries expose the original owner generation, requested timestamp, spec and
history digests, and original receipt. They omit the full intent and owner
token. A cursor is scoped to its Runtime and cannot advance beyond the store's
current head.

## SQLite identity and refusal

The owned header is application ID `1096111181`, user version `1`, format ID
`agent-harness-fixture-dispatch-intents`, and mode `FIXTURE_DISPATCH`. Metadata
pins Runtime and mode. The schema contains bounded metadata, a singleton
sequence head and immutable dispatch-intent rows with SQL type, range, size and
uniqueness constraints. The complete small index checksum is SHA-256 over
compact sorted ASCII JSON containing the protocol's exact identity projection.

Foreign, unsupported-version, wrong-mode, wrong-Runtime, malformed schema,
head, metadata, index or selected payload files fail closed. The backend does
not adopt or migrate another store's file. Busy/locked, full and unavailable
SQLite conditions are reduced to sanitized storage errors. These checks detect
accidental corruption and inconsistent same-user writes; they are not an
authentication boundary against a malicious same-user process.

The header is included in the format-identity registry and verified against
actual headers for all previously owned SQLite formats.

## Verification evidence

Focused storage and pure-contract tests cover replay, uniqueness, capacity,
clock rollback/refusal, strict and escape-hatch validation, bounded pages,
small-index corruption, selected and unselected payload handling, foreign
headers, process exits around initialization and registration commit, and
concurrent first opens/identical registrations. The accepted retention protocol
remains the authority for all invariants and future e4b3/e4c revalidation.

Acceptance: 66 final focused tests and 1146 full-suite tests (467.21 s) on unchanged production source, locked sync, Ruff lint/format, both mypy modes (94 files), wheel/sdist, source-external isolated lifecycle/pagination/refusal/reopen smoke with all 47 exact runtime pins, preserved 196 public exports/83 schemas and original intent schema, structural checks and independent persistence-risk acceptance passed. The final deterministic checksum-test correction is test-only and passed the final focused/tool checks after the full suite.


## F04 exact DDL validation correction

The owned-schema comparison preserves case inside quoted CHECK literals while
normalizing whitespace. The previous whole-DDL uppercasing could accept a
case-changed literal and only fail later during a valid registration. Actual
metadata, head and intent constraint mutations now fail UnsupportedStorageFormat
on existing operations and reopen, without changing the file. Valid generated
DDL, whitespace normalization, version 1 and application ID 1096111181 remain
unchanged.

Independent F04 acceptance passed with 113 combined focused and 1193 full-suite
tests (357.37 s), required locked tools/both mypy modes, wheel/sdist, both
source-external 47-pin intent/observation smokes and preserved prior schemas.
Source is aaf3906; combined checked checkpoint is f84ff50.
