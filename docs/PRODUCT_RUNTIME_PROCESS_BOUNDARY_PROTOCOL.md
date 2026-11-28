# Product Runtime provider process-boundary protocol

Status: accepted offline design. Product owner history supports `FIXED_FAKE_V1` and
`CODEX_PROCESS_BOUND_V1`. Current startup selects only `FIXED_FAKE_V1` for every new fixed Product
generation, with or without provider settings. A configured generation also retains its exact
RecoveryCapsuleV2 digest. The fixed-fake basis proves only that the fixed Product composition used
FakeProviderAdapter and fake quota observation; it grants no Codex adapter, systemd, provider,
model, account, paid, or external-action authority. The process-bound basis requires a retained
RecoveryCapsuleV2 digest. An existing owner with this basis now has recovery-only wiring through
the retained capsule and Codex process-use coordinator; current startup still does not select the
basis or enable Codex dispatch. After every profile coordinator succeeds, Product recovery builds
an owner/capsule-bound typed Task/Attempt resolver from complete, terminal current-pass journal
records and passes it to `_scan_projects`. The focused resolver test mocks the scan, while a
separate routing test verifies the typed port reaches ProductRunner. The Task-side adapter, exact
Project/profile owner-pin selection, and owner-mediated quota observer are accepted offline in
P2b-2q/r/s. The private direct-construction test seam in 2t composes them with
ProductRuntimeGeneration for offline tests. The 2u probe exercises one Task route through that seam
using an instrumented adapter; 2v exercises the generation-derived `CodexAppServerAdapter.execute`
through the same seam against the repository fake AppServer, ending in unresolved cleanup. These
tests do not wire ordinary Product startup or establish successful active cleanup, process
emptiness, host containment or process-bound START selection. Fixed-child launch wiring and
end-to-end Codex Task restart acceptance remain open.
Legacy Product owners without a basis remain fenced.

## Accepted M2-P2 fixed-child composition and selection design

Status: accepted offline design after independent Sol review on 2026-11-07, with no blocking
findings. P2a was implemented and independently approved offline. Overall P2 composition remains
incomplete, and startup remains `FIXED_FAKE_V1`. This design narrows the fixed-child composition
stage already required by M2-P2; it does not change current startup or grant provider authority.

The ordinary Product control API and command service always record `FIXED_FAKE_V1`, regardless of
provider-runtime settings. The presence of settings, a retained capsule, or a child command-line or
environment value alone cannot select Codex. Until M2-S1 and M2-S2 pass, `CODEX_PROCESS_BOUND_V1`
may be selected only through an internal test-composition injection that is not exposed by the
normal control API, CLI, or environment. That injection is bound to disposable fake app-server and
profile inputs and cannot be used for a live provider process.

The parent-owned selection is durably recorded in the pending Product START command and included in
the parent-child launch binding. Before `CLAIM_START`, the child reads the exact pending START record
and verifies that its selection, fixed-resource digest, and exact provider-runtime digest match the
launch binding and opened resources. Any absent, changed, invalid, or mismatched value refuses the
claim; there is no fallback between the fixed-fake and process-bound bases. After M2-S1 and M2-S2,
ordinary Codex selection still requires a code-owned admission decision from the separate reviewed
gate, recorded through the same pending START and launch-binding path.

`CODEX_PROCESS_BOUND_V1` may be claimed only after the child opens the exact provider-runtime
observation pinned by that launch, captures or reuses the immutable candidate-generation capsule,
loads it back by digest from the invocation store, verifies that it is exactly `RecoveryCapsuleV2`
for the Runtime and candidate generation, and rechecks its physical identities and complete
Project/profile membership. The invocation store must support the complete format-4 capsule and
process-use journal schema. An orphan capsule, incomplete membership, missing journal, or any
validation failure grants no Codex authority and cannot be repaired from current catalog data.
`CLAIM_START` must record the selected basis and exact capsule digest atomically after these checks.
The child must continue to retain and use the owner-held lock through claim, recovery, and the
handoff to its generation.

Every Project runner in one process-bound generation must receive the same immutable Codex settings,
retained capsule, invocation journal, and owner identity. The adapter factory, scoped quota
observer, and launch/recovery boundary must be composed from that single pinned bundle. Task and
quota scopes use the existing journaled launcher: retain and read back the exact typed intent before
spawn, wait for the exact scope join, then retain the exact unit observation. A missing observation,
duplicate process-use identity, or uncertain join leaves process evidence unresolved and the
generation fenced. Product Attempt recovery continues to require the exact typed Task/Attempt
request and proof bound to the owner generation and retained capsule; a profile-only Codex proof or
fixed-fake proof is not a fallback.

At each Task or quota handoff, revalidate the provider-runtime observation and owner fence before
persisting launch intent and again after the exact scope join, before accepting the observed launch
result. Changed or invalid pins, or ambiguous/uncertain handoff evidence (including a missing
observation), close the generation fence, cancel and drain in-flight work, and leave the owner in
recovery; the handoff must not accept the Task or quota result. An ordinary accepted STOP or
cancellation follows the existing [STOP/drain confirmation protocol](PRODUCT_RUNTIME_OWNER_PROTOCOL.md):
STOP is durably fenced, active work drains, and the owner records STOPPED while still alive only
after proving drain. The owner then exits; the parent confirms process exit and lock release before
permitting a new generation. Cancellation alone does not force recovery fencing or imply
`RECOVERY_REQUIRED`. Recovery of a prior process-bound owner continues to use its prior retained
capsule and complete journal, never a newly captured capsule.

Implementation and installed-child acceptance must use a disposable fake app-server and fake
profile resources with no provider account or model turn. The fake-server path must not be selectable
by ordinary startup and cannot activate a Product Role or authorize a live provider call. M2-S1 and
M2-S2 admission and live-evidence gates remain separate prerequisites for any live execution.
This offline design is independently accepted. P2a is implemented and accepted offline; the
remaining P2 composition slices must preserve these selection, recovery, and live-admission
boundaries.

## Accepted offline child-composition transport amendment

Status: accepted offline after independent review on 2026-11-09. This amendment resolves only the
offline test path from the parent process controller into an installed child. It does not change
the accepted production selection boundary above or grant live execution authority.

The parent test composition is a code-owned private injection into the process controller. It
selects `CODEX_PROCESS_BOUND_V1` only for one fixed offline fixture composition and supplies that
composition's expected provider-runtime digest, fake AppServer content identity, and one fixed
code-owned child bootstrap entrypoint. The entrypoint identity is a constant of the offline test
composition; it is not a caller-selected module/script path or a general registry. The composition
does not accept serialized callables, environment selectors, or arbitrary provider settings.
Without this injection, command registration and child launch continue to accept only
`FIXED_FAKE_V1`.

The child bootstrap is fixed test code executed in a separate isolated interpreter against the
installed Harness package. It supplies two fixed in-process test ports to child startup: fake manager
capture and a fake process-use supervisor. The supervisor launches only the pinned fake AppServer
and supplies its exact join, stop, observation, emptiness, and recovery behavior; it does not call
host systemd or operate on host process scopes. No callable object, caller-selected module/script
path, supervisor identity, manager snapshot, or composition selector is transported through child
arguments or environment.
The child still receives the exact START command and launch-binding fields needed to bind durable
selection. Those values carry no authority by themselves: before claim, the child verifies the exact
pending START, execution basis, resource and provider-runtime digests, retained V2 capsule, physical
identities, complete Project/profile membership, fake AppServer identity, and fixed test bootstrap
composition. The bootstrap checks the fake AppServer content identity against the pinned provider
settings before claim; it does not trust a caller-supplied digest. A fixed child bootstrap entrypoint
may be present in the private `Popen` argv, but callers cannot choose or alter it, and it conveys no
execution authority. Missing or mismatched composition evidence refuses before `CLAIM_START`; there
is no fallback.

The parent fixture and child bootstrap are restricted to disposable profiles without credentials,
the exact fake AppServer executable pinned by content identity, fake manager observations, and the
fixed fake process-use supervisor. They must not invoke a host systemd manager, native Codex binary,
live provider, model, account, or paid action. The test composition cannot be activated by the normal
command service, process controller API, CLI, or environment. The installed-child test must run with
isolated Python mode and an empty environment, drive the actual owner startup and lifecycle code,
and verify successful fake dispatch/STOP plus refusal before claim when any required pin or
injection is absent or changed. This fixture does not establish host process containment; that
evidence remains in M2-P3.

Implementation may now add the narrow private parent test composition and child bootstrap seams
described here. Ordinary START remains fixed-fake until the separate M2-S1/S2 admission decisions
and evidence pass. This amendment closes no P2, P3, M2-01, M2-03, M2-04, M2-07, or M2-08 acceptance
item. Independent acceptance covers only this offline contract, not its implementation or any live
provider capability.

## Accepted offline child-composition OS-port completeness amendment

Status: accepted offline after independent review on 2026-11-09. This amendment completes the
required isolation boundary for the offline child composition above. It does not select process-bound
START in ordinary startup or grant host process, systemd, provider, model, account, or paid authority.

The fixed composition is one private code-owned value, validated as complete before startup performs
abandoned-generation recovery or attempts `CLAIM_START`. It binds the exact fake manager capture and
manager-anchor acquisition, exact-unit observation and stop, cgroup subtree and profile-inventory
observation, and fake AppServer spawn operations to the same pinned fixture identity. Every
host-facing process operation on this path must use these composition-bound ports. A missing port,
changed identity, or unsupported adapter refuses before recovery or claim; no host default or
production fallback may be reached.

The implementation preserves the concrete `ProcessScopeSupervisor`, its owner-task and exact-launch
checks, joined-session receipt, one-use release-ticket logic, and real cleanup/proof append and
readback. The offline composition may inject only its fixed fake spawn operation into the supervisor;
the supervisor retains the actual fake process and its streams through join, output settlement, STOP,
and cleanup. Spawn injection does not bypass journaled intent or exact `OBSERVED` readback.
Manager-anchor, unit-stop, unit-observation, subtree and inventory ports use fixed composition-bound
adapters with exact identity validation. They must not accept arbitrary manager objects or bypass
binding and revalidation checks. Recovery may inject observations but must retain the production
recovery routine that appends and reads back `PROVEN_EMPTY`; the fixture cannot fabricate terminal
proof.

Before any abandoned-process recovery or claim, the child validates the fixed composition together
with the exact pending START and launch binding, provider-runtime and resource digests, retained V2
capsule, physical identities, complete membership, and fake executable content identity. Recovery
must use the interrupted owner's retained capsule and pins; a candidate generation's capsule cannot
stand in for them. The installed-child fixture must establish successful fake dispatch and STOP/drain, plus refusal without
any host process operation when a required port is missing or a pin changes. It must also cover
changed manager/unit identity, a nonempty subtree, failed stop, failed durable proof readback, and
recovery from an interrupted owner. UNKNOWN or malformed manager, unit, and inventory observations
must remain unresolved, and cancellation during cleanup must retain ownership until cleanup settles.
Host systemd access in this fixture must fail the check if reached. These checks establish offline
composition behavior only; M2-P3 host containment and live
systemd acceptance remain separate gates.

The accepted transport amendment above is narrowed by this port-completeness requirement: its phrase
"fake process-use supervisor" does not authorize replacing the concrete supervisor or omitting any
host-facing port used by launch, active cleanup, or abandoned recovery. Ordinary startup remains
`FIXED_FAKE_V1`. This amendment closes no P2, P3, or M2 exit criterion.

## Accepted M2-P2b active-generation process-use gate

Status: accepted offline after independent Sol review on 2026-11-07 with no blocking findings.
The standalone P2b-1 gate primitive, P2b-2a external AppServer session boundary, P2b-2b exact
`OBSERVED` append/readback in the standalone journaled launcher, and P2b-2c acquisition-backed
profile-lock duplication are accepted offline. The P2b-2 owner-task mediation contract is accepted
offline as a protocol amendment. The Task-side Codex adapter now routes through the owner request
port and is accepted offline as P2b-2q; ProductRuntime generation wiring and quota-observer
composition remain open. These slices
define a future process-bound composition only; current startup remains `FIXED_FAKE_V1`, and they
grant no Codex startup selection, provider, account, model, paid, or live-action authority.

### Authority, gate, and lock order

The active authority is minted by the claimed `ProductRuntimeGeneration` only while it holds the
exact owner lock and revalidates the exact runtime/generation, `owner.execution_basis ==
CODEX_PROCESS_BOUND_V1`, `head.owner.process == read_current_process_identity()`, `RUNNING`
non-recovery-only head, resource and provider-runtime digests, and retained `RecoveryCapsuleV2`
digest. This Codex-specific predicate is a protocol requirement only: fixed-fake startup does not
provide Codex process-use or recovery authority. Active authority is distinct from prior-owner
recovery authority, which requires a recovery-only fence after the prior owner process is absent.
Pass active authority explicitly to every Project Task and quota runner, launcher, and active
recovery. A short admission mutex/state is distinct from the exclusive process-use lifetime lease.
Under the short mutex, a launch revalidates owner, cancellation and pins; durably writes and
reads back its exact intent; creates the scoped launcher process; waits for bounded launcher
placement/join; verifies the exact unit; and appends and reads back the exact `OBSERVED` record.
This bounded admission section is released after launcher placement and observation are confirmed;
it never waits for the provider process operation to finish. Failure or ambiguity in intent, spawn,
join, exact-unit observation, or `OBSERVED` append/readback closes admission and remains unresolved;
it never retries with a new intent or assumes no scope exists.

The distinct exclusive generation lease covers a Task or quota process-use from before admission
through full provider/quota operation, cancellation, exact scope termination/join, and completion
observation. It serializes all Projects and profiles. Normal RUNNING recovery may stop a process only
after its active lease has drained or transitioned to a state that prevents further authorized
work; otherwise recovery refuses. For STOP cleanup after a failed drain, admission closes and the
exact owner moves to `RECOVERY_REQUIRED` before its revoked lease may be cleaned up. Lock order is
per-Task runner lock, generation
lease, capsule-pinned profile lock, then the short admission mutex for intent/spawn creation and
the scoped launcher/join. Quota visits use their Task lock and the same lease. The launcher passes
the profile lock descriptor into the scope; no separate launcher mutex exists in the current path.
The scope can therefore retain this descriptor after its parent operation is revoked. Recovery
must first revoke/drain the lease and stop only its validated exact unit, then acquire the distinct
profile recovery lock for final evidence. Launch and recovery lock guards are never held together.
Gate-held recovery takes no other Task lock; it returns a Task proof only to its caller already
holding that Task's lock.

STOP uses the same short admission mutex to close admission without waiting on a lifetime lease.
That closure is the STOP linearization point: no process-use intent or launcher creation may occur
after it. STOP waits only for any already active bounded admission section to finish, then commits
`BEGIN_STOP` under `GenerationDispatchHandoff`, releases the handoff, signals cancellation, and
drains all lifetime leases admitted before closure. If the durable STOP commit
fails after closure, admission stays closed and cannot reopen; apply exact-owner recovery handling
when its identity can still be verified. `GenerationDispatchHandoff` remains the separate short
Task request-send/STOP fence. No code may wait for a generation lease while holding it. Quota
launches use admission even though they send no Task request.

Normal STOPPING cleanup authority is separate from active RUNNING dispatch authority and from
prior-owner recovery authority. A cleanly cancelled operation that terminates and joins all its
scopes does not by itself require `RECOVERY_REQUIRED`; the owner may write `STOPPED` while alive
only after complete drain. If a lease does not drain, close admission and transition the exact
still-owned generation from `STOPPING` to `RECOVERY_REQUIRED` before using cleanup-only authority.
That authority revalidates owner identity and process, owner lock, capsule/settings pins, and exact
journal membership before every exact stop or proof append. It permits cleanup of validated units
only: no Task proof consumption or new work. If revalidation or cleanup is uncertain, no `STOPPED`
claim is made. After a clean STOP, the child exits and the parent confirms exit and lock release.

Cancellation validation is phase-specific. New intent persistence and launcher admission require
the exact owner to remain `RUNNING` with cancellation unset. During a clean `STOPPING` drain,
cancellation is expected to be set; that operation may only terminate/join already admitted scopes
and record post-stop observations bound to the exact owner and STOP identity. In
`RECOVERY_REQUIRED`, only cleanup authority for the exact still-owned process may act; it must
revalidate owner identity/process, lock, capsule/settings pins, and journal membership before an
exact stop or proof append. A cancellation value or owner/STOP identity inconsistent with the
current phase fails closed: no intent, spawn, stop, proof, or Task mutation proceeds.

### Exact evidence and fail-closed outcomes

Before intent persistence and spawn, the lease revalidates the RUNNING phase, unset cancellation,
settings, capsule, profile, and provider-runtime pins. After scope join and before accepting
observations, it revalidates the applicable STOP or RUNNING phase and exact owner/STOP identity. A
Task record must match the full `ProviderInvocationKey` (`scope`, `attempt_id`, `request_id`), retained
invocation plan, exact Attempt, provider, and profile. A quota record has its own exact
quota-observation ID and cannot satisfy a Task proof. The record also binds owner Runtime,
generation, capsule digest, and exact unit.

Recovery snapshots every page of the current generation/capsule journal and rejects duplicates,
page gaps, changed membership, or unmatched records. Under active recovery or the exact-owner
cleanup-only authority, it stops only the exact unit of a validated record; unknown or mismatched
units are untouched. After revoking any lease that can still act, it checks the exact unit and
initial cgroup snapshot, then takes the capsule-pinned profile recovery lock for fresh final
unit/cgroup/manager observations, inventory, stable-journal validation, and exact `PROVEN_EMPTY`
append/readback. Revalidate owner, settings, capsule, and journal membership before every cleanup
action, proof append, and proof consumption. A Task proof is one-use, tied to the active lease/pass,
exact invocation key, record, and unit. ProductRunner re-reads and validates it under the Task lock
and lease before proof-dependent Task mutations. Both stay held through durable writes.

Proof consumption races with STOP through the short admission mutex. A begin-consume transition
revalidates the proof and owner under that mutex before any Task write. If ProductRunner marks the
proof consumed before STOP closes admission, cancellation is deferred for that bounded write phase;
it may finish while retaining the Task lock and lease, and STOP waits for the lease to drain. If
STOP closes admission first, or the proof has not passed final validation, discard it before the
first Task write and leave the Attempt for later reconciliation. Once STOPPING, that lease may
complete only this already-consumed write phase; it cannot start another process-use. Proofs
cannot be cached, replayed for another Task/Attempt/request, or reused after lease release.

STOP closes admission and cancellation drains admitted leases; a later launch must neither write
intent nor spawn. A clean cancellation is not recovery failure. A lease that cannot drain requires
the exact still-owned `RECOVERY_REQUIRED` transition before cleanup-only stop/proof. Busy locks,
partial/ambiguous journal writes, unresolved launcher creation, late launches, unknown units or OS
observations, incomplete membership, changed pins, or stale proof produce no proof and no Task
mutation or new launch. Keep admission closed; if exact drain, owner transition, or revalidation is
unavailable, do not stop an unvalidated unit or claim recovery completion/`STOPPED`. No
profile-only fallback, stale proof reuse, or Codex startup selection is allowed. A later child uses
only the prior owner's retained capsule and journal. M2-S1/M2-S2 and live/provider authority remain
closed.

## Accepted M2-P2b-2 owner-task admission mediation

Status: accepted offline after independent Sol review on 2026-11-07 with no blocking findings.
This amends the accepted P2b admission boundary: the bounded section now includes launcher
placement/join, exact-unit observation, and `OBSERVED` append/readback. Source documentation commits:
`a222c37`, `51d5dcb`, and `e847287`. This is a protocol change only, not implementation authority;
Product/Codex wiring remains open. Current startup remains `FIXED_FAKE_V1`, and no Codex startup
selection, provider execution, or S1/S2/live authority is authorized.

### Source facts and ownership boundary

Current `ProductRunner` awaits `adapter.execute` in its runner task
(`src/agent_harness/core/product_runner.py:1112`). Codex `_drive_inner` acquires the profile lock
and creates `ScopeLaunch` (`src/agent_harness/providers/codex/adapter.py:789-823`), then starts the
client through `_race` (`adapter.py:846`); `_race` creates and drains child tasks
(`adapter.py:924-937`). `GenerationDispatchHandoff` starts the submitted request as a child task and
can create a cleanup task (`src/agent_harness/core/product_dispatch.py:83, 142`). Scoped launch
passes the lock descriptor to `systemd-run` and `_await_join` returns when launcher placement is
observed, not when the provider process exits (`src/agent_harness/providers/codex/launch.py:609-623`).
Owned-mode `AppServerClient.start()` spawns the process and creates reader, stderr and watcher tasks
(`src/agent_harness/providers/codex/client.py`). Its owned-mode `close()` starts teardown, which
signals the process group and stops/proves the exact scope unit. P2b-2a adds an external stream-only
session entry point, but that session still creates and owns its protocol tasks; it does not
transfer them to a parent supervisor.
The existing adapter and ProductRunner child-task shapes cannot pass the task-affine P2b-1 lease
between their owning tasks. The external session API supplies only protocol streams; it does not
mediate that lease or transfer protocol-task ownership. These shapes motivate the accepted mediation
contract; this slice does not implement it or claim the current code already satisfies it.

### M2-P2b-2a implemented external AppServer session boundary

Status: implemented and accepted offline after independent Sol review on 2026-11-07. Source commits:
`d1113d9`, `6d277db`, `26a2a40`, and `c230bd6`. The focused client command
`uv run --locked pytest -q tests/unit/test_codex_app_server_client.py` passed 68 tests. Scoped Ruff
check/format, mypy, diff, and ASCII checks passed; the full suite was not run.

`AppServerClient.from_streams()` returns an `ExternalAppServerClient` over `AppServerStreams`.
`AppServerStdin` exposes only write/drain and `AppServerReader` only read/readline. The external
session receives no `LaunchSpec`, `ScopeLaunch`, `ProfileLock`, `asyncio.subprocess.Process`, raw
transport, file descriptor, or process-control API. It performs the normal initialize handshake
over the supplied streams. A supervisor-driven close or fatal protocol failure drains local protocol
tasks and drops wrappers without closing physical parent-owned endpoints. It does not control the
process, stop a scope, or report process termination/containment; external `close()` returns `None`
and `termination` remains unknown.

When a server-request handler initiates close, the client starts teardown without awaiting that
handler. A later external close from outside the session task group awaits teardown and joins the
recorded handler; caller cancellation is deferred until both have completed.

This slice does not implement the parent Process supervisor or adapter-side session close/join
before parent cleanup, ProductRunner admission pumping, adapter process-lifecycle split,
Task/quota/STOP/recovery wiring, or Codex startup selection. The accepted P2b-2 contract requires
that join as part of future integration. Startup stays `FIXED_FAKE_V1`; M2-S1/S2 and live gates
remain closed.

### Accepted P2b-2 protocol-task ownership clarification

Status: accepted offline after independent Sol review on 2026-11-07. This protocol clarification
resolves the task ownership boundary introduced by P2b-2a. It does not implement or authorize
Product/Codex wiring.

`ExternalAppServerClient` owns its protocol reader, stderr and server-request tasks as a private
session task group. Its `close()` cancels and joins that group, drops restricted wrappers, and does
not close physical endpoints or control the process or scope. The adapter child must call and await
`close()` from a task outside the session task group before sending its typed finish/abort request.
When a handler initiates `close()`, that handler call may return to avoid self-join; the later
adapter-side `close()` must join the recorded handler and session teardown. If session close remains
unresolved, no terminal cleanup reply, recovery proof, proof-dependent Task/Run write, or lease
release is allowed.

The parent supervisor owns the `Process`, physical stream endpoints, process watcher, and the
admission, abort, stop, teardown and exact-unit cleanup tasks. The owning coordinator tracks and
joins the adapter child and every parent-owned helper task. Adapter-child completion is permitted
only after the external session has joined its private task group and received a terminal cleanup
reply. Terminal cleanup replies are RESOLVED-only: the exact scope must be proven empty and the
profile-lock descriptor ordering below must be satisfied. If cleanup is uncertain, the owner keeps
unresolved state internally and sends no terminal reply; the child remains waiting during normal
operation. During cancellation drain, the pump cancels and joins the child without a terminal
acknowledgment. The owning coordinator must retain its lease and Task lock until recovery permits
release; the standalone pump owns no lease. This is structured ownership through the session's
close/join contract; the supervisor does not receive or manipulate the session's internal task
handles. A close that blocks or fails to join keeps the operation unresolved and prevents lease or
Task-lock release.

### Accepted exact external session-join receipt

Status: implemented and accepted offline after independent review on 2026-11-08. The external
session returns an opaque `ExternalAppServerJoinReceipt` after its private task group and any
handler-initiated close have joined. The receipt is bound to the exact `AppServerStreams` instance
claimed by that session; matching a replacement container or an unrelated session is rejected.
`OwnerProcessUsePort.request_resolution` requires the receipt as a keyword-only capability.

The eventual owner coordinator must compare the receipt with the exact streams retained for that
process-use placement before accepting FINISH or ABORT. An opaque request ID, result ID, terminal
status, or caller-supplied boolean does not prove that the protocol task group joined. Missing or
mismatched evidence keeps resolution unresolved and prevents terminal replies, recovery proof use,
Task/Run writes, and lease release. This receipt proves only protocol-task join; the parent still
owns process exit or exact stop, scope-empty observation, endpoint closure, and profile-lock
descriptor ordering. The owner request pump and that comparison are not implemented by this slice.

### Accepted owner-task coordinator contract

The `ProductRunner` owning task acquires the per-Task runner lock and then the generation lifetime
lease. It starts the adapter/observer as tracked child task(s), but never passes the lease to them.
The owning task itself services a typed, bounded request/reply admission port while tracking child
completion. It may wait on a port-ready notification and child completion together; any helper wait
task is owned, canceled and joined by that same coordinator. There is no detached pump task. The
owning task keeps the Task lock and lease through adapter completion, exact current-pass recovery
proof validation/consumption, and all proof-dependent durable Task/Run writes; it releases the lease
before releasing the Task lock.

Each child launch request is a value, not authority. It binds the active owner Runtime/generation;
for Task launch, the complete `ProviderInvocationKey` and exact current Attempt/plan; for quota, the
exact quota-observation ID; and the pinned capsule, profile/settings identity, `ScopeLaunch`, exact
`LaunchSpec` (argv, environment and working directory), and held profile-lock identity. The child
keeps its original profile lock open and held until a successful parent reply or a fully aborted and
drained request. The parent compares every field to the active generation and durable records,
revalidates all resource/provider/settings/capsule pins, and verifies the held lock's fd and path
identity against the pinned profile. It duplicates the fd, rechecks the duplicate and path identity,
and uses only that parent-owned duplicate for the scope. `fstat` and path identity are not proof that
the fd currently carries an active `flock`. The parent must verify active flock capability on the
exact pinned file using an independent no-follow open and nonblocking exclusive-lock probe. If the
probe acquires the lock, the parent retains that fd as its own lock and uses it for the scope. If the
probe reports contention, the parent may use the duplicated child fd only with a parent-verifiable
acquisition capability tied to the successful lock operation for that exact open file description.
If it cannot establish either parent ownership or that active child capability, it refuses before
intent/spawn. Metadata, a `held` flag, fd number, object reference or path identity alone never
proves active flock authority.

The in-process request port keeps the launch request immutable and data-only. It receives the child's
acquisition-backed `ProfileLock` through a separate keyword-only borrowed `lock_source` argument.
The owner validates that source against the request and independently verified capsule/profile pins,
then creates and uses only its own `ProfileLockDuplicate`. The argument is a capability for
validation and duplication; it does not authorize spawn or transfer ownership of the child's
original descriptor. The child must keep its original held until the parent sends a terminal reply.
Passing the Python object alone does not enforce that lifetime. Cancellation, child drain and
terminal-reply ordering remain responsibilities of the later owning-task coordinator.

This interface detail was independently reviewed and accepted offline on 2026-11-07. It clarifies
how the accepted lock verification requirement enters the in-process port; it does not change the
authority or lifecycle requirements above.

For each request, the owning task enters `lease.admission()` and revalidates RUNNING phase,
cancellation unset, owner identity/process, generation, exact Task or quota membership, capsule,
profile/settings and provider pins. Under the accepted amended P2b boundary, this section durably
writes and reads back the exact intent; performs bounded `systemd-run` creation and bounded
`_await_join`; performs a bounded exact-unit observation; and appends and reads back the exact
`OBSERVED` record within a bounded storage deadline. STOP closure waits for this complete
bounded section; no launcher placement, unit observation, or journal readback may wait on provider
process exit. If any bound is exceeded, admission fails closed and remains unresolved. The
section ends after placement and observation are confirmed, never after provider operation
completion. A launch-placement reply returns only the process's restricted protocol/stream
capability and opaque request ID/result. It does not contain `asyncio.subprocess.Process`,
`ScopeLaunch`, `ProfileLock`, an fd, or process-control methods. The child uses only restricted
streams for provider protocol work; it has no direct or ambient spawn path. Task and quota launches
use the same port, lease, validation and admission sequence; their exact journal identities remain
distinct, and a quota observation can never satisfy Task proof.

Future implementation must split protocol/session behavior from subprocess and scope lifecycle, or
provide equivalent owner-authorized callbacks. `ExternalAppServerClient.start()` does not spawn.
The parent supervisor scaffold is implemented and independently accepted offline: it retains the
Process, profile-lock duplicate and watcher; checks owner-task identity and the exact session-join
receipt; and defers cancellation while bounded waiters join. It still returns `UNRESOLVED`, retains
the duplicate, and performs no exact-unit stop or fresh cgroup emptiness proof. It is not wired to
ProductRunner, Task/quota dispatch, or STOP/recovery. A standalone bounded
`ProductProcessUseRequestPump` primitive is implemented and independently accepted offline. It runs
one tracked Task or quota child in its owner task and services typed launch and resolution messages
through a bounded queue, requiring the session-join receipt to match the exact placement streams.
Cancellation drains and joins child/waiter work and preserves captured resolution messages. The pump
does not supply cleanup authority or prove process termination, exact-unit stop, or scope emptiness,
and it is not integrated with this supervisor, ProductRunner, Task/quota dispatch, or STOP/recovery.
This scaffold does not change any authority or lifecycle requirement below. The external session
owns its private reader, stderr and server-request tasks and `close()` cancels/joins them before dropping restricted
wrappers. Its adapter caller must await session close from outside the session task group before it
sends a typed finish/abort request. This also joins a handler that initiated close. The session does
not close parent-owned physical endpoints, trigger process teardown, signal the process group, wait
on or terminate the process, or stop/clear the unit.

The parent supervisor owns the actual `asyncio.subprocess.Process`, physical streams, process
watcher, teardown, abort, exact-unit stop and final cleanup. It registers and joins every parent-owned
task under the owning coordinator. A child cleanup request is sent through the typed port and
awaited; the parent performs bounded process teardown, scope observation and task joins before
replying. The only terminal reply is RESOLVED, and it is forbidden until session tasks are joined,
exact scope emptiness is proven, and the accepted descriptor ordering is satisfied. If these facts
are uncertain, the owner records no-reply unresolved state; the child remains pending, and
admission, lease release, proof consumption and Task/Run writes stay blocked. A blocked session
join or any other unjoined task keeps admission closed. This ownership boundary must be enforced by
the interfaces, not by convention or by hiding a raw Process handle in an object.

The parent retains ownership of each scope/process handle and all admission, abort, stop and cleanup
work. The child has no independent scope stop/abort authority; it requests and awaits parent
resolution. The restricted stream capability exposes no `terminate`, `kill`, `wait`, `Process`, or
scope-control operation; closing a stream cannot terminate the process or stop/clear the scope.
Split protocol close from scope teardown: child protocol completion sends a typed finish/abort
request and waits for a terminal cleanup reply. The parent retains the actual process handle, waits
for exact provider exit or performs the phase-authorized exact stop, then observes and proves the
exact scope empty. On normal success and on a resolved abort, it closes its duplicated profile-lock
fd, any independently acquired parent-owned lock fd, and every redundant duplicate before sending
the terminal cleanup reply. The child keeps its original fd open through that reply, then closes it
and exits; the owning coordinator joins the child. Only after that join and confirmation that every
provider-inherited fd and all parent-owned profile-lock descriptors are gone (including the
independent-lock fallback) may it acquire a profile recovery lock or append/consume recovery proof.
The same fd ordering applies to success and failure; any unproven scope emptiness or uncertain
descriptor identity remains unresolved with the fds retained.

The external session owns and joins reader, stderr, and server-request tasks through its awaited
`close()` contract. The parent process supervisor owns and joins watcher, teardown, and exact-unit
cleanup tasks. Adapter-side cleanup subprocess/tasks must be structured and joined before the
adapter child reports completion; the parent tracks and joins that child plus every parent-owned
launch, abort and cleanup task. A `RECOVERY_REQUIRED` fence may authorize external cleanup of a
validated exact scope, but it never permits releasing the local lifetime lease, Task lock, owner
lock, or any child/cleanup task that has not joined. If local work remains unjoined, no proof or
Task/Run write is allowed. Recovery-lock acquisition and proof append wait until all local tasks
have joined and all inherited and parent-owned profile-lock descriptors are gone, including an
independent-lock fallback and every redundant duplicate.

On cancellation before launch reply, the parent either rejects before intent or runs the exact
bounded abort/observation path, closes its duplicate only after exact emptiness is proven, and then
returns RESOLVED. The child closes its original only after that reply. Ambiguous intent/readback,
launcher creation, unit observation, `OBSERVED` append/readback, or reply delivery closes admission
and stays unresolved without a terminal reply. Never retry with a fresh intent or claim that no
scope exists. The owning coordinator retains the lifetime lease and owner lock until every local child,
launcher and cleanup task is joined; a recovery fence does not waive that drain. Unjoined work,
unknown units, changed fd/path identity, or uncertain cancellation produces no proof, Task mutation,
new launch, or owner `STOPPED` claim.

The resolved-only terminal-reply clarification was implemented and independently accepted offline
on 2026-11-08 with no blocking findings. The request value permits only `RESOLVED`; unresolved
cleanup uses an internal no-reply outcome. During cancellation drain, the standalone pump cancels
and joins the child without sending a terminal acknowledgement. Source commits: `de85c5e` and
`32b2cbb`. This changes no cleanup authority and does not claim that the current standalone pump
proves scope emptiness or descriptor ordering. The full repository suite was not run.

The request pump never holds `GenerationDispatchHandoff` while waiting for a child, profile lock,
scope placement, or port reply. STOP closes admission under the same admission primitive; queued
requests fail before intent. It then commits `BEGIN_STOP` under the accepted handoff, releases that
fence, signals cancellation and drains the lease. If STOP closes while bounded admission is active,
it waits only for that admission result; no later request can start. The owner replies or aborts the
in-flight request, drains its child and scope work, and follows the accepted STOP/proof arbitration.
Normal STOPPING cancellation does not itself force recovery. If any child or cleanup task remains
unjoined, do not release the lease or Task lock, consume proof, write STOPPED, or allow a new visit;
on failed drain, use only the accepted exact-owner `RECOVERY_REQUIRED` cleanup path. There is no
profile-only fallback.

Future implementation acceptance requires race tests for Task and quota request symmetry; exact
key/observation and pin
validation; fd duplication, replacement and close lifetime; admission-through-`OBSERVED` with a
live provider process still running; intent/spawn/observation/reply ambiguity; cancellation before,
during and after admission; queued request versus STOP closure; Task-lock/lease release order; proof
freshness through durable writes; and join failure for adapter, scope, abort and cleanup tasks. The
tests must show no Handoff/admission deadlock, no direct child spawn, no detached pump, and no
release of the task-affine lease until every child and owned cleanup is complete. Any uncertainty
fails closed with no Task mutation or launch. These tests remain required and were not run during
this documentation-only contract acceptance. Current startup stays `FIXED_FAKE_V1`; the accepted
P2b-2 contract grants no Codex selection, provider/account/model/paid action, or S1/S2/live
authority.

### Accepted M2-P2b-2i active-owner process cleanup authority contract

Status: design contract independently accepted after Sol review on 2026-11-08. This contract is
additive to the accepted owner-task coordinator contract above; it does not implement or authorize
Codex startup, provider execution, systemd action, live account use, or paid behavior. Startup
remains `FIXED_FAKE_V1`.

The current `RecoveryStopGuard` is for recovery of an already fenced prior owner. It requires the
recovery-only Product state and cannot authorize cleanup while the Product generation is still the
current live owner. Active cleanup requires a separate owner-task-bound guard. A FINISH/ABORT request,
external session-join receipt, launch placement, process handle, journal row, or caller callback is
only evidence/input; none issues that guard or authorizes a stop by itself.

#### Issuer and exact operation binding

Only the Product owner coordinator may issue the active cleanup guard, while running in the same
asyncio task that owns the current generation lifetime lease and the exact Task lock. It binds the
guard to the active owner identity and current process identity, retained `CODEX_PROCESS_BOUND_V1`
basis, Product resource digest, pinned provider/settings digest, retained RecoveryCapsuleV2 digest,
generation lease identity, Task lock identity, and the exact Task-or-quota operation. It also binds
the capsule-pinned manager anchor, exact process-use intent, and its durable `OBSERVED` event.

For Task work, the operation key includes the complete `ProviderInvocationKey`, matching Attempt,
and plan digest. For quota work, it includes the exact quota-observation ID; quota identity cannot
satisfy Task proof. The process-use ID must be unique in the exact current generation journal, and
the intent, full digest, request/result IDs, provider/profile/settings pins, unit name, and
`OBSERVED` InvocationID/ControlGroup must match the retained operation and capsule. Missing or
ambiguous `OBSERVED` evidence is unresolved and grants no stop target.

The guard is valid only in its captured owner task and while all bound owner, lock, lease, resource,
provider, capsule, journal, manager-anchor, and phase facts still match. It does not derive authority
from the cleanup request or join receipt. Revalidate these facts immediately before each stop and
after each bounded systemd action. The standalone `RecoveryStopGuard` remains distinct and
recovery-only; an active guard cannot be reused after owner exit or for a later generation.

#### Phase-specific permission

- `RUNNING`: permit cleanup only for the exact already-admitted Task or quota operation while its
  lifetime lease is active. Do not reopen admission, start another operation, or treat FINISH/ABORT
  as permission. A natural provider exit may proceed to fresh proof; a still-active unit may be
  stopped only after the exact identity and intent checks below.
- `STOPPING`: require the exact durable pending STOP command for this owner generation and the
  cancellation signal caused by that command. Admission is already closed. Cleanup may cover only
  an operation admitted before STOP; queued work must be refused before intent or spawn. A generic
  cancellation, stale STOP identity, or child request cannot authorize this phase.
- `RECOVERY_REQUIRED`: require the still-current owner identity and process, held Product owner
  lock, and a verified transition written by that same generation. Admit cleanup only for already
  retained scopes; permit no new Task/quota work, provider calls, Task/Run writes, or successful STOP
  confirmation. If the owner has exited or the control head is recovery-only, this active guard is
  unavailable and the existing prior-owner recovery coordinator is required.

Every phase requires the same exact generation, operation, capsule, manager anchor, durable intent,
and `OBSERVED` identity. Phase changes revoke prior authorization except where the exact admitted
operation remains eligible under the matching STOP or RECOVERY_REQUIRED transition. The lease and
owner/task locks remain held across revalidation; an owner-state label alone never grants cleanup.

#### Stop, empty-scope proof, and reply ordering

The active guard authorizes only the exact unit from the retained V2 intent. Before stopping, take a
fresh exact-unit observation and compare unit name, description, slice, InvocationID, and
ControlGroup with the durable `OBSERVED` record. Validate the manager anchor separately against the
capsule-pinned manager identity; manager identity is not an `OBSERVED` unit field. Recheck the live
guard immediately before invoking the exact-unit stop helper. A different unit or manager identity,
missing `OBSERVED`, changed pin, failed query, timeout, or ambiguous stop remains unresolved; never
search by profile prefix or retry with a new intent.

Natural exit and stop-command completion are not proof of an empty boundary. After either path,
validate the manager anchor, obtain a fresh terminal/absent exact-unit observation, capture one
complete fresh cgroup-v2 subtree snapshot for the intent-bound ControlGroup, then repeat exact-unit
and manager-anchor validation. Both unit observations must be compatible with the retained unit
identity; any present InvocationID or nonempty ControlGroup must match the durable observation. Apply
the existing [exact-unit observation transition matrix](#exact-process-scope-journal): reject
`ABSENT` to present and pruned-stopped to exact-present transitions; allow exact-stopped to absent
only under the matrix's complete subtree check. The snapshot must be complete and prove the exact
subtree empty. The stop command's return code, process watcher, one unit observation, or one cgroup
snapshot alone is insufficient.

Run privileged orchestration in the owning task. Use deadlines around awaited phases without
detaching or canceling the authoritative cleanup coroutine. Track and join every parent-owned
subprocess, watcher, observation, and cleanup helper before sending `RESOLVED`. A deadline or
cancellation is uncertainty, never permission to release a descriptor or issue a terminal reply.
If cleanup cannot finish, transition to the exact verified `RECOVERY_REQUIRED` state where
possible, keep admission closed, and retain all still-held owner/Task locks, the generation lease,
parent lock duplicates, and unjoined cleanup work.

Live cleanup does not append or consume `PROVEN_EMPTY`; that event belongs to prior-generation
recovery. After the exact scope is proven empty and every parent-owned cleanup helper has joined,
close every parent-owned profile-lock descriptor before sending the child-facing `RESOLVED` reply.
The child closes its original descriptor only after that reply, then exits; the coordinator joins the
child and any remaining local helper tasks. Only after descriptor closure and all joins may the
coordinator acquire a profile recovery lock, consume current-pass proof, or perform proof-dependent
Task/Run writes. A failed or unproven cleanup sends no terminal reply and does not release the lease
or Task lock. `RESOLVED` means cleanup is complete, not that the provider Task succeeded; provider
outcome stays a separate fact.

#### Independent review and implementation acceptance

The independent review approved the issuer, phase and cleanup protocol after clarifying helper join
ordering, manager-anchor comparison, and observation transitions. Review must challenge
foreign-task issuance/use, wrong owner/process/lock, basis or digest changes,
foreign or replayed journal identity, stale or substituted InvocationID/ControlGroup, and every
phase transition. Failure tests must cover owner cancellation during stop, observation, and child
drain; delayed or unjoined helpers; stop timeout followed by a continuing systemd job; unit exit
without empty cgroup; changing manager anchors; descriptor close order; and refusal of `PROVEN_EMPTY`
in live cleanup. Prove that unresolved cleanup emits no terminal reply and cannot release the lease,
Task lock, owner lock, parent duplicate, proof, Task/Run write, or `STOPPED` claim. Use offline fake
systemd/profile/process fixtures only. Keep live gates closed.

### M2-P2b-2m owner-held active-operation binding clarification

Status: design clarification accepted offline after two independent Sol reviews on 2026-11-08,
with no blockers. This is a design-only clarification: it has no runtime cleanup or live behavior,
does not amend the accepted 2i authority contract, and does not change current startup. It resolves
the source-level gap between that contract and the current owner-task pump interfaces. The next
implementation slices proceed as separately scoped and reviewed tasks under the approved M2 plan.

Before any process-use intent or launcher action, the claimed `ProductRuntimeGeneration` coordinator
creates an owner-held operation-binding object inside the exact ProductRunner asyncio task that
already owns the generation lease and Task-lock capability for that visit. Binding creation,
revalidation, intent persistence/readback, bounded launcher creation/join, exact-unit observation,
and `OBSERVED` append/readback all occur inside the bounded `lease.admission()` section. That
section ends only after `OBSERVED` is verified; it does not remain open across provider runtime.
The operation binding, lifetime lease, and Task lock remain held by the owner task through the
provider operation and cleanup resolution. Creation validates and retains those exact lease and
lock objects, their owner task, current owner identity/process, and `CODEX_PROCESS_BOUND_V1` basis.
It snapshots the resource digest, provider-runtime/settings digest, retained RecoveryCapsuleV2 and
digest, generation, exact TaskKey, and capsule-pinned manager-anchor identity. The object exposes no
raw fd, Process, raw stream endpoints, or subprocess capability through child messages. The
placement may expose only the accepted restricted stream wrappers; owner resources remain in the
coordinator's private operation state. The retained manager-anchor identity is a pin only, not a
live exact-stop capability.

For Product Task and quota launches, pass that retained snapshot into the journaled launch context.
The launcher captures a fresh capsule-bound `PrelaunchManagerRoot` and compares the complete
`ManagerAnchorSnapshot`, excluding only `observed_at`, before persisting intent or spawning. A
missing or changed snapshot refuses before the process-use journal is mutated or a process is
started. The held capture remains subject to the launcher's existing revalidation around spawn and
observation. Non-Product callers may omit this optional expected snapshot and retain their existing
launch behavior.

The binding identifies exactly one operation kind. A Task operation records the complete
ProviderInvocationKey, exact Attempt ID, retained invocation plan digest, provider/profile and
settings pins. The invocation scope's Project and Task must exactly equal both the enclosing
TaskKey and the Task-lock capability's TaskKey. A quota operation records the exact
quota-observation ID and the exact TaskKey of the enclosing admitted Task visit that owns its lease
and Task lock. The child request schema need not be expanded with Task identity for quota: the
owner-held binding supplies it, and a request or journal record registered against another TaskKey
is refused. Quota evidence never satisfies Task proof. Task and quota identities are disjoint and
cannot be substituted for one another.

The owner-held object is created before intent persistence or spawn and advances only through
owner-task methods that verify its current phase. It retains the exact launch request and
supervisor association, process-use intent and full digest, durable `OBSERVED` append/readback,
placement request/result IDs, exact stream identity, external-session join receipt state, and
descriptor ownership/closure state. It validates that the process-use ID is unique in the exact
generation journal and that the typed intent and `OBSERVED` event match the bound owner, operation,
capsule, provider/profile/settings, unit, InvocationID, and ControlGroup. The capsule-pinned
manager-anchor identity is revalidated separately; it is not an `OBSERVED` unit field. Missing,
ambiguous, substituted, replayed, or changed facts keep the binding unresolved and authorize no stop.

The active cleanup guard is issued only by the generation coordinator from this retained binding,
in the same owner task, after exact `OBSERVED` readback and current owner/lease/Task-lock/pin/phase
revalidation. A callback, launch request, pump message, placement, join receipt, process handle, or
journal row cannot construct or recreate the binding or guard. The pump remains a bounded routing
primitive: its child messages contain only protocol data and restricted streams, while resolution
IDs and a matching join receipt route to the already-retained operation state and never reconstruct
authority. Ambiguous admission remains in that owner-held state even if no placement reply exists.

The binding and guard revalidate the exact owner, operation, lease, Task lock, pins, journal facts,
manager anchor, and current phase immediately before and after each bounded stop action. Cleanup
must acquire and use a live capsule-pinned `PinnedManagerAnchor` with the exact-unit stop capability,
verify that anchor against the retained manager-anchor identity, and hold it through stop and
revalidation. Never reuse a closed prelaunch anchor or derive stop authority from the retained
identity alone. The live manager anchor is checked separately from the exact unit's `OBSERVED`
identity. `RUNNING`
permits only the exact already-admitted operation. `STOPPING` additionally requires the exact
durable pending STOP command for this generation and the cancellation signal produced by its
verified commit; generic cancellation cannot authorize cleanup. `RECOVERY_REQUIRED` requires the
still-current owner/process, held owner lock, and verified transition by that generation, and
permits cleanup of retained scopes only. No phase authorizes new Task/quota work. Phase changes
revoke earlier permission except for the same admitted operation under its matching verified
STOPPING or RECOVERY_REQUIRED transition.

An unresolved operation must not unwind through ProductRunner's current unconditional
`_with_process_use` lease-release `finally` or Task-lock context exit. The owner task remains alive
and fenced, retaining the lease, Task lock, owner lock, parent profile-lock duplicates, and all
unjoined cleanup work until cleanup resolves or the owner process dies and responsibility passes
to prior-owner recovery. Cancellation and deadlines during cleanup record uncertainty; they do not
cancel/detach the authoritative phase or release its resources. A dead owner cannot issue active
authority; the prior-owner recovery coordinator applies its separate recovery-only contract.

The current `ProcessScopeSupervisor` remains fail-closed `UNRESOLVED`; this design does not add
its stop or empty-boundary proof implementation. Unresolved cleanup sends no terminal reply,
performs no proof or Task/Run write, and cannot confirm `STOPPED`. This clarification claims no
supervisor integration, terminal-reply integration, or Codex/Product launch wiring.
Startup stays `FIXED_FAKE_V1`; no systemd, provider, model, account, paid, or live operation is
authorized beyond the offline fake fixtures named above.

Future implementation acceptance tests, using offline fake profile/systemd/process data, must
reject foreign-task issuance and use, context reuse, wrong or inactive lease/Task lock, fixed-fake
and recovery-only owners, stale/replayed/substituted Task or quota operation, cross-Task quota
substitution, changed pins/phase, wrong or missing `OBSERVED` identity, and generic cancellation in
STOPPING. They must also cover admission ambiguity before placement; cancellation during stop,
observation, join and child drain; unresolved no-reply retention of lease/Task/owner locks,
descriptors and unjoined work; and successful resource release only after resolved cleanup and
required reply/join ordering.
These implementation tests have not been run. The three implementation slices in the M2 plan
remain the next work under separate scoped briefs, focused failure tests, and independent review.

## Problem

The Product recovery coordinator currently accepts a `ProcessBoundary(profile_id)` callback, while
the fixed child supplies none. Codex constructs scope unit names from a profile ID and a Task-local
Attempt ID, but does not retain the exact unit in durable state. The Codex recovery callback takes a
profile lock and clears every matching unit for that profile. Its executable, profile root, systemd
settings, and manager context are not pinned by the Product owner generation. A later process cannot
prove that a current catalog entry names the same profile home or that a matching unit belongs to the
interrupted Attempt.

For legacy owners, an absent callback or missing identity keeps the prior generation fenced. For a
verified `FIXED_FAKE_V1` owner only, Product recovery may supply a code-owned empty process-boundary
proof when no callback was injected, because this fixed composition launches no provider process.
Before using it to mutate an interrupted Task, recovery also validates that the exact retained
invocation request and Attempt lineage identify `FakeProviderAdapter` (`provider.fake`,
`adapter.fake`, and the fixed adapter version). Missing, malformed, or other provider identities
remain unresolved without Task mutation or a recovery-completion marker. This proof does not resolve
unknown external-action outcomes. A profile name, lock release, dead owner PID, or prefix-matched
unit is not sufficient cleanup authority.

## Immutable generation capsule

Before `CLAIM_START`, the Runtime bootstrap constructs a canonical, bounded, secret-free recovery
capsule from the exact provider configuration that the generation will use. The Project set and
provider profile set are fixed for the generation. Adding or changing a provider profile's home or
execution settings requires a new generation; the active catalog may still revoke or narrow
permission, and every action boundary must recheck those live restrictions.

The versioned compact ASCII capsule records at least:

- Runtime ID, candidate generation, capsule format, provider ID, and supported adapter/CLI identity;
- exact provider executable and explicitly allowed launcher executable paths, with physical file
  identities, owner/mode checks, and a content digest or revalidated immutable package identity;
- each selected profile ID, exact profile root and home paths, directory identities, and the exact
  pre-provisioned profile lock path and file identity;
- the resolved systemd user-manager identity, UID, runtime-directory and cgroup-root identities,
  launcher environment allowlist, exact `systemd-run`, `systemctl`, and `env` paths and identities;
- every relevant call, join, termination, and cgroup-observation timeout;
- the explicit Project/profile membership from the generation's pinned configuration; and
- when a `product-provider-runtime.json` file is present, its exact file-byte SHA-256 digest. The
  digest binds every setting byte, including app-server PATH, and is compared with the
  parent-child launch pin before capsule reuse or `CLAIM_START`.

The capsule contains no authentication bytes, provider session files, prompt content, Task data,
ambient environment, or secret values. It is stored as immutable canonical bytes in the existing
Product invocation store under a generation-qualified key. The store computes its SHA-256 digest.
`CLAIM_START` validates that the capsule Runtime ID and candidate generation match the owner
identity it is about to create, then atomically records that capsule's digest in the new Product
owner history. Every later owner transition retains it. The prior generation's owner history keeps
its own digest through recovery. An orphan capsule written before a failed claim grants no
authority. A recovery child loads only the prior owner's retained digest, verifies the exact bytes
and all physical identities, and never rebuilds an old capsule from today's catalog or environment.
The profile lock file and profile directories must be provisioned before claim; recovery never
creates or replaces them.

The owner-control serialization change is Product-only. Existing `EMPTY_OWNER_ONLY` and
`FIXTURE_DISPATCH` request, receipt, history, and database bytes remain unchanged. Capsule format,
size, profile-count, path, owner, mode, inode, and digest bounds must be enforced before the
capsule can be retained or a generation claimed.

The owner-history contract has an optional Product-only `execution_basis` field. `FIXED_FAKE_V1`
and `CODEX_PROCESS_BOUND_V1` are supported values. New Product claims must set a basis atomically;
older Product owner records may decode without it but cannot be recovered. The process-bound basis
requires a retained RecoveryCapsuleV2 digest. `EMPTY_OWNER_ONLY` and `FIXTURE_DISPATCH` reject
Product execution provenance while preserving their prior serialized bytes. RecoverAbandoned
carries the exact retained basis and capsule digest, including an absent digest for the fixed-fake
basis. Current startup still selects only `FIXED_FAKE_V1`. Before recovery work, Product recovery
loads any retained capsule by exact digest and validates its canonical bytes, type, Runtime ID, and
generation. It never rebuilds that capsule from current settings. For an existing
`CODEX_PROCESS_BOUND_V1` owner, recovery validates the complete generation journal against the
retained capsule profile set and runs the standalone per-profile coordinator before Project scans.
Any missing profile history, unmatched profile, or coordination failure leaves the generation
`GLOBAL_UNSAFE` without Project scan or completion. The basis is not selected by startup and does
not enable provider dispatch, live execution, or action authority. M2 exit remains open.

### Codex recovery capsule v1 contract

The first offline capsule contract uses `agent_harness.providers.codex.recovery_capsule` and does
not persist capsules or grant Runtime authority. Its exact JSON record has format version 1,
provider ID `codex`, Runtime ID, positive candidate generation, explicit adapter and CLI identity
strings, named identities for `codex`, `systemd-run`, `systemctl`, and `env`, profiles-root and
profile-root, `CODEX_HOME`, `HOME`, and lock physical identities, Project/profile membership, explicit runtime UID and username, the
`systemd-user` manager discriminator, runtime-directory and cgroup-root identities, all
`ScopeSettings` values, and all `ClientLimits` values. Executable records require SHA-256 of the
opened file content. The launcher environment is limited to the explicitly recorded PATH and
XDG_RUNTIME_DIR values; no ambient environment is read.

Canonical encoding is compact ASCII JSON with recursively sorted object keys, escaped non-ASCII
characters, no insignificant whitespace, arrays in contract order, and SHA-256 over the exact
bytes. The decoder rejects duplicate keys, extra or missing fields, noncanonical bytes,
unsupported versions, invalid identities, and digest mismatch. Capsule bytes are limited to 1 MiB,
the selected profile set to 64 entries, Project/profile membership to 16,384 entries, and each
encoded path to 4,096 ASCII bytes. Executables are capped at 512 MiB for streaming digest capture.

Capture takes explicit settings, runtime identity, profile paths, and Project/profile membership.
It requires a pre-existing profiles root and profile roots/homes with the runtime UID and mode
0700, profile lock files with that UID and mode 0600, and an explicit runtime directory with that
UID and mode 0700. Executables, lock files, runtime/cgroup directories, and profile paths are
opened without following symlinks and are never created or repaired. Executables must be root-owned
or runtime-owned, executable, and not group/world writable. Verification compares device, inode,
owner, mode, and executable content digest against the captured capsule, except that a confirmed
boot change permits a different runtime directory device id. That directory is the per-boot user tmpfs: a reboot assigns a new device id
while the inode, owner, and mode stay, and a boot-id change only proves the prior process ABSENT.
A device change on the profiles root or any other durable capsule path remains a mismatch. This
contract/capture module is an implementation slice. The separate format-4 storage slice records opaque capsule
bytes; ClaimStart digest binding, the process-use journal API, process-boundary wiring, and Runtime
recovery remain open and unaccepted.

### Codex recovery capsule v2 capability contract

Format version 2 is an additive offline schema. It preserves the v1 record and adds a named,
digest-verified `busctl` executable identity, its exact canonical path, and the literal observer
protocol identity `busctl-exact-user-unit-v1`. Capture is explicit and performs the same no-follow
physical checks as other executables, including regular-file type, single link, safe owner and
mode, stable replacement checks, and a bounded content digest. Version dispatch retains the v1
public `RecoveryCapsule` API and decodes v2 as a subtype. Version 1 canonical bytes and digests do
not change, and v1 does not contain a `busctl` field or provide exact-unit query capability.

Version 2 is only a capability contract. The locator-bearing process-use intent retains the v2
capsule's exact executable set during validation, including the pinned `busctl` identity; v1
process-use intents retain their existing four-executable set. This does not implement an exact-unit
observer, authenticated private BUSERROR notification socket, profile lock, journal, PROVEN_EMPTY
composition, process wiring, or recovery authority. The opaque capsule store needs no schema
migration; existing v1 capsule bytes are not rewritten or rebuilt. No host systemd query is part of
capture or verification.

An optional lowercase SHA-256 `provider_runtime_digest` field binds a V2 capsule to the exact
`product-provider-runtime.json` bytes used to prepare the candidate generation. It is omitted when
absent, preserving all legacy v1/v2 canonical bytes and digests. New configuration-backed Product
claims require an exact match with the launch pin; older strict readers reject newly captured
records carrying this field. The V2 contract, capture helper, and Product startup's immutable-store
reuse validation and ClaimStart binding implement this additive field offline. No secret values or
database migration are added. Existing process-bound owners now receive a typed Task/Attempt
recovery resolver after all profile coordinators succeed; new startup remains fixed-fake-only.
Fixed-child launch wiring and end-to-end restart acceptance remain open.

### Exact pre-existing profile recovery lock primitive

`agent_harness.providers.codex.profile_recovery_lock` accepts only a validated concrete v1 or v2
capsule and a selected profile ID present in that capsule. It opens the capsule-pinned profiles root
component by component without following symlinks, then opens the selected profile root and its
existing `profile.lock` relative to retained directory descriptors. It compares directory and lock
device, inode, owner, mode and kind with the capsule, requires runtime ownership, mode 0600 and a
single-link regular lock file, then acquires exclusive nonblocking `flock`. It never creates,
truncates, reads, writes, chmods, unlinks or repairs the lock. Contention is a distinct busy error;
other unresolved conditions fail closed without inspecting a lock-holder PID.

The held guard retains the directory and lock descriptors, supports idempotent release and context
management, and exposes `revalidate()` to check that the named root, profile and lock paths still
refer to the capsule-pinned objects while the lock remains held. This primitive establishes only
local filesystem identity and lock contention facts. It does not verify that a recorded unit was
stopped first, observe systemd or cgroups, prove process absence, compose `PROVEN_EMPTY`, write the
process-use journal, wire Runtime recovery, or grant recovery authority. Callers must preserve the
ordering in Recovery ordering steps 3-4 and use revalidation before relying on final evidence.

## Exact process-scope journal

> Accepted and implemented amendment (2026-11-12): the statements in this section and in the
> read-only manager/process anchor section that require matching manager and observer cgroup and
> mount namespace identities, and the V1 `CodexProvenEmptyProcessUse` evidence fields that record
> them, are superseded for new evidence by the
> [unprivileged manager-root attestation amendment](#unprivileged-manager-root-attestation-amendment-accepted-2026-11-12)
> The text below is retained as accepted history.

### Current standalone Codex implementation status (2026-11-07)

The standalone Codex runner and quota composition can be explicitly supplied a validated V2
capsule and process-use journal. For those contexts, one shared launch path retains and reads back
the typed intent before `systemd-run`, binds the token and capsule digest to the exact unit,
Description and `codex.slice`, and appends exact V2 OBSERVED only after confirmed join. A
context-free standalone scope retains its prior behavior. Journaled launches acquire only the
profile lock, validate capsule and scope settings, then inventory existing profile scopes
read-only; any existing scope refuses launch without stopping it or writing a new intent. This
opt-in provider path is offline verified only; Product Runtime does not pass the context and remains
fixed-fake-only. It does not implement Product `ProcessBoundary`, PROVEN_EMPTY, recovery authority,
or provider child wiring. Journal behavior checks use injected systemd/observer/process seams and
local SQLite. Importing the existing adapter/quota test modules also invokes their user-manager
capability probe, so those test selections are not wholly offline evidence.

Every provider scope launched by the Product Runtime, including a Task Attempt and a quota
observation, has one durable process-use record in the Product provider invocation store. A
versioned additive store extension retains these records without rewriting existing invocation
plans, receipts, session bindings, or live-action rows. The explicit migration sequence must
preflight all stores before mutation, preserve prior bytes and digests, and roll back on any
inconsistent input. Existing nonterminal invocations without process-use evidence stay fenced;
their unit must never be guessed from the current catalog, profile prefix, or Task-local Attempt ID.

Before `systemd-run` can be invoked, the adapter writes an immutable start intent containing:

- a globally unique process-use ID and exact systemd scope unit name;
- Runtime ID, owner generation, and the capsule digest retained by that owner;
- provider ID, profile ID, and the bound profile root and lock identities;
- for a Task execution, the exact Project/Task/Run/Attempt invocation key; for a quota read, a
  distinct observation identity and purpose; and
- the expected launcher/provider executable identities and the intent timestamp.

The unit name contains the profile ID and a collision-resistant process-use token, not only the
Task-local Attempt ID. The same token and capsule digest are included in the systemd unit's
`Description` property, which recovery can read back. The intent commit precedes unit creation.
After systemd confirms that the process entered the requested scope, the adapter durably records
the observed unit identity, including `InvocationID` and `ControlGroup` or equivalent manager
properties needed to distinguish the unit from an unrelated or replaced unit. A lost
acknowledgement leaves an intent whose exact named unit can be reconciled by matching its token
property; it does not authorize adoption. Unit state moves monotonically from intent to observed
to proven-empty. Ambiguous or malformed transitions remain unresolved.

Intent and observation payloads use canonical bounded encoding and content digests. The journal
rejects duplicate process-use IDs, conflicting unit names, out-of-order state transitions, changed
capsule digests, and owner-generation mismatch. Recovery validates the full process-use index and
each retained payload before stopping any unit.

The process-scope journal is an additive format-4 extension of the Product provider invocation
store. Product opening explicitly migrates format 3 to format 4 after all existing store
preflights; a format-2 store migrates through the accepted format-3 migration first. Existing
plans, receipts, digests, session bindings, live-action rows, and historical payload bytes are
preserved exactly. Ordinary store construction never performs these migrations. Corrupt or
unsupported input rolls the migration back. The process-use table is append-only and can bind both
Task invocations and quota observations without changing their existing record payloads.

Format 4 is one complete schema, including the generation capsule table and both process-use
tables; there is no partial format-4 intermediate. The exact columns are:

- `generation_capsules(runtime_id, generation, digest, payload)`, primary key
  `(runtime_id, generation)`, unique `(runtime_id, generation, digest)`;
- `provider_process_uses(process_use_id, runtime_id, owner_generation, capsule_digest, provider_id,
  profile_id, unit_name, intent_payload, intent_digest, intent_at)`, primary key
  `process_use_id`, unique `unit_name`, composite foreign key
  `(runtime_id, owner_generation, capsule_digest)` to the exact capsule row; and
- `provider_process_use_events(process_use_id, sequence, event_kind, event_payload, event_digest,
  recorded_at)`, primary key `(process_use_id, sequence)`, foreign key `process_use_id` to the
  immutable parent.

Generation and sequence are positive SQLite integers. All IDs and timestamps are bounded nonempty
text, digests are lowercase 64-character SHA-256, and every BLOB is 1 byte through 1 MiB.
Capsules are opaque ASCII bytes at the generic storage boundary. `event_kind` permits only
`OBSERVED` and `PROVEN_EMPTY`. All three tables reject UPDATE and DELETE. The exact schema includes
indexes on `(runtime_id, owner_generation)` and `(runtime_id, profile_id)` in the process-use
parent.

Intent payloads are canonical ASCII JSON and include an explicit purpose plus either the exact
Project/Task/Run/Attempt invocation key or a distinct quota-observation identity and purpose.
Observed-event payloads retain the manager's `InvocationID` and `ControlGroup`, or a separately
reviewed equivalent. The provider-neutral format-4 journal API now stores canonical opaque JSON
payloads with computed digests, validates exact capsule linkage and immutable intent retries,
enforces contiguous event sequencing and the reviewed OBSERVED/PROVEN_EMPTY transition rules, and
provides bounded keyset pages that validate each complete record. A separate Codex payload module
now validates offline Task Attempt and quota-observation intent lanes, exact generic-parent and
capsule identities, profile/Project membership, and typed OBSERVED unit Description,
`InvocationID`, manager namespace and canonical `ControlGroup` fields. The payloads remain
structural records; they do not establish fresh evidence or containment. Typed `PROVEN_EMPTY`
validation is available only for the locator-bearing V2 intent. V1 intents without a retained
manager ControlGroup root remain unbound and are never upgraded or accepted by the authority-facing
validator. V2 retains resolver version 1, the fixed `codex.slice`, exact unit component, manager
ControlGroup root captured before launch, its `PhysicalIdentity`, and its derived expected
ControlGroup. The physical identity path is the capsule-pinned cgroup root path joined with the
manager ControlGroup-relative root path. V2 OBSERVED must match the complete identity and locator;
PROVEN_EMPTY retains before/after physical identities and requires both to match the intent. The
structural `CodexProvenEmptyProcessUse` contract records direct
INTENT-to-PROVEN_EMPTY or OBSERVED-to-PROVEN_EMPTY evidence, including exact
`user@UID.service`/manager ControlGroup equality, its `/init.scope` MainPID cgroup line, stable
MainPID and process start time, matching manager/observer cgroup and mount namespace identities,
the cgroup2 mount root `/` and pinned physical root, and exact-unit observations bracketing the
filesystem check. Each observation is either `ABSENT` with `LoadState=not-found` or
`PRESENT_STOPPED` with the exact unit ID/name, intent-bound Description and ControlGroup, fixed
slice, nonzero InvocationID, `LoadState=loaded`, an allowed terminal state/substate, and no pending
Job. Present identity must stay stable across snapshots and match retained OBSERVED identity when
supplied. A verified present unit can be garbage-collected between snapshots (`PRESENT_STOPPED` to
`ABSENT`); appearance from absence and replacement are rejected. The explicit
`PRESENT_STOPPED_PRUNED` variant permits an empty ControlGroup only when the independently checked
subtree is `ABSENT`; an empty property is never proof by itself. Exact-to-pruned and pruned-to-pruned
require that absent result; pruned-to-exact is rejected. Both unit cases still require the exact
expected subtree path to be absent or report `populated 0`.

The pure `proven_empty_event_input()` helper accepts only a fully validated V2 process-use record,
its exact generic parent, locator-bearing intent, RecoveryCapsuleV2, typed evidence, and event time.
It revalidates the stored intent and event digests, canonical intent and OBSERVED payload bytes,
full event chronology, and the typed evidence against the exact predecessor. It prepares sequence 1
for an intent-only record or sequence 2 for one validated V2 OBSERVED record. Existing
PROVEN_EMPTY, malformed history, V1 OBSERVED payloads, digest mismatches, or noncanonical payloads
are rejected. The helper only returns a provider-neutral event input; it does not append the event,
collect or authenticate operating-system evidence, acquire a lock, or grant recovery authority.
The new event time must not precede the intent, retained event predecessor, or final exact-unit and
filesystem facts in the evidence. Retained V2 OBSERVED payloads do not carry `observed_at`, so their
journal `recorded_at` cannot be compared to the source read time in this slice; it remains audit
time only. Evidence collection, owner/launcher fencing, profile-lock ordering, and the actual
journal append remain separate coordinator responsibilities and open work.

These payloads are structural records only; they do not obtain or authenticate the observations they
record, prove freshness, establish containment, or grant recovery authority. The read-only
`pinned_manager_anchor` queries the local user manager and exact `user@UID.service`, checks the
manager/service ControlGroup equation and the MainPID `/init.scope` cgroup, brackets process state
and start time, and holds pidfd, namespace, Runtime-directory and manager-root descriptors through
its async context. It reopens namespace and directory paths and re-queries both managers before
normal exit. The separate cgroup observer validates the capsule-pinned mount and reads the exact
expected subtree's `cgroup.events`. Neither primitive queries the exact Codex scope, acquires the
profile lock, validates journal history, composes the facts into `PROVEN_EMPTY`, or authorizes
recovery. Operational use still assumes trusted local system and user manager endpoints; matching
ControlGroup strings do not authenticate the user-bus peer as MainPID. Only matching cgroup/mount
namespaces, a unified cgroup2 mount with root `/`, the exact pinned physical cgroup root, and the
supported `/init.scope` layout are in scope.
Missing manager/proc/system-bus properties, manager-root replacement, manager/path/namespace
replacement, unavailable proc or system-bus access, unknown layout, profile-lock contention, or
incomplete observations must remain unresolved. The current primitives cover only manager/process
identity and local cgroup subtree facts; the exact-unit, profile-lock, journal, and coordinator checks
remain open. Typed intents bind capsule bytes
through their canonical digest, but do not validate that digest against Product ClaimStart or
owner-history. The PROVEN_EMPTY transition discriminator and optional previous OBSERVED fields are
structural only: the coordinator must verify the actual journal predecessor and may pass `None` only
after validating that no OBSERVED event precedes the evidence. No dispatch, process execution, or
recovery is wired; a coordinator must still validate every page and every typed evidence field
before any process action.

## Read-only cgroup v2 subtree observer

The offline cgroup observer opens the capsule cgroup-root path component by component with
no-follow directory descriptors. It strictly parses `/proc/self/mountinfo`, requires exactly one
cgroup2 mount at that path with mount root `/` and a matching device, rejects any nested mount below
the pinned root, and compares the mount identity across the observation bracket. Under the pinned
root it opens the retained manager ControlGroup root, `codex.slice`, and exact unit component using
no-follow descriptor-relative traversal. The manager root must match the V2 intent's complete
`PhysicalIdentity`; its descriptors and the root descriptor are rechecked before return.

If the manager root exists but the exact slice or unit directory is absent, the observer returns a
typed `ABSENT` result for the retained expected path. Otherwise it reads only that unit's
`cgroup.events` through a no-follow descriptor and accepts one bounded, strict `populated 0` or
`populated 1` value. Populated zero becomes the typed exact-path empty observation; populated one
becomes a separate nonempty observation that cannot satisfy `PROVEN_EMPTY`. Missing or replaced
manager roots, symlinks, nested mounts, malformed or unreadable files, and any identity change remain
unresolved.

This observer establishes local cgroup filesystem facts only. It does not establish that the
systemd manager's path maps to this mount, prove process absence or freshness, acquire or verify the
profile lock, or authorize recovery. It does not query systemd, inspect `/proc/<pid>`, or compose with
the typed `PROVEN_EMPTY` validator or a Runtime coordinator. The next operational slice must provide
the exact-unit, profile-lock and coordinator checks before these observations can support recovery.

The additive `observe_cgroup_v2_subtree_snapshot()` API retains the typed subtree result, the
capsule-pinned cgroup2 mount ID and physical mount-point identity, and UTC observation start and
completion timestamps from that same validated filesystem pass. The existing result-only API and
payload types are unchanged. The timestamps bound the local read only; they do not establish
freshness against systemd, a process boundary, a profile lock, or recovery authority. The snapshot
supplies structural inputs required by `CodexProvenEmptyProcessUse`; evidence collection, journal
validation, lock ordering, event append, and `PROVEN_EMPTY` composition remain separate and open.

## Read-only manager/process anchor

> Accepted and implemented amendment (2026-11-12): the manager namespace descriptor comparison and
> reopen checks in this section cannot succeed for an unprivileged process on the supported host
> and are superseded by the
> [unprivileged manager-root attestation amendment](#unprivileged-manager-root-attestation-amendment-accepted-2026-11-12)
> The text below is retained as accepted history.

The offline `pinned_manager_anchor` verifies the capsule-pinned `systemctl` bytes, copies them into
an immutable sealed executable snapshot, and runs that snapshot through `/proc/self/fd` with a
scrubbed environment. It reads only the user manager's `ControlGroup` and the exact system-manager
`user@UID.service` identity, load/active state, `ControlGroup`, and `MainPID`. It requires the two
ControlGroup paths to equal the locator-bearing intent and the current Runtime UID to equal the
capsule UID.

The anchor pins MainPID with pidfd, parses a strict live process state/start-time pair and one
unified `/proc/<pid>/cgroup` entry equal to `<ControlGroup>/init.scope`, and compares held manager and
observer cgroup/mount namespace descriptors. It opens and retains the capsule Runtime-directory and
manager-root directory chains and rechecks their path identities. The caller's async context body
runs while these descriptors remain open; normal exit reopens namespace paths, rechecks process
facts, and re-queries both managers. Timeout, cancellation, oversized output, identity replacement,
PID exit/reuse, unknown state, or any disagreement fails closed.

This anchor establishes only a bracketed local manager/process observation. It does not query the
exact Codex scope, stop a unit, acquire the profile lock, read cgroup events, verify journal history,
or accept `PROVEN_EMPTY`. The trusted local manager endpoint remains an explicit assumption; matching
ControlGroup values do not authenticate the D-Bus peer. No host systemd query is run by default tests.

## Recovery ordering

Abandoned-generation recovery holds the Runtime owner lock and freshly proves the prior owner is
`ABSENT` or `DIFFERENT_IDENTITY`. It then:

1. Loads the exact generation capsule by the digest retained in the prior owner, verifies its
   canonical bytes, identity, owner, mode, paths, executables, profile homes, profile locks, and
   systemd manager context without following symlinks or creating paths.
2. Reads every provider process-use record bound to that generation, including pre-turn Codex
   scopes whose invocation is still `PLANNED` and quota-observation scopes that have no Task.
3. For each unresolved record, queries only its exact recorded unit under the pinned systemd
   context. A present unit must match the durable start intent and any retained manager identity.
   Recovery may stop only that exact verified unit, then must perform a fresh complete cgroup-tree
   emptiness check. A verified terminal unit may remain loaded or be garbage-collected; recovery
   must not require unit unload. An absent unit is accepted only after the manager and cgroup path
   are both freshly observed to contain no process. A missing or mismatched unit identity is not
   adopted.
4. After stopping recorded units, attempts to acquire the exact pre-existing profile lock with the
   accepted no-follow rules and performs a fresh profile-unit inventory. A contended lock or any
   unjournaled, replaced, or otherwise unknown matching unit leaves recovery globally unsafe.
   Unknown units are never stopped by wildcard. Recovery does not inspect lock-holder PIDs or use
   them as authority.
5. For a process-bound generation, only after every affected profile has fresh
   empty-boundary evidence may the child run the existing complete recovery-only Project/Task scan.
   It may then write the completion marker and retain the old generation's recovery capsule digest.
   Before ClaimStart, it creates and validates a new capsule for the candidate generation when that
   generation has explicit provider configuration, then atomically claims START with the
   `FIXED_FAKE_V1` basis for currently supported startup and any captured capsule digest plus the
   current fixed-resource digest. A future startup selection of `CODEX_PROCESS_BOUND_V1` requires
   a separate dispatch and child-composition stage.
   The fixed fake-only generation with absent settings has no capsule digest and uses its basis for
   the no-provider proof. Recovery validates the prior owner's retained capsule when one exists; it
   never rebuilds that capsule from current settings or reuses it for a new owner. Existing
   `CODEX_PROCESS_BOUND_V1` owners use the implemented recovery-only profile coordinator before
   the Project/Task scan; an empty capsule profile history remains fenced.

The profile lock being held during recovery is expected if the old provider scope inherited its
descriptor. Recovery does not wait for that lock before stopping a verified exact unit; under the
Runtime owner lock it first validates and stops only that recorded unit and performs an initial
empty-scope check. It then acquires the exact pre-existing profile lock and holds it continuously
through the final repeated manager, exact-unit, and cgroup observations and the boundary decision.
This prevents a late launcher from racing the final proof. If the lock is contended, recovery remains
fenced without inspecting or acting on lock-holder PIDs. No process is signaled or adopted by PID;
systemd operations use the saved exact unit and manager context. Product invokes this coordinator
only for an existing process-bound owner, after its durable recovery fence and under the already-held
LocalOwnerLock; it does not reacquire that lock.

For a legacy owner without `FIXED_FAKE_V1`, missing execution provenance keeps the generation
fenced; no current configuration or orphan capsule may fill the gap. A verified `FIXED_FAKE_V1`
owner with no retained capsule digest may use the fixed fake-only empty-boundary proof only for an
interrupted invocation whose durable request identity and Attempt lineage match the fixed fake
adapter. A foreign or unverifiable invocation remains unresolved before Task mutation. If that owner
does retain a digest, missing or invalid capsule bytes fence recovery before any recovery write or
Task scan. A process-bound basis requires its exact capsule, complete journal profile coverage,
and fresh coordinator proof before scans. Stale or replaced paths, missing process-use records for an
unresolved scope, unknown units, busy or mismatched locks, failed systemd queries, incomplete
cgroup observations, or journal inconsistency remain fenced. The same retained invocation identity
check applies when a terminal recovery-completion marker is rescanned. Clean STOPPED generations
still use the accepted normal drain protocol.

## Interfaces and implementation sequence

The profile-only `ProcessBoundary(profile_id)` port is replaced by a typed boundary request bound
to Runtime generation, capsule digest, provider/profile, process-use ID, exact unit, and optional
RunScope/Attempt. The provider adapter receives an intent writer before any scoped child can start.
The recovery coordinator passes the retained owner generation and process-use records; it cannot
call profile-wide cleanup. `ProductRuntimeGeneration`, the fixed child, and every Project runner
must receive the exact same immutable provider composition and boundary implementation.

Implement in this order:

1. Versioned capsule contracts, canonical codec, physical identity validation, and Product owner
   digest binding, with no provider dispatch.
2. The explicit invocation-store migration and append-only process-use journal, including intent
   before launch and manager-observation records; test all crash gaps and preservation of existing
   invocation/session/action bytes.
3. Exact-unit recovery and lock/cgroup verification using disposable fake systemd processes; prove
   unknown, unjournaled, replaced, and mismatched units remain untouched and fenced.
4. Wire the accepted composition into the fixed child only after stages 1-3 pass independent review.
   Keep the fake-only default until provider-specific action mediation, spending, Role, and live
   gates are separately accepted.
5. Run an installed-child restart/crash matrix across intent-before-spawn, scope-created-before-
   acknowledgement, turn-start fence, owner crash, exact stop, and fresh ClaimStart. No live model,
   account, paid use, Task submission, or external write is part of this offline evidence.

## Required acceptance evidence

- Canonical capsule encoding and digest reproducibility; missing, malformed, symlinked, replaced,
  wrong-owner, wrong-mode, or changed executable/profile/lock identities retain the fence.
- Atomic Product owner capsule-digest retention and byte-compatible existing non-Product owner
  modes; explicit migration, corruption rollback, and preservation of invocation receipts, session
  references, action journals, and historical payloads.
- ClaimStart rejects a capsule whose Runtime ID or candidate generation differs from the owner
  identity being committed; a new generation's capsule digest is retained separately from the
  prior generation's digest.
- A failed format-3-to-format-4 migration rolls that stage back to a valid, byte-identical format-3
  store. The accepted format-2-to-format-3 migration and the new format-3-to-format-4 migration are
  individually atomic stages; a validated format-3 intermediate is supported and a later open may
  retry only the second stage after complete store preflight.
- Crash injection before intent commit, after intent and before spawn, after systemd creates the
  unit but before observation commit, after observation, during stop, and before fresh cgroup proof.
- Exact-unit-only stop under the pinned capsule; profile-lock acquisition after the exact stop;
  unknown units,
  prefix-only matches, stale manager context, partial cgroup reads, and absent journal records never
  authorize cleanup or ClaimStart.
- Recovery includes `PLANNED` attempts with a persisted pre-turn session binding and quota
  observations, performs no provider re-dispatch, and completes the entire bounded Project scan
  before the next generation can claim START.
- Installed fake-only child restart tests show no provider/model/account/paid operation and make no
  claim of live provider safety or M2 completion.

### P3 installed-wheel matrix

The installed-wheel P3 tests need a source-external interpreter: under `uv run` the package resolves
to `src/` and each test skips with "requires the source-external installed-wheel interpreter". Run
them serially, in one process, from the checkout root against a Python 3.13.12 environment that has
the locked dependencies and only the built wheel:

```sh
work=$(mktemp -d /tmp/agent-harness-p3.XXXXXX)
uv build --wheel --out-dir "$work/wheel"
uv export --locked --format requirements.txt --no-emit-project --output-file "$work/requirements.txt"
uv venv --python 3.13.12 "$work/venv"
uv pip sync --python "$work/venv/bin/python" "$work/requirements.txt"
uv pip install --python "$work/venv/bin/python" --no-deps "$work"/wheel/agent_harness-*.whl
env -u PYTHONPATH -u PYTHONHOME "$work/venv/bin/python" -m pytest -p no:cacheprovider -rs -q \
  tests/unit/test_product_process_controller_recovery.py \
  tests/unit/test_systemd_manager_attestation_host.py -k installed_wheel
```

The selector `installed_wheel` covers every P3 installed-wheel test in that module, including the
process-bound before-intent and before-spawn retry, the exact Task-unit stop retries, the
turn-start and thread-start acknowledgement-loss cases, the unknown inventory unit and unknown
authorized action cases, and the host-gated systemd tests (the real-host V2 evidence test lives in
`test_systemd_manager_attestation_host.py`). Always pass `-rs`. A skipped test is not
evidence: record each skip reason, and treat a host-gated skip as UNVERIFIED rather than passed. The
matrix is complete only when the summary shows zero failures and every skip is individually
explained. The START and registration deadlines are wall-clock bounds: run the matrix on an idle
host, and reproduce a timeout-shaped failure alone with a narrower `-k` selector before treating it
as a regression. Rebuild the wheel after any `src/` change; the wheel under test must match the commit
that is reported.

## Exact user-unit observation slice

The offline Codex exact-unit observer accepts only a concrete locator-bearing V2 process-use intent,
its exact concrete RecoveryCapsuleV2, the existing generic intent record, and an active pinned
manager anchor. It revalidates the typed intent/capsule relationship, checks the capsule physical
identities, and requires the anchor's retained capsule digest to match the observer capsule. The
anchor digest binds the held Runtime-directory descriptors to that capsule. The observer opens the
exact pinned `busctl` without following symlinks, verifies identity and digest, and executes a
bounded sealed snapshot through its inherited FD. The child receives only
an explicit scrubbed environment including the capsule Runtime directory and a fresh private
notification endpoint. Kernel credentials must identify the exact child PID for any notification.

The only manager method call is `org.freedesktop.systemd1.Manager.GetUnit(s)` on the user manager for
the exact intent unit. It is followed by explicit `org.freedesktop.DBus.Properties.Get(ss)` calls
for individually named exact Unit properties: `Id`, `Description`, `Slice`, `InvocationID`,
`LoadState`, `ActiveState`, `SubState`, `Job`, and `ControlGroup`. Each Properties.Get targets
`org.freedesktop.systemd1` at the object path returned by exact GetUnit. No unit
enumeration, `LoadUnit`, introspection, mutation, or fallback is allowed. Both query types use the
controlled `busctl call` verb with automatic start and interactive authorization disabled, a
required reply, and the bounded D-Bus timeout. The `get-property` verb is unsupported because its
systemd implementation does not apply these per-message flags. `Properties.Get` must return one
outer `v` containing exactly one inner value with the expected signature, including `ay` as exactly
sixteen integer bytes. Only an authenticated
`org.freedesktop.systemd1.NoSuchUnit` notification from that exact GetUnit invocation can produce
ABSENT. The present case requires strict typed JSON signatures, exact unit and expected description,
`codex.slice`, loaded state, a nonzero 32-character InvocationID, a supported stopped state pair,
`Job == (0, "/")`, and the exact locator ControlGroup. Empty ControlGroup may return the existing
pruned-stopped variant without claiming why it was pruned.

The read-only identity-candidate extension also returns `PRESENT_ACTIVE` only for exactly
`LoadState=loaded`, `ActiveState=active`, `SubState=running`, a zero/no pending Job, a nonzero
16-byte InvocationID, exact Id/unit name, intent-bound Description, `codex.slice`, and the exact
nonempty intent ControlGroup. Transitional or other active states, empty/mismatched ControlGroup,
malformed signatures, or any other D-Bus error remain unresolved. `PRESENT_ACTIVE` is not a stopped
observation and is explicitly rejected by structural `PROVEN_EMPTY` validation. It identifies a
possible exact target for a separately designed stop operation; this observer does not stop,
signal, adopt, journal, enumerate, or authorize recovery.

These are non-atomic read-only observations across separate D-Bus calls. They do not establish
process absence, nested-cgroup safety, lock ownership, freshness, PROVEN_EMPTY, process containment,
or recovery authority. Any other bus error, missing error notification, foreign or malformed
notification, nonzero exit, timeout, cancellation uncertainty, output overflow, signature mismatch,
or failed revalidation remains unresolved.

## Standalone exact-unit stop request

The offline `request_stop_exact_unit()` helper accepts only a concrete locator-bearing V2 intent,
its exact generic parent and RecoveryCapsuleV2, an active capsule-bound manager anchor, an explicit
caller guard, and an optional typed retained OBSERVED payload. The optional OBSERVED payload is
validated through the shared process-use validator. If the caller passes `None`, it must already
have validated the full journal history and established that this intent has no OBSERVED event.

The helper first obtains a fresh observation and returns `NO_STOP` for ABSENT or an already terminal
unit without acquiring the caller guard. `NO_STOP` is not proof of process absence and cannot
authorize recovery. For `PRESENT_ACTIVE`, the helper verifies exact intent-bound description, unit
and ControlGroup identity, and compares a retained OBSERVED InvocationID and ControlGroup when
supplied. It then acquires the caller guard, which must retain the exact Runtime owner fence and
launcher quiescence through one more fresh exact-unit observation and the stop request. The final
observation must match the initial and retained identities; the helper then revalidates the manager
anchor. The anchor exposes no generic command callback: its private stop
capability is bound to the exact intent unit and invokes only the sealed capsule-pinned systemctl
snapshot with `--user --no-pager --no-ask-password stop <unit>`, scrubbed environment, bounded
output, no stdin, and the capsule stop timeout. It revalidates the manager anchor after command
completion. Nonzero exit, timeout, cancellation, output overflow, identity mismatch, closed or
changed anchor, and uncertainty fail closed. Timeout and cancellation kill and reap the local
systemctl child; the systemd stop job may already have begun.

`COMMAND_COMPLETED` means only that the local systemctl command returned success. It does not prove
that the unit stopped, its cgroup is empty, the boundary is `PROVEN_EMPTY`, or recovery is
authorized. The helper does not acquire the profile lock. The caller still must make fresh exact
unit and cgroup observations, perform the initial empty-scope check, then acquire the exact profile
lock and repeat final observations while holding that lock.

The helper does not establish its caller preconditions. Before acting on any observation as recovery
evidence, the prior Runtime owner must be fenced; each intent must get at most one unit-creation
attempt; ambiguous launches must never be replayed; every cooperating or delayed launcher that can
create the reserved unit name must be fenced before the final observation and stop; every new launch
must use fresh process-use IDs and unit names; and retained journal history must be fully validated.
The initial read is only a stop-target candidate (or a no-stop hint), and `NO_STOP` never authorizes
recovery. The typed caller-guard protocol still has no production implementation. A standalone
profile coordinator with offline injected tests now pages and validates the retained generation
history, stops only verified active exact units through that caller guard, observes initial and
final empty cgroup snapshots, holds the exact profile lock through final per-record checks and full
profile inventory, then appends validated `PROVEN_EMPTY` events. Its injected lock-contention tests
cover the inherited launcher-lock fence, including a delayed local subprocess that keeps the
inherited descriptor after an initially absent unit and empty snapshot. A journaled launch test also
reconstructs a context with an already-retained process-use ID and verifies refusal before a second
spawn. These are offline failure-evidence tests. Independent review approved the coordinator and
evidence on 2026-11-07. Recovery-only Product wiring invokes the coordinator for an existing
`CODEX_PROCESS_BOUND_V1` owner after the durable recovery fence and before Project scans; it does
not reacquire the LocalOwnerLock. After all profile coordinators succeed, Product recovery builds
an owner/capsule-bound typed Task/Attempt resolver from complete, terminal current-pass journal
records and passes it to `_scan_projects`. The focused resolver test mocks the scan, while a
separate routing test verifies the typed port reaches ProductRunner. This proves the profile
process-use gate and exact Task/Attempt binding before scan; fixed-child Codex launch wiring and
end-to-end restart acceptance remain open. New startup claims remain fixed-fake-only, and no Codex
dispatch, live provider execution, or action authority is implemented.

## Accepted capsule-bound profile scope inventory protocol (offline scanner implemented)

This read-only protocol was independently accepted. Its typed offline directory scanner is
implemented; offline evidence collection, Runtime wiring, and live query remain unimplemented.

`Manager.ListUnits` is not a safety or completeness inventory. The systemd v262 implementation may
silently omit units that the caller cannot see. The [official D-Bus reference](https://www.freedesktop.org/software/systemd/man/262/org.freedesktop.systemd1.html)
describes its result as the manager's currently loaded units; that does not establish complete
visibility for this caller. If ever used, it is discovery-only: a returned unexpected name may
keep recovery fenced, but an empty result or absence of an unknown name can never establish
inventory completeness, prove absence, or let recovery pass. The accepted protocol does not require a
`ListUnits` query. A future discovery-only use needs its own explicit capsule capability and must
not widen the current `observer_protocol` value `busctl-exact-user-unit-v1`.

The accepted authoritative inventory enumerates direct child cgroup directories under the exact
`codex.slice` rooted at the capsule-pinned cgroup2 mount and the intent-bound manager ControlGroup
root. It reuses the accepted cgroup mount, physical identity, and manager-root checks, then opens
each path component relative to held directory descriptors with no-follow directory flags. The
implementation must obtain entries from the opened `codex.slice` descriptor, inspect each entry
relative to that descriptor without following symlinks, retain and recheck the directory identities,
and bracket the listing with fresh mountinfo and path-identity checks. A changed listing, replaced
path, nested mount, incomplete read, or any unresolved entry type fails closed. Regular cgroup
interface files are not child cgroups; symlinks, special entries, and unrecognized child directories
are unresolved.

Direct child directories must be canonical Harness `.scope` names with the required suffix. The
existing parser must assign each name to exactly one profile ID; malformed names, ambiguous profile
parsing, duplicate entries, or unexpected nested `.slice` directories keep recovery fenced. The
accepted protocol supports only direct scope children of `codex.slice`; it does not recursively inventory a
scope's descendants because its exact `cgroup.events` `populated` value covers its subtree. That
recursive kernel behavior and the expected directory entry types still require review against the
supported kernel interface and filesystems.

Compare the selected profile's inventoried scope names with the fully validated prior-generation
process-use journal. Every journaled intent still receives an exact user-manager `GetUnit` and
controlled property observation, whether or not its cgroup directory is present. The exact observer
continues to verify each known unit's intent-bound Description, Slice, InvocationID, state, Job, and
ControlGroup. Only a known, exact active unit identity may be passed to the exact stop helper. Any
unknown or mismatched selected-profile scope leaves recovery fenced and is never stopped or adopted.
For every journaled intent, exact-unit observations and final per-intent `cgroup.events` subtree
checks remain required. Inventory absence alone is never proof of process absence.

Take the initial directory inventory under the Runtime owner recovery lock and one-shot launch
fence before recovery acts. After exact known-unit stops and the initial empty-scope checks, acquire
the exact pre-existing profile lock and repeat the directory inventory while the owner and launch
fences remain held. Keep the profile lock held through fresh exact-unit and per-intent cgroup
observations and the final boundary decision. A new, unknown, changed, or invalid selected-profile
directory, a delayed launch, or lock contention leaves the generation fenced.

The accepted V2 extension defines the optional field
`profile_scope_inventory_protocol: Literal["cgroup-v2-codex-slice-directory-inventory-v1"] | None`.
Canonical serialization omits it when absent, so new readers accept old V2 capsules and preserve
their existing canonical bytes and digests. Older strict V2 readers reject, rather than ignore,
newly captured capability records containing this field. The existing `observer_protocol` remains
`busctl-exact-user-unit-v1`. The new capability and capsule digest must be explicitly captured and
pinned by the owner and each process-use intent before inventory is available.

Implementation acceptance must include byte-preservation tests showing that capsules without the
optional field retain their existing canonical bytes and digest, and that capsules with the field
serialize the exact literal, round-trip on new readers, and are rejected by old strict readers.
Capture and owner/process-use digest binding must remain explicit.

The implemented snapshot API requires a concrete V2 capsule carrying the exact inventory capability
and a validated locator-bearing intent. It retains selected unit names and identities, the pinned
mount ID/root identity, and UTC observation bounds. It rejects entries on a different device from
the pinned cgroup2 root as additional protection against transient nested mounts. The result is an
inventory observation only: it does not prove process absence, write a journal record, stop a unit,
compose `PROVEN_EMPTY`, wire into Runtime, or authorize recovery. The [Linux cgroup v2 documentation](https://docs.kernel.org/admin-guide/cgroup-v2.html)
describes child cgroups as directories and `cgroup.events populated` as recursive over descendants;
the [systemd `systemd-run` reference](https://www.freedesktop.org/software/systemd/man/262/systemd-run.html)
documents `--slice` for assigning a new `.scope` to the requested slice. The future launcher must
still verify exact placement under `codex.slice` during integration; the scanner only inventories
that accepted layout. These sources inform implementation but do not replace independent review of
the implementation and tests. No live query, journal write, stop operation, `PROVEN_EMPTY`
composition, Runtime wiring, or recovery authority is added by this implementation.

## Accepted offline: immutable profile-specific owner pins

The coordinator may retain one immutable pin set keyed by exact `(Project, profile)` membership
from a single capsule and generation. It resolves pins from the enclosing Task's Project and the
Task or quota operation profile before creating a binding. Each binding retains its selected
immutable pins for later validation, evidence and cleanup; shared coordinator state is never
mutated per operation. A missing membership refuses before child or launch-handler invocation.
Single-pin coordinator callers remain supported. Independent Sol review accepted the implementation
on 2026-11-08. This amendment does not wire ProductRuntimeGeneration, quota composition, startup,
or live process-use authority.

## Accepted offline: owner-mediated Codex quota observation

When both owner arguments are absent, composition uses the existing standalone scoped quota path.
When both are present, the observer uses the supplied profile, exact quota observation ID, and
owner request port. Supplying exactly one argument refuses before profile lock, profile-home, or
process side effects. The owner path validates its capsule/settings and profile lock, prepares the
launch and verifies auth-file identity before `request_launch`, and binds the request to the exact
observation ID and capsule/runtime/provider/settings/profile/lock metadata.

The observer uses only the restricted streams returned by the owner, runs the existing read-only
quota protocol, then closes and joins the external session before requesting exact FINISH or ABORT
resolution with the matching request/result IDs and join receipt. Protocol failure and cancellation
cannot produce a successful quota result: they request ABORT and propagate the failure after
resolution. The profile lock is released only before launch entry, after a typed prelaunch
refusal/cancellation, or after exact owner RESOLVED. Ambiguous placement, failed close/join,
failed resolution, or unconfirmed terminal reply retains the lock with the unresolved owner state.
The standalone scoped observer retains its existing launch and cleanup behavior. Independent Sol
review accepted this implementation on 2026-11-08. This does not wire ProductRuntimeGeneration,
startup, START, controller, or live process-use authority.

## Accepted implementation: private generation composition for offline tests

The ProductRuntimeGeneration seam is private and available only through direct
construction. It derives Codex adapter and quota settings, retained capsule, and process-use journal
from the already-open ProductRuntimeResources. Before any runner receives a coordinator, it checks
the current RUNNING owner identity and CODEX_PROCESS_BOUND_V1 basis, process identity, resource
digest, provider observation digest, retained capsule digest and generation, and exact complete
Project/profile pin membership. An optional injected settings expectation must equal the derived
settings.

One immutable pin set, owner coordinator, generation lease gate, dispatch handoff, and Codex
adapter/quota composition are shared across all Project runners. The coordinator must retain the
actual _ProductGenerationOperationSource. The existing Codex composition's profile-wide
process_boundary is never installed. A typed test resolver checks the exact boundary context and
Project/profile, but the private wrapper always changes its result to non-empty-proof status; it
cannot establish process emptiness. A fake RESOLVED callback cannot bypass the coordinator's
concrete supervisor, exact scope-empty proof, or retained-lock and generation-lease rules.

This seam changes no ordinary resource-factory composition, startup child selection, command
or control API, parent controller, CLI, or environment variable. These remain FIXED_FAKE_V1. It
does not claim successful active cleanup, installed-child recovery, process-bound START, or live
execution. Independent Sol review accepted this offline seam on 2026-11-08; verification evidence is
recorded in [MASTER_PLAN section 196](MASTER_PLAN.md#196-m2-p2b-2t-private-generation-composition-test-seam-accepted-offline-2026-11-08).

## Accepted private offline process-bound START test path

The child startup implementation can exercise `CODEX_PROCESS_BOUND_V1` only when its private
manager-capture dependency is explicitly injected. Before ClaimStart, it validates the exact
pending command and launch binding, recaptures the immutable V2 capsule with the retained digest,
and checks complete Project/profile membership. It then composes the child from the opened Product
resources after READY. A composition failure records `RECOVERY_REQUIRED` and releases the local
owner lock.

The ordinary command service remains fixed-fake. The existing owner-process CLI accepts an
execution-basis argument but cannot supply this private injection, so it refuses Codex startup
before ClaimStart. This path is an offline composition test seam, not parent/controller selection,
production Codex startup, successful recovery-backed Task closure, or live provider authority.
Independent review accepted the implementation on 2026-11-09; see [MASTER_PLAN section 214](MASTER_PLAN.md#214-m2-p2b-2x-private-offline-process-bound-child-startup-accepted-2026-11-09).

## Accepted active-generation Task-boundary recovery-pass contract

The current-generation boundary remains fail-closed. Ordinary live cleanup alone cannot mint a
Task proof. A separate active Task/Attempt recovery pass may do so only with the existing Task lock,
generation lease, and a fresh capsule-pinned profile recovery lock:

1. Bind the recovery request to the exact owner generation, process, resource/settings/capsule pins,
   Project/profile, `TaskKey`, Attempt, and `ProviderInvocationKey`. Freeze new provider launches for
   this exact recovery phase.
2. Complete ordinary live cleanup in the accepted order: exact-unit stop/process exit, empty-scope
   observations, and parent-helper joins; close parent-owned profile-lock descriptors; send the
   exact `RESOLVED` reply; then have the child close its original descriptor and exit; finally join
   that child and remaining local helpers. `RESOLVED` means cleanup completion only.
3. After all descriptors and joins are complete, acquire the distinct capsule-pinned profile
   recovery lock and retain it through final boundary decision and capability consumption. Hold the
   Task lock and generation lease. Revalidate the exact RUNNING owner and unset cancellation, take
   fresh manager/exact-unit/cgroup observations and profile inventory, and require a complete
   stable current-generation journal with unique exact Task/Attempt identity.
4. From this fresh pass, prepare and append the exact target record's `PROVEN_EMPTY` event. Verify
   the full append acknowledgement, canonical payload and digest, sequence, and exact durable
   readback. Revalidate owner and journal membership before append and after readback. Uncertain or
   ambiguous append produces no Task proof.
5. Issue a private one-use capability bound to the exact proof event, request, owner visit, Task
   lock, and generation lease. The generation's typed boundary callback may present a candidate
   proof to ProductRunner but must not consume the capability.
6. ProductRunner acquires generation admission and calls an issuer-backed consumer before the first
   proof-dependent Task write. The consumer verifies the candidate object and one-use capability,
   revalidates owner, journal, Task lock, lease and exact invocation, then atomically consumes it.
   Admission denial or failed validation produces no proof-dependent write. Release the retained
   profile recovery lock only after consume or invalidation. Discard an unconsumed capability and
   release its lock when the owner visit or lease ends.

**Accepted amendment to the cleanup rule:** ordinary live cleanup does not append or
consume `PROVEN_EMPTY`; this event remains unavailable to normal success/abort cleanup. A separately
authorized active Task/Attempt recovery pass, after cleanup and under the fresh profile recovery
lock, may append it as described above. This active pass does not infer Task success from `RESOLVED`;
provider outcome and action reconciliation remain separate. Process death discards in-memory
capabilities; an owner restart must use fenced prior-generation recovery.

Do not issue a capability for quota observation, wrong or substituted identity, unjoined work,
failed or ambiguous cleanup, changed journal or resource pins, STOP-closed admission, or a stale
lease/Task lock. If STOP closes admission first, invalidate the capability and leave the Attempt for
recovery without Task writes. If consumption wins first, defer cancellation through the bounded
write phase while retaining required locks. A later implementation and independent review must
prove lock ordering, fresh evidence, append/readback, single use, same-visit binding, STOP/cancellation
races, journal substitution, admission denial, and restart fallback before enabling a positive
current-generation boundary.

Independent contract review accepted this protocol amendment on 2026-11-09. It changes no runtime
behavior or startup selector; the current-generation Task boundary remains fail-closed until an
implementation passes the listed failure-path review.

## Accepted implementation: ProductRunner proof-consumer gate

`ProductRunner` may be configured with a typed proof-consumer port only alongside a typed boundary
and the generation process-use gate. In automatic Attempt recovery and explicit reconciliation, the
consumer runs under generation admission after fresh Task/Attempt/invocation checks and before
proof-dependent Task writes. A false or raised result refuses the write. If STOP closes admission
before consumption, the consumer is not called and the Attempt remains unresolved.

This is only the under-admission consumer port. It does not implement the opaque issuer/capability,
active-generation profile recovery-lock pass, fresh `PROVEN_EMPTY` evidence, or any
ProductRuntimeGeneration wiring. Independent review accepted the isolated slice on 2026-11-09; see
[MASTER_PLAN section 216](MASTER_PLAN.md#216-m2-p2b-2z-productrunner-proof-consumer-gate-implemented-offline-2026-11-09).

## Accepted offline design: M2-P3 systemd-backed fake-owner test composition

Status: independently reviewed and accepted on 2026-11-09. This design does not implement the
process path or close P3.

The installed owner tests currently inject `ProductOfflineComposition`, which replaces manager
capture, process inventory, exact-unit observation and provider spawn with a complete fake set. Keep
that composition unchanged. Its exact fake AppServer wrapper may expose fixed test scenarios for
cancellation, distinct-account quota switching and due-quota recheck; the wrapper accepts no
scenario path or caller configuration. A second exact code-owned
`ProductSystemdFakeComposition` may be added
only for installed-wheel P3 integration tests. Its separate private child entrypoint uses the
code-owned fake AppServer executable; process-use launch, manager capture, profile-unit inventory,
exact-unit and cgroup observation, STOP, active cleanup and abandoned-owner recovery use the real
production systemd/process-use functions. It must not use synthetic manager snapshots, fake unit
inventories, PID-only fixture stop, or fake recovery observations.

Persist the composition mode as a new `RuntimeExecutionBasis` value:
`CODEX_PROCESS_BOUND_SYSTEMD_TEST_V1`. Only the exact systemd-test composition's private START
registration may stamp it. The ordinary command service, user CLI, environment, configuration,
Control Plane API and Product resources cannot select it. The existing
`CODEX_PROCESS_BOUND_V1` remains bound to the complete fake-port composition, and ordinary Product
startup remains `FIXED_FAKE_V1`.

Before any host manager or cgroup query, require exact agreement among the private composition type,
pending START basis, child launch binding, retained owner basis, Runtime/generation recovery context
and capsule/journal lineage. A cross-mode retry or recovery refuses without Task scan, ClaimStart,
process-use mutation, process stop or fallback to the other composition. Never infer the mode from
the current settings, capsule shape or whether a systemd service happens to be available. Unknown
process, unit, cgroup, lock or journal facts keep the generation unresolved and retain its ownership
fence.

The integration fixture uses disposable state, a pinned digest-checked fake AppServer and the
installed package in Python isolated mode. Where the host supports a disposable systemd user
manager, tests must observe the exact transient unit and cgroup membership, exercise owner STOP/drain
and same-mode restart recovery, and verify the unit is empty before releasing Task/generation
resources. Cross-mode startup and recovery must refuse before host observations. Missing host support
is a skip/UNVERIFIED result, never a reason to use `ProductOfflineComposition` for the same case.
No real Codex CLI, provider account, credentials, model turn, account mutation or paid action is
allowed.

Independent design review must confirm the basis-to-composition checks and failure ordering before
implementation. The design review approved this proposal on 2026-11-09. Separate code review and
failure-path tests are required before this path contributes P3 acceptance; see [MASTER_PLAN section
231](MASTER_PLAN.md#231-m2-p3-systemd-backed-fake-owner-test-composition-design-accepted-offline-2026-11-09).

## Unprivileged manager-root attestation amendment (accepted 2026-11-12)

Status: accepted 2026-11-12 after independent review and implemented (merged into `develop`;
independent implementation review found no production-code defect). The namespace-descriptor text
above is historical for new evidence; the code follows this section. This section supersedes only
the namespace-descriptor statements marked with a pointer to it; every other accepted guarantee is
retained.

### Problem and host evidence

The accepted anchor and the `PROVEN_EMPTY` evidence require the Harness to open
`/proc/<MainPID>/ns/cgroup` and `/proc/<MainPID>/ns/mnt` of the systemd user manager and compare
their device/inode identities with the Harness's own. On the supported host this cannot succeed for
an unprivileged Harness process:

- The user manager (MainPID of `user@<uid>.service`) has `CapPrm=CapEff=cap_wake_alarm`; Harness
  processes have `CapPrm=0`.
- Opening `/proc/<pid>/ns/*` requires the kernel ptrace access check (`PTRACE_MODE_READ_FSCREDS`).
  That check denies the open with EACCES when the target's permitted capabilities are not a subset
  of the caller's, so the check fails for every unprivileged caller whose target holds any
  capability.
- Reading `/proc/<MainPID>/cgroup`, `/proc/<MainPID>/stat` and `/proc/<MainPID>/mountinfo` is
  permitted on the same host, and the two mountinfo files list identical mount-ID sets.

This is a structural property of current systemd user managers, not of a sandbox or execution
environment; the earlier attribution in MASTER_PLAN section 240 to the execution environment is
incorrect and must be corrected when this amendment is accepted. Consequences today: the test
helper `_probe_manager_context()` in `tests/unit/scope_support.py` returns False, so the installed
systemd fake-owner test is skipped, and every production `CODEX_PROCESS_BOUND_V1` path that needs a
manager anchor fails closed on this host: the pre-launch manager root (`prelaunch_manager_root`),
active exact-unit stop, exact-unit observation and abandoned-generation recovery (all reach
`pinned_manager_anchor`). The failure is safe but total; no process-bound launch, stop or recovery
can succeed.

### Replacement: attestation without access to the manager's namespace links

The Harness proves, using only data an unprivileged process can read, the two facts the namespace
descriptors were protecting: (a) the manager's ControlGroup strings mean the same cgroups as the
Harness's cgroup filesystem paths, and (b) the manager sees the same cgroup2 mount the Harness
observes. The attestation is performed by every manager-anchor capture (pre-launch capture, anchor
open, and every revalidation) in the order below. Failure at any step is a refusal of the whole
capture; no partial result is returned.

1. Harness cgroup namespace is the initial one. Open `/proc/self/ns/cgroup` (read-only,
   close-on-exec). Require `fstatfs` `f_type` equal to the nsfs magic `0x6e736673` and `fstat`
   `st_ino` equal to `0xEFFFFFFB` (4026531835, the initial cgroup namespace). Any other value,
   including an unreadable or non-nsfs link, is a refusal. The Harness also opens
   `/proc/self/ns/mnt` and retains both descriptors (retained check 4 below). This step runs first
   because it needs no manager query and makes every later path absolute: with the Harness in the
   initial cgroup namespace, a path in `/proc/<pid>/cgroup` read by the Harness is relative to the
   real cgroup root.
2. Manager queries, using the existing pinned, sealed `systemctl` snapshot with a scrubbed
   environment and the existing Runtime-directory bracketing. Three values are read:
   `S`, the system manager's `ControlGroup` for `user@<uid>.service` (with its existing Id,
   LoadState, ActiveState and MainPID checks); `M`, the user manager's own `ControlGroup` property
   (the existing user-manager query); and `I`, the user manager's `ControlGroup` for its
   `init.scope` unit (one added user-manager `show` query).
3. Path equation. `M`, `S` and the expected root from the locator-bearing intent (or, before the
   intent exists, the pre-launch capture) must be exactly equal strings, and `I` must equal `S`
   followed by `/init.scope`. All values use the existing canonical cgroup path form: absolute, no
   empty or `.` or `..` component, no trailing slash except the root itself, ASCII, no NUL, no
   deleted marker. The user manager derives `M` and `I` from its own view and the system manager
   derives `S` from the initial namespace; because the Harness is in the initial namespace (step 1)
   and `S` is absolute, exact equality shows that the user manager's cgroup namespace root is `/`,
   so its strings denote the same cgroups as the Harness's paths. The path-prefix case is
   included: any manager string that differs from `S` by a prefix, suffix or encoding is a refusal.
4. Manager root physical identity. The existing no-follow descriptor-relative open of the manager
   ControlGroup root under the capsule-pinned cgroup root compares the opened directory with the
   intent's `manager_control_group_root_identity`. The stored boot id is the owner process boot id
   already retained for that generation. If that boot id is unchanged, the ControlGroup inode must
   still match; a replacement during the same boot is a refusal. If the boot id changed, the open
   re-attests the manager root only when the cgroup device is unchanged, the directory is the
   same configured path, and the owner and mode still match, and recovery may continue with that
   attested identity. A changed cgroup
   device, an unreadable directory, or a copied state root stays a refusal. A boot-id change by
   itself only proves the prior process ABSENT; it is not a re-attestation.
5. MainPID pin and cgroup line. `pidfd_open(MainPID)` (close-on-exec), liveness check, then a strict
   read of `/proc/<MainPID>/stat` (state and start time) and `/proc/<MainPID>/cgroup`. The cgroup
   file must be ASCII, end in one LF, and contain exactly one line of the form `0::<path>`; the
   path must be canonical (step 3 form) and equal `S` followed by `/init.scope`. A hybrid or v1
   line, extra lines, a `..` component, a relative path, or a trailing ` (deleted)` marker is a
   refusal.
6. Mount view. Starting after step 5 and while the pidfd is held, read `/proc/<MainPID>/mountinfo`
   and `/proc/self/mountinfo` (manager first, Harness second), then read both again in the same
   order. Each file is read to EOF with the existing 4 MiB mountinfo bound. Parsing is the existing
   strict mountinfo parser: ASCII with octal escapes decoded only in path fields, LF-terminated
   lines, the single ` - ` separator, decimal mount and parent IDs, no duplicate mount IDs, no
   NUL. The following must hold: the set of mount IDs is
   identical for the manager and the Harness in both reads; each file contains exactly one entry
   with filesystem type `cgroup2`; that entry's mount point equals the capsule-pinned cgroup root
   path (`/sys/fs/cgroup` on the supported host) and its mount root is `/`; its mount ID, parent ID,
   device, root, mount point, filesystem type and source are identical across both processes and
   both reads; and no other mount in either file lies below that mount point. The mount ID in
   mountinfo comes from a reusable allocator (the unique 64-bit mount ID is not exposed there), so
   the argument is not that IDs are globally unique forever. It is that every mount belongs to
   exactly one mount namespace, so two namespaces alive at the same moment have disjoint ID sets:
   identical full ID sets, read from both processes while the manager is pinned, mean the manager
   and the Harness see the same namespace's mounts. ID reuse is a residual window (see the lost
   guarantees list): it needs a different namespace to adopt exactly the full ID set of the
   Harness's own namespace, which requires full-set churn in the Harness's own namespace, a
   privileged or same-UID action that is out of scope. A mismatch within one
   attempt, or between the two reads, discards that attempt. At most three attempts are made inside
   one capture; each passing attempt must itself consist of two matching read pairs. Exhaustion is
   a refusal.
7. pidfd bracket close. After the last mountinfo read, recheck pidfd liveness, and require the
   `/proc/<MainPID>/stat` start time and the `/proc/<MainPID>/cgroup` result to equal those of step
   5. An exited, reused or changed process is a refusal.
8. Retained checks (existing, kept). The Harness's own cgroup and mount namespace descriptors,
   the Runtime-directory chain, the manager-root chain and the pinned `systemctl` snapshot are
   rechecked, and both managers are re-queried (`S`, `M`, `I` again equal their first values) at
   normal exit and at every revalidation. At revalidation the Harness reopens `/proc/self/ns/cgroup`
   and `/proc/self/ns/mnt` and requires the same device/inode as the held descriptors, and
   repeats the step 1 magic and inode check.

The unprivileged attestation never opens, needs, or compares any `/proc/<MainPID>/ns/*` link.

### Optional strengthening: endpoint peer binding

Binding the manager endpoint to the pinned MainPID (SO_PEERCRED or SO_PEERPIDFD on
`/run/user/<uid>/systemd/private`, or `GetConnectionUnixProcessID` on the user bus) is optional and
is not part of this amendment's required checks or evidence. Reason: the pinned `systemctl` opens
its own connection, so a separate Harness probe connection would not bind the answers it reads
(time-of-check to time-of-use), and the only adversary it would add against is a same-UID process
that already controls the Harness's own files and processes, which the accepted design treats as
out of scope. The accepted assumption therefore stands: trusted local system and user-manager
endpoints; matching strings do not authenticate the bus peer. V2 evidence records the fixed value
`manager_peer_binding = "NONE"`; a later peer-binding implementation requires a new evidence
version (never a silent change of V2 meaning).

### Guarantees retained and lost

Retained unchanged: unit identity and the intent/OBSERVED binding (resolver version 1,
`codex.slice`, exact unit component, `InvocationID`, Description token); exact `user@<uid>.service`
and ControlGroup equality; MainPID pidfd pinning with start-time stability and the `/init.scope`
cgroup line; unified cgroup2 mount with root `/`, one such mount, no nested mount below it, and the
capsule-pinned physical root identity; manager-root physical identity before and after; the
exact-unit observation bracket; profile-lock ordering; and every fail-closed outcome. The
Harness's own cgroup and mount namespace identities are still held and rechecked for stability.

Replaced, with an explicit weakening:

- Kernel-object identity of the manager's cgroup namespace is replaced by the path equation. The
  guarantee needed for containment is that the manager's strings and the Harness's paths denote the
  same cgroups, and exact equality plus the initial Harness namespace proves it. It no longer proves
  that the manager is in the same namespace object (a distinct namespace whose root is also `/`
  would be indistinguishable, which is semantically equivalent for every path used here).
- Kernel-object identity of the manager's mount namespace is replaced by mount-ID set equality and
  an identical single cgroup2 mount entry across two reads. Residual window: the four reads are not
  atomic. A manager that replaced or entered a different mount namespace (needing a user namespace
  or privilege the supported manager does not use) after the last read, or between two attempts, is
  detected only at the next capture or revalidation, not at the instant of replacement. Within one
  capture a replacement between reads changes the ID set and is refused. A further residual
  window is mount-ID reuse: a replacement namespace could pass only if it re-created exactly the
  Harness namespace's full ID set after the unmount of the old IDs, which needs full-set churn in
  the Harness's own namespace and is out of scope. Namespace descriptors had
  the same time-of-use limit between reopen checks; the new check is weaker only in that a replaced
  namespace is inferred from content rather than from object identity.
- The retained owner-side anchor identity no longer includes any manager namespace inode (see
  schema section); it includes the stable attested facts instead.

No other guarantee is lost. The accepted limits (trusted manager endpoint, `/init.scope` layout,
no authentication of the bus peer) are unchanged.

### Refusal type and consequences

All failures raise one refusal type: a new `ManagerAttestationError`, a subclass of the existing
`ManagerContextUnavailableError`, carrying a closed `reason` enumeration so existing handlers
(including the `unit_observer` handler that maps the base class to an unresolved observation) keep
failing closed. The reasons are: `HARNESS_CGROUPNS_NOT_INITIAL` (step 1, including unreadable link,
wrong magic or wrong inode), `MANAGER_QUERY_FAILED` (step 2: a manager query fails, times out,
returns a malformed, empty, duplicate or noncanonical property, or the `init.scope` unit or the
user service is missing or in an unexpected state), `MANAGER_ROOT_MISMATCH` (step 3, any of `S`,
`M`, `I` or the expected root differ), `MANAGER_ROOT_IDENTITY_CHANGED` (step 4 and its rechecks:
the manager root directory cannot be opened safely, the cgroup device changed, or the
ControlGroup inode differs while the stored boot id is unchanged. A changed boot id re-attests
that root only when the cgroup device is unchanged, the directory is the same configured
path, and the owner and mode still match, and then recovery may continue. An unreadable directory or a copied state root stays a
refusal.), `PROC_CGROUP_MALFORMED` (step 5 parse failures, `..`, relative or deleted
path), `PROC_CGROUP_MISMATCH` (valid line that differs from `S` plus `/init.scope`),
`MANAGER_PROCESS_UNSTABLE` (pidfd exit, PID reuse, zombie, unreadable or changed stat or start
time, step 5 or 7), `MOUNTINFO_MALFORMED` (unreadable, oversized or unparsable mountinfo),
`CGROUP2_MOUNT_INVALID` (zero or several cgroup2 entries, wrong mount point, root other than `/`,
or a nested mount), `MOUNT_VIEW_MISMATCH` and `MOUNT_VIEW_UNSTABLE` (step 6), and
`NAMESPACE_CHANGED` (a retained Harness descriptor changed). When the attempts are exhausted the
reason is `MOUNT_VIEW_MISMATCH` if the last attempt showed any difference between the manager and
the Harness within a read pair, and `MOUNT_VIEW_UNSTABLE` if the last attempt's cross-process pairs
matched but the two reads differed. The remaining step 8 rechecks (Runtime-directory chain, pinned
`systemctl` snapshot, capsule physical identities, executable and process-owner checks, systemctl
output bounds) keep raising the existing base `ManagerContextUnavailableError` and are not given
reasons. A refusal has these effects, with no retry-by-fallback to any other evidence form:

- Pre-launch (`prelaunch_manager_root`, product generation startup): no process-use intent is
  written, no `systemd-run` is invoked, the owner start fails.
- Active stop (`unit_stopper`): no stop is issued and no PROVEN_EMPTY facts are produced; the Task
  or owner cleanup remains unresolved and keeps its fence.
- Exact-unit observation and recovery: the record stays unresolved, no `PROVEN_EMPTY` event is
  appended, the generation stays fenced, no Project/Task scan runs and no ClaimStart is made.
- Any refusal grants no launch, stop or recovery authority and never downgrades to V1 evidence.

### Evidence schema and version rules

Only the PROVEN_EMPTY event payload and the in-memory anchor snapshot carry namespace identities.
Process-use intents and OBSERVED payloads (payload version 2, resolver version 1) contain none, so
they and the format-4 journal tables are unchanged; no store migration is needed.

1. `CodexProvenEmptyProcessUse` (evidence_version 1) is frozen as the V1 model. It is validated
   read-only and is never constructed for a new event. Its field names and equations are unchanged.
2. A new `CodexProvenEmptyProcessUseV2` has `evidence_version` equal to 2. Relative to V1 it removes
   `manager_cgroup_namespace` and `manager_mount_namespace`, keeps `observer_cgroup_namespace` and
   `observer_mount_namespace` (the Harness's own descriptors; the cgroup one must have inode
   `0xEFFFFFFB`), and adds `attestation_version` (fixed 1), `user_manager_init_scope_control_group`
   (`I`), `mount_id_set_sha256` (SHA-256 over the ascending decimal mount IDs, each followed by LF),
   `mount_count`, `mountinfo_attempts` (1 through 3), `attested_cgroup2_mount_id`, and
   `manager_peer_binding` (fixed `"NONE"`). The mount-view fields (`mount_id_set_sha256`,
   `mount_count`, `mountinfo_attempts`, `attested_cgroup2_mount_id`), `I` and the other manager
   facts are taken from the "before" manager capture, the same capture that supplies the existing
   manager fields; the "after" capture must have passed its own complete attestation and must equal
   the retained identity (below), but its mount-set digest, count and attempts are not recorded.
   The existing MainPID before/after and start-time fields, `proc_main_pid_cgroup`, cgroup2 mount
   facts (mount ID, root `/`, pinned physical root identity), exact-unit observations and filesystem
   check timestamps are kept, and the cgroup2 mount ID observed by the cgroup subtree observer must
   equal `attested_cgroup2_mount_id`.
   Its validator enforces the step 3 and 5 equations (`manager_control_group`,
   `user_service_control_group` and the manager root equal; `I` and `proc_main_pid_cgroup` equal the
   root plus `/init.scope`).
3. Extra fields are forbidden by the contract base class, so a V2 payload carrying a V1 namespace
   field, or a V1 payload carrying a V2 field, fails validation. The version discriminates the
   union; an unknown version is rejected. The writer helper `proven_empty_event_input()` accepts
   only V2 evidence from this amendment on; given V1 evidence it refuses. No code path converts,
   upgrades or rewrites a V1 payload into V2 or the reverse, and no check treats V1 and V2 evidence
   as interchangeable.
4. Owner-side retained anchor identity (`ManagerAnchorSnapshot`, held only in owner memory) becomes
   a V2 snapshot with its own `attestation_version` field. It drops the manager namespace inodes
   and holds: `S`/`M`/`I`/MainPID cgroup path, MainPID and start time, the manager root physical
   identity, the cgroup2 mount ID and mount point, and the Harness's own cgroup/mnt descriptors.
   `mount_id_set_sha256`, `mount_count` and `mountinfo_attempts` are recorded in the snapshot for
   audit but are excluded from the retained identity comparison, because the unrelated mount set
   legitimately changes over an owner's lifetime; the equality that matters is enforced inside
   each capture (step 6). Exactly one shared comparison helper defines the retained identity
   (every field except `observed_at` and those three audit fields) and requires both operands to
   be the exact V2 snapshot class. It replaces the eight open-coded
   `model_dump(exclude={"observed_at"})` comparisons: `ManagerAnchorSnapshot.revalidate`
   (`manager_context.py`), `runtime/product_generation.py`, `runtime/product_owner_operation.py`
   (three sites), `providers/codex/unit_stopper.py`, `providers/codex/process_use_launch.py` and
   `providers/codex/process_use_recovery.py` (`_same_manager`). Each site has a test showing that a
   changed cgroup2 mount ID or Harness mount-namespace identity is refused there while a changed
   mount-set digest alone is not. A V1 snapshot
   object cannot exist across processes (it is never persisted), so an upgraded owner always
   captures a V2 snapshot; a snapshot of a different class or version is a type refusal.
5. Meaning of an existing stored V1 PROVEN_EMPTY event after upgrade. The event is immutable and
   journal events are append-only. Recovery reads it with the V1 validator (unchanged logic) and
   treats exactly that process-use record as already terminal, as it was under the accepted rules:
   no authority is lost because the record is not rewritten and its terminal status stands (the
   coordinator's existing fresh observation of already-terminal records is unchanged, now built
   from V2 attestation and compared only with the V1 event's unit identity). No authority
   is gained: it authorizes nothing for any other record, unit, profile or generation; it is never
   a predecessor or an input to V2 evidence; and it does not satisfy a V2 requirement on any other
   record. A record that has no PROVEN_EMPTY event is settled only by a V2 event built from a fresh
   attestation. A generation may therefore contain V1-settled and V2-settled records; each record
   is judged by the version of its own event, and a record never has two PROVEN_EMPTY events (the
   existing monotonic rule). Whatever else recovery requires of a settled record (profile-unit
   inventory, profile lock, Project/Task scan) is unchanged. On the supported host no V1
   PROVEN_EMPTY event can exist, because the V1 evidence cannot be obtained there.

### Code paths that change (implementation phase)

`providers/codex/manager_context.py`: remove `_open_namespace_fd` use for the manager and the
manager entries of `_NAMESPACE_NAMES`, `_open_namespace_set` and `_reopen_and_check_namespaces`;
keep the Harness's own descriptors; add the step 1 check, the `I` query in `_query_argv` and
`_query_manager_pair`, the `S`/`M`/`I` equation, strict mountinfo parsing and the pidfd-bracketed
mount view; `_capture_stable_snapshot`, `_snapshot` and `ManagerAnchorSnapshot`;
`pinned_manager_anchor` and `prelaunch_manager_root` (same signatures); the new
`ManagerAttestationError`. `providers/codex/process_use.py`: freeze V1 evidence, add the V2 model
and union, V2-only `proven_empty_event_input()`. `providers/codex/process_use_recovery.py`:
`_same_manager` and the evidence assembly. `providers/codex/unit_stopper.py`,
`providers/codex/unit_observer.py`, `providers/codex/process_use_launch.py`,
`runtime/product_generation.py`, `runtime/product_owner_operation.py`: use the V2 snapshot and the
retained-identity comparison; keep ordering and fail-closed behavior.
`runtime/product_offline_composition.py`: the synthetic snapshot builder produces V2 snapshots.
`tests/unit/scope_support.py`: `_probe_manager_context()` probes the new attestation.

### Offline tests

Using injected `/proc` readers, systemctl runner, namespace opener and pidfd opener, no host
systemd:

- Success: matching `S`/`M`/`I`, one cgroup line, equal mountinfo reads; V2 snapshot and evidence
  round-trip; V2 retained identity ignores the mount-set digest and `observed_at`.
- Harness namespace refusals: link not on nsfs (wrong `f_type`), initial-namespace inode mismatch,
  unreadable `/proc/self/ns/cgroup`, and a held descriptor that changes at revalidation.
- Manager ControlGroup refusals: `M` differs from `S`; `S` differs from the intent root by a
  prefix; `I` is not `S` plus `/init.scope`; missing `init.scope` unit.
- `/proc/<MainPID>/cgroup` refusals: contains `..`, relative path, deleted marker, v1 or hybrid
  line, extra lines, missing LF, NUL, non-ASCII, mismatched path.
- Mount view refusals: ID set differs between manager and Harness; changes between the two reads;
  duplicate mount ID; missing or duplicate cgroup2 entry; cgroup2 root not `/`; mount point not the
  pinned root; nested mount below it; malformed line, missing separator, oversized file; three
  unstable attempts exhaust the budget while a stable second attempt passes.
- pidfd refusals: process exits during the mount reads; PID reuse (changed start time); changed
  cgroup line after the reads.
- Failure effects: each refusal leaves no intent (pre-launch), issues no stop, appends no
  PROVEN_EMPTY event and keeps the generation fenced.
- Version rules: V2 evidence with V1 namespace fields, V1 evidence with V2 fields, an unknown
  `evidence_version`, `proven_empty_event_input()` given V1 evidence, a V1 payload resubmitted as
  V2 and a V2 payload decoded as V1 are all rejected; a stored V1 PROVEN_EMPTY event is read as
  settled for its own record only, supplies no input to a V2 event and leaves a second record
  unsettled; a cross-class snapshot comparison is refused; intent and OBSERVED payload bytes and
  digests for existing records are unchanged (cross-version digest pin).

### Host test

On the supported host with a reachable user manager and pidfd support,
`test_installed_wheel_systemd_fake_owner_observes_scope_and_drains_stop` must run instead of
skipping: `_probe_manager_context()` is changed to the new attestation prerequisites (initial cgroup
namespace, readable manager cgroup and mountinfo, no `/proc/<pid>/ns` access), and the installed
wheel test exercises launch, exact-unit observation, STOP/drain and restart recovery through the
real V2 attestation. A host where the attestation refuses (for example a non-initial cgroup
namespace) remains a skip with the refusal reason recorded as UNVERIFIED. The existing 82 scope-layer
tests (`test_codex_scope_launch.py`, `test_codex_product_runner.py`,
`test_codex_manager_context.py`) must continue to pass.

### Implementation notes and real-host findings (2026-11-12)

The first run against the real supported host (systemd 259, kernel 7.0) exposed four defects that
no offline test could show, in addition to the namespace descriptor issue above. Each is fixed
without relaxing a check, and each has an offline regression test:

- The strict mountinfo parser rejected every nsfs bind mount (snapd and docker namespace files),
  whose mount root is a pseudo value such as `mnt:[4026533445]`. The parser now accepts exactly
  `<lowercase word>:[<decimal>]` as a non-path root; the cgroup2 mount must still have root `/`.
- The manager process scheduler state (`R`, `S`, `D`) changes between two reads of a busy manager.
  It is validated as a live state on every read but is no longer part of the compared identity;
  PID, start time and the exact `init.scope` cgroup line remain compared.
- systemd 259 `busctl` reports `ERRNO=` and `EXIT_STATUS=` notifications on exit in addition to
  `BUSERROR=`. The exact-unit observer accepts those two keys only as bounded decimals, at most
  once each, with `EXIT_STATUS` equal to the observed exit status; any other key still refuses.
- systemd 259 exposes `Slice` and `ControlGroup` on the `org.freedesktop.systemd1.Scope`
  interface, not on `Unit`; the exact-unit observer reads them from `Scope` (observed units are
  always scopes).

The existing installed-wheel test asserted a `PROVEN_EMPTY` event after a clean STOP. The accepted
protocol states that ordinary live cleanup does not append it (prior-generation recovery and the
active Task-boundary pass do), and no code path appends it at clean STOP, so that assertion now
expects `OBSERVED` only. Real-host V2 `PROVEN_EMPTY` evidence is asserted by
`test_installed_wheel_systemd_abandoned_owner_recovery_appends_v2_proven_empty`
(`tests/unit/test_systemd_manager_attestation_host.py`), which abandons the owner and lets the next
START recover the prior generation through the real attestation. Both installed-wheel tests skip
under the source tree by design and run only from a source-external installed wheel.
