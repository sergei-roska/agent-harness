# Fixture dispatch observation storage

Status: independently accepted M1-05e4b2b implementation on 2026-10-25.

This is a standalone caller-reported return journal; it does not inspect or execute a
runner, prove Task closure, settle an intent or authorize retry.

See [the accepted protocol](DISPATCH_OBSERVATION_PROTOCOL.md) for the complete
contract. The implementation is in `state.dispatch_observations` and
`state.sqlite_dispatch_observations`. These modules are deliberately not
re-exported from the package. The backend owns application ID 1096111182,
format `agent-harness-fixture-dispatch-observations`, version 1 and mode
`FIXTURE_DISPATCH`; its database is separate from the accepted intent journal.

An observation retains the original complete intent and receipt, then records
a separate caller identity and runner-return claim. `CLOSED` remains an
unverified caller claim. Report IDs are immutable and exact replay returns the
original receipt. New reports must preserve complete original context, and the
store enforces 1024 total entries and 64 per intent. Backend timestamps are
sampled only for eligible new entries and must not move backward. Filtered and
unfiltered pages pin a sequence watermark; cursors must repeat the exact filter.

The implementation validates the bounded small index inside each transaction
before lookup, replay or paging. It checks format identity, metadata, schema,
head, consecutive sequence keys, index checksums, context mappings and
canonical timestamps before materializing selected payloads. Selected
observations and receipts receive canonical encoding, digest, receipt-link and
index checks. Unselected large JSON payloads are not loaded. Foreign and
partial formats are refused without adoption or repair.

Focused tests cover strict nested models and computed digests, real fixture
runner return compatibility, replay and capacity ordering, context conflicts,
page watermarks, corruption and payload bounds, format isolation, sanitized
SQLite failures, process exits and concurrent process registration. They use
only local temporary databases and fake fixtures; no provider call or other
store mutation is part of this slice.

Acceptance: 67 focused and 1189 final-source full-suite tests (418.95 s), locked sync, Ruff lint/format, both mypy modes (99 files), wheel/sdist, isolated source-external report lifecycle/filtering/context/refusal/reopen smoke with 47 exact runtime pins, unchanged 196 package exports/83 public schemas and all 6 prior direct dispatch schemas, structural checks and independent persistence-risk acceptance passed. The full suite ran after the DDL-literal correction with source/tests frozen. The earlier interrupted full run is not verification.
