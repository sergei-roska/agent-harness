# M2 local maintenance authority protocol

Status: bounded maintenance direction independently reviewed on 2026-11-10. No maintenance
authority, global admission gate, deployment fence, authenticated baseline service, or migration
command is implemented. This document grants no migration permission and does not enable v2 writes
or Runtime dispatch. Manager capabilities, key custody, enrollment, OS enforcement and lease
recovery remain separate implementation gates.

Note 2026-11-12: R1 no longer depends on this authority. The proposed [ExecutionStore v2-lite protocol](M2_EXECUTION_STORE_V2_LITE_PROTOCOL.md) specifies a
narrower upgrade (stopped owner, owner lock, absent process, no active Run) that does not provide
the fence described here and does not claim protection against non-cooperating same-UID writers.
This direction is not weakened and remains the route for any future migration that must exclude them.

## Current enforcement boundary

`LocalOwnerLock` uses a no-follow, non-inheritable advisory flock on `runtime-owner.lock`. The
Product child acquires it before opening `ProductRuntimeResourceFactory`; the parent controller
registers and observes commands but does not own the lock or contain the child process tree.
Therefore the owner lock serializes cooperating Runtime owners only. It does not block Product API
processes, direct store users, already-open SQLite connections, or old binaries that do not consult
a new maintenance flag.

`open_existing_product_task_submission_service()` independently opens Product resources. The
FastAPI surface includes submission, review, resume, and cancellation POSTs plus Task/artifact reads.
`ProductRuntimeResourceFactory.open_existing()` preflights existing files and store formats, then
constructs stores; it does not consult a maintenance state. SQLite stores own separate transactions.
The ExecutionStore rechecks format markers after `BEGIN IMMEDIATE`, but it has no global admission
gate. Another direct SQLite client can bypass Harness code entirely.

The fixed-resource digest pins Runtime/project identity, manifest bytes, file identities and
directories. It does not pin the executable, dependency environment, or database schema version.
The current launcher is a direct local server process. The systemd-backed code is private test
composition, not production service management. There is no verified production process inventory,
cgroup fence, dedicated service UID, or deployment switch in this repository. `/proc` inspection,
PID absence, a stopped owner record, lock availability, and elapsed time alone cannot prove that
all old writers are gone.

## Required authority and trust boundary

Add a separate administrative `MaintenanceAuthority`, outside the application-writable Runtime
root. It is a protocol interface, not an existing component or an approved always-on root daemon.
It owns a durable append-only sequence and signs each canonical record with a deployment key
unavailable to the Harness API and Runtime UID. A record binds:

- operation ID and monotonically increasing authority sequence;
- Runtime ID and canonical state-root device/inode;
- previous and target ExecutionStore format IDs/versions;
- exact old and candidate deployment manifest digests, including executable, Python runtime and
  locked dependency set;
- current manifest and fixed-resource digest plus each fixed database device/inode;
- phase, owner generation and exact STOP command/receipt identity when applicable; and
- authenticated baseline identifier/digest after capture.

Records contain no account IDs, provider data, credentials, paths beyond the fixed state-root
identity, or exception text. A verifier rejects an invalid signature, duplicate/unknown fields,
noncanonical encoding, wrong Runtime/root, stale sequence, unexpected prior phase, changed store
identity, unknown version, or stale deployment digest. Missing authority, key, record, permission,
signature, sequence, or live status is a refusal, not an implicit `IDLE` state.

The protocol requires an authenticated, live, request-bound status for every lease acquisition. A
caller supplies a fresh nonce, Runtime/root identity, deployment digest and requested lease scope.
The authority responds with a signed record echoing the nonce and binding the current sequence,
boot epoch, phase and deployment identity. A cached `IDLE` or `COMPLETE` record is never sufficient.
The authority records the lease and returns its exact receipt before the caller starts work. It
linearizes admission by reading the head and recording a lease in one serializable operation;
`REQUESTED` advances that same head and closes later lease admission. A lease is usable only for
its recorded scope and epoch. Signature authenticity without a live nonce, monotone head and
replay check is insufficient.

Two deployment choices remain open:

1. Prefer a one-shot administrator helper, activated only for maintenance, combined with an
   existing system manager that provides authenticated live request/lease decisions, service
   lifecycle control and verified MAC/cgroup evidence. This avoids an always-on Harness root
   daemon, but no such integration is implemented or verified here.
2. If the supported manager cannot provide those live operations, a separate broker with an
   authenticated local socket, protected signer, durable ledger and lease registry could provide
   them. This adds an always-on privileged service and needs a separate platform/product decision;
   this protocol does not assume it is approved.

## Local system manager assessment (2026-11-11)

A read-only check of this development host found systemd `259.9-0ubuntu0.1` for both the user and
system managers. D-Bus introspection exposed unit/job lifecycle operations, but no manager method
for nonce-bound maintenance leases or authenticated maintenance status. This is a finding about
the inspected manager API, not proof that a separately installed helper could not implement that
contract. The official [systemd Manager D-Bus API](https://freedesktop.org/software/systemd/man/latest/org.freedesktop.systemd1.html)
documents service-manager operations; the project still needs an explicit authority for its signed,
fresh, caller-bound lease protocol.

Both managers reported `degraded`; lifecycle methods were present, but this check did not establish
reliable production service readiness, enrolled unit coverage, cgroup emptiness, or process
containment. AppArmor was enabled at the kernel level, while the inspected process reported
`unconfined`; the host did not permit verification of its loaded profile set. Therefore this host
does not provide evidence that a MAC policy denies database access to untrusted same-UID processes.
The [systemd execution documentation](https://freedesktop.org/software/systemd/man/latest/systemd.exec.html)
states that `AppArmorProfile=` is available for system services and unsupported for user services;
this does not establish a configured or suitable policy on this host.

No service, policy, account, or host configuration was changed. This assessment does not select a
maintenance-authority implementation. The existing-manager option remains unverified, the broker
option remains a separate product/platform decision, and the v2 baseline and migration remain
disabled until a complete authority and OS/MAC fence is designed and verified.

In either option, durable events and baselines belong in an administrator-controlled authority
store outside the Runtime root, for example
`/var/lib/agent-harness/maintenance/authority.sqlite` and
`/var/lib/agent-harness/maintenance/baselines/<operation_id>.json`, writable only by the authority
identity. The exact service identity, signing-key credential, live response transport, key
provisioning/rotation and host integration must be selected and independently reviewed. Missing
or inaccessible infrastructure refuses startup and migration. A hash beside the writable database
is not authenticated evidence.

The supported trust model includes only the trusted administrator, verified service manager,
MAC policy and the exact signed Harness deployment. A dedicated UID, DAC mode, advisory flock,
systemd mask, cgroup-empty observation, or signature does not prevent an already-running
same-UID process with filesystem access from opening SQLite directly. The service-manager fence
must therefore be combined with an independently verified mandatory-access-control or
credential/namespace boundary that denies the Runtime database to untrusted same-UID processes and
prevents stale/escaped writers from retaining usable access. SELinux/AppArmor confinement or a
separately reviewed single database broker are possible mechanisms, not verified capabilities of
this repository. If untrusted same-UID code can access the database, or the selected MAC/namespace
policy cannot prove denial and revocation for existing processes, migration is refused. This
includes the current shared-user/local-launch setup.

Updated API, owner, coordinator and stores acquire a lease before touching Product stores and hold
it through the complete logical operation, including related Task/Run/invocation writes. The
authority closes admission before waiting for leases to drain. The OS/MAC boundary is still
required: cooperative leases cannot constrain old binaries or raw SQLite clients.

## Durable states and legal transitions

Every phase is an authority-signed compare-and-swap against `(operation_id, sequence, prior_phase)`.
Replays with the exact same operation and request return the retained receipt; changed data under
the same operation ID conflicts. No normal API or Runtime process may create, delete, clear, or
advance authority records.

| Phase | Effect and allowed work |
| --- | --- |
| `IDLE` | No migration is active. Normal operation requires a fresh nonce-bound authority response for the exact caller, operation scope, Runtime/root and pinned deployment. A cached IDLE record is never accepted. |
| `REQUESTED` | Persist exact old/new version and deployment identities and close admission at one authority sequence. No new Task writes, submissions, reviews, resumes, cancellations, Runtime STARTs, ordinary reads or store leases are admitted. Permit only sanitized status, completion of existing leases within their scope, and the exact active owner's drain STOP. |
| `DRAINING` | Existing owner finishes its exact STOP protocol, drains visits/store work, records verified STOPPED and exits. Pre-request API/store leases may finish only their already-admitted bounded work. No new action authorization, model/provider call, quota observation, Task visit, cancellation projection or recovery starts. An in-flight effect must finish or be durably left unresolved; uncertainty blocks migration. |
| `FENCED` | OS manager has stopped/masked every enrolled API and owner service, verified service scopes/cgroups empty and closed API listeners. The authority owns the exclusive gate lease and the exact `runtime-owner.lock`; it revalidates root, manifest and all fixed-resource identities. An independently verified MAC/namespace boundary denies database access to untrusted same-UID processes. Any unknown process, usable old handle, lock disagreement, or unsupported same-UID access leaves maintenance blocked. |
| `BASELINED` | A dedicated migration worker captures complete v1 file identity, SQLite integrity/schema facts, every scope/history, all raw request/receipt payload hashes and exact heads. The authority signs and stores the baseline in admin-only storage outside the Runtime root. No baseline is accepted from a prior operation or another root. |
| `MIGRATING` | Only the exact migration worker holds the signed one-operation permit and exclusive gate/owner locks. It validates v1 again inside `BEGIN IMMEDIATE`, updates only approved version markers, and commits. All API/owner units remain stopped and masked. |
| `POSTFLIGHT` | Read-only full validation checks exact v2 schema, metadata, integrity, heads, histories and byte hashes against the authenticated baseline. Any mismatch remains fenced. |
| `DEPLOYED` | Authority verifies the installed candidate deployment digest and that only the matching v2 entrypoint can be selected. Parent and child open-existing preflight must verify both authority and deployment pins before any store/API admission. |
| `COMPLETE` | Authority signs durable completion, rechecks all postflight facts, then may release the exclusive lease and enable only the v2 services. Normal operations still require a fresh nonce-bound response for the exact current deployment and latest authority sequence; prior COMPLETE responses are not reusable. |
| `BLOCKED` | Sticky fail-closed state for ambiguous drains, lost baseline, invalid signature, crash, marker mismatch, identity change, or unknown process. No normal access or automatic cleanup. Explicit operator reconciliation advances the same operation; it never erases evidence. |
| `ABORTED_V1` | Allowed only before the database marker commit, after baseline comparison proves exact unchanged v1 and the old deployment pin remains selected. The authority signs this exact outcome before releasing maintenance for v1 service restart. |

Phases never move backward or disappear. A crash at any phase restarts into that recorded phase;
startup denies all ordinary access until a live authority response verifies and resumes or marks it
`BLOCKED`. A lost acknowledgment is resolved by the exact operation ID, nonce-bound request,
monotone sequence and signed receipt. It never creates a replacement operation or assumes the last
write failed. Once v2 markers commit, `ABORTED_V1` is forbidden. Downgrade is not supported; use a
separately reviewed authenticated backup restore with proven loss bounds, otherwise finish forward
while fenced.

### Lease epochs, draining and replay

Lease admission and maintenance closure serialize against the same authoritative head. A live
lease response binds a unique lease ID, caller/service identity, operation scope, Runtime/root,
deployment digest, boot epoch, authority sequence and fresh request nonce. Admission linearizes
when the authority durably records that lease at epoch E. `REQUESTED` linearizes when its CAS
increments the sequence to E+1 and closes the lease set. There is no check-then-wait gap: a caller
that races the close is either recorded before it at E or refused after it at E+1. No normal lease
may be created from a caller's cached file or process memory.

Leases recorded before closure are grandfathered only to finish their exact admitted operation and
persist its already-authorized outcome. They cannot authorize another Task, retry, provider call,
model turn, quota observation, action, or cancellation. If an API request requires additional
admission or side effects after closure, it stops and returns maintenance status without claiming
acceptance. Existing provider work that cannot be interrupted safely must complete and be journaled
or remain explicitly unresolved; migration cannot erase that uncertainty.

The sole drain exception is a one-use capability bound to the operation ID, Runtime/root, exact
current owner generation, exact retained STOP command ID and owner lease epoch. It authorizes only
the owner to commit its STOP transitions and persist outcomes/reconciliation for work already in
flight at closure. It authorizes no new forward Task visit, action, provider call, quota read,
cancellation projection, abandoned-owner recovery, START or replacement command. A different STOP
command, generation, sequence or replayed capability is refused.

When the authority or application restarts, it reads the protected monotone head; inability to
prove the latest sequence means `BLOCKED`, never IDLE. Every restart increments a protected boot
epoch and invalidates prior process-local leases and nonce responses. The authority reconciles
recorded lease receipts before any new admission. A possibly started multi-store operation whose
completion receipt is missing remains unresolved until its exact journals are reconciled; process
death or lease expiry alone does not prove it did nothing. If authority crashes during `REQUESTED`
or later, stores and services remain fenced. Recovery resumes the same operation/sequence lineage;
it does not clear state, reuse a previous IDLE/COMPLETE response, or mint a new migration ID.
Every status call uses a new nonce and authenticated caller identity; duplicate nonces, sequence
rollback, prior-boot responses, and responses for another Runtime, root, operation or deployment
are refused. The verifier always requires the latest authoritative head and never accepts a cached
phase as freshness evidence.

## Admission coverage

The maintenance state is global for one fixed Runtime root. Every updated code path must verify it
before using any Product store and retain the gate lease for the full operation:

- FastAPI Product API composition and every route, including GET Task/artifact reads, all POSTs,
  request replay, error/readback paths and background work. While active, normal routes return a
  bounded 503 maintenance status; only a fixed status endpoint may read the signed public phase.
- Runtime parent `start`, `stop`, registration, inspection, and retry paths. During `DRAINING`, only
  the exact retained STOP for the retained owner is allowed. A stale parent cannot register START.
- Product child bootstrap, after acquiring the owner lock and before opening any store, then before
  ClaimStart, recovery, scheduler discovery, queue reads, due quota observation, Task visit, and
  every dispatch boundary. Maintenance is not a reason to run abandoned-owner recovery.
- Direct TaskStore, ExecutionStore, ConfigurationStore, catalog, invocation, artifact, submission,
  resume, cancellation, runtime-control, retry-registry and checkpoint transactions. New code checks
  the gate at admission and after acquiring its SQLite transaction lock. A direct store API without
  a valid lease refuses, including read-only history APIs during the migration window.
- Existing open connections in updated binaries: every new read/write transaction rechecks the
  signed state after acquiring its DB lock; long-running logical operations retain the operation
  lease. The OS service fence must terminate old/unmodified processes and release their handles.

The migration worker has a narrowly scoped capability minted by the authority for the exact
operation, state root, database identity, old/new format and phase. It cannot create Tasks, inspect
provider credentials, make quota calls, or launch a Runtime. No ordinary API token, Runtime owner
token, instruction, command-line flag, environment variable, PID, lock ownership, or caller boolean
is a maintenance bypass. Current sources implement none of these gates; the list is a requirement,
not present behavior.

Cancellation and recovery do not bypass maintenance. Requests arriving after `REQUESTED` receive a
sanitized 503 and are not queued or acknowledged as accepted. Existing cancellation intent is
preserved but not projected until normal service resumes. The only lifecycle progress during
`DRAINING` is the already-running owner completing its exact STOP drain. Read-only Task/artifact
queries and abandoned recovery are also blocked, because another store may be between verified
phases. Health/status exposes only phase, bounded retryability, and operation age; never hashes,
paths, owner tokens, account data, or provider details.

## Entry, migration, and restart ordering

1. Before closing admission, resolve any abandoned, nonterminal, recovery-required, or ambiguous
   owner using the existing old-version recovery protocol. If that cannot be proven complete, do
   not enter maintenance. Then validate an authorized operator request and obtain a new signed
   `REQUESTED` record. Pin exact Runtime/root, old/new format, and whole deployment digests. Freeze
   new API admissions and STARTs.
2. If an owner is live, send its exact STOP through the accepted parent/controller path while in
   `DRAINING`. Require its durable verified STOPPED receipt, complete store drain, process exit and
   lock release. If the drain becomes nonterminal, recovery-required, or ambiguous after admission
   closes, keep maintenance fenced and use a separately specified safe abort/reconciliation path
   before any old-version recovery. Never start recovery or migrate through the closed gate.
3. Stop and mask the API deployment and all enrolled old Runtime parents/children using a verified
   OS manager. Prove cgroup/scope empty, listener closed, and no permitted process can open the DB.
   Acquire the exclusive maintenance gate, then the exact owner lock; recheck control head and all
   file/root identities. If service-manager or namespace/cgroup evidence is UNKNOWN/unavailable,
   block. The current private systemd test composition is not production proof.
4. Capture and sign the authenticated v1 baseline outside the application-writable tree. Use safe
   no-follow opens, owner/mode/link-count checks, stable device/inode/size/time observations, exact
   store header/schema, SQLite integrity/foreign-key checks, complete Run receipt/head chains, and
   per-row payload digests. Verify stable bytes during capture. A baseline write acknowledgment loss
   is resolved from the authority's exact signed operation receipt; missing or partial baseline
   blocks.
5. Keep every API and owner service stopped, the maintenance lease exclusive, and owner lock held.
   Revalidate the signed operation, OS fence, database identity and v1 baseline. Start `BEGIN
   IMMEDIATE` before final authoritative validation. Update only approved v2 markers. Roll back on
   any mismatch. Preserve receipt/request bytes, TaskStore, other stores, manifest bytes and fixed
   file identities.
6. After commit, compare every exact payload/head to the authenticated baseline, run full v2
   postflight, and durably flush the database and authority phase. On any crash, missing evidence,
   invalid signature or lost comparison, stay `BLOCKED`; do not infer success from markers alone.
7. Install/select the exact signed v2 deployment while services remain masked. Verify all parent,
   child and API entrypoints self-attest to that deployment digest and require v2 store preflight.
   Record `DEPLOYED`, then `COMPLETE` only after a final baseline/postflight and process-fence
   validation.
8. Release the owner lock and exclusive gate, then enable only the pinned v2 API/owner deployment.
   New starts remain denied until all parent and child checks accept `COMPLETE`. Old binaries are
   refused by the OS deployment selection and, if they reach the DB, by v2 header checks; the
   latter alone does not close the stale-prevalidation race.

The manifest does not contain store versions and the fixed-resource digest does not contain
executable or schema versions. The maintenance authority's signed deployment pin is a distinct
required identity. Do not claim that a resource digest or app version string alone fences an old
binary.

## File safety, contention, and data rules

The Runtime state root and fixed databases retain current owner-only constraints: canonical root,
no symlink, regular owner-owned files, database mode `0600`, link count one, safe fixed directories,
and checked device/inode identity. Authority files live outside the application-writable tree in
manager-owned directories; verify directory and file ownership/mode, no-follow opens, regular-file
type, link count one, bounded canonical bytes, atomic temp-write/fsync/rename/directory-fsync, and
signature on each read. Never delete SQLite `-journal`, `-wal`, or `-shm` files manually. WAL mode
remains unsupported until its checkpoint and crash protocol is separately proven. SQLite markers
must be rechecked inside the locked migration transaction.

When `REQUESTED` is persisted, new lease requests are refused so migration cannot starve behind
continuously arriving work. Existing leases drain to a fixed bounded deadline. A timeout leaves
`DRAINING` or `BLOCKED`; it does not signal arbitrary PIDs, kill unknown processes, or advance by
elapsed time. Lock wait, OS inventory, signature, and store reads are bounded; contention or
UNKNOWN retains maintenance. Concurrent requests are serialized by authority sequence; exact
replay returns its receipt, a different operation conflicts while one is active.

No snapshot, Task, Run, Attempt, invocation, artifact, or receipt payload is rewritten. Baseline
verification compares raw request/receipt bytes and row identities to pre-migration facts; v1 has
no stored per-payload hash, so only the authenticated offline baseline can anchor that comparison.
All active Tasks and invocations stay parked. Legacy Attempts remain without inferred account
binding; active Runs without a quota-round marker remain fenced for explicit fact-based
reconciliation after migration. No migration creates a marker or projects Task state.

## Staged implementation and required evidence

1. **Authority record:** implement signed canonical state, sequence/CAS, atomic durability,
   public-key verification, admin-only signer, fresh nonce-bound caller/status/lease exchanges,
   monotone boot/sequence state, safe file identity, replay and crash/lost-ack tests. Select and
   independently verify the system-manager or separately approved broker option. No migration
   functionality.
2. **Cooperating admission:** add shared operation leases and phase checks to every direct store,
   Product API route, Runtime parent and child. Test stale leases, gate transition races, direct
   connections, all read/write paths, exact lease epochs, pre-close completion limits, STOP-only
   drain, rejection of START/recovery/cancel during maintenance, and no initialization or mutation
   when authority is missing/corrupt.
3. **OS/deployment fence:** provision a dedicated service identity and manager-controlled API/owner
   units; test stop/mask, cgroup emptiness, listener closure, old-process exit, stale binary refusal,
   exact executable/dependency digest, and independently verified MAC/namespace denial of direct
   same-UID database access including already-running clients. If production infrastructure cannot
   provide this evidence, keep migration unsupported.
4. **Baseline and migration worker:** test authenticated complete baseline capture, DB content and
   identity races, full v1 chain validation, v2 postflight, every crash/lost-ack boundary, marker
   atomicity, byte preservation, BLOCKED recovery, and no old process reopening after commit.
5. **Restart acceptance:** test the exact v2 API and owner package, clean restart, recovery parking
   for active/legacy Tasks, stale parent/child launches, old executable selection, rollback
   refusal after commit, and sanitized maintenance status. Use disposable local databases and no
   provider/account/credential/network or paid action.

Stage 1 must decide whether a verified existing system manager can provide the nonce-bound live
status/lease interface or whether a separately approved privileged broker is needed. The
recommended conditional approach is a one-shot admin helper using an existing manager only if that
manager can prove the exact interface and MAC/process fence; do not add an always-on Harness root
service by default. If neither approved option can supply it, stop at refusal.

Until all stages pass independent review, current supported behavior is fail-closed refusal. In
particular, a desktop process running under a shared user UID without independently verified
mandatory access control or equivalent credential isolation from the database, or a host where
process/cgroup evidence is inaccessible, cannot safely perform this migration. Root-owned records,
file modes, systemd masking and cgroup emptiness do not deny an untrusted same-UID client that
already has direct SQLite access.
