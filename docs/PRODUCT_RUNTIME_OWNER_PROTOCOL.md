# Product Runtime owner and scheduler protocol

Status: accepted design. It defines an offline, single-owner coordinator for already-persisted
PRODUCT Tasks. The fake-only child START handshake, in-process owner loop, and fixed child process
entrypoint are implemented. The entrypoint takes only the canonical state root, Runtime ID and
START command ID, and composes the existing bootstrap and owner loop. One owner loop can claim a
generation, scans bounded command pages, and runs at most one scheduler visit at a time with a
minimum configured delay between completed visits. It uses the shared generation fence for
matching STOP and confirms STOPPED only after the active visit drains and durable state and receipt
validate. The generation retains its owner lock through child exit. This does not provide parent
process control, process containment, live provider execution, submission UI, or M2 acceptance.
The separate recovery-only scan is implemented; full process-boundary and restart acceptance remain
open (see Master Plan section 128).

## Purpose and boundary

The accepted ProductRunner is a library. It advances one Task when called, but has no process
owner, durable scheduler, or timer. The accepted quota-wait reconciliation adds bounded
Project-scoped Task discovery and locked due visits. This protocol defines the missing coordinator
that keeps calling the runner after the originating chat or request has disconnected.

TaskStore remains authoritative for Task identity and lifecycle. Execution, invocation, artifact,
workspace, product catalog, and Runtime control stores keep their existing separate authority.
The scheduler never infers a Task outcome from a cursor, process exit, quota hint, or owner record.
It does not add another recovery algorithm: it delegates each visit to ProductRunner's existing
`run` or `visit_due_quota_wait` path.

The first owner is offline-testable and single concurrency. A provider still requires every
separate live gate, including verified process containment, current Role approval and permission
enforcement, fresh quota/billing eligibility, and explicit authorization for live verification.

## Immutable control boundary

The accepted control process is permanently `EMPTY_OWNER_ONLY`. It must not be switched to
Product dispatch by a flag, caller, environment variable, or alternate entry point. Product
dispatch requires an independently reviewed additive Runtime control protocol and format that
bind owner generation, stop fencing, diagnostic state, and dispatch capability. Existing
EMPTY_OWNER_ONLY files remain readable only as that mode and are not migrated in place.

The Product owner uses the same fixed state-root owner lock primitive and process identity
observations. The kernel lock establishes one live owner; durable generation/token records fence
commands and callbacks. Neither one substitutes for the other. Unknown ownership, failed process
observation, unresolved previous generation, or unavailable storage means RECOVERY_REQUIRED and
zero dispatch. A timeout or stale heartbeat never authorizes takeover.

Every state-changing command is bound to Runtime ID, generation, owner token, command ID, and
original request digest. Exact retries return the stored receipt; changed reuse is refused. STOP
is durably recorded before any active visit is cancelled and prevents new visits immediately.
The owner retains the lock until visits, asynchronous store calls, provider relays, and cancellation
cleanup have drained. Failure to prove drain prevents STOPPED and the next generation from starting.

## Explicit Project bindings

The owner receives a validated, bounded set of enabled Project bindings from Harness-owned
configuration. Each binding names one Project ID, the configured PRODUCT Role ID, its TaskStore
scope, and the stores/workspace/provider composition required to construct a ProductRunner. No
Project, Role, profile, repository, credential, or ambient CLI home is discovered from the host.
Duplicate Project bindings are rejected. Each Task is checked against the Project binding and its
pinned snapshot before a runner is constructed or invoked.

This first scheduler supports one configured Product Role per Project. The catalog and Task's
immutable snapshot remain authoritative for the actual Agent priority, profile identities, limits,
provenance, and current revocations. Multiple accounts for that Role are selected by the existing
ProductRunner quota gate. A newly edited catalog or snapshot never changes the Task's pinned inputs;
live restrictions are still re-read by the runner before each Attempt.

## Discovery and fair scheduling

The owner performs bounded work in turns and executes at most one Task visit at a time across all
configured Projects. It alternates Project bindings round-robin and retains only in-memory page
cursors and queue position. For a complete scan, each Project's first page starts at `after=None`;
every call uses one bounded TaskStore page. A page failure does not advance that Project's cursor.
After the last page, the next pass begins at `None`. Process restart always begins at `None`; no
cursor is persisted as a recovery position and no cross-page snapshot is claimed.

The scheduler keeps two bounded discovery lanes: current `PRODUCT` Tasks in `RUNNING` or
`RECOVERING`, and due quota waits from `due_quota_waits`. Each lane has an independent in-memory
cursor and page buffer per Project. The scheduler alternates lanes and Projects, consuming at
most one candidate per lane turn; it retains unvisited candidates until consumed. A full scan of
each lane completes before its cursor returns to `None`. This prevents a continually replenished
runnable queue from starving quota-wait work, and prevents one Project or early page from
monopolizing visits.

A normal candidate goes through the recovery-ready check, then `ProductRunner.run`; a quota
candidate goes through the recovery-ready check and `visit_due_quota_wait`, which rechecks Task
state and timing under the composite Task lock. Both entry points receive the active cancellation
and dispatch-fence ports. If no wait is due, the owner performs no quota probe or provider call
for that candidate. A hint never proves availability; a due visit performs fresh existing
eligibility checks and can switch to another eligible account through ProductRunner.

Review-waiting, terminal, FIXTURE, other-Project, and unsupported states are never dispatched.
Review remains an explicit user/service action recorded through `record_review`; after its durable
transition, the next owner scan may continue the Task. UNKNOWN or ambiguous work remains governed
by ProductRunner recovery and process-boundary evidence. The owner never repeats a dispatched
Attempt solely because the process restarted.

Fairness is bounded rather than instantaneous: a newly submitted or newly due Task behind the
current keyset cursor may wait until the next full pass. Both discovery lanes and every configured
Project get turns before any lane returns to a previously visited page. A single ProductRunner
call is itself bounded by the existing per-Task transition and model-turn limits; STOP cancellation
interrupts the active call and drains it before lock release.

## Startup, run loop, and stop

1. Acquire the fixed owner lock and validate the explicit state root. Reconcile the previous owner
   generation and prove any prior provider containment empty before any new dispatch. Unknown
   process identity, live child, or process-boundary observation fences all dispatch.
2. Validate the configured Project bindings and build only the offline/fake or separately
   authorized ProductRunner compositions. Verify exact Project, Role, snapshot and store
   ownership. Acknowledge the new generation RUNNING only after owner infrastructure preflight;
   RUNNING does not itself make any Task dispatch-ready.
3. Before the normal scheduler considers an interrupted Task, it calls a recovery-only public
   ProductRunner operation. This operation reconciles durable invocation, Run, workspace, and
   process-boundary facts and returns without starting a new Attempt. The current public `run()`
   combines recovery with forward progress, so it cannot serve this purpose. Add and independently
   verify the recovery-only seam before implementing the owner. Tasks needing user reconciliation
   remain parked; unrelated Tasks may proceed only if no global process-boundary uncertainty exists.
4. Run one fair scheduler turn: observe durable STOP first; then inspect one candidate from the
   fair page lanes under fixed page and visit bounds; re-read command generation and current
   authorization immediately before each visit; execute one Task call; record a bounded sanitized
   diagnostic on failure.
5. The current adapter `execute()` API returns only after a full provider turn and cannot serve as
   a STOP handoff acknowledgment. ProductRunner and the adapter need an explicit split-phase
   dispatch API. The adapter calls a generation-scoped `DispatchHandoff` exactly around submission
   of the provider request (for Codex app-server, the `turn/start` request and its bounded JSON-RPC
   acknowledgment). The handoff serializes current-generation/non-STOPPING validation, the
   invocation's durable `DISPATCHED` write, and the provider request submission/acknowledgment. It
   releases its synchronization lock after a positive handoff acknowledgment or a definite
   not-started result; it does not hold the lock for the provider turn's full duration and does not
   release it merely because an async `execute()` task was scheduled. The owner processes STOP
   through the same synchronization point: a Stop request may be retained while a handoff is in
   progress, but `STOPPING` is not durably acknowledged until the handoff lock is acquired. Once
   the durable STOPPING transition commits, no later provider request for that generation may
   begin; cancellation is signalled after that commit. A check before entering `run()` or before
   only `mark_dispatched` is insufficient because one call may start multiple Attempts and a stop
   could otherwise land before the adapter call. If handoff acknowledgment times out or fails
   ambiguously, cancel and drain the pending send while still fenced. If containment cannot prove
   that no late send can occur, retain RECOVERY_REQUIRED/UNKNOWN and block later dispatch. The
   recovery path that retires a provably never-dispatched invocation as NOT_STARTED does not cross
   this adapter boundary and must remain able to finish without launching a provider.
6. Between turns, wait on a bounded owner wake signal or timer. Submission, review, and STOP
   notifications are hints only; after wake, reread authoritative durable state. Lost signals are
   recovered by periodic scans. No chat connection is held open and no model/quota probe is
   triggered by a UI refresh.
7. On STOP or process shutdown, durably fence dispatch, signal cancellation through both normal
   and due-visit ProductRunner entry points, await the full runner/provider/store drain, reconcile
   known facts, write a terminal owner acknowledgment only when evidence supports it, then release
   the owner lock. A deadline with unresolved work records RECOVERY_REQUIRED/UNKNOWN rather than
   false STOPPED.

The initial implementation may poll local durable state at a fixed bounded interval; it must not
busy-spin. The interval affects discovery latency only, never quota availability or execution
authorization. Wait hints can inform the next wake deadline, but owner restart and periodic
fallback scans remain mandatory.

## Failure behavior

- TaskStore page failure: retain the same input cursor, record a sanitized owner diagnostic, and
  retry on a later bounded turn; do not skip the page or dispatch from cached candidates.
- Wait-index read failure: use the accepted due-now rule, then rely on locked due-visit
  revalidation and the runner's fresh eligibility checks.
- ProductRunner, catalog, configuration, workspace, or process-boundary uncertainty: do not
  dispatch another Task until the uncertainty has a supported resolution.
- Quota observer transport or parsing failure: preserve it as an observation failure. Do not
  silently treat it as a confirmed quota block, an available account, or proof that all accounts
  are exhausted; owner acceptance must prove the resulting behavior cannot cause unsafe retry or
  indefinite false quota waiting.
- STOP during a page read or before a Task visit: discard the candidate and acknowledge no new
  work. STOP during a visit: cancel and drain that visit before release.
- Crash during an Attempt: owner restart begins discovery from the first page and asks the
  ProductRunner to reconcile from durable journals and actual process-boundary evidence. No blind
  provider retry, timestamp-based takeover, or synthetic receipt is allowed.
- Persistent storage corruption or a foreign format: fail closed with a sanitized diagnostic;
  do not repair, migrate, or delete it automatically.

## Required acceptance evidence

Independent implementation acceptance must cover:

- exact generation/token/command fencing and durable STOP-before-cancel ordering;
- a recovery-only Task API that cannot begin an Attempt, plus a split-phase adapter request
  handoff fence shared with durable STOP so no provider request can begin after STOPPING is
  recorded; timeout/ambiguous-send cases must drain or block future dispatch;
- one-owner races, crash before and after RUNNING/STOP acknowledgments, restart from first page,
  and no dispatch while a previous owner or Attempt is unresolved;
- Project binding validation and cross-Project Task isolation, including identical Task IDs;
- bounded page progress and two-lane fairness for runnable/recovery Tasks and due quota waits across
  Projects and pages; test newly inserted work behind a cursor, no work skipped after page errors,
  and eventual discovery without chat signals;
- due quota waits are visited through the accepted page API and `visit_due_quota_wait`; future
  hints cause no provider activity; all-exhausted profiles wait; a newly eligible account is
  selected only after fresh checks;
- STOP before/during/after a Task visit and at every Attempt boundary, including a race where the
  Stop request arrives during the adapter handoff, an acknowledgment timeout, and a late send
  response; cancellation drain, late callback fencing, offloaded store-write drain, and truthful
  RECOVERY_REQUIRED on ambiguous containment/effects;
- task review transitions observed from durable TaskStore state and no dispatch for review-waiting,
  terminal, FIXTURE or unsupported Tasks;
- fake-backed end-to-end operation continues after the initiating client disconnects and after an
  owner process restart, with no live provider or paid action in default checks;
- exact process/store composition and sanitized diagnostics from an installed-package entry point.

The in-process fake-only loop does not provide detached process ownership, process containment,
abandoned-generation recovery, or restart integration, and does not claim M2 acceptance. Live
provider, paid action, account mutation, Role activation, and remaining authorization, spending,
billing, UI, release and user-review gates stay separate.
