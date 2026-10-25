# M1-05c2 empty owner process protocol

Status: proposed review checkpoint, not accepted or implemented. Baseline `571d2b0` has the independently accepted [journal](RUNTIME_CONTROL_STORAGE.md) and [local owner primitives](LOCAL_OWNER_PRIMITIVES.md). The [c1/c2 sequence](RUNTIME_OWNER_PROCESS_DESIGN.md) requires independent review of this concrete protocol before process implementation.

## Boundary and API

Only EMPTY_OWNER_ONLY on one trusted local Linux state root is supported. The process performs control-journal operations and observations; it never accepts Tasks, loads providers/plugins/skills, launches children or writes workspaces. Existing launcher/HTTP behavior remains unchanged. M1-05d supplies operator commands/service integration later.

Proposed synchronous local coordinator: `EmptyOwnerController(state_root, runtime_id)` with explicit `start(command)`, `stop(command)` and `inspect()` operations. The first two accept the existing strict immutable RuntimeCommand of the matching operation and return the latest command record plus separate bounded process/lock observations. Waiting has a finite local monotonic budget bounded by the command deadline. A wait timeout is an observation of unresolved work, not a successful acknowledgment. No public arbitrary executable, proc root, native home or signal target is accepted.

The fixed paths are runtime-owner.lock and runtime-control.sqlite under the same canonical provisioned root. The controller initializes/validates the owned journal and registers intent before any candidate launch. Different runtime_id metadata is refused, not adopted. Exact command/write replay remains distinct from reading current outcomes.

## Launch and START ordering

1. Revalidate command/runtime/root and persist REGISTER_COMMAND under bounded CAS retry. A resolved existing command returns its current outcome without launching. An eligible PENDING START may launch at most one empty candidate per explicit call/retry; no background relaunch loop exists.
2. Launch only the installed supported Harness Python executable with isolated mode and a fixed internal module, explicit root/runtime/command arguments, shell=False, close_fds=True, start_new_session=True, explicit cwd and replacement env. Begin with an empty environment plus only demonstrated interpreter necessities; never copy ambient credentials, CLI homes, PYTHONPATH or provider/billing settings. Stdio uses DEVNULL, not inherited Control Plane pipes. The coordinator retains its Popen handle for its own child observation/reaping only.
3. Candidate obtains its own fixed LocalOwnerLock before any owner-generation mutation. A contender allocates nothing; it may explicitly reject only a still-unbound pending command through journal CAS. Same-command races must not reject a winner's bound request. A terminal owner record while the kernel lock remains held still means contention.
4. Under the lease, validate journal mode/identity and read the exact command/head. Reconcile a previous nonterminal owner as below. Confirm the START target is still the last generation; never retarget a stale request. Generate a fresh unpredictable owner token in the candidate, read its actual strict process identity and CLAIM_START atomically.
5. Empty preflight checks only owned storage, root/lease identity and EMPTY_OWNER_ONLY boundaries. READY commits before reporting successful startup and while the command is eligible. Failure after claim records FAIL_START only for a settled empty startup; uncertainty records REQUIRE_RECOVERY when possible. No readiness precedes the durable READY receipt.

The internal process entry is an implementation detail, not a new supported user launch command. Parent exit does not automatically stop the independent owner. Empty candidates that exit before claim do not become generations. A failed spawn leaves a pending/unresolved command or an explicit unbound rejection with evidence; it cannot fabricate an owner acknowledgment.

## Command loop and STOP

After READY, initialize the discovery cursor from that receipt's exact START command/global revision. This avoids scanning unrelated prior history. Poll bounded composite command pages, with at most one page per iteration and no unbounded startup catch-up. Re-read each eligible pending command against the current head before acting. Resolved revisions are observations, not new requests.

Only a STOP for this exact generation may enter BEGIN_STOP. Wrong-generation, competing or unsupported pending commands are explicitly rejected only while unbound. Each mutation has a fresh write ID and global CAS; retries re-read the exact command/head and remain within both the command deadline and a finite attempt budget. Proposed initial limits: 16 CAS attempts, at most 50 ms between retries and a 50 ms idle poll interval. Deadline expiry before BEGIN_STOP cannot authorize cleanup. Journal semantics remain authoritative if wall time rolls back.

BEGIN_STOP commits STOPPING and the active STOP binding before cleanup. The empty owner has no Task, child or provider writes to drain. It still settles its own outstanding synchronous journal operations and validates the lease before CONFIRM_STOP. Confirm the observed empty cleanup through the retained eligible BEGIN_STOP proof, then release the lease last and exit. The controller distinguishes durable acknowledgment from subsequent lock release/process disappearance. An exact old receipt cannot signal, start or stop anything.

No product signal escalation is part of this slice. An unexpected SIGTERM/SIGINT or internal error attempts a bounded REQUIRE_RECOVERY observation before exit when storage/identity permit it; it never invents a STOP command or clean STOPPED. If persistence is unavailable, preserve prior durable facts and release only as the process exits. Signal handling must not perform journal IO inside the low-level signal handler; set an internal flag and finish in the normal loop. Bound this error exit independently of an operator command.

## Abandoned recovery

A new candidate holds the real owner lease and uses its own actual process identity. A prior nonterminal generation is not abandoned merely because the lock is free or a timestamp expired. Observe the retained boot/PID/start-tick identity freshly. UNKNOWN or a matching still-present process blocks takeover; no numeric PID is signalled. The c1 zombie observation alone is not a reaping/cleanup acknowledgment, so the initial conservative policy waits rather than treating it as absent.

Only definite absence or definite different identity, combined with this owned EMPTY_OWNER_ONLY implementation's lack of child/effect execution, supports terminal RECOVER_ABANDONED with the independent observer. Preserve old generation/token/process and UNKNOWN command history; clear no external effect. Use a reason that describes empty-owner reconciliation, not arbitrary provider safety. Then an eligible START targeting that settled last generation may claim exactly the next generation. All old-owner callbacks remain fenced by journal generation/token/recovery_only rules.

No automatic restart occurs. Restart is a settled STOP/reconciliation followed by a distinct explicit START. Task execution, provider/process-tree containment and pre-dispatch Task cancellation require later reviewed protocols; this empty recovery rule must not be reused for them.

## Implementation gates and acceptance

Before implementation, review the controller result schema, exact fixed module/arguments/env, internal error-exit budget, command/wait/spawn-failure decisions, CAS/discovery bounds and real signal/recovery ordering. Clarify whether explicit start retries may launch another empty candidate for an existing PENDING request. These are technical review questions, not accepted behavior.

Required evidence includes actual simultaneous starts and same-command retries, no independent generation per contender, Control Plane/parent exit independence, explicit environment and exec-descriptor checks, readiness and stop commit ordering, old command/token fencing, live-old-owner and unknown identity refusal, bounded deadline/CAS/storage contention handling, clean STOP then separate START, actual abrupt exits around claim/READY/STOP/recovery and exact original replay after reopening. Test signal flags and durable unresolved error exits without fabricated successful commands. Verify no Task/provider import/dispatch or native-home discovery at the actual entry boundary.

Run focused real-process/failure tests, locked full checks, clean mypy, wheel/sdist and source-external exact-lock process smoke before acceptance. Existing c1 lock/identity and journal evidence is reusable only within its original scope. This draft is documentation only; no process or application test result is attributed to it.
