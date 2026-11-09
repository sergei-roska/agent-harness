# Product Runtime parent process controller protocol

Status: accepted protocol; the fake-only Product Runtime parent controller is implemented in the
2026-11-06 process-controller slice. This does not add M2 acceptance. It preserves the accepted
[Product Runtime owner protocol](PRODUCT_RUNTIME_OWNER_PROTOCOL.md) and keeps parent process
control separate from child lifecycle authority.

## Boundary

The parent is a local controller for one existing `PRODUCT_DISPATCH` Runtime root. It accepts
validated immutable START/STOP commands and observes their existing control-journal records. It
does not open Task, Run, workspace, catalog, provider-invocation, configuration, or artifact stores.
Only the child opens the full fake-only Product resource graph and owns the fixed Runtime lock.

The synchronous public surface is `ProductRuntimeProcessController(state_root, runtime_id)` with
`start(command)`, `stop(command)`, and read-only `inspect(command_id=None)`. Commands must match the
selected Runtime and requested operation. The controller accepts no executable, module, provider,
profile, environment mapping, process ID, signal, Task, or Project input. It pins the canonical
state root, manifest and existing control store plus the complete fixed-resource digest. The
control-only service may add revalidated
`get_head()` and `get_command(command_id)` reads; each read is bounded and cannot initialize or
repair a store.

The controller keeps only Popen handles for candidates it launched itself. It may call `poll()` and
`wait()` on those handles. It binds a candidate to a durable owner only after observing the exact
successful START record, its matching owner identity, the candidate PID, and a fresh exact process
MATCH. A losing candidate's exit never proves that the actual owner exited. It never adopts a
numeric PID from the journal as a child handle and never calls `terminate`, `kill`, `send_signal`,
or `os.kill`. Parent exit leaves an already-started child independent. `start_new_session` is
process detachment, not process-tree containment.

Before START, the control-only parent pins the exact state-root device/inode, manifest device/inode
and SHA-256 digest, control database device/inode, and the canonical digest of all fixed resources.
It obtains the seven non-control database identities and fixed directory identities through safe
metadata reads only; it never opens those stores. It passes the bounded values to the child. The
child compares the full digest with the resources it actually opened before `CLAIM_START`; mismatch
refuses startup without allocating a generation. The binding is only a
parent-to-child consistency check against replacement races, not a secret, permission grant or
proof that the caller is trusted. The child still validates every store, Role binding, process
identity and live restriction through its own accepted startup path.

## Command ordering and idempotency

1. Validate the exact command and pin the current root, manifest, Runtime ID, control file identity
   and `PRODUCT_DISPATCH` mode. Register the original command before any process launch. Keep the
   registration receipt separate from the latest command read.
2. Re-read the current command and head. Never launch a resolved command. For START, launch only
   while the exact request is still PENDING and unbound. If it is already bound to a generation,
   wait for that command and observe the exact owner; do not spawn a duplicate for the bound START.
   STOP never launches a process.
3. Concurrent parents may both observe the same unbound PENDING START and launch one candidate
   each. This is bounded. The child lock and exact command/head claim remain the authority: one
   candidate may claim; a losing candidate cannot reject or complete the winner's command. An
   exact retry may launch another candidate only while that same command is still pending and
   unbound. A changed request using the same ID is refused by the journal.
4. After a pending STOP is registered, only the exact owner loop can commit `BEGIN_STOP`, drain,
   and confirm `STOPPED`. The parent only observes. It does not write owner transitions or signal
   the child. A START success observation requires the exact command outcome and owner identity,
   `RUNNING`, and a fresh matching process identity. A completed STOP observation requires the
   exact successful command and `STOPPED`, the child exit when this controller owns its Popen
   handle, and a fresh free owner lock. When no Popen handle exists, require a non-MATCH process
   identity observation plus an available lock; UNKNOWN or CONTENDED remains unresolved.
5. A command or process wait deadline returns a bounded timed-out observation with current durable
   facts. It never changes a PENDING or UNKNOWN command, marks an owner FAILED, kills a process,
   retries a provider operation, or authorizes a new generation. Reopen and restart reconciliation
   of abandoned generations is a separate gate.

Command registration, command/head reads, and final observation each have fixed bounded retries or
budgets. Wait time is capped by both a code-owned maximum and the command's original deadline.
Monotonic deadlines are frozen at call entry; final read-only observation has a separate bounded
budget. A timeout does not extend eligibility. Exact SQLite receipts resolve ambiguous registration
writes before another mutation is attempted.

## Fixed child launch

The only launch is:

```text
[sys.executable, "-I", "-m", "agent_harness.runtime.product_owner_process",
 "--state-root", root, "--runtime-id", runtime_id, "--start-command-id", command_id,
 "--root-device", root_device, "--root-inode", root_inode,
 "--manifest-device", manifest_device, "--manifest-inode", manifest_inode,
 "--manifest-sha256", manifest_digest,
 "--control-device", control_device, "--control-inode", control_inode,
 "--resource-digest", resource_digest]
```

Use `shell=False`, `close_fds=True`, `start_new_session=True`, `cwd=state_root`, an empty
environment, and DEVNULL for stdin/stdout/stderr. Require the supported installed Python package;
do not add source paths, use ambient `PATH`, or inspect developer or user homes. Isolated mode
prevents Python from using `PYTHONPATH`, the current directory, or user site configuration. No
owner lock descriptor, Control Plane pipe, credential, repository instruction, or ambient provider
configuration is passed to the child. All output authority remains in the existing durable control
journal; the child failure text is not forwarded to API callers or logs.

The child is permanently fake-only at this stage. Neither the parent nor child can select Codex,
another live provider, an arbitrary executable, user-authored code, or paid behavior. `-I` and
`start_new_session` do not prove process-tree containment and are not evidence for live execution.

## Observation and failure

Inspection is read-only and contains a fresh Runtime head, an optional exact command record, an
optional `ProcessObservation` for the retained owner identity, and an independently sampled lock
status (`AVAILABLE`, `CONTENDED`, `UNKNOWN`). These samples are not atomic. A terminal owner record
does not prove the process exited or lock was released; a free lock does not prove the prior owner
or its effects are reconciled.

- Spawn failure leaves the already-registered command and its current outcome untouched.
- Child exit before READY is observed from the command/head and exact Popen handle; it does not
  fabricate rejection or success.
- A child exit with `RUNNING`, `STOPPING`, `RECOVERY_REQUIRED`, or UNKNOWN journal facts is
  unresolved. The parent does not claim task recovery or launch a replacement automatically.
- A PENDING STOP after the child exits remains pending until an explicit, separately reviewed
  abandoned-generation path can resolve it.
- Storage, process identity, lock, or manifest uncertainty produces UNKNOWN and zero process
  signaling. Corrupt state is never repaired or migrated.

## Required acceptance evidence

- Actual installed-package launch in Python isolated mode with an empty environment, explicit
  state-root cwd, closed inherited descriptors, and no current-directory/PYTHONPATH/user-site
  dependency.
- Deterministically replace the root, manifest, or control database after parent preflight and
  before child open. The child must refuse before `CLAIM_START`, `READY`, Task discovery, or any
  dispatch; the command and generation remain unchanged.
- START and STOP through the actual parent API, with duplicate/replayed commands, changed-ID
  reuse, an already-bound START, simultaneous same-command parents, and a losing child candidate.
- READY requires the exact successful START record, matching Runtime/generation/process identity,
  and fresh `RUNNING`; STOP requires successful STOPPED receipt, child exit or exact absent/mismatched
  process observation as applicable, and a free lock.
- Spawn failure, child early exit, timeout, stale deadline, changed manifest/file identity, SQLite
  contention, unreadable/malformed process observation, and process/lock disagreement all return
  bounded unresolved facts without false completion, automatic retry, PID signaling, or cleanup.
- Parent exit leaves the child alive and owning the lock; child exit releases its descriptor. No
  provider process, live model turn, real Task dispatch, account mutation, external write, or paid
  action occurs.
- Independent risk review, locked focused tests, Ruff, format, strict mypy, diff/ASCII/link checks,
  and an installed-package smoke. Full restart/abandoned-owner reconciliation remains a separate
  implementation gate.

This protocol does not implement process-tree containment, abandoned-generation recovery,
automatic restart, live-provider acceptance, M2-02 spending/billing completion, M2-10 account UI,
M2-05 release workflows, M2-06 user review, or full M2 acceptance.
