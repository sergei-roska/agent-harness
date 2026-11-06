# Existing fixture Task resource protocol

Status: independently accepted e4c3a decision on 2026-10-27, baseline develop
`66763d2`. The [implementation](FIXTURE_TASK_RESOURCES.md) is independently
accepted on 2026-10-28.
This is the first [e4c3 integration gate](FIXTURE_DISPATCH_INTEGRATION_SEQUENCE.md).
It adds no owner, dispatch, Task transition, report or recovery authority.

## API and scope

Add runtime/fixture_task_resources.py, direct-module exports only:

```python
open_existing_fixture_task_resources(
    prepared, *, fixture_test_only=False,
) -> FixtureTaskResources
```

Require fixture_test_only to be the actual boolean True and prepared to be an
actual PreparedFixtureTask before clocks, filesystem or backend access.
Revalidate its result and spec through warning-suppressed supported model
validation and reject malformed escaped values. Check the supported platform
before calling prepared.validate() or touching the filesystem. Require result
status CONFIGURATION_PREPARED, result.receipt.scope equal to spec.scope,
result.spec_sha256 equal to spec.digest, result.prepared_project_revision equal
to spec.project.config_revision, and result.snapshot_id equal to
spec.snapshot.snapshot_id. The normalized result validates history_sha256
syntax and mapping; the live accepted preparation context supplies the history
binding, without resampling source history here. No clock is sampled.
The actual live preparation handle supplies the directory and lease. A detached
result, serialized path or caller-selected state directory cannot substitute.

FixtureTaskResources is a context-scoped in-process handle, not a ContractModel,
new lease or independently closable context. It exposes read-only properties
state_directory, configuration, runs, invocations, content and tasks, plus
validate() -> None. Every property and validate() checks the retained prepared
handle and refuses after its context exits. The caller retains that context
through every composed read and performs a final validate() after the reads.
Escaped raw backend references are trusted in-process objects, not a sandbox.

The function never acquires or releases a Runtime, preparation, runner or bridge
lock. It does not prepare a Task, call a graph/adapter/clock/process, register a
report or invoke a Task mutation. The existing backends remain independently
supported. No existing file, package export, model, format or dependency changes.

## Fixed existing files

Only these five direct children of prepared.state_directory are opened:

| Filename | Concrete backend | application_id / user_version |
| --- | --- | --- |
| configuration.sqlite | SQLiteConfigurationStore | 1095254867 / 1 |
| execution.sqlite | SQLiteExecutionStore | 1096111173 / 1 |
| invocations.sqlite | SQLiteProviderInvocationStore | 1096111174 / 1 |
| artifacts.sqlite | SQLiteArtifactContentStore | 1096111176 / 1 |
| tasks.sqlite | SQLiteTaskStore | 1096111177 / 2 |

Do not construct OfflineRunDriver or open graph.sqlite/task_graph.sqlite.
These checkpoint files are separate authority and are unnecessary for exact
business-history/closure reads. Do not enumerate Task directories or import
native homes, repository instructions, credentials or caller filenames.

## All-file preflight before constructors

Use the accepted e4c1 safety discipline on the prepared directory and these
five files. Before any backend constructor, check every required file and every
present selected-file SQLite companion, and check all five 100-byte headers:

- Canonical existing directory, correct local UID, no group/other write bits;
  no symlink or non-directory root. Retain its device/inode identity.
- Required entries are existing regular single-link files with correct UID,
  no group/other write bits, and distinct device/inode identities. Missing,
  zero-length and foreign-format files are refused without initialization.
- Header reads use O_NOFOLLOW/O_CLOEXEC, bounded exact reads, descriptor/path
  identity checks and SQLite magic/application_id/user_version validation.
  Unsupported platform checks precede filesystem access.
- For each selected filename, optional -journal/-wal/-shm entries must be owned
  regular single-link files with safe write bits, never symlinks. Do not create,
  delete, recover manually or adopt a companion. SQLite's existing supported
  backend behavior remains separate from this metadata preflight.

Reuse parameterized existing safety helpers where appropriate without changing
the global Runtime factory's behavior. Helpers tied to its global filename list
cannot be reused as if they covered these per-Task filenames. New helper errors
must map to the Task resource error family below with fixed sanitized messages.

Only after the complete preflight, construct configuration, runs(configuration),
invocations(runs), content, then tasks(configuration, runs,
invocation_history=invocations, content_store=content). Set all accepted backend
SQLite timeouts explicitly to 0.05 seconds. Backends retain their complete
existing schema/metadata/history validation; a header match alone is not enough.
Revalidate the complete prepared context, root and selected file identities
after construction before returning. Do not catch constructor failures and try
another root, backend, empty file or repair path.

All-file preflight prevents ordinary constructor adoption of absent/empty
resources. It does not promise byte-level read-only behavior for SQLite's
existing transactions or hot-journal recovery, hard real-time IO bounds, or
elimination of a hostile same-UID namespace race between validation and backend
open. No logical record write or explicit provisioning is performed by this
factory. Existing backend errors and those limits remain honest.

## Lifetime and validation

Retain the exact prepared handle, canonical directory and five primary file
identities. validate() first checks the live prepared context, then rechecks
root/file safety, exact retained identities and all five headers/companions.
Disappearance or replacement detected by this handle after initial capture is
Conflict, never permission to create or adopt a replacement. The existing
preparation validator may refuse root/configuration/lease drift first with its
accepted error; that earlier refusal takes precedence and propagates unchanged. Companion presence and identity are sampled,
not pinned across ordinary SQLite activity. Schema/history validation remains
the responsibility of each backend's existing operation.

The handle is valid only during its retained preparation context. It does not
renew that context, resample source history, supply cross-store atomicity or
prove that a Task/Run/report matches the caller's intent. Call the accepted
observation audit with the exact BoundFixtureDispatchIntent and the handle's
tasks/runs/invocations ports for that separate semantic check. The Task backend
receives content and invocation history so its own closure verification remains
active. No cached terminal flag or file-existence shortcut replaces those reads.

## Errors and compatibility

Add FixtureTaskResourceError, FixtureTaskResourceInvalidInput,
FixtureTaskResourceMissing, FixtureTaskResourcePathError and
FixtureTaskResourceConflict. For this factory's own checks, initial absence is
Missing; unsafe root/file or
companion metadata is PathError; unsupported header/format is the existing
UnsupportedStorageFormat; captured identity drift is Conflict. Invalid flag,
handle type or malformed detached model data is InvalidInput. A closed prepared
handle is InvalidInput. Other accepted preparation errors and StorageError
subclasses propagate unchanged with their sanitized messages, including an
earlier preparation refusal of an unsafe or missing root/configuration/lease. Do not include
paths, model dumps, owner tokens or diagnostics in new normal messages.

No public package exports or prior schemas change. The new handle is not a
data contract. Existing global fixture resource, owner, runner, preparation,
binding, audit and store behavior remains unchanged. Importing their classes
does not authorize invoking their execution methods.

## Required implementation evidence

- Real prepared/bound Tasks at selected Project revisions 1 and 2; actual runner
  closure and retained report audited with these concrete ports. Factory and
  audit introduce no graph/provider call or logical record write.
- All-file preflight before every constructor: each missing/empty/foreign slot,
  a valid earlier slot plus an invalid later slot, malformed metadata/schema
  after a correct header, unsafe UID/mode/type/hard-link/companion cases, and
  no provisioning, repair, checkpoint open or lower-lock acquisition.
- Root and every selected file replacement/disappearance, malformed escaped
  result/spec, strict gates before IO, open/validate/property refusal after
  context exit, and actual preparation lease contention/release evidence.
- BUSY/lock errors remain bounded/sanitized with existing classifications;
  normal in-place SQLite history appends remain valid while primary identities
  stay fixed. Test actual composed closure verification, not fabricated ports.
- Focused/frozen full tests, locked sync/Ruff, standard and clean mypy,
  wheel/sdist, source-external exact-lock real preparation/closure/audit smoke,
  prior schema/export/source/format preservation, structural checks and
  independent filesystem/lifetime/composition acceptance.

This protocol-only batch needs structural/source and independent decision
review. It claims no resource implementation or new application test.
The e4c3b visit, e4c3c installed owner/drain and e4d acceptance remain separate.

Independent decision review accepted the exact API, all-file preflight,
constructor wiring, retained context/identity checks and preparation-error
precedence. Actual source APIs and header values, ASCII/local links/diff and
unchanged source/tests/lock/toolchain passed verification. Only e4c3a
implementation may now be assigned; no future visit or owner API is approved.
