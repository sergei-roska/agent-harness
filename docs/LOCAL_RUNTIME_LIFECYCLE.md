# Local development Runtime lifecycle contract

Status: independently accepted M0-06 local-development design. This document defines a local-development baseline and implementation acceptance criteria. It does not implement Runtime, commands, process containment, ownership or cancellation. The only current launcher remains the loopback health/API-doc bootstrap described in README.

## Scope and assumptions

The initial development target is one Linux host and one trusted local operator. Control Plane binds to loopback and remains independent of Runtime. State and lock files use an explicitly provisioned Harness-owned local directory; network filesystems, multiple hosts, remote access, multi-user authorization and other operating systems are unsupported by this baseline. This is a development design, not a final release-platform decision.

One Runtime owner executes at most one action-bearing Attempt at a time across the Harness. Projects may retain separate configuration and queued tasks. This conservative limit is independent of the target quota reserve or the number of registered Agents/Profiles. No provider is enabled by the existence of a Runtime owner.

The existing `./launcher.sh` does not acquire Runtime ownership, create lifecycle commands, open a task queue, or launch providers. No new supported launch command or HTTP route is introduced here. Commands below are logical data intents for future implementation.

## Authority and command identity

Control Plane persists operator intents and exposes their acknowledged outcomes; Runtime owns execution-state transitions. A web request is not the owner process, and web worker count cannot multiply Runtime capacity. Stopping Control Plane does not imply Runtime or provider termination. Stopping Runtime must leave configuration and inspection available through Control Plane.

Each durable lifecycle command records an opaque command ID, its operation, explicit target owner generation or expected stopped generation, actor reference, request time and deadline. Task cancellation also pins Project/Task/Run identity. Identity is immutable: an exact retry returns the same command record/outcome, while changed arguments under the same ID conflict. An accepted request is pending until the owner acknowledges the resulting state; timeout means unresolved, not implicit success.

A monotonically increasing durable generation and unpredictable owner token bind all ownership updates, dispatch receipts and command acknowledgments. Compare-and-swap updates require the current generation/token. A delayed stop, callback or cancellation from an earlier generation cannot affect a later owner. Tokens are coordination identity, not permission grants. Fixed and current restrictions remain authoritative.

## Owner and startup protocol

The local design uses both a nonblocking exclusive kernel file lock and a durable owner record. The lock serializes compliant local owner processes; the durable record supplies generation, command correlation and recovery evidence. Neither a PID file nor an in-memory semaphore is sufficient.

1. Open the stable lock file in the trusted state directory and acquire its exclusive nonblocking lock. Never unlink, replace or recreate the lock inode while another owner may hold it. Ensure child processes do not inherit the owning descriptor. A held lock rejects a second start as already owned; it does not permit a second scheduler.
2. Under the lock, read the durable owner generation and command record. Reconcile any previous incomplete generation and identified child containment before creating a new dispatch-capable generation. A stale heartbeat alone never authorizes takeover or killing a PID.
3. Persist STARTING with the new owner token/generation and process/boot identity before accepting work. Preflight supported storage formats, explicit Harness configuration, workspaces, recovery reconciliation, fake/live capability gates and current restrictions.
4. Enter RUNNING only after preflight and orphan checks pass. Startup does not submit a Task or automatically resume an ambiguous action. A failed or expired startup records failure and performs bounded cleanup; unresolved children/actions yield RECOVERY_REQUIRED rather than STOPPED.
5. Hold the lock for the owner's full lifetime, through cleanup. Release it only after durable terminal ownership state or an explicit recoverable failure checkpoint. An abrupt process death leaves the durable record for the next lock holder to reconcile.

Linux `flock` locks are associated with open file descriptions and are released when all associated descriptors close; descriptor inheritance therefore matters. The lock is advisory and does not constrain arbitrary external programs. See the [Linux flock manual](https://man7.org/linux/man-pages/man2/flock.2.html).

## Runtime states and command outcomes

These are proposed Runtime states, separate from the eight existing Task states. They are not added to the implemented schemas by this design.

| Runtime state | Meaning and allowed progress |
| --- | --- |
| STOPPED | No active owner or identified owned child execution; inspection/configuration remain available. Start may begin a new generation. |
| STARTING | Owner lock held, durable generation registered, preflight/recovery pending; no dispatch. |
| RUNNING | Owner is current and preflight passed; bounded eligible work may dispatch after action policy. |
| STOPPING | Stop accepted for this generation; reject new dispatch and perform bounded child/action cleanup. |
| RECOVERY_REQUIRED | Ownership, containment or action outcomes are unresolved; inspection and supported reconciliation continue, dispatch is blocked. |
| FAILED | Startup or another bounded operation failed with a diagnostic and no unresolved owned execution/effect. Dispatch remains blocked. Use RECOVERY_REQUIRED while ownership, children or effects are ambiguous; a failed command may coexist with that Runtime state. |

Command outcomes distinguish PENDING, SUCCEEDED, REJECTED, FAILED and UNKNOWN. They describe lifecycle requests, not Task acceptance or side-effect truth. A start already satisfied by its recorded owner is idempotent; a request aimed at a stale generation is rejected without signaling the new owner. Automatic retry budgets are explicit and bounded; no polling loop creates new commands or model probes indefinitely.

## Stop, restart and cancellation

Stop first fences new dispatch for the current generation, then requests cancellation of active work and waits until the configured deadline. Before a child launch, persist intent, selected capability/profile/configuration identity and a recoverable containment reference. After launch, persist observed process identity; a crash between these writes requires orphan reconciliation before another launch.

Each launch records an explicitly bounded wall timeout and cancellation grace deadline. The development baseline uses a configurable positive timeout, a finite positive grace interval, max concurrency one, and no automatic retry of ambiguous effects. Exact values belong to validated execution configuration; a request cannot remove the upper bound by omitting a deadline. Expiry enters timeout/cancellation handling with a recorded cause.

A graceful cancellation request may be followed by forceful cleanup only through a verified owned containment boundary. Success requires observing termination of the contained descendants, not just a signal delivery or parent exit. Waiting for a child is bounded; failure to establish termination leaves UNKNOWN process facts and RECOVERY_REQUIRED. Preserve partial workspace/artifact evidence. Cancellation or timeout cause may coexist with an unknown action outcome; it does not fabricate CANCELLED effects or authorize replay.

A numeric PID or process-group number read after a restart is insufficient proof of identity. The design requires boot identity, persisted launch/owner identity and a race-resistant live process/containment handle before signaling. Linux pidfds provide process handles, but reacquiring a handle from an old PID still requires identity verification. See the [Linux pidfd_open manual](https://man7.org/linux/man-pages/man2/pidfd_open.2.html).

A plain process group is insufficient containment for an arbitrary process capable of escaping it. Live adapters require a demonstrated owned process-tree boundary. A delegated, appropriately restricted cgroup v2 subtree is a candidate: Linux exposes recursive termination through `cgroup.kill` and population observations through `cgroup.events`. The launch must enter containment before untrusted/provider code runs, and execution must be unable to migrate outside it or affect another owner's subtree. Availability, delegation rights, launch race handling and escape prevention are unverified; inability to prove them blocks live child execution. Do not mutate host cgroup configuration implicitly. See the [kernel cgroup v2 documentation](https://docs.kernel.org/admin-guide/cgroup-v2.html).

Restart is an acknowledged stop/reconciliation followed by an explicit start for the next generation. It is never a blind replay of the last Attempt. On crash, acquiring a released owner lock does not prove that descendants stopped or side effects did not happen. The next owner must inspect identified containment and journal/checkpoint consistency before dispatch. Ambiguous effects use supported reconciliation or wait for a decision.

## Workspace and storage policy

The baseline serializes action-bearing execution globally, so Runtime cannot concurrently mutate two tasks' workspaces. A workspace reference remains lexical until preflight resolves and validates an explicitly allowed root. Pin the approved canonical location/identity for the Run and revalidate it before writes and resume; changed symlinks, replaced roots, inaccessible paths or a conflicting lease block execution. Do not import native repository instructions merely by resolving the directory.

The owner records workspace ownership with generation/token and the action identity before dispatch. No developer Git worktree rule automatically establishes product workspace isolation. Do not reset, clean, switch or integrate user changes implicitly. External editors/processes are outside the advisory owner protocol; they are not made isolated by this design. Conflicting external mutation requires inspection and a safe stop or an independently verified workspace mechanism.

TaskStore journal facts and LangGraph checkpoints remain separate. Apply the [M0-05 experiment's](research/RECOVERY_PROTOTYPE.md) candidate ordering and reconciliation when implementing M1-04, including pending node-output writes that may bypass node execution on resume. Validate pinned intent, effective graph result, current durable receipt/checkpoint and live restrictions at their applicable boundaries. Configuration storage alone does not implement these rules.

## Failure and recovery acceptance matrix

The following are required M1-05/M2 implementation checks, not demonstrations performed by this document.

| Trigger or gap | Required observable outcome |
| --- | --- |
| Two simultaneous starts | One owner lock/generation wins; the other acknowledges existing ownership or rejects; one dispatcher. |
| Same command ID retried or changed | Exact retry reuses the outcome; changed payload conflicts; no duplicate owner/effect. |
| Crash before/after STARTING or RUNNING acknowledgment | Durable command/owner facts reconcile; no false successful start or second dispatcher. |
| Old owner heartbeat expires while still holding lock | No forced takeover from a timestamp alone. |
| Old generation stop/callback reaches a new owner | Fencing rejects it; the current owner and unrelated processes are untouched. |
| Owner dies before child identity receipt | Persisted launch/containment intent permits supported reconciliation; unidentified execution blocks dispatch. |
| Parent exits while descendant remains alive | Runtime cannot claim clean STOPPED; owned containment cleanup/observation or RECOVERY_REQUIRED. |
| PID reused or containment identity uncertain | No signal based on a stale number; block and diagnose. |
| Child ignores graceful cancellation or escapes candidate boundary | Bounded escalation only through verified ownership; unsupported escape prevention blocks live capability. |
| Crash after external effect or pending graph output | Reconcile durable receipts and effective graph state before projection or retry. |
| Permission revoked or workspace identity changes during stop/resume | No new affected dispatch; preserve existing evidence and coherent owner/task state. |
| Control Plane exits or Runtime stops | The other lifecycle is explicit; configuration/inspection availability is demonstrated separately. |

Acceptance requires fake process-tree tests, actual concurrent start races, durable command/generation failure tests and negative identity/escape probes on the selected OS. Live-provider containment additionally needs the M0-04/M2 capability evidence; cooperative fake processes alone do not prove arbitrary CLI containment. No live experiment, account operation, paid use or product Role activation is authorized by this document.

## Evidence and remaining boundaries

Existing evidence includes the loopback launcher/health/API-doc bootstrap, the separate M0-05 fake recovery experiment, and the independently accepted [M1-04 offline Task path](M1_04_ACCEPTANCE.md). None implements the Runtime lifecycle contract above. The independently accepted [M1-05 implementation sequence](RUNTIME_CONTROL_DESIGN.md) now defines the ordered delivery slices; [M1-05a pure lifecycle contracts](RUNTIME_CONTRACTS.md) are implemented and independently accepted. Those data schemas do not establish ownership or execute lifecycle commands. The subsequently accepted [M1-05b standalone control journal](RUNTIME_CONTROL_STORAGE.md) retains semantic EMPTY_OWNER_ONLY transitions and original receipts, without proving process or kernel-lock observations. This change needs structural/consistency checks and independent design review; no application test result is attributed to the new design.

M0-06 closes the reviewed local-development design question. Runtime ownership, process supervision/containment, workspace enforcement and user workflows remain implementation gates; pure lifecycle schemas and standalone command storage are independently accepted. Remote deployment, final release OS/support policy, additional concurrency and product Role selection remain separate decisions.
