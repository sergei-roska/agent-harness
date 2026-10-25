# M1-05e3b fixture configuration preparation protocol

Status: independently accepted e3b decision on 2026-10-25; the
[configuration-only implementation](FIXTURE_TASK_PREPARATION.md) is independently accepted. Accepted e1, e2 and [e3a](FIXTURE_SUBMISSION_SERVICE.md) are
prerequisites. This protocol grants no dispatch authority.

## Scope and explicit API

Prepare only the selected fixture's configuration history in an owned derived
Task-state directory. Read a retained catalog request, revalidate the complete
FixtureTaskSpec and exact source history, bind the directory, then copy immutable
Project revisions 1..N and the selected snapshot through ConfigurationStore.
No Task, Run, invocation, artifact, graph, provider, owner process or operator
command is created or advanced. Preparation never grants dispatch authority.

Implement a separate control_plane/fixture_preparation.py. Do not change accepted
models, stores, facade, Runtime modes, lock implementation, runner or dependencies.
Use FixtureTaskPreparer(state_root: Path, runtime_id: str,
configuration: ConfigurationStore). Constructor is lazy: validate/pin the explicit
existing canonical absolute current-UID root with no group/other write bits;
open no file, lock or source store. No root discovery or native configuration.

prepare(submission_id) returns a synchronous context manager. Its entry prepares
configuration and yields a PreparedFixtureTask handle with result, spec,
state_directory and validate(). The handle retains a per-Task LocalOwnerLock
until context exit, including across caller awaits/offloaded work. It contains
no adapter and invokes no callback. The caller must join all work before exit.
Exit releases resources, never removes a lock file. A closed handle's validate()
raises FixturePreparationInvalidInput. A saved Path or result is not a lease.

result is a frozen schema-v1 FixturePreparationResult with receipt:
FixtureSubmissionReceipt, status: Literal[CONFIGURATION_PREPARED],
spec_sha256/history_sha256: strict lowercase SHA-256, prepared_project_revision:
strict int 1..64, snapshot_id: OpaqueId and relative_task_root: strict string
equal to the mapping derived from the receipt below. Do not serialize the lease,
absolute path or full spec into that result. This is a fresh configuration
observation, not a durable receipt, Task state or execution eligibility proof.

## Retained inputs, source and bounds

Validate strict submission ID before IO. The fixed submissions.sqlite must
already exist as a safe regular current-UID file under state_root. Pin and
revalidate its device/inode before each catalog boundary; do not explicitly
provision it or register requests. Use e2 exact get_submission with its format,
Runtime and selected-row validation. Missing catalog/ID raises
FixturePreparationMissing. An existing safe empty file may be initialized by
the unchanged backend; it still has no request and creates no Task directory.

Revalidate the stored envelope/receipt through warning-free dump/validation and
the e3a full-spec canonical/scope/digest boundary. Never infer that direct e2
data previously passed e3a. Observe UTC once for this preparation and require
requested_at and the runner's attach/evaluation/report/output times not to be
future. Unlike exact e3a receipt acknowledgment, preparation always rechecks
source/time prerequisites, including on re-entry; failure preserves prior facts.

Require selected Project revision N <= 64 before history reads. Read exactly
Project revisions 1..N and the scoped selected snapshot from the explicit source,
with no list_projects, latest-head selection or source writes. Revalidate every
returned model, exact Project ID/revision, selected Project == spec.project and
snapshot == spec.snapshot. Missing/malformed/unequal facts fail before Task-root
creation. Each canonical Project JSON is at most 1 MiB, and all Project JSON
plus selected snapshot canonical bytes total at most 16 MiB. Compute all bounds
and retain the validated complete preparation input before target writes.
Canonical JSON uses sorted keys, compact separators, ASCII escaping,
allow_nan=False and warning-free model dumps.

history_sha256 is SHA-256 of canonical ASCII JSON for the ordered array of full
validated Project JSON objects for revisions 1..N. Selected snapshot identity is
already pinned by the full spec digest and exact source comparison. Copy no old
snapshots, Roles, profiles, CLI homes, credentials or runtime databases. No
revision is renumbered. Source and target stores remain separate transactions.
Legacy exact configuration reads can materialize a large corrupt payload before
the preparation byte check; do not claim bounded legacy IO or malicious-input
memory isolation. This includes source reads and target-prefix preflight.
The operation bounds history count and new copied content.

## Fixed mapping, paths and resource ownership

Map exactly state_root/fixture-tasks-v1/<key>, where key is SHA-256 of canonical
ASCII JSON with exactly mapping_version: 1, runtime_id, project_id and task_id.
No Run/submission-specific alias may bypass e2's one-Run-per-Task rule. Caller
paths in a spec are never used for state placement. Reject mapping/identity
conflicts; never invent a suffix or select another directory.

Only after all input/source checks, provision absent fixture-tasks-v1 and key
directories with mkdir mode 0700, without parents=True or chmod. On a concurrent
FileExistsError validate the winner. Require canonical non-symlink directories,
current UID and safe write bits. Pin state_root, parent and Task-root device/inode
identities and recheck the full chain before writes and handle validation. Cache
previously observed parent/Task identities per preparer so replacement is not
silently adopted on later calls. Refuse disappearing, replaced or unsafe paths.

Acquire the accepted LocalOwnerLock(Task_root), which uses the fixed child
runtime-owner.lock, then the existing fixture runner lock
.agent-harness-fixture-task.lock through its unchanged lock helper. Prevalidate
both named lock files as safe regular files; pin/recheck their identities. The
second lock serializes with the already implemented standalone runner, which
does not acquire the new per-Task lease. During configuration work hold both;
release the runner lock before yielding the handle, retaining LocalOwnerLock.
Thus a future caller can run the unchanged runner, which reacquires its own
lock, without self-deadlocking. Do not recursively reacquire LocalOwnerLock.

The future e4 order must be global Runtime lease -> this per-Task preparation
context -> runner lock -> bridge lock. e3b never acquires global Runtime authority
or reads/changes EMPTY_OWNER_ONLY commands/mode/generation. LocalOwnerLock at a
derived Task root is a resource mutex, not a Runtime owner. e4 must separately
define generation checks, actual dispatch/recovery and draining all writes
before releasing these leases; no context/result supplies those permissions.

Bound directory enumeration to 34 entries including a sentinel. Allowed names
are the two above locks, .agent-harness-offline-run.lock, fixture-submission.json,
.fixture-submission.pending, and these seven SQLite basenames:
configuration.sqlite, execution.sqlite, invocations.sqlite, graph.sqlite,
tasks.sqlite, artifacts.sqlite, task_graph.sqlite, plus each basename's -journal,
-wal and -shm companions. Unexpected names or excess entries conflict. Every
selected entry must have safe regular-file metadata; directories/symlinks/unsafe
UID or write bits fail without adoption. Never delete unknown data. Existing
execution-bearing names are observed only as presence, not decoded or accepted.

## Durable binding and partial-root recovery

fixture-submission.json is an immutable binding intent, published before any
configuration write. Exact canonical ASCII bytes, at most 4096, contain:
format_id: agent-harness-fixture-preparation, format_version: 1, runtime_id,
submission_id, scope, request_sha256, spec_sha256, project_revision, snapshot_id
and history_sha256. The complete expected value is derived from freshly checked
retained inputs/source; require exact bytes, not hash-only equality. It is not a
completion marker, signature or new database format.

Publish under both locks using a fixed .fixture-submission.pending file opened
with O_CREAT | O_EXCL | O_RDWR | O_CLOEXEC | O_NOFOLLOW and mode 0600. Write all
expected bytes with a bounded progress loop, fsync/close, then os.link the complete
pending file to the absent final name without replacement. Fsync the directory
where supported by the selected Linux implementation. Validate final identity
and exact bytes before removing the owned pending name. No final file is opened
for writing. If final already exists, require its safe metadata and exact bytes.

On explicit re-entry after a crash, an absent final plus a safe pending file of
size <= expected length may be resumed only if its bounded bytes are an exact
prefix of expected, its device/inode is stable and link count is one. Append
the remaining expected suffix, fsync and publish. Any changed prefix conflicts;
never truncate/replace it. With a valid final, remove a leftover pending name
only when it names that same final inode; any different pending inode conflicts.
Validate identities immediately before unlinking that owned temporary name.
The final binding is retained permanently. A final
inode may have two links only while the matching pending hard link exists.
Other files written by preparation require one link. No hostile same-UID race
or hardware power-loss durability is promised; actual process crashes are tested.

No binding and no configuration file is a recoverable empty/lock-only root.
A matching pending prefix can complete the binding. A configuration or other
execution-bearing file without the final binding conflicts; never adopt it as
an incomplete preparation. Once final exists, altered/missing binding with such
files fails closed without automatic repair or a different root mapping.

## Ordered configuration projection and re-entry

With valid binding and both locks held, safely provision an absent
configuration.sqlite exclusively with mode 0600, then open the unchanged
SQLiteConfigurationStore(timeout=0.05). Validate type/UID/mode, one link and
pinned identity before every backend boundary. Foreign content is refused;
an owned empty file/SQLite hot-journal recovery follows the existing backend.

Preflight the target completely before a missing revision is written: read its
selected Project head and every exact revision 1..N, and selected snapshot.
Head must be absent or <= N. Existing records must form exactly the head prefix
1..head and equal freshly checked source; rows above the claimed head among
1..N conflict. Existing selected snapshot must exactly equal spec.snapshot.
No unbounded list or arbitrary SQL is added. Unselected Project/snapshot rows
are not claimed validated or absent by these exact reads.

If any execution-bearing basename/companion other than configuration.sqlite
and its own -journal/-wal/-shm companions exists,
require the entire expected Project prefix and snapshot already complete and
equal, then make no configuration writes. An incomplete target in that case
conflicts and remains available for future e4 reconciliation. Preparation
never repairs Task/Run/graph state or infers its outcome from file presence.

Otherwise save missing revisions in order using existing CAS: None for revision
1, then previous revision, and finally save the selected snapshot. Each is its
own atomic commit. Revalidate lease, path chain, binding and configuration file
before each write. A crash leaves a truthful matching prefix; exact re-entry
continues after checking all retained facts. Never copy a database file, mutate
an existing revision, repair a conflicting record or fabricate rollback/Task
state. After all writes re-read head, full expected prefix and snapshot, then
validate paths/binding/leases before releasing the runner lock and yielding.

handle.validate() requires its still-held Task lease and pinned path/lock,
manifest and configuration-file identities. It does not reread Task state or
grant live authorization. The result describes configuration as observed at
entry; future dispatch must revalidate its own source/live restrictions and
state. Context exit cannot cancel or join work the caller has failed to drain.

## Errors, implementation and evidence

Use FixturePreparationError with InvalidInput, Missing, Conflict, PathError and
Busy subtypes with that full prefix. Source/catalog/target StorageError subtypes
pass through unchanged; reuse typed e3a structural/source failures unchanged.
Map lock contention to Busy, path/identity/metadata failures to PathError and
other resource IO failures to StorageUnavailable. Fixed sanitized messages and
original causes; no payload/SQL/warning output. No implicit retry, polling,
expiry extension, Task status or hard real-time deadline is introduced.

After decision acceptance, worker owns one new preparation module, focused tests
and a child-process recovery helper, plus an implementation reference. Lead owns
Git/status/design docs. Prior modules, models, exports/formats and dependency
behavior remain unchanged. New result/handle are direct module exports only.

Required evidence: selected revisions 1 and >1 with real source/target stores;
all retained/full-spec/time/source/history bounds and gaps before Task writes;
direct e2 envelopes rechecked; exact complete and partial-prefix re-entry;
Project/snapshot conflict before additional target writes; no execution-bearing
state creation; independent Task/Project/Runtime mapping and changed binding
refusal; safe UID/mode/type/identity/umask and replacement checks; real two-process
same-Task contention and different-Task preparation; current runner-lock
contention; leases held across an awaited/offloaded body and released on exception;
no self-deadlock when the runner lock is reacquired in that body, without running
the graph; busy/foreign/corrupt target and capacity failures; actual child exits
before/after binding publication, each configuration commit and final verification,
including incomplete pending writes and leftover hard links. Recovered results
must preserve exact catalog originals, binding and config, without Task/provider
or source writes. A complete target with unrelated execution files grants no
Task outcome or dispatch eligibility, and an incomplete one is not repaired.

Run focused tests, locked sync, Ruff lint/format, both mypy modes, full pytest,
wheel/sdist, source-external exact-lock real-history preparation/reopen/lease
smoke, prior-schema/export preservation, ASCII/link/diff and independent risk
acceptance. This protocol-only slice requires structural checks and independent
decision review, and proves no application behavior. e4/e5 remain gated.

Independent decision review approved the API, source/history bounds, retained
child-lease/runner-lock handoff, binding recovery and target preflight. A
disposable probe of the existing lock helpers acquired, released and reacquired
the runner lock while retaining LocalOwnerLock; this is foundation evidence,
not a preparation implementation test. Both source and target legacy exact-read
limits remain explicit. ASCII/local-link/diff checks passed; no new application
behavior is claimed by this protocol-only slice.
