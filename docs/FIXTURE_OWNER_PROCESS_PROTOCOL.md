# Fixture owner control process

Status: independently accepted e4c2 decision on 2026-10-26. The separate
[implementation](FIXTURE_OWNER_PROCESS.md) is independently accepted on 2026-10-27. Baseline
`e895c50` has the independently accepted [fixed resource factory](FIXTURE_RUNTIME_RESOURCES.md),
[e4b3 data integration](M1_05_E4B3_ACCEPTANCE.md) and [F05 cancellation drain](FIXTURE_TASK_RUNNER.md#cancellation-drain).
This slice establishes fixture-mode process ownership only. No Task dispatch,
Task cancellation, execution recovery or live provider is authorized.

## Boundary and API

Add runtime/fixture_owner.py, direct-module exports only:

```python
FixtureOwnerController(state_root, runtime_id, *, fixture_test_only=False)
controller.inspect() -> FixtureOwnerInspection
controller.start(command) -> FixtureOwnerCommandResult
controller.stop(command) -> FixtureOwnerCommandResult
```

Before IO require explicit boolean True opt-in, Path and strict OpaqueId, using
the accepted resource factory. The constructor opens only its five existing
fixed databases, pins their identities and never creates a database or launches
a process. There is no injected backend, clock, executable, signal target,
native home, environment, callback, dispatch switch or alternate filename.
Factory errors and accepted StorageError subclasses propagate unchanged with
sanitized messages. New FixtureOwnerError, FixtureOwnerInvalidInput and
FixtureOwnerSpawnError cover invalid command/environment and spawn failures.
A spawn failure explicitly leaves registered START intent unresolved.

Do not subclass or call EmptyOwnerController, its process entry or its abandoned
recovery policy. Reuse the accepted control contracts/store, resource factory
and local lock/process primitives. Existing EMPTY_OWNER_ONLY behavior, formats,
exports, models, launchers, HTTP and local-operator commands remain unchanged.
No new public package export, persistence format or dependency is needed.

This process does not register submissions or intents, prepare/bind Tasks,
audit/register reports, open per-Task execution databases, call a graph/adapter,
run a model or start another process. Importing accepted composition modules
is not execution. Pending submissions and configuration revisions may exist.
The process never consumes them. Standalone fixture APIs are not fenced by
this control-only owner; e4c3 must separately establish that execution boundary.

## Observation models

Add two direct-module frozen schema-v1 ContractModel values, forbidden extras,
with strict booleans and existing nested models:

- FixtureOwnerInspection: observed_at (AwareUtcTimestamp), head
  (RuntimeControlHead), process (ProcessObservation or None), lock_status
  (AVAILABLE, CONTENDED or UNKNOWN).
- FixtureOwnerCommandResult: command (RuntimeCommandRecord),
  registration_receipt (RuntimeControlReceipt or None), inspection
  (FixtureOwnerInspection), wait_status (RESOLVED or TIMED_OUT),
  spawned_candidate (strict bool).

An inspection checks resources, reads the current head, samples the retained
owner process if present, then nonblockingly probes the fixed LocalOwnerLock
and releases it immediately. Recheck resources before returning. The probe may
create runtime-owner.lock with accepted c1 semantics. It never mutates the
control journal, signals a process or acquires a Task/runner/graph lock.
Unknown process or lock observations remain explicit, and these samples are
not atomic. A terminal row is not proof of lock release or process absence.

A result retains the exact registration receipt returned to this invocation,
including ALREADY_REGISTERED original_registration semantics. It is separate
from the latest command outcome. RESOLVED means the current outcome is not
PENDING; UNKNOWN is a durable unresolved fact, never success. TIMED_OUT does
not prove launch failure, owner death or absence of later acknowledgment.
Models contain data, not authorization or a new process/Task safety marker.

## Budgets, registration and launch

Preserve the accepted local control timing discipline: 1.0 second monotonic
registration budget, command wait/launch ending at the earlier of 5.0 seconds
from entry or the supplied wall deadline mapped once at entry, separate
0.5 second final read-only observation budget, 2.0 second child error-exit
budget, at most 16 mutation attempts, 0.05 second SQLite timeouts and sleeps
bounded by remaining budget. Check eligibility again at actual transition
boundaries. There is no hard real-time guarantee for OS stalls. No unbounded
retry, implicit retargeting, new command ID or process restart is allowed.

Revalidate existing RuntimeCommand objects through strict warning-suppressed
model dumps and validation, including model_copy/model_construct escape cases.
Require matching Runtime and START/STOP operation before IO or clock reads.
Do not mutate caller input. Historical/expired command registration remains a
valid durable request; it does not revive launch or transition permission.

Persist REGISTER_COMMAND before any launch, using the original immutable
command. An exact resolved retry returns its current observation without
spawning. A pending bound START is observed without spawning or rejecting it.
An unbound pending START may launch at most one candidate per explicit start
invocation while eligible; a later explicit retry may launch another candidate.
STOP registers and observes only, never launches or signals. A lock contender
exits without rejecting a command another candidate may have won.

Use one stable write_id per normalized CAS request. On ambiguous storage
failure, lookup that exact receipt before retrying. A confirmed stale revision
with no receipt permits a new request/write_id after rereading and rechecking
the exact command, head, resources, lease and eligibility. Reusing a historical
receipt does not authorize another transition or effect. Store failures and
final-observation failure propagate honestly without fabricating success.

Launch only the installed supported Python distribution using the un-resolved
sys.executable path and fixed module agent_harness.runtime.fixture_owner:
`[sys.executable, "-I", "-m", module, "--state-root", root, "--runtime-id", id,
"--command-id", command_id, "--resource-identity-sha256", fingerprint]`.
Use shell=False, close_fds=True, start_new_session=True, cwd=state_root,
env={} and DEVNULL for all stdio. No executable search, inherited pipe,
environment merge, provider CLI, native configuration discovery or shell.

The internal fingerprint binds launch to the parent's retained root and five
primary device/inode identities, Runtime ID and canonical root string. Use
SHA-256 of sorted-key compact ASCII JSON with keys runtime_id, state_root and
identities; identities maps "." and the five fixed filenames to [device, inode].
Use retained identities, after resource.validate(), and validate again before
Popen. This is an ephemeral continuity check, not a secret or persisted format.
The child opens its own accepted factory handle, recomputes and compares this
fingerprint before any lock acquisition or journal mutation. No companion
identity, mtime, size, configuration/control head or clock enters the hash.
Changing a root/file between parent and child must not silently select a copied
or replacement journal. Same-UID hostile namespace TOCTOU remains excluded.

The installed module entry is internal and fixture-only; it validates exact
arguments, returns 0 for normal exit or 2 for invalid/uncertain failure without
printing paths, tokens or diagnostics, and supplies the same explicit opt-in internally. It is not a new
supported operator command. Parent exit does not terminate a launched owner.
Track/reap only candidates launched by this controller instance using Popen;
never waitpid or signal arbitrary retained PIDs.

## Candidate, claim and readiness

Install SIGTERM/SIGINT flag handlers immediately on internal entry. Handlers
only set a flag. After factory/fingerprint validation, acquire the stable,
non-inherited c1 owner lease, then revalidate resources and lease before reads
and transitions. No lower-level Task/runner/bridge lock is taken. Signal before
claim exits without owner allocation. Acquire no generation on contention.

Under the lease reread exact command and head. A resolved or bound command
exits without claim. Reject an unbound stale-generation request with CAS and
an honest reason. The initial or terminal base also needs all of these:

- recovery_only is false; an existing owner is STOPPED or FAILED, and its exact
  process is freshly ABSENT or DIFFERENT_IDENTITY. MATCH, including a zombie,
  and UNKNOWN block a new generation even if the journal says terminal.
- No retained dispatch intents or observations exist. Check actual unfiltered
  first pages via list_intents(limit=1) and list_observations(limit=1), including
  their accepted index-integrity guards. A report is not cleanup authority.
- resources.validate() and lease.validate() pass at the transition boundary.

These are checkpointed independent reads, not an atomic five-store snapshot.
The child repeats them at claim/readiness boundaries; arbitrary standalone
callers remain outside this owner protocol. No dispatch relies on these samples.

The empty execution-journal gate is deliberate for this control-only slice.
It is not a claim that arbitrary standalone work is safe or absent. Existing
configuration and submission records are allowed; no Task directory discovery
or execution-store inspection occurs. e4c3 must separately replace this gate
with accepted execution/recovery integration before dispatch can be enabled.
Any prior nonterminal owner blocks claim, even with definitely absent process.
Never call RecoverAbandoned or acknowledge as that former owner. A candidate
may reject only its own still-unbound START, preserving old owner and bound
command facts. There is no manual repair API or automatic crash takeover here.

For an eligible claim generate secrets.token_hex(32), get actual current
LocalProcessIdentity and persist CLAIM_START for exactly last_generation + 1.
Recheck actual process identity and all eligibility on every retry. Retain the
lease through the entire owner loop and cleanup. Persist STARTING before
readiness; no generation/token in a row alone proves live ownership.

Before READY validate resources/lease/current head and process again, repeat
the empty execution-journal gate, recheck the bound START and deadline, and
process one bounded early command-discovery page. An eligible early STOP can
commit BEGIN_STOP from STARTING without fabricating RUNNING. Otherwise READY
commits RUNNING and successful START acknowledgment. In e4c2 this means only
that the control loop is ready. It never means Tasks can execute.

If preparation/readiness becomes uncertain after claim, attempt REQUIRE_RECOVERY
for this exact owner within the error budget, only while its resources/lease/
current identity remain valid. Expired bound START uses EXPIRE_COMMAND with
that exact identity, preserving recovery semantics. Do not convert observed
execution-journal entries, replaced resources or uncertain cleanup into FAILED.
If no safe durable write remains possible, preserve the last facts and exit.

## Discovery, STOP and exit

Start command discovery at after=None before READY. Read at most one 64-record
page before readiness and one page per loop iteration. Advance the composite
(storage_revision, command_id) cursor to the last returned item even when the
page has no next_cursor; keep it for empty pages. Never reset at tail or start
from READY. A STOP beyond the early page is processed later if still eligible;
there is no fixed discovery latency across arbitrary retained command history.

Reread current command/head before acting on a historical item. Ignore resolved
records and this owner's bound START. Expire eligible unbound expired commands;
reject stale/competing unbound requests only with fresh CAS and actual current
incompatibility. Never reject another bound command or mutate another owner
identity. Revalidate resources, lease, current exact owner/process and signal
flag before/after retries and before ordinary transitions.

For this generation's eligible STOP commit BEGIN_STOP before cleanup. The
journal handles an interrupted pending START atomically. Stop discovery and
never READY afterward. This implementation owns no Task, offloaded work,
provider or execution child to drain; only its synchronous control work must
settle. Recheck current binding, resources/lease/process and signal, then commit
CONFIRM_STOP with the exact durable STOP binding. The bounded synchronous
settlement budget is 5.0 seconds from BEGIN_STOP; an eligible retained BEGIN_STOP
proof permits a late confirmation of already settled facts, as the existing
journal specifies. A passed deadline never grants a new operation or dispatch.
Release the lease last and exit. Committed STOPPED and later process/lock release remain separate facts.
STOP does not terminalize Tasks, settle intents/reports or authorize retry.
Records appended by external standalone callers during RUNNING are not consumed
or claimed as owned work; they block the next START under the empty-journal gate.

A STOP expired before BEGIN_STOP leaves the running owner intact. After bound
BEGIN_STOP, inability to complete within the applicable budget, pending signal,
resource drift or uncertainty attempts REQUIRE_RECOVERY and unresolved command
outcome, never a successful stop. No signal escalation or arbitrary-PID cleanup
is introduced. SIGKILL/crash preserves the existing control history; later
candidates refuse nonterminal prior owners until separately accepted recovery.
A signal after committed STOPPED cannot undo that receipt; lease release still
runs. Clean restart is successful STOP, verified eligibility and a distinct
explicit START targeting the last generation.

## Required implementation evidence

- Real installed subprocess START/STOP/inspect and clean restart with valid
  preprovisioned fixed roots; configuration/submission availability while
  stopped/running; no Task/Run/intent/report/execution mutation by this process.
- Simultaneous same/different START races yield at most one live lease/generation;
  contenders cannot reject a winner; old command/token/process facts cannot
  change another generation. Exact and changed duplicate behavior is explicit.
- Actual parent exit independence, isolated installed Python/fixed launch/env={},
  no inherited descriptors, harmless poisoned native-home/PYTHONPATH markers
  ignored, exact fingerprint continuity and replaced-root/file launch refusal.
- Early STOP before claim/readiness and beyond one page, cursor cohort/tail
  behavior, expired bound/unbound commands, busy/retry/CAS/clock rollback,
  separate final read budget and preserved exact original receipts.
- Real exits before/after claim, READY, BEGIN_STOP and CONFIRM_STOP; nonterminal
  recovery refusal for ABSENT/DIFFERENT/MATCH/UNKNOWN/zombie samples; terminal
  live/unknown process refusal and nonempty intent/report gate. No abandoned
  recovery operation or inferred Task/effect settlement.
- Resource drift throughout control operations, mode/Runtime/header refusal
  without provisioning/repair, sanitized errors and signal/storage-error exit;
  stable lease retained until final durable stop/recovery attempt and cleanup.
- Forbid prepare/bind/runner/provider/model/Task/Run/process-child callbacks and
  new execution/Task/runner/graph files. Existing data claims alone create no
  permission; only the fixed internal owner process may be launched by start.

Implementation runs focused and frozen full tests, locked sync/Ruff, standard
and clean mypy over src/tests, wheel/sdist, source-external exact-lock actual
process lifecycle/refusal smoke, prior schema/export/format preservation,
ASCII/local links/diff and independent process/lifetime/authority review.
This protocol-only decision needs source/structural review; it claims no new
application tests or fixture process behavior. e4c3 dispatch/live checks/drain,
e4d whole-path acceptance, e5 transport and M1-05f cancellation remain separate.
