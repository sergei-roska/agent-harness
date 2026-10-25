# Fixture Runtime mode boundary

Status: independently accepted standalone M1-05e4a backend boundary on 2026-10-25. This does not add a
fixture process, controller, dispatch journal, Task consumer or execution
permission.

`SQLiteRuntimeControlStore(path, runtime_id)` keeps the default
`EMPTY_OWNER_ONLY` mode. Callers may explicitly pass the keyword-only
`mode="FIXTURE_DISPATCH"` to create or reopen the same journal format with a
different immutable identity. The selected mode is available from the
read-only `store.mode` property. Invalid mode values fail before path access
or clock use.

Both modes use application ID `1096111179`, schema version 1, the existing
tables and indexes, and exactly four metadata entries. Opening an existing
journal requires the expected Runtime ID and mode. Cross-mode construction,
malformed metadata and foreign identities fail closed without adopting or
repairing the file. There is no migration, inference or fallback.

Each read validates the complete format header and bounded metadata identity in its SQLite read
transaction. Each write validates it after acquiring `BEGIN IMMEDIATE` and
before replay lookup, clock sampling, CAS or mutation. This prevents an
already-open instance from continuing after the journal's Runtime ID or mode
has changed while retaining the same SQLite application and schema versions.

The journal continues to persist typed caller claims and derive immutable
records. Fixture mode does not verify a process, lease, Task, effect,
authorization, readiness or safe cleanup. Existing `EmptyOwnerController`
callers use the default mode and refuse fixture-mode files before starting a
process or registering a command. Future fixture dispatch and recovery require
separate acceptance of e4b, e4c and e4d in the
[mode protocol](FIXTURE_RUNTIME_MODE_PROTOCOL.md).

Focused implementation checks:

```sh
uv run --locked pytest -q tests/unit/test_sqlite_runtime_modes.py tests/unit/test_sqlite_runtime_control.py
```

Acceptance evidence: 52 new mode tests, 159 combined control/mode/format/capacity/
empty-owner tests and 1103 final-source full-suite tests (335.54 s) passed.
Locked sync, Ruff lint/format, both mypy modes (89 files), wheel/sdist, a
source-external installed-wheel lifecycle/reopen/original-replay and cross-mode/
cached/empty-controller refusal smoke with all 47 applicable exact runtime
pins, unchanged 196 prior exports/83 public schemas, ASCII/local-link/diff
checks and independent risk acceptance passed. Real initialization/mutation
commit exits and concurrent same/different-mode initializers are covered.
