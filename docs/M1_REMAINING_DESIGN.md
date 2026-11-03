# M1 remaining slices design

Status: lead design on 2026-10-29, baseline develop `e41a2dd`, accepted after
independent decision review. The first draft was rejected for an understated
restart dead end and an unamended cancellation rule; the user then chose the
restart parking scope (slice R). Two re-reviews tightened the R
classification; the last missing UNRESOLVED shape (settled receipt before
Task closure) was added exactly as the reviewer specified. It defines the remaining work for the
[M1 completion target](MASTER_PLAN.md#m1-completion-target) after the accepted
[installed fixture dispatch](FIXTURE_OWNER_DISPATCH.md), the in-progress
[e4c4 restart](FIXTURE_HISTORY_RESTART_PROTOCOL.md) and the accepted
[UI shell](UI_SHELL.md). It grants no behavior by itself. All execution stays
offline, fake-provider and fixture-only; no product Role, live provider or
`main` promotion is in scope.

## Verified starting facts

- A Task record is created at the first visit, not at submission or intent
  registration (`core/fixture_task.py` create_task/prepare_run/attach nodes).
- Graph cancellation checks before the DISPATCHED mark (`core/offline_run.py`,
  three pre-mark checks) end the visit `CANCELLED_BEFORE_DISPATCH` with the Task
  RUNNING and the invocation PLANNED. No accepted path closes that Task, and
  the e4c4 restart gate treats it as unresolved, so it blocks later STARTs.
- Cancellation observed after the mark reaches the fake through the visit's
  `_FixedAdapter` combined event. The fake returns a genuine CANCELLED receipt
  (pre-start, gate, policy or per-action point), and the Run and Task close
  CANCELLED with journal-verified closure. This is the accepted e4c3b
  mark-then-close path.
- Nodes after the provider receipt (publish, evaluate, project, close) do not
  observe cancellation; a SUCCEEDED receipt still closes COMPLETED or FAILED.
- The lane ledger is in memory. The owner loop thread calls `lane.step()`; the
  visit runs on a worker thread with its own event loop.
- The fake adapter scenario and execution gate are a private lane test seam;
  every product dispatch uses SUCCESS. The fixed visit authorizer allows any
  planned action while admission is open, so no fixed policy refuses an unsafe
  planned action in the owner path.
- The only complete FixtureTaskSpec builder is test code
  (`tests/unit/fixture_task_specs.py`). No source function assembles an
  effective-context preview. Fixture Runtime roots are provisioned only by
  tests. The HTTP app has no JSON API, write protection or threadpool offload,
  and `list_submissions` provisions an absent catalog.

## Slice order

| ID | Outcome | Depends on |
| --- | --- | --- |
| e4c4 + e4d | Restart implementation acceptance, combined with whole-path fixture Runtime acceptance | Current candidate |
| R | Restart parks consistent unresolved originals of a dead or drained predecessor instead of refusing START | e4c4 merged |
| A | Fixture authoring core: test-only catalog, snapshot and spec builders, scenario field, fixed action predicate, effective-context preview and preflight | develop |
| F1 (M1-05f) | Durable Task cancellation requests, delivered before intent or at the adapter boundary | e4c4 merged |
| F2 | Lane/visit consumption of the spec scenario and the fixed fixture action policy | A, F1 |
| T (M1-05e5) | Fixture application service and protected loopback JSON API | A, F1 (cancel endpoint), F2 for scenario evidence, R for status categories |
| U (M1-06b) | UI wired to the API: projects, context preview, task submit/list/detail/cancel, Runtime controls | T |
| M1 | Independent milestone acceptance through the UI and installed package | all |

A, F1 and R have disjoint source files and may run in parallel; shared test
provisioning helpers are reconciled at merge. F1 and F2 change the same
lane/visit files and run sequentially in one worktree. A is merged together
with F2, never alone: until F2 the lane allows every planned action, so an
UNSAFE_ACTION spec must not become submittable before runtime enforcement.

## R - parking unresolved originals at restart

User decision on 2026-10-29: M1 recovery means the Runtime recovers after an
owner crash at any point; a Task whose execution was interrupted is shown as
unresolved and is never re-executed. Resuming prior-generation work is out of
M1 scope.

The accepted e4c4 gate is amended. Assessment keeps its exact inventory,
binding, integrity and closure checks and its no-mutation rule. It now
classifies every original into exactly one of three classes; the current
combined "closure incomplete" predicate must be split accordingly:

- SETTLED: journal closure, unchanged rules.
- UNRESOLVED: every fact that is present matches the spec and its pins, and
  closure is merely absent. Allowed shapes: no Task database, or exactly one
  zero-length store (never configuration) that is the last present store in
  creation order, after validated empty predecessors (see the restart
  protocol), or a zero-length
  Task database with no header and only safe companion files (a crash during
  first store initialization); a Task that is PENDING or RUNNING with inputs,
  evaluation plan, snapshot and Run equal to the spec; an invocation that is
  absent, PLANNED, DISPATCHED without receipt, or RECEIVED with an unsettled
  receipt, whose plan matches the spec; an invocation RECEIVED with a settled
  receipt matching the plan, where the Run is nonterminal or already projected
  exactly from that receipt, published results and reports match the receipt
  and spec, and only Task closure is missing (crash after the receipt before
  closure); observations that are audited and report
  CANCELLED_BEFORE_DISPATCH or WAITING_RECONCILIATION. An independently audited
  BUSY observation is also permitted solely as a claim carrying no store facts;
  it cannot settle work or waive any independent consistency check.
- CONFLICT: anything else, including any spec or pin mismatch (invocation
  plan, snapshot, Task inputs, evaluation plan, initial Run), a terminal Task
  whose closure disagrees with its Run or receipt, a settled receipt on a Task
  that disagrees with it, a non-empty store with a foreign or corrupt header,
  forged, orphan or unaudited observations, head/receipt disagreement and any
  inventory, revision or identity change between passes.

Missing or zero-length Task storage permits only other provably empty, valid
business stores. Retained Run/invocation or other business records without a
Task are CONFLICT, even if their headers match. A published evaluation report
requires all actual result references/bytes to be present and verified; report
claims alone are insufficient. Read-only recomputation may verify the report's
observed values, exact spec/plan/receipt binding and timestamp without writing
execution facts or producing Task closure. These are technical clarifications
of the accepted consistency boundary, independently reviewed on 2026-10-29.

UNRESOLVED originals no longer refuse START when the existing predecessor
rules already hold: a terminal previous owner, or a nonterminal one that is
observed ABSENT or DIFFERENT_IDENTITY and reconciled through
RECOVER_ABANDONED. CONFLICT keeps refusing START and BUSY keeps its retry
behavior. The
fixture provider runs inside the owner process, so a verified-absent owner
leaves no live fixture execution; this argument is fixture-only and does not
extend to a future child-process provider without containment evidence.

UNRESOLVED originals belong to an earlier generation, so the unchanged lane
parks them as foreign and never visits, binds or invokes them. No fact is
deleted or rewritten. The assessment result exposes the unresolved
submission IDs as data for status reads; it is not authority. Evidence: real
crash during an adapter gate (DISPATCHED without receipt), after intent
before visit, before the mark, during first Task store initialization
(zero-length database) and after a settled receipt before Task closure each
allow the next START, leave every old fact
byte-identical, never re-invoke, and dispatch a new submission in the new
generation; each conflict class, including an invocation plan mismatch and a
closure that disagrees with its receipt, still refuses; the protocol text and
the implementation note are amended in the same change.

## A - fixture authoring core

New source modules under `core/` (exact names are the worker's choice within
this boundary), each requiring an explicit `fixture_test_only=True` opt-in:

1. Fixture catalog: one Harness-owned global instruction bundle, one Role, one
   Agent and one AccountProfile for the offline fake provider. Identifiers and
   texts state they are test-only fixtures, not product Roles. Base Role and
   global texts are source-defined. The profile carries no credential.
2. Snapshot builder: from a stored ProjectDefinition that enables exactly the
   fixture Role and Agent, build a ConfigurationSnapshot that passes
   `validate_snapshot_references`. Other enabled catalogs (plugins, MCP
   servers, skills, other Roles/Agents) are refused as unsupported.
3. Effective-context preview: a frozen model listing the seven named layers of
   the specification (fixed policy, global, Role base, Project, Project-Role,
   Agent, Task goal) in that order, each with source identity/revision and
   text, empty layers marked empty. It states that concatenation order is not
   precedence or enforcement, describes the fixed fixture action policy as the
   machine-enforced layer, and never includes a credential reference.
   Preflight returns explicit PASS/FAIL checks with reasons: reference
   validation, fixture Role/Agent enabled and bound, provider is the offline
   fake, required capabilities supported, unsupported catalogs absent.
4. Scenario field: `FixtureTaskSpec.fixture_scenario`, one of SUCCESS, HOLD,
   UNSAFE_ACTION, PROVIDER_AUTH_ERROR, default SUCCESS. Serialization must
   omit the field at its default so existing specs, digests, catalog
   originals and retained fixtures stay byte-identical.
5. Fixed action predicate: a pure allowlist of fixture operations and target
   forms used by SUCCESS specs. UNSAFE_ACTION specs plan one additional
   action outside the allowlist (an external write to a non-artifact target).
6. Spec builder: deterministic from (Project, snapshot, Task ID, Run ID, goal,
   scenario, timestamp). One Step, one Attempt, one planned allowed action,
   one ASCII result output derived from the goal, an evaluation plan expecting
   exactly that output, report artifact and timestamps. Request timeout
   exceeds the HOLD duration with margin. The result must pass FixtureTaskSpec
   validation, the e1 request limits and the e3a facade source validation.

No runtime, store, lane or HTTP change belongs to A.

## F1 - Task cancellation (M1-05f)

Decision: a user cancellation never sets a graph pre-mark cancellation. It
acts only (a) before an intent exists, where the original is never minted, or
(b) at the adapter boundary of an admitted visit, where the fake reports a
genuine CANCELLED receipt. A STOP keeps its accepted admission-close behavior
unchanged. Rationale: (a) needs no execution facts and (b) produces
journal-verified closure that restart accepts. Delivering the request to the
pre-mark checks would create the unresolved RUNNING/PLANNED state that no
accepted path closes.

This amends the rule in [Runtime control design](RUNTIME_CONTROL_DESIGN.md)
against calling a fake provider to manufacture closure evidence, which is
updated in the same change. A request that is already known when an admitted
visit starts still lets that visit mark DISPATCHED and call the adapter, which
returns its own pre-start CANCELLED receipt without starting the provider
action. This is permitted only for an explicit user cancellation of a visit
that was admitted before or concurrently with the request, never to close an
earlier unresolved original. Adapter-contract requirement: an adapter used on
this path must return CANCELLED before launching any process or effect when
the cancellation is already set at entry; an adapter that cannot guarantee
this is unsupported for user cancellation. The fake satisfies it
(`providers/fake.py` pre-start check).

1. Store: a new standalone Runtime-pinned SQLite cancellation-request store
   (`cancellations.sqlite`), modelled on the submission catalog: owned format
   identity with the next unused application ID, immutable rows, at most one
   request per submission, capacity equal to the catalog, bounded pagination,
   corruption/foreign-format refusal. Registering for a submission that already
   has a request returns the original request unchanged with `created=False`.
   A request pins submission ID, scope (Project/Task/Run), actor and request
   time; it carries no outcome.
2. Facade: validates the submission exists in the catalog with the same scope
   before registering. Absent submission or scope mismatch is refused. No
   Task, Run, invocation, intent or observation write.
3. Resources: the fixed e4c1 resource set includes the cancellation store as
   a required file; provisioning helpers create it.
4. Lane before intent: in `_attempt`, for a job without an original, check the
   store before minting. A request resolves the entry in memory without
   minting, preparing or visiting. BUSY or unavailable reads fail closed: the
   attempt is UNCOUNTED and nothing is minted. Every later generation repeats
   the check, so a submission cancelled before its intent never gets one. A
   request registered after this check races only with the intent registration
   that follows and is handled as (5).
5. Lane during a visit: check the store immediately before a visit starts and
   then on owner-loop steps while the worker is alive (bounded to the existing
   scan interval). On a request, latch it on the job; when the visit loop and
   its per-visit user-cancellation event are registered, a latched request is
   applied at registration, and later requests use `call_soon_threadsafe`,
   tolerating a loop that has already closed. The visit adds that event only to
   the `_FixedAdapter` combined sources, never to the private graph event.
   Polling errors are caught inside the poll: they are not cancellation, never
   reach the lane failure handler (which would close admission) and are
   retried on the next step.
6. Outcomes, derived by status reads from durable facts, not stored:
   NOT_DISPATCHED (request and no intent), CANCELLED (Task closed CANCELLED by
   journal closure), FINISHED_FIRST (Task closed COMPLETED or FAILED),
   UNRESOLVED (a CANCELLED_BEFORE_DISPATCH or WAITING_RECONCILIATION
   observation, or an intent of a non-current generation without journal
   closure), otherwise REQUESTED. NOT_DISPATCHED is reported as "not
   dispatched", which is truthful even if a racing intent appears later.
7. Restart: requests are not execution facts. A cancelled queued submission
   never blocks restart; a cancelled visited submission is closed and passes
   the restart gate.

Evidence: store unit/concurrency/format tests; cancel while stopped then START
never mints; cancel during a gated visit gives a genuine CANCELLED receipt,
CANCELLED closure, audited observation and a passing restart; a request
present at visit start still marks and then cancels pre-start, never
CANCELLED_BEFORE_DISPATCH; a request after the receipt leaves COMPLETED;
STOP behavior and accepted lane/visit/restart tests unchanged; installed-child
end-to-end cancel.

## F2 - scenario consumption and fixed action policy

The lane derives the fake scenario from the bound original's spec instead of
the fixed default; the test seam may still override it. SUCCESS and
PROVIDER_AUTH_ERROR map to the fake's SUCCESS and AUTHENTICATION scenarios.
HOLD uses SUCCESS with an execution gate set by `call_later` after a fixed
duration (15 s), so a user cancellation can arrive at the gate. The fixed visit
authorizer also applies A's predicate to every planned action and denies
disallowed operations with a fixed reason. UNSAFE_ACTION specs plan the
disallowed action first, so the run ends FAILED with the denied action
recorded and no simulated effect. A's allowlist covers every operation used by
existing accepted test specs, so their outcomes do not change. Every scenario must end with journal
closure that the observation audit and restart assessment accept; any
scenario that cannot is removed rather than shown as working.

## T - fixture application service and loopback API (M1-05e5)

1. Explicit root: `./launcher.sh --fixture-root /absolute/path` passes the path
   to an app factory; without it the UI keeps its unconfigured state. The
   service provisions an absent root (owned directory, mode 0700, all fixed
   stores, FIXTURE_DISPATCH mode, Runtime ID `runtime.fixture`) and validates an
   existing one; it never repairs a foreign or unsafe root. The launcher stays
   loopback-only with its hardened environment.
2. Service: synchronous methods over the accepted facades only (configuration
   service, A builders, e3a submission facade, F1 cancellation facade, fixture
   owner controller, read-only store/audit/prepared reads). HTTP handlers offload
   every call with a threadpool. No handler runs the fixture graph or writes
   Task, Run, invocation, intent or observation records.
3. Routes under `/api/v1/`: status (health, root configured, Runtime projection
   without tokens), projects list/create/read/revise with expected revision,
   context preview and preflight for a revision, task submit (Project, expected
   revision, goal, scenario, client request ID), task list per Project with
   status, task detail (spec summary, dispatch state, Task/Run heads, result
   artifact text and hash, evaluation report, cancellation outcome), cancel,
   Runtime start/stop (server-built commands with bounded deadlines; PENDING is
   reported as pending).
4. Idempotency: the client request ID deterministically derives submission,
   Task and Run IDs. A repeat with the same Project, revision, goal and
   scenario returns the existing submission without rebuilding the spec; a
   repeat with a different body is a conflict. Project revisions use
   expected-revision CAS and report conflicts.
5. Truthful status: a BUSY or unavailable store read is reported as busy or
   unknown, never as an empty list or a state. Status categories come from the
   catalog, intents, audited observations, Task/Run heads, R's unresolved
   classification and F1 outcomes. No GET path provisions or creates any file
   (`list_submissions` and `get_submission` provision an absent catalog, so
   reads run only after the root is validated as fully provisioned).
6. Write protection: every route checks Host is the bound loopback authority;
   non-GET routes require `Content-Type: application/json`, a fixed custom
   request header and an absent or same-origin `Origin`. No CORS headers.
   Inputs are validated and bounded; errors use fixed messages without paths,
   tokens or stack traces.
7. Project isolation: list/detail/cancel/preview scope by Project; a request
   naming another Project's Task is refused; snapshots never mix Projects.

## U - UI integration (M1-06b)

Extend the accepted shell and tokens: Overview with Runtime state and
start/stop; Projects list/create/edit with Project, Project-Role and Agent
textareas, revision and conflict handling; effective-context preview with
layers, restrictions and preflight; Tasks per Project with submit form (goal,
scenario), status list with polling, detail with result, evaluation and
cancel. Unavailable, busy, unknown, pending and unresolved states are explicit;
disabled actions state why. No fixture data is embedded in the UI.

## Acceptance

Each slice: worker focused tests and locked tools, independent review on the
risk dimensions above (A: contract compatibility; F1/F2: concurrency,
cancellation, restart; T: HTTP write protection and truthful projection; U:
browser behavior in both themes), then frozen full suite, wheel/sdist and a
source-external installed-package check where packaging is touched. M1
acceptance demonstrates through the UI against an installed package: Project
configuration and preview, submission, inspection, queued and in-flight
cancellation, STOP/START with retained history, owner-crash recovery while
idle and while a HOLD Task is executing (the interrupted Task shown
UNRESOLVED, the Runtime restarted and new Tasks executed), Project isolation
and UNSAFE_ACTION refusal.

## Known limitations kept honest

Interrupted work is never resumed in M1. These windows leave a permanently
UNRESOLVED original (visible, never re-executed, not blocking restart under R):

- owner crash after intent registration and before Task closure, at any point:
  before the Task exists, before the DISPATCHED mark, during adapter execution
  (DISPATCHED without receipt, including the HOLD gate), and after the receipt
  before closure;
- STOP that closes admission before the DISPATCHED mark
  (CANCELLED_BEFORE_DISPATCH, Task RUNNING, invocation PLANNED);
- a user cancellation of such an original, which reports UNRESOLVED.

Closing never-dispatched attached Runs and completing receipt-retained work
under a later generation need a separately reviewed closure/resume path after
M1. Cancellation after the provider receipt cannot stop publication or
closure. Cancellation is cooperative; the in-process fake is not a process
boundary, and the R safety argument does not extend to child-process
providers.
