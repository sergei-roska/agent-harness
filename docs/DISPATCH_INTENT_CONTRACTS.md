# Fixture Dispatch Intent Contract

Status: independently accepted on 2026-10-25.

`agent_harness.state.dispatch.FixtureDispatchIntent` is a pure, frozen schema-v1
data model for one future test-only fixture dispatch claim. It is exported from
that module only. It has no package-level export, storage format, journal,
dispatch behavior or dependency additions.

## Fields and validation

The model contains a strict `test_only=true`, caller-supplied `intent_id`,
original `FixtureSubmissionReceipt`, `RuntimeOwnerIdentity`, positive signed
64-bit `control_revision`, intended START command ID, aware UTC-normalized
`requested_at`, lowercase SHA-256 claims for the spec and Project history,
prepared Project revision from 1 through 64, snapshot ID and the relative Task
root. It rejects extra fields, non-boolean fixture flags, bool/float integer
values, invalid IDs/digests/timestamps and a receipt/owner Runtime mismatch.

The relative root must equal `fixture-tasks-v1/<key>`. The key is SHA-256 of
compact sorted ASCII JSON with exactly `mapping_version: 1`, `runtime_id`,
`project_id` and `task_id` from the receipt. Run, submission, intent and owner
identities do not affect this mapping. This duplicates the accepted preparation
encoding locally and does not import the preparer.

`intent_sha256` is a read-only property over the complete normalized
`model_dump(mode="json", warnings=False)` with sorted keys, compact separators,
ASCII escaping and non-finite values disallowed. It is not a schema field,
signature, generated identity or durable receipt. Supported Python and JSON
validation produce equivalent normalized data and hashes. As with other
contracts, Pydantic construction/copy escape hatches are trusted Python APIs;
dumping or hashing an object produced through them is not validation.

## Meaning and limits

The model validates syntax and internal claims only. It does not establish that
the catalog receipt exists, that either digest is true, that configuration was
prepared, or that control revision, START command or owner is retained/current.
It does not inspect a process, hold a lock, check permissions, reserve capacity,
create a Task, run a graph or report a Run outcome. Invented but internally
consistent values remain valid data and do not confer execution authority.

Construction reads no clock or filesystem and performs no store/provider/runtime
work. Its dependencies are pure common, execution/runtime contract and
submission receipt data. No provider, core, graph, control-plane, preparer or
SQLite backend is imported by the module. The owner token is an internal
coordination identity and must not be exposed in operator output.

## Verification evidence

Focused tests cover strict flags, versions, identifiers, integer bounds,
digests, aware timestamps, Runtime agreement, mapping, nested immutability,
Python/JSON/schema validation, normalized hashing, retained-field hash changes,
and rejection of digest-field injection. They also create a real accepted
preparation result and validate its receipt, digests, revision, snapshot and
root without executing a graph. A subprocess verifies import/construction
without filesystem/clock calls and checks that core, providers, control plane,
executable Runtime and SQLite backends are not loaded.

This remains an intent data contract only. Durable intent/observation behavior
and journal integration require their separate accepted decisions.

Acceptance evidence: 6 focused and 1109 final-source full-suite tests (332.16 s),
locked sync, Ruff lint/format, both mypy modes (91 files), wheel/sdist and a
source-external installed-wheel genuine preparation/intent smoke at selected
revisions 1/2 with 47 applicable exact runtime pins passed. Prior 196 exports/
83 public schemas, ASCII/local-link/diff and independent shared-contract checks
passed. The smoke independently recomputed the canonical digest and verified
round-trip, mapping and injected-hash refusal, without Task or graph execution.

The separate [immutable retention backend](DISPATCH_INTENT_STORAGE.md) is now
independently accepted. It preserves complete original claims and receipts;
observations, integration and execution remain separately gated.
