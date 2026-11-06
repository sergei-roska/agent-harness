# M1-05e4a immutable fixture Runtime mode protocol

Status: independently accepted e4a decision on 2026-10-25. The accepted
[preparation context](FIXTURE_TASK_PREPARATION.md) creates configuration only.
The [standalone mode extension](FIXTURE_RUNTIME_MODE.md) is independently accepted. No fixture process, controller or dispatch journal exists.

## Ordered e4 delivery

| Slice | Outcome | Gate before implementation |
| --- | --- | --- |
| e4a | Standalone control journal with explicit immutable fixture mode | This exact mode/compatibility/transaction protocol; no execution |
| e4b | Durable fixture dispatch intent and observation journal | Separate generation/catalog/Task binding, bounded discovery, original-intent replay, settlement/reconciliation and commit-crash protocol |
| e4c | Separate installed fixture-owner process and controller | Separate START/STOP, global lease, source provisioning, fake-only dispatch, drain and abandoned-generation protocol over accepted e4a/b |
| e4d | Integrated fixture Runtime acceptance | Submit while stopped, discover after start, one dispatcher, exact repeat, STOP fencing/drain and actual whole-path crash evidence |

This decision approves only implementation of e4a. e4b-d are required future
gates, not approved executable APIs. e5 operator transport and M1-05f Task
cancellation remain separate. No live provider, paid action, product Role,
HTTP route, UI or new supported Runtime command is enabled here.

## Scope and exact API

Extend only the accepted SQLiteRuntimeControlStore constructor with the
keyword-only mode: str = "EMPTY_OWNER_ONLY". Before path IO or clock use,
require type(mode) is str and exactly one of EMPTY_OWNER_ONLY or
FIXTURE_DISPATCH. Invalid values raise ValueError with a fixed message and
leave an absent database absent. Existing path/runtime/timeout checks retain
their behavior; existing callers retain the default mode without edits.

Historical scope: e4a accepted only EMPTY_OWNER_ONLY and FIXTURE_DISPATCH; it
did not grant Product dispatch authority. The later accepted M2
[Product Runtime control mode protocol](PRODUCT_RUNTIME_CONTROL_PROTOCOL.md)
adds PRODUCT_DISPATCH as a separate exact value. The current constructor's
fixed invalid-mode message is `mode must be EMPTY_OWNER_ONLY, FIXTURE_DISPATCH, or PRODUCT_DISPATCH`.
This later wording/value extension does not change the e4a fixture meaning or
enable a Product controller.

The instance pins this value once at construction and exposes a read-only
mode property returning that string. No setter, environment override, root
search, mode inference from existing contents, fallback, migration or conversion
is permitted. An explicit fixture-mode store is a data journal only, not an
execution switch. Keep the provider-neutral RuntimeControlStore Protocol and
all existing request/receipt/head models and package-level exports unchanged.
The new property belongs directly to the backend class.

All existing journal operations retain their data-level semantics in both
modes: immutable commands/owner records, CAS, chronology/deadlines, receipts,
replay, recovery_only fencing and bounded chains/pages. They persist caller
claims and derive records; they do not verify a lease, process, Task, effect,
authorization, readiness or safe cleanup. In particular, allowing the typed
RECOVER_ABANDONED operation in the standalone fixture-mode journal does not
approve the empty process's absence-based recovery policy for fixture Tasks.
A future fixture coordinator must meet separately accepted e4b/c evidence before
using any operation to authorize dispatch or assert settlement. No such
coordinator, process entry or Task consumer is implemented in e4a.

## One immutable mode per owned journal

Keep the existing schema version 1, application ID 1096111179, format ID
agent-harness-runtime-control, tables/indexes and four metadata keys. At e4a,
FIXTURE_DISPATCH was the only new mode alternative. The later accepted Product
mode adds a second alternative through the same metadata value; no new SQLite
format or schema migration is introduced. runtime_id and mode are exact
immutable expected identity, not discoverable defaults. Existing empty-mode
files remain byte-compatible and need no upgrade.

The fixed future owner mapping remains runtime-control.sqlite plus the same
runtime-owner.lock beneath the explicit Runtime root. There is no secondary
fixture journal name or lock alias permitting two owners of one root. The
standalone backend still accepts an explicit path; selecting that fixed
mapping is the responsibility of the separately gated future controller.

Opening an existing journal requires exact expected metadata, including the
explicitly selected mode. Default/empty construction refuses a fixture journal;
fixture construction refuses an empty journal, even if Runtime, generation,
commands or write IDs match. Raise UnsupportedStorageFormat without changing
bytes, schema, head or receipts. Do not copy configuration, requests or Tasks
to a replacement root to evade the conflict. Old builds already refuse a
fixture journal at construction because they require EMPTY_OWNER_ONLY; no
claim is made about hostile file replacement under a running older build.
Mixed-version concurrent owners are unsupported.

Initialization retains BEGIN IMMEDIATE before all format/metadata decisions.
Concurrent first constructors choosing the same mode can validate the winner;
constructors choosing different modes produce one winner and one typed refusal,
with no overwrite or partial second identity. Unknown/foreign/malformed format
and metadata continue failing closed. Do not widen version or metadata checks
merely to accept fixture mode.

## Identity checks inside each operation snapshot

Constructor validation alone is insufficient. The current backend checks only
application_id/user_version at new connection boundaries; mode metadata is
checked during initialization. Before supporting a second mode, add bounded
identity validation inside every operation's actual SQLite transaction:

- Every public read begins its current read transaction, then validates format
  and all four metadata entries before reading heads, history, pages or replay.
- Every mutation obtains BEGIN IMMEDIATE, then validates that same complete
  identity before clock sampling, replay lookup, CAS or any business write.
- Initialization validates/publishes the selected immutable mode within its
  existing initialization transaction.

Use the existing bounded metadata discipline: inspect at most five key/value
metadata rows for exact count/type/byte bounds before fetching their bounded
contents. Require precisely format/version/runtime_id/mode and exact expected
values. A cached store must refuse a changed mode or Runtime metadata even if
the file's application_id/user_version and payload records still match.
Checking before BEGIN alone does not establish the operation's read snapshot.
Do not add unbounded scans, silent retries or automatic metadata repair.

Reuse sanitized existing StorageError subtypes and original causes. Busy,
locked and capacity failures remain StorageUnavailable, and failed mutations
leave prior facts intact. This extension adds no inode/hostile same-UID race
isolation guarantee beyond the accepted backend; Runtime path/lease protections
remain coordinator responsibilities. Process-crash evidence is separate from
hardware power-loss durability.

## Empty owner and authority boundary

Do not modify EmptyOwnerController, its installed entry, local service,
operator, preparation context, fixture runner, providers, models, dependencies
or accepted tests to select fixture mode. All current empty-mode callers keep
the default and must refuse fixture metadata before command/owner mutation or
process launch. Normal empty-mode regressions remain required, including
isolated installed process START/STOP evidence already accepted for unchanged
entry code. Reuse valid prior process evidence rather than claiming new dispatch.

A mode property, RUNNING row, retained request, preparation result or Task lease
provides no execution permission. e4c must hold the global Runtime lease through
preparation -> runner -> bridge and all draining. STOP must durably fence new
dispatch, then join every started coroutine/callback/offloaded write before
lease release. Generation CAS alone cannot fence independent Task stores.
Cancellation and never-dispatched attached-Run closure remain M1-05f gates.

Owner death, an absent PID and a free global lock do not prove settled Task or
provider facts. e4b/c must specify bounded discovery and dispatch retention,
source/history rechecks, actual receipt/checkpoint reconciliation, signals,
deadlines and uncertainty before abandoned recovery or another generation.
No empty-only cleanup shortcut, fabricated provider receipt or blind effect
replay is approved. A child cannot inherit an in-memory ConfigurationStore;
e4c must select and validate an explicit Harness-owned shared source path.

## Implementation ownership and acceptance

After independent decision acceptance, one worker owns only
state/sqlite_runtime_control.py, a new focused test module, one optional new
process helper and a new implementation reference. Lead owns Git, protocol and
status docs. Existing models/exports/tests, other stores, process/controller
entries, dependencies and schemas remain unchanged. If implementation needs a
wider change, report the evidence before expanding the slice.

Required focused evidence:

- Strict mode input before path/clock IO, default-mode compatibility, immutable
  property, explicit fixture persistence/reopen and original receipt replay.
- Byte-preserving cross-mode constructor refusal and cached-instance refusal at
  every public read/mutation/replay boundary. Test metadata changes with equal
  application ID/version and otherwise valid matching payloads; preserve the
  changed bytes on refusal. Exercise transaction ordering with a deterministic
  seam so metadata validation cannot drift outside the actual snapshot.
- Actual two-process first initialization with same and different modes; abrupt
  child exits before/after actual initialization commits for both modes and
  subsequent exact reopen. Retain existing per-operation crash/replay evidence
  for unchanged transitions and add a real fixture-mode mutation/reopen case.
- Foreign/corrupt/malformed/oversized metadata, busy and capacity failures with
  sanitized causes and unchanged durable facts. No real disk filling.
- Actual unchanged empty-controller construction against a fixture-mode file
  refuses without spawn, command registration or head/byte changes. Importing
  the backend must not import a graph, provider or preparation module, inspect
  native configuration or create state.

Run focused tests, locked sync, Ruff lint/format, both mypy modes, full pytest,
wheel/sdist, source-external exact-lock two-mode/reopen/refusal smoke, prior
public-schema/export preservation, ASCII/local-link/diff and independent risk
acceptance. This protocol-only change needs independent decision review and
structural consistency checks, not a claimed new application test. e4b-d and
all product execution remain unimplemented after e4a.

Independent decision review approved the exact immutable mode boundary,
inside-transaction identity checks, default/old constructor refusal and the
distinction between generic journal claims and future fixture recovery
authority. ASCII/local-link/diff and status consistency checks passed. No application behavior was attributed to that protocol-only decision; the
separate implementation has its own acceptance evidence.

The later [e4b delivery split](FIXTURE_DISPATCH_SEQUENCE.md) independently
accepts only its first pure intent contract. Dispatch persistence, observation
and recovery semantics remain separate gates before e4c.
