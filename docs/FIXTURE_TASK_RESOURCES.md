# Existing fixture Task resources

The accepted [e4c3a protocol](FIXTURE_TASK_RESOURCES_PROTOCOL.md) defines the
fixed files, preflight order, lifetime, error contract and required evidence for
this implementation. It is the first gate of the
[e4c3 integration sequence](FIXTURE_DISPATCH_INTEGRATION_SEQUENCE.md).

`runtime.fixture_task_resources` composes the five existing per-Task business
SQLite stores under a live `PreparedFixtureTask` after explicit
`fixture_test_only=True` opt-in. It adds no package-level export, database
format, setup command, Runtime owner, dispatch, Task transition, report or
recovery authority.

```python
from agent_harness.runtime.fixture_task_resources import open_existing_fixture_task_resources

with preparer.prepare(submission_id) as prepared:
    resources = open_existing_fixture_task_resources(prepared, fixture_test_only=True)
    # audit_fixture_dispatch_observation(..., tasks=resources.tasks, runs=resources.runs,
    #                                    invocations=resources.invocations, ...)
    resources.validate()
```

The caller retains the preparation context through every composed read and
calls `validate()` after them. The handle is an in-process, context-scoped
bundle of references (`state_directory`, `configuration`, `runs`, `invocations`,
`content`, `tasks`), not a data contract, lease or closable context. Every
property and `validate()` refuses after the preparation context exits and
otherwise re-runs the accepted preparation validator first, so an earlier
preparation refusal of root, configuration or lease drift propagates unchanged.

Gate order before any filesystem access: strict boolean flag, exact
`PreparedFixtureTask` type, warning-suppressed JSON revalidation of the escaped
result and spec with pin equality (status, scope, digest, Project revision,
snapshot), platform support, closed-handle check and `prepared.validate()`. No
clock is sampled and no lock is acquired; the only `flock` activity is the
revalidation of the already held preparation lease.

Only `configuration.sqlite`, `execution.sqlite`, `invocations.sqlite`,
`artifacts.sqlite` and `tasks.sqlite` are touched. The graph checkpoint files
(`graph.sqlite`, `task_graph.sqlite`) are never opened and no
`OfflineRunDriver` is built. Before any backend constructor, the factory checks
the canonical owned root, every required file (existing, regular, single-link,
owned, no group/other write bit, distinct identity), every present
`-journal`/`-wal`/`-shm` companion (same metadata rules, never symlinks, never
created, removed or adopted) and all five 100-byte headers (magic, application
id, user version) using the accepted e4c1 header reader with `O_NOFOLLOW`. A
missing file is `FixtureTaskResourceMissing`; unsafe metadata is
`FixtureTaskResourcePathError`; an empty, truncated or foreign header is the
existing `UnsupportedStorageFormat`. Constructors then run in dependency order
with 0.05 second timeouts and their own complete schema, metadata and history
validation. Constructor and preparation errors are not caught.

After capture, `validate()` treats any disappearance or replacement of the root
or a primary file (including replacement by a symlink or directory) as
`FixtureTaskResourceConflict`, never as permission to create or adopt. A safe
mode regression is a `PathError`. Companions are sampled, not pinned: normal
SQLite companion turnover and in-place history appends keep the handle valid.

New error messages are fixed strings with no paths, model dumps or backend
diagnostics. The e4c1 module is unchanged; only its private header, mode and
identity helpers are reused, with local root, file and companion checks.

Focused check: `uv run --locked pytest -q tests/unit/test_fixture_task_resources.py`.

Acceptance: independently accepted on 2026-10-28 after filesystem, lifetime
and composition review. Review found only an untested canonical-root check;
a test-only follow-up now covers symlinked-parent and `..` roots and kills the
corresponding mutant. Final focused run: 137 tests; the full-suite evidence
below predates that test-only addition.

Evidence on frozen source and tests:

- 136 focused tests (about 57 seconds) and 1507 full-suite tests (475.13
  seconds) passed; locked sync, Ruff lint/format, standard and clean mypy over
  112 files, and wheel/sdist build passed.
- Real prepared and bound Tasks at selected Project revisions 1 and 2, actual
  runner closure and the retained report audited through
  `audit_fixture_dispatch_observation` with this handle's tasks, runs and
  invocations ports (`JOURNAL_CLOSURE`). The factory and audit are shown to
  add no provider call, no graph/checkpoint open, no `OfflineRunDriver`, no new
  lock acquisition and no byte change in the Task directory.
- Preflight tests cover each missing, empty, truncated and foreign slot, a
  valid earlier slot with an invalid later slot (no constructor ran, nothing
  created), wrong header version/application id, an unrelated SQLite database,
  malformed schema and metadata after a correct header (backend error
  propagates), unsafe type/mode/hard-link/owner for every file and companion
  kind, unsafe or non-canonical roots, and sanitized OS errors with closed
  descriptors.
- Lifetime tests cover primary and root replacement/disappearance (conflict),
  replacement during construction, preparation-validator precedence, refusal
  after context exit, and real preparation lease contention and release.
- A held SQLite write lock on each file yields a bounded, sanitized
  `StorageUnavailable`.
- Mutation probes (skipping the companion check, the header check, identity
  comparison, the live-handle check, or reporting missing instead of conflict)
  each made the focused tests fail.
- A source-external installed-wheel smoke (fresh venv outside the source tree,
  47 of 47 applicable exact locked runtime pins matched; one emscripten-only
  pin is not applicable) ran real preparation, runner closure, this factory and
  the observation audit at Project revisions 1 and 2, plus a missing-slot and a
  foreign-slot refusal. The smoke uses copied development helpers.
- The 52 baseline `.py` source files, 203 package exports and 85 public schema
  exposures are unchanged; `pyproject.toml` and `uv.lock` are unchanged.

Limits: the metadata preflight does not make SQLite byte-level read-only (its
existing transactions and hot-journal recovery remain), gives no hard real-time
IO bound, and cannot eliminate a hostile same-UID namespace race between
validation and backend open. The handle gives no cross-store atomicity, does not
renew the preparation context, and does not prove that a Task or report matches
the caller's intent; that is the separate observation audit. Raw store objects
that escape the handle are trusted in-process references. The e4c3b visit,
e4c3c installed owner and drain, and e4d acceptance remain separate and open.
