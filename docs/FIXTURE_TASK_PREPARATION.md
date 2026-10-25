# Fixture Task preparation implementation reference

Status: independently accepted on 2026-10-25.

The implementation is `agent_harness.control_plane.fixture_preparation`. It
exposes `FixtureTaskPreparer`, `PreparedFixtureTask`, and a frozen
`FixturePreparationResult` directly from that module. This slice does not add
package-level exports or a command.

Construct a preparer with an existing canonical state root, one Runtime ID, and
an explicit configuration source. Call `prepare(submission_id)` as a synchronous
context manager. Preparation rechecks the retained e2 catalog record, full e3a
fixture spec, fresh Project revisions 1 through the selected revision, and the
selected snapshot before creating the mapped Task directory. Project history is
limited to 64 revisions, 1 MiB per canonical Project, and 16 MiB total.

Under the derived Task directory, preparation publishes an immutable binding
through `.fixture-submission.pending` and `fixture-submission.json`, then
projects missing configuration revisions and the selected snapshot with the
existing SQLite CAS APIs. Re-entry accepts only an exact retained binding and
target prefix. SQLite commits remain separate; a process exit can leave a
truthful prefix that a later call can continue. Unexpected files, unsafe paths,
changed identities, conflicting rows, or incomplete configuration beside
execution files fail closed.

The yielded handle keeps the per-Task `runtime-owner.lock` lease through the
context body. The existing fixture runner lock is released before yield so a
caller may enter the unchanged runner lock inside the body. `validate()` checks
the retained lease and pinned local identities, binding, and configuration file.
The frozen result identifies the retained receipt, selected revision, snapshot,
history digest, spec digest, and relative Task root.

This context copies configuration only. It does not create Task or Run records,
invoke a provider, touch graph checkpoints, acquire global Runtime ownership, or
grant dispatch authority. A later execution caller must establish its own
authorization and recovery rules and drain work before leaving this context.

## Failure and limits

Preparation errors use `FixturePreparationError` with InvalidInput, Missing,
Conflict, PathError, and Busy subtypes. Existing configuration-source, catalog,
and SQLite target `StorageError` subtypes pass through unchanged. New resource
I/O errors use fixed sanitized messages and retain the original exception as
their cause.

The new copy and directory enumeration are bounded. Existing exact source and
target store reads can materialize a legacy payload before the preparation byte
limit is checked; the implementation does not claim bounded legacy-store I/O
or malicious-input memory isolation. A target with execution files must already
have the accepted SQLite application ID and schema version before the writable
store is opened. An initialized target may still receive the unchanged SQLite
backend's hot-journal recovery while it is opened for preflight.

The implementation tests benign process exits, not hostile same-UID races or
hardware power-loss durability. It does not promise exactly-once effects or
global Runtime ownership.

## Verification status

Implementation verification passed: `uv run --locked pytest -q` reported 1035
passed on the unchanged implementation source, and the final expanded focused
suite reported 59 passed. Ruff lint and format checks and both standard and
non-incremental mypy checks passed. The final focused additions were tests only;
the full-suite run preceded those additions. Independent risk acceptance passed
on 2026-10-25. Wheel/sdist and a source-external installed-wheel smoke passed
with all 47 applicable exact runtime pins, selected revisions 1/2, unchanged
source/catalog facts, reopen, offloaded lease validation and runner-lock handoff.
All 196 prior exports and 83 public schemas remain unchanged.
