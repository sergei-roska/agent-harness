# Fixture Runtime resource binding

Status: independently accepted e4c1 decision on 2026-10-26; its
[factory implementation](FIXTURE_RUNTIME_RESOURCES.md) is subsequently independently
accepted without owner or dispatch authority. Baseline develop
`89b33e4` has accepted e4b3 data integration and F05 whole-run cancellation
draining. This first e4c slice fixes resource paths before owner/process/dispatch
implementation. It creates no Runtime ownership or execution authority.

## Delivery boundary

Refine e4c into e4c1 fixed existing-resource binding, e4c2 fixture-owner process
and current-control lifecycle, and e4c3 serialized dispatch/live action checks
with complete drain and conservative recovery. Each needs its own concrete
protocol and independent acceptance. e4d still owns whole-path Runtime
acceptance. The accepted EMPTY_OWNER_ONLY controller/recovery remains unchanged.

e4c1 opens already provisioned, valid Harness databases only. It does not
provision, initialize, migrate, repair, rename or copy them. Existing backend
constructors remain supported independently, including their explicit fixture
setup use. There is no new command, launch path, model, format or dependency.

## API and fixed layout

Add runtime/fixture_resources.py, direct-module exports only:

```python
open_fixture_runtime_resources(
    state_root, runtime_id, *, fixture_test_only=False,
) -> FixtureRuntimeResources
```

`FixtureRuntimeResources` exposes read-only properties `state_root`, `runtime_id`,
`configuration`, `control`, `submissions`, `intents`, `observations`, `preparer`
and `binder`, plus `validate() -> None`. It is an in-process handle, not a
ContractModel, JSON document, persistent snapshot or closable lease. Its stores
open their ordinary connections per operation. It samples no clock and acquires
no owner, preparation, runner or graph lock.

| Fixed child of state_root | Backend | Existing application_id / user_version |
| --- | --- | --- |
| configuration.sqlite | SQLiteConfigurationStore | 1095254867 / 1 |
| runtime-control.sqlite | SQLiteRuntimeControlStore, explicit FIXTURE_DISPATCH | 1096111179 / 1 |
| submissions.sqlite | SQLiteFixtureSubmissionStore | 1096111180 / 1 |
| dispatch-intents.sqlite | SQLiteFixtureDispatchIntentStore | 1096111181 / 1 |
| dispatch-observations.sqlite | SQLiteFixtureDispatchObservationStore | 1096111182 / 1 |

Configuration comes only from this fixed source file. Construct the accepted
FixtureTaskPreparer with this root/runtime/configuration object and the accepted
FixtureDispatchBinder with that preparer and these exact control/intent objects.
Do not accept an injected store, source path, filename, clock, executable or
environment. Expose the actual concrete backends, not authorization wrappers or
claims that an arbitrary caller-supplied port shares a root.

Existing alternate standalone intent/observation filenames are not adopted or
searched. This new composition has no migration promise. Its fixed files must
be explicitly provisioned through existing accepted backends before use. A
missing source or journal fails without creating it.

## Ordered validation and opening

1. Before IO require the boolean True fixture flag, a pathlib.Path and strict
   OpaqueId runtime_id. Require local Linux and supported O_NOFOLLOW/O_CLOEXEC
   safe-open primitives; unsupported input/platform is InvalidInput.
2. Require an existing canonical absolute non-symlink directory, current UID
   ownership and no group/other write bits, consistent with accepted local
   root policy. Resolving the supplied path must not change it. Retain its
   device/inode and recheck that identity through construction and validate().
3. Preflight all five required files before constructing any backend. Each
   must exist, be a regular non-symlink current-UID file, have no group/other
   write bits and exactly one hard link. Their device/inode pairs must be
   distinct. Record identities. No missing or empty database is initialized.
4. For every present -journal/-wal/-shm companion of those fixed names, require
   a non-symlink regular current-UID safe-mode file with one hard link. Companion
   appearance/disappearance is allowed between operations; it is not a durable
   identity pin. No unrelated root entry is discovered or opened.
5. Safely open each required database read-only with no symlink following,
   compare fstat/lstat identity, read exactly the bounded 100-byte SQLite header,
   and require SQLite magic plus the application's existing application_id and
   user_version above. Check named identity again after close. Use existing
   format constants where available; reserve no new format ID. This prevents
   constructors from adopting empty or foreign uninitialized SQLite files.
   Header checks do not replace full backend validation or prove payload truth.
   The [SQLite header specification](https://sqlite.org/fileformat.html#the_database_header)
   places the four-byte big-endian user_version at offset 60 and application_id
   at offset 68.
6. Construct explicit fixture-mode control first, then configuration, catalog,
   intent and observation stores at the fixed paths with internal timeout 0.05 s.
   Their accepted constructors validate complete existing formats/Runtime/mode.
   Then construct the preparer/binder without calling prepare/bind. If any
   step fails, return no handle. Backend errors propagate; do not repair or
   retry. Ordinary constructor transactions/connection IO remain unchanged.
7. Before return, validate root and all fixed file identities/safety/headers
   again, validate present companions, and perform control.get_head() to use
   its accepted Runtime/mode/integrity guard. `validate()` repeats these same
   checks against retained primary identities. In-place valid appends are
   allowed; replacing a root or primary file refuses even with identical bytes.
   Do not pin mtime, size, head revision, companion inode or configuration head.

Read handles are closed on every path. There is no long-lived descriptor,
cleanup deletion or retained filesystem lease. Existing backend constructors
can take transactions and normal SQLite connection recovery; this is not a
zero-IO or a hostile-filesystem sandbox claim. No logical data mutation,
schema initialization or format adoption is authorized by this factory.

## Errors, trust and authority

FixtureRuntimeResourceError base; FixtureRuntimeResourceInvalidInput,
FixtureRuntimeResourceMissing, FixtureRuntimeResourcePathError and
FixtureRuntimeResourceConflict subclasses. Missing required files use Missing;
unsafe paths/metadata use PathError; retained root/file identity changes use
Conflict. Wrong SQLite header identity/version uses existing
UnsupportedStorageFormat. Existing StorageError/preparation/binding errors
propagate unchanged. New errors have fixed sanitized messages with causes;
never print paths, backend diagnostics or model/serializer warnings.

Root/path checks are point-in-time checks in the accepted trusted local
same-UID process boundary. They neither make five stores atomic nor protect
against hostile Python or concurrent malicious same-UID namespace replacement.
The handle does not revoke raw stores already obtained by a caller. Future
owner code must retain real Runtime ownership, call validate() at its own
boundaries and separately recheck current control/restrictions before effects.
It must keep preparation/runner/bridge work drained before releasing ownership.

The factory calls no catalog registration, preparation, intent retention,
observation registration/audit, runner, adapter, evaluator, coordinator,
process observer, controller or native-home discovery. It creates no Task,
Run, execution database, child directory, lock or report. It does not authenticate
source configuration, settle an intent or enable fixture dispatch.

## Required implementation evidence

Real accepted preprovisioned databases and existing submission/preparation/
binding/report interoperability at selected source revisions 1 and 2; concrete
fixed-path object wiring and repeated equal reads; no caller-supplied alternate
source/port/filename. Strict gates before IO, missing-each-file refusal with no
new file, zero/truncated/uninitialized/foreign/versioned headers refused before
constructor adoption, actual EMPTY_OWNER_ONLY and wrong-Runtime refusal.

Symlink ancestor/file/companion, unsafe owner/mode, hard-link alias, nonregular
file, checkpointed root/primary replacement during opening and after return, harmless new
valid revisions and companion turnover; safe descriptor closure and sanitized
OS/format/storage errors. Validate rejects changed primary identities without
reading another scope. Quiescent files/rows remain unchanged, including refused
opens; test permitted connection IO honestly. Concurrent opens use existing
bounded storage failure semantics and never initialize or mutate data.

Forbid registration/preparation/bind/runner/provider/Task/Run/process/clock
callbacks during open/validate. Prove no execution files or owner lock appear.
Run focused/full tests, locked sync/Ruff/both mypy modes, wheel/sdist,
source-external exact-lock real fixed-root open/validate/refusal/interoperability
smoke, previous schema/export/format preservation, ASCII/local-link/diff checks
and independent filesystem/composition review. A protocol decision needs only
source/structural review and claims no new application behavior.
