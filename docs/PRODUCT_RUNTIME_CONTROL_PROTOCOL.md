# Product Runtime control mode protocol

Status: accepted design. The mode-only SQLite constructor extension, shared child-side generation
send/STOP fence, existing-only control command registration service, fake-only child START
handshake, fake-only in-process scheduler/STOP drain coordinator, and fixed fake-only child process
entrypoint are implemented. Product START claims require and atomically persist a fixed-resource
digest; recovery fencing requires equality with the retained digest. Absent digest fields are
omitted from EMPTY_OWNER_ONLY and FIXTURE_DISPATCH payloads to preserve their bytes. The entrypoint
takes the canonical state root, Runtime ID, START command ID and bounded parent-pinned launch
binding. It confirms STOP only after the active visit drains and durable STOPPED state and receipt
validate. It does not provide process containment, abandoned-generation takeover, live permission,
or UI.

## Purpose

The accepted local control journal has an immutable `EMPTY_OWNER_ONLY` mode. A separately accepted
`FIXTURE_DISPATCH` mode protects the offline fixture dispatcher. Neither mode may be repurposed
for Product Tasks. Product dispatch needs its own exact mode, checked by both the controller and
the owner before any dispatch-capable initialization.

The Product Runtime owner protocol depends on this mode for durable START/STOP generation state
and the shared STOP/adapter-handoff fence. The Task, Run, invocation, catalog, workspace, and
checkpoint stores remain separate authorities; Runtime control records never substitute for
their facts.

## Control-only command registration

`ProductRuntimeCommandService` is a narrow caller-side service for an already provisioned
Runtime. It reads and pins the existing manifest, opens only the fixed `runtime-control.sqlite`,
and verifies its exact SQLite format, Runtime identity, and `PRODUCT_DISPATCH` mode. It does not
open or create the other Runtime stores or any resource directories. Before each write it
revalidates the manifest, state-root identity, and control database identity.

The caller supplies a validated immutable `RuntimeCommand` with the exact pinned Runtime ID. The
service writes `RegisterCommand` with bounded retries for stale expected-revision conflicts only;
semantic refusals are returned to the caller. Store idempotency for the command ID is preserved.
The receipt proves registration only. This service does not launch or terminate a process, monitor
command completion, acquire an owner lock, acknowledge STOPPED, or expose `ConfirmStop`.
Its SQLite handle uses existing-file mode, so a control database removed after preflight cannot be
silently recreated during open. If the pinned file is replaced by an empty SQLite database, the
store refuses it before schema initialization or DDL.

## Child START handshake

`start_product_runtime` is the offline-only child bootstrap for an already registered START. It
acquires the fixed existing owner lock, opens the full pre-provisioned fake-only resource graph,
and verifies that the exact Runtime command is pending START for `last_generation`. It refuses a
nonterminal prior owner, a recovery fence, or any unsupported resource state; it does not recover
or take over an abandoned generation.

After all checks, the child records `CLAIM_START` with a fresh owner token and current process
identity, then records `READY`. It returns `ProductRuntimeGeneration` only after READY, and the
generation keeps the raw owner lock private with no public release operation. Startup does not
visit or dispatch Tasks. If a failure
occurs after claim, it tries to record `RECOVERY_REQUIRED`; it never writes a false FAILED or
STOPPED result. The startup API adds no close or STOPPED operation for a returned running
generation. This slice does not launch a process, run a scheduler, or acknowledge `ConfirmStop`.

## Exact mode extension

Extend `SQLiteRuntimeControlStore` to accept exactly one additional value:

```text
PRODUCT_DISPATCH
```

Validation remains strict and occurs before filesystem access, database creation, or clock reads.
Existing accepted values and the default stay unchanged:

- `EMPTY_OWNER_ONLY` remains the default and refuses all Product dispatch.
- `FIXTURE_DISPATCH` keeps its existing fixture-only meaning and refuses Product dispatch.
- `PRODUCT_DISPATCH` is required by the Product owner and its controller. It refuses both empty
  and fixture dispatch.

The selected value is immutable for the life of the owned journal. There is no inference,
fallback, conversion, setter, command-line override, environment override, or migration between
modes. A file already initialized with another mode is refused without byte, schema, head, command,
receipt, or metadata changes.

## Durable format and behavior

This is a mode-value extension only. Keep the accepted schema version 1, application ID
`1096111179`, format ID `agent-harness-runtime-control`, tables/indexes, metadata keys, command
models, receipt models, and all generic transition semantics unchanged. Persist the exact
`PRODUCT_DISPATCH` value in the existing immutable mode metadata. No new SQLite format, schema
migration, public command model, package model export, Task record, or product authority is added
by this slice. A Product Runtime still initializes its own control database instance, pinned to
this mode.

Older code that does not recognize `PRODUCT_DISPATCH` must reject the file as unsupported; it
must not open it under its `EMPTY_OWNER_ONLY` default. New code opened with any mode other than the
exact stored value must fail closed. Existing empty and fixture database bytes and their pinned
serialization remain unchanged.

The generic `RuntimeControlStore` continues to own immutable command and owner generations,
global CAS, replay, bounded histories, command expiry, recovery-only fencing, and STOP transitions.
Mode selection does not prove the process owns the kernel lock, that a PID is alive, that a child
boundary is empty, that ProductRunner resources are correct, or that dispatch is authorized.

For PRODUCT_DISPATCH, `ClaimStart` carries the required fixed-resource digest and the sole supported
execution basis, `FIXED_FAKE_V1`, and writes both in the new owner record within the same journal
transaction. The provider recovery-capsule digest remains optional. All later owner revisions retain
these fields. `RecoverAbandoned` requires the freshly observed resource digest, basis, and optional
capsule digest (including absence) to equal the retained owner values. An old owner row without a
fixed-resource digest or execution basis is parseable but cannot authorize recovery. The provenance
fields are Product-only; exact serialization omits absent values so EMPTY_OWNER_ONLY and
FIXTURE_DISPATCH payload bytes remain unchanged.

## Product owner binding

`ProductOwnerController` and the installed Product owner entry point must explicitly construct
the store with `mode="PRODUCT_DISPATCH"`. Construction of the empty-owner controller and fixture
resources must continue to request their original modes explicitly or use the existing default.
No caller may select Product mode from request data, Task contents, Role identity, environment,
CLI home, or a presence of catalog files.

The Product owner still requires the fixed `runtime-owner.lock` under one explicit safe state root,
generation/token fencing, process identity validation, and recovery of the previous generation.
The dispatch fence is one per current generation. Each adapter request handoff and the durable
`BEGIN_STOP` transition use the same in-process synchronization object. `STOPPING` is durably
committed before cancellation; after it commits, no new provider handoff for that generation may
begin. A non-draining or ambiguous send leaves recovery required and blocks a false STOPPED
acknowledgment. The `EMPTY_OWNER_ONLY` controller never acquires this Product capability.

Product mode is not a live-provider allow switch. The owner factory must still choose explicit
offline fake adapters for default tests. Live adapters remain gated on the accepted Role and exact
permission binding, in-turn Spending Guard, verified non-metered billing, current profile
restrictions, provider isolation, and authorized live evidence.

## Required evidence

Independent implementation acceptance must establish:

- strict recognition of all three exact mode strings before path IO, database creation, and clock
  reads; invalid and boolean/non-string values fail without creating a file;
- fresh initialization and reopen in each mode, exact persisted metadata, and unchanged
  EMPTY_OWNER_ONLY/FIXTURE_DISPATCH histories;
- all six cross-open combinations refuse mismatch without modifying database bytes or receipts;
- an older-mode simulation rejects PRODUCT_DISPATCH as an unsupported mode without repair or
  reinterpretation;
- preserve the accepted fixture protocol's transaction-scoped metadata checks, cached-instance
  refusal, and concurrent initialization guarantees; mode extension tests are separate from
  Product owner/controller integration tests;
- owner/controller selection cannot be changed by request fields, Task data, environment, or
  automatic fallback;
- the Product dispatch fence and durable STOP share one synchronization object, with races before,
  during and after adapter handoff, cancellation drain, timeout, and late callback evidence;
- installed-wheel initialization/reopen/refusal from an external state root, with exact locked
  runtime pins and no live provider invocation.

The in-process Product owner loop is fake-only and does not provide detached process ownership,
process containment, abandoned-generation recovery, or full M2 acceptance. Live provider, paid
action, account mutation, Task dispatch evidence, and remaining authorization gates stay separate.
