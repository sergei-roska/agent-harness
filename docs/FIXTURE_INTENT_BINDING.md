# Fixture intent binding

Status: implemented synchronous context over the accepted fixture preparation,
intent retention and historical Runtime control stores. This is not dispatch
authority, a Runtime lock, a Task or Run write, or proof of an external effect.

`agent_harness.control_plane.fixture_dispatch_binding` provides
`FixtureDispatchBinder` and `BoundFixtureDispatchIntent` directly. Construction
uses caller-supplied `FixtureTaskPreparer`, `SQLiteRuntimeControlStore` and
intent-store port and performs no store access. `bind(intent,
fixture_test_only=True)` validates the complete intent before I/O, requires the
explicit `FIXTURE_DISPATCH` mode, checks both retained intent indexes and the
exact original historical owner/START facts, then enters the existing
configuration-only preparation context.

Before retaining the intent, the binder validates the live prepared result and
complete fixture spec against the original receipt, digests, selected Project
revision, snapshot, Task/Run scope and relative root. It then registers or
replays the unchanged immutable intent, repeats preparation and historical
control checks, and yields a context-scoped handle. The child preparation lease
is held until context exit. Handle properties and `validate()` refuse after
exit; while open, `validate()` checks the retained preparation, both original
intent indexes and the same historical facts without re-preparing or reading
source history again.

Malformed new inputs and malformed data returned by supplied ports produce
fixed binding errors. Existing storage and preparation errors pass through.
An active body exception remains primary if preparation lease release also
fails, and a cleanup failure during normal exit is propagated. Re-entry uses
the existing receipt and never creates replacement identities. Failure after
configuration preparation or intent commit preserves those facts.

The historical control observation proves only retained data. It does not
prove OS lock ownership or that the selected generation was active globally.
Future execution still needs independent owner, current restriction, action
boundary and drain checks. The binder opens no runner, provider, Task, Run or
graph execution path.

## Acceptance

Independently accepted on 2026-10-25. 147 combined focused and 1235 frozen combined full-suite tests (425.43 s), locked sync, Ruff lint/format, both mypy modes (103 files), wheel/sdist, source-external real binding/replay/refusal/lease smoke at selected revisions 1/2 with 47 exact runtime pins, unchanged prior package exports/schemas and direct-module schemas, structural checks and independent risk acceptance passed.
The initial combined run had 1234 passes and one failure in the unchanged
empty-owner test helper: its readiness filename appeared before PID text was
written. The separately reviewed test-only repair writes a sibling file then
atomically replaces the readiness path; all 38 empty-owner tests and the final
combined suite passed. Product code and binder tests stayed frozen. No Task,
Run, graph, provider or fixture-owner execution is enabled by this context.
