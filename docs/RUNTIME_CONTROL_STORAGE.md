# Runtime control storage

Status: independently accepted standalone M1-05b SQLite implementation, source
commit `40665d0`. This is not an owner process or an execution integration.

The [e4a mode extension](FIXTURE_RUNTIME_MODE.md) is independently accepted. It preserves the default empty mode and adds an explicit immutable
fixture-mode identity in the same owned format. It adds no fixture owner or
Task dispatch; the original component evidence below is historical.

## Provisioning and API

`SQLiteRuntimeControlStore(path, runtime_id)` explicitly provisions one local
database for the immutable default `EMPTY_OWNER_ONLY` mode. The e4a extension
accepts explicit `mode="FIXTURE_DISPATCH"`; `store.mode` is read-only and every
operation validates its complete expected identity inside its own transaction. `path` must be a `Path` to a
regular file, and `runtime_id` is pinned in the format metadata. Importing the
module does not open or create state. The synchronous `RuntimeControlStore`
port exposes `get_head`, current and exact owner/command revisions, exact write
receipts, bounded command pages, and `apply(RuntimeControlWriteRequest)`.

The versioned write request contains a unique `write_id`, pinned Runtime,
expected global revision, and a strict discriminated operation. The backend
implements `REGISTER_COMMAND`, `CLAIM_START`, `READY`, `FAIL_START`,
`BEGIN_STOP`, `CONFIRM_STOP`, `REQUIRE_RECOVERY`, `REJECT_COMMAND`,
`EXPIRE_COMMAND`, and `RECOVER_ABANDONED`. It derives all owner and command
records. Callers cannot replace owner state or submit a successful acknowledgment.

Each mutation starts `BEGIN IMMEDIATE`, samples the injected aware UTC clock,
checks exact replay before CAS/deadline checks, and commits one transaction.
Receipts retain typed references to affected immutable entity revisions. The
global storage revision is separate from each entity's consecutive local
ordinal, so history gaps and dangling references can be detected. The current
head, command/owner head rows, entity revisions, and write references are bound
by foreign keys.

An identical command registered with a new write ID records a distinct global
`ALREADY_REGISTERED` receipt referencing its original registration revision.
Exact retries return the stored original receipt. A stale
CAS, changed write ID, changed immutable command ID, invalid transition, or
clock rollback writes nothing.

## State and limits

`CLAIM_START` allocates only the next generation and pins its owner token and
process identity. `READY` atomically changes STARTING to RUNNING and records the
successful START acknowledgment. `FAIL_START` settles an empty failed startup.
`BEGIN_STOP` binds one STOP and can atomically fail an interrupted START.
`CONFIRM_STOP` requires the retained eligible `BEGIN_STOP` request and its
decision time; it may record a late settled observation. `REQUIRE_RECOVERY` and
`EXPIRE_COMMAND` preserve unresolved bindings. `RECOVER_ABANDONED` records a
separate observer in its immutable request, fences the old owner with
`recovery_only`, and never fabricates an old-owner acknowledgment. Terminal
abandoned recovery clears bindings and permits only a later generation.

Requests, entities, and receipts are limited to 64 KiB. Each command and owner
generation has at most 32 entity revisions. `list_commands(after=None, limit=64)`
accepts limits from 1 through 128 and returns at most that many records. Its
optional typed cursor holds the positive signed-64-bit global storage revision
and command ID. SQL compares and orders both fields with BINARY collation; the
next cursor is the last returned key when more records remain. This permits
continuation within a multi-command revision cohort, including with a page
limit of one, without skipping or duplicating rows. Capacity exhaustion and
signed-64-bit revision overflow fail closed without truncating history.
Relevant reads and replays validate bounded entity chains, identity/index
agreement, predecessor ordinals, current head pointers, write receipts, and
typed revision references. This does not authenticate a complete scan of every
older generation.

The owned file uses application ID 1096111179, format
`agent-harness-runtime-control` version 1, and the exact schema recorded in the
implementation. Foreign, partial, newer, malformed, symlink, non-regular, and
other Runtime identity files are refused without adoption or repair. The
existing configuration, execution, invocation, graph, artifact, Task, and Task
graph formats remain unchanged.

## Trust boundary

The owner record, token, process identity, and recovery assertion are retained
claims. This journal does not prove OS lock ownership, process liveness, absence
of descendants or external effects, or safe execution. No process is launched
or signalled, no provider is invoked, and no Task, Run, or checkpoint store is
written. M1-05c must supply observations under a real stable owner lock, and
M1-05e must separately review any execution or recovery integration before
connecting a fixture driver.

## Reproducible checks

```sh
uv sync --locked
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked mypy src tests
uv run --locked pytest -q tests/unit/test_sqlite_runtime_control.py tests/unit/test_sqlite_format_identity.py
```

Acceptance evidence: 62 focused tests and 806 full-suite tests (288.81 s), locked
sync, Ruff lint/format, mypy, wheel/sdist build, ASCII/local-link/diff checks,
and a source-external installed-wheel lifecycle/reopen/replay smoke passed.
All 42 preexisting public model schemas remained identical and all 47
applicable locked runtime dependency versions matched. Independent review and
a targeted receipt-chain challenger passed after regressions for semantic
payload/ref corruption, constructor contention, composite pagination and
abandoned-recovery acknowledgment cleanup.
