# M1 remaining slices design

Status: lead design on 2026-10-29, baseline develop `e41a2dd`, pending
independent decision review. It defines the remaining work for the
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
| A | Fixture authoring core: test-only catalog, snapshot and spec builders, scenario field, fixed action predicate, effective-context preview and preflight | develop |
| F1 (M1-05f) | Durable Task cancellation requests, delivered before intent or at the adapter boundary | e4c4 merged |
| F2 | Lane/visit consumption of the spec scenario and the fixed fixture action policy | A, F1 |
| T (M1-05e5) | Fixture application service and protected loopback JSON API | A, F1 (cancel endpoint), F2 for scenario evidence |
| U (M1-06b) | UI wired to the API: projects, context preview, task submit/list/detail/cancel, Runtime controls | T |
| M1 | Independent milestone acceptance through the UI and installed package | all |

A and F1 have disjoint files and may run in parallel. F1 and F2 change the
same lane/visit files and run sequentially in one worktree.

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
accepted path closes. The adapter is not called to manufacture evidence: the
visit was already admitted and reaches the adapter as part of its normal
dispatch, and the adapter's own pre-start cancellation check is the accepted
e4c3b mark-then-close mechanism.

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
   minting, preparing or visiting. Every later generation repeats the check, so
   a submission cancelled before its intent never gets one. A request
   registered after this check races only with the intent registration that
   follows and is handled as (5).
5. Lane during a visit: check the store immediately before a visit starts and
   then on owner-loop steps while the worker is alive (bounded to the existing
   scan interval). On a request, set a per-visit user-cancellation event in the
   visit loop through `call_soon_threadsafe`. The visit adds that event only to
   the `_FixedAdapter` combined sources, never to the private graph event.
   Store errors during polling are not cancellation and do not fail the lane;
   they are retried on the next step.
6. Outcomes, derived by status reads, not stored: REQUESTED (no decision yet),
   NOT_DISPATCHED (request and no intent), CANCELLED (Task closed CANCELLED by
   journal closure), FINISHED_FIRST (Task closed COMPLETED or FAILED), and
   UNRESOLVED (intent without journal closure, including a pre-existing
   CANCELLED_BEFORE_DISPATCH or parked original). NOT_DISPATCHED is reported as
   "not dispatched", which is truthful even if a racing intent appears later.
7. Restart: requests are not execution facts. A cancelled queued submission
   never blocks restart; a cancelled visited submission is closed and passes
   the e4c4 gate.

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
disallowed operations with a fixed reason, so UNSAFE_ACTION ends FAILED with
the denied action recorded and no effect. Every scenario must end with journal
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
   Task and Run IDs; an existing submission is returned without rebuilding the
   spec. Project revisions use expected-revision CAS and report conflicts.
5. Truthful status: a BUSY or unavailable store read is reported as busy or
   unknown, never as an empty list or a state. Status categories come from the
   catalog, intents, audited observations, Task/Run heads and F1 outcomes.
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
cancellation, STOP/START with retained history, owner-crash recovery, Project
isolation and UNSAFE_ACTION refusal.

## Known limitations kept honest

- A STOP or crash inside the pre-mark window still leaves an unresolved
  original that blocks restart; resolving never-dispatched attached Runs needs
  a separate reviewed closure path after M1.
- Cancellation after the provider receipt cannot stop publication/closure.
- Cooperative cancellation only; the fake is not a process boundary.
