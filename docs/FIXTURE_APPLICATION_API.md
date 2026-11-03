# Fixture application service and loopback API

Status: implemented on branch `feat/fixture-transport` (baseline `develop` `514d6e2`
merged with slice A `4db43ad`), with initial source/security corrections independently
reviewed at `b643ce3`; F1/F2 dependencies are wired in the current candidate, with final
source review and acceptance pending. This is slice T (M1-05e5) of the
[M1 remaining design](M1_REMAINING_DESIGN.md) section "T - fixture application service and loopback
API". It is test-only, offline and fake-provider only: it gives the local UI (slice U) a protected
JSON API over the accepted fixture components. There is no product Runtime, no product Role and no
live provider. An explicit fixture root enables the accepted fake-provider scenarios and the
durable F1 cancellation facade.

## Serving

`./launcher.sh [--port PORT] [--fixture-root ABSOLUTE_PATH]` execs
`python -I -m agent_harness.control_plane.serve` (argparse `--port`, `--fixture-root`). The host is
hard-coded to `127.0.0.1`; the launcher keeps its environment hardening and locked sync and passes
the root as an argument, never an environment variable. The app is built by
`create_app(fixture_root, *, port=None, enabled_scenarios=("SUCCESS",), cancellations=None)` in
`control_plane/app.py`. The module-level `app` is `create_app(None)`: `/health`, `/ui/*` and `/docs`
behave as before and `/api/v1/status` answers; every other `/api/v1` route returns 503 with the fixed
message `fixture runtime not configured`. Direct `create_app(root)` keeps the SUCCESS-only default;
the production `serve` entry point enables every accepted F2 scenario only when `--fixture-root` is
explicitly supplied.

## Fixture root

Runtime ID `runtime.fixture`.

- Absent path: the parent must exist, be canonical, owned by the current UID, not a symlink and not
  group- or world-writable. The root is created with mode 0700 and holds `runtime-control.sqlite`
  (FIXTURE_DISPATCH mode), `configuration.sqlite`, `submissions.sqlite`,
  `dispatch-intents.sqlite`, `dispatch-observations.sqlite` and `cancellations.sqlite`, created
  through the accepted store constructors, then validated with `open_fixture_runtime_resources`. A
  failure after the directory exists leaves it in place with a fixed "remove it before retrying"
  message.
- Existing path: only validated. It is never repaired, chmodded or completed; a missing store, an
  unsafe mode or owner, a symlink, a foreign or corrupt format or a changed identity refuses startup
  with a fixed message that contains no path.
- `runtime-owner.lock` is the controller's own fixed lock file, created by the accepted
  `FixtureOwnerController.inspect()`. Startup calls it once so that no later GET creates a file; if
  the file disappears while the server runs, the Runtime status reports lock `MISSING` instead of
  recreating it. A root without the lock file is therefore valid input and gains it at startup.
- Roots provisioned before the cancellation database existed are refused at startup (fail closed, no
  repair, no in-place completion) and must be recreated: remove or replace the root and start again.
  Existing roots must already contain the fixed `cancellations.sqlite` store; it is never repaired
  or provisioned during a read.

## Service

`control_plane/fixture_service.py` `FixtureApplicationService` (synchronous, `fixture_test_only=True`
opt-in) wraps only accepted facades: `LocalControlService` configuration methods, the slice A
builders, `FixtureSubmissionService.submit`, `FixtureOwnerController`, and read-only store,
preparation and audit reads. No handler or service method runs the fixture graph or writes Task, Run,
invocation, intent or observation records. HTTP handlers call it through
`starlette.concurrency.run_in_threadpool`. One service per app; Runtime start/stop are serialized
by a lock and one controller instance keeps its child process handles.

Provisioning is the classmethod `FixtureApplicationService.provision`, used at startup only.

Every public service operation validates its pinned Runtime resources before
reading and before publishing its result, including cache-backed projections.
Missing, replaced or cross-root symlink resources fail closed without a GET
provisioning path. Task reads use `FixtureTaskPreparer.read_existing(stored)`,
which validates the existing mapping, manifest, configuration and lock identities
and retains an existing-only lease. `LocalOwnerLock(existing_only=True)` opens
without O_CREAT; writable acquisition defaults remain unchanged. The read context
never calls preparation, mkdir, configuration projection or binding repair.
Missing Task paths/required files report unknown and unverified; expected
pre-graph interrupted facts can still be classified unresolved. Namespace safety
uses the existing before/after identity checks, not a claim of race-free
containment against another process of the same UID.

Validation errors expose only safe known field labels; arbitrary unknown keys or
path-like input locations are not echoed.

## Routes (`/api/v1`)

| Method and path | Purpose | Success | Notable errors |
| --- | --- | --- | --- |
| GET `/status` | health, root configured, enabled scenarios, Runtime projection | 200 | none (a failed Runtime read is `runtime_error`) |
| GET `/projects` | latest revision of every project | 200 | 503 busy/unavailable |
| POST `/projects` | create revision 1 plus its snapshot | 201 | 409 `project_exists`, 422 |
| GET `/projects/{id}` | latest revision | 200 | 404 |
| POST `/projects/{id}/revisions` | revise with `expected_revision` (CAS) | 201 | 409 `stale_revision` with `current_revision`, 409 `revision_limit` (64), 404, 422 |
| GET `/projects/{id}/revisions/{n}` | one stored revision | 200 | 404 |
| GET `/projects/{id}/preview?revision=&goal=` | slice A effective-context preview and preflight | 200 | 404, 422 |
| POST `/projects/{id}/tasks` | submit a fixture Task | 201 created, 200 replay | 409 `stale_revision`, 409 `client_request_conflict`, 422 `preflight_failed` with `failed_checks`, 422 `scenario_unavailable`, 404 |
| GET `/projects/{id}/tasks?limit=&before_sequence=` | Tasks of one project, newest first, with status | 200 | 404, 422 |
| GET `/projects/{id}/tasks/{submission_id}` | detail with verified reads | 200 | 404 (also for another project's Task) |
| POST `/projects/{id}/tasks/{submission_id}/cancel` | register a cancellation | 202 created, 200 replay; body `{created, task, task_read}` | 404 (including another Project), 503 busy/unavailable (request not recorded) |
| GET `/runtime` | Runtime projection | 200 | 503 |
| POST `/runtime/start` | server-built START command | 200 succeeded, 202 pending | 409 rejected/failed/unknown with `reason`, 503 |
| POST `/runtime/stop` | server-built STOP command | 200, 202 | 409 `runtime_not_started`, 409 rejected, 503 |

Request bodies are strict (`extra="forbid"`): project `name` (1-128), `instructions`,
`project_role_instructions`, `agent_instructions` (each at most 4000 characters, no control
characters; role/agent text is the Project-Role and Agent override of the fixture Role/Agent), an
optional client `project_id`; task `expected_revision`, `goal` (1-2000 non-blank), `scenario`
(default SUCCESS), `client_request_id` (strict OpaqueId syntax). The bound on each text field keeps
the canonical spec, which embeds the project several times with `\uXXXX` escapes, under the 1 MiB
submission limit; a worst-case non-ASCII project is a test.

Projects enable exactly the fixture Role and Agent at revision 1 with `workspace_ref`
`fixture-workspace`. A snapshot `snapshot.r{N}` is saved with each revision, dated
10 seconds in the past because the spec builder requires a Task to follow its snapshot by whole
seconds and the facade refuses future times; a snapshot missing after a partial failure is saved
lazily at the next submission. A project holds at most 64 revisions, the e3a preparation bound.

Scenarios: direct `create_app(root)` enables only `SUCCESS` unless its caller explicitly selects
more. The production launcher with an explicit fixture root enables `SUCCESS`, `HOLD`,
`UNSAFE_ACTION` and `PROVIDER_AUTH_ERROR`, which the accepted F2 lane consumes and enforces. Without
an explicit fixture root, the application remains unconfigured and exposes no scenario submission
route.

## Idempotency

The client request ID derives `submission.<h>`, `task.<h>` and `run.<h>` with
`h = sha256("agent-harness-fixture-client-request-v1:runtime.fixture:" + id)[:32]`. A repeat with the
same project, revision, goal and scenario returns the stored submission (200) without rebuilding the
spec; any other body is 409. A submission race that reaches the catalog is resolved by re-reading it.
The project and revision must be the latest stored revision unless the request is a replay.

## Write protection

Every `/api` request: exactly one `Host` header whose value is `127.0.0.1:PORT` or `localhost:PORT`
(lowercase name, the bound port; an app built without a port accepts any loopback port), else 403
`forbidden_host`. `/health`, `/ui/*` and `/docs` are outside the prefix and unchanged.

Every non-GET/HEAD request additionally needs: no `Origin` or `Origin` equal to `http://<Host>` (403
`forbidden_origin`; a `Sec-Fetch-Site` other than `same-origin`/`none` is refused too), header
`X-Agent-Harness: 1` (403 `missing_request_header`), `Content-Type: application/json` with at most a
`charset=utf-8` parameter (415), and a body of at most 131072 bytes counted while reading, so chunked
bodies are bounded as well (413). No CORS header is ever emitted and no route accepts PUT, PATCH or
DELETE. Validation errors list field names only. Unexpected errors return
`{"error":{"code":"internal_error","message":"the request could not be completed"}}`. Messages
never hold paths, tokens, stack traces or request values; the owner token and process identity never
leave the service. Swagger UI "Try it out" cannot send the custom header; use a script.

## Status projection

`control_plane/fixture_status.py` is a pure function from collected facts; every read is labelled
`OK`, `BUSY` or `UNKNOWN` and a failed needed read yields `BUSY` or `UNKNOWN`, never a state or an empty
list.

| Status | Fact sources |
| --- | --- |
| QUEUED | catalog row, no intent, no cancellation request; also a request with no intent while an owner is active or unread (cancellation `REQUESTED`, unverified) |
| NOT_DISPATCHED | cancellation request, no intent and no active owner, read in the order cancellation, Runtime, intent (F1 outcome `NOT_DISPATCHED`) |
| DISPATCHED | intent of the current owner generation (control head `STARTING`/`RUNNING`/`STOPPING` and a `MATCH` process observation), no verified closure |
| COMPLETED, FAILED, CANCELLED | only a journal-verified Task closure: `SQLiteTaskStore.get_task` validates a stored closure against the Run history, the retained invocation receipt and the byte-verified evaluation report before returning it |
| UNRESOLVED | an audited `WAITING_RECONCILIATION` or `CANCELLED_BEFORE_DISPATCH` report, or an intent of a non-current generation (owner stopped, failed, absent or different process) without verified closure |
| BUSY, UNKNOWN | intent, Runtime head or process, cancellation or needed Task read failed (lease contention and `StorageUnavailable` are BUSY) |

Observation reports are listed as `caller report` with their audit result for the newest report;
they never produce a stronger status by themselves. Cancellation sub-status (when a request exists):
`NOT_DISPATCHED`, `CANCELLED`, `FINISHED_FIRST` (closed COMPLETED or FAILED), `UNRESOLVED`, else
`REQUESTED`. The configured service reads the immutable request from `cancellations.sqlite`; outcomes
are projected from the request, intent, audited reports and journal-verified Task closure, never
stored as claims.

The list uses cheap reads (catalog, intent, observation summaries, control head, process
observation, cancellation) and verifies Task closure for at most 16 rows per call, only for a
row with a `CLOSED` report or an earlier-generation intent. A verified terminal closure is immutable
and cached; a row beyond the budget is `UNKNOWN` ("not verified") rather than a guess. The detail
always re-verifies.

## Detail

Spec summary (goal, scenario, Project revision, snapshot and IDs, acceptance criteria), dispatch
facts (intent ID and generation, reports with their audit), Task and Run head state with storage
revisions and invocation phase, result artifact text (4096 bytes, non-ASCII and control bytes
escaped, with byte count and SHA-256 of the verified bytes) and the evaluation report summary. Task
facts are read only for a submission that already has an intent: the lane prepared its Task
directory before registering the intent, so re-entering `FixtureTaskPreparer.prepare` takes the
per-Task lease briefly and writes nothing (the configuration is complete, the binding exists, the
lock files exist; the GET-purity test compares every file's size, mtime and digest). A held lease
(`FixturePreparationBusy`) or busy store is `BUSY`. The detail builds the audit input directly
from the retained intent and the historical control fact; it never calls `bind`, which would
re-register the intent.

## Failure causes in the Task detail

`GET /projects/{id}/tasks/{submission_id}` carries two read-only fields next to `task`, `result` and
`evaluation`. Both come from the Run and invocation records that the Task closure read has just
validated against each other, so they hold values only for a closed (COMPLETED, FAILED or CANCELLED)
Task whose closure is verified. Otherwise (queued, running, parked, unresolved, unreadable) they read
`UNVERIFIED` and carry no values; a record that cannot be read at that moment reads `UNAVAILABLE`.
Nothing is derived or guessed and nothing is written; the list rows do not carry them.

- `failure`: `{read, verified}` plus, when `read` is `OK`: `outcome` (the settled receipt outcome:
  SUCCEEDED, FAILED, CANCELLED or UNKNOWN), `error_kind` (for example PROVIDER_FAILURE for a refused
  UNSAFE_ACTION, AUTHENTICATION for PROVIDER_AUTH_ERROR, CANCELLATION; null on success),
  `error_message` (sanitized text, ASCII-escaped and bounded to 256 bytes), `effects`
  (NONE, COMPLETE, PARTIAL or UNKNOWN) and `started` (whether the provider reported a start).
- `actions`: `{read, verified, items}` where each item is `{action_id, operation, target, state}`
  with `state` the recorded Action outcome (PLANNED, DISPATCHED, SUCCEEDED, FAILED, CANCELLED,
  UNKNOWN). For an UNSAFE_ACTION Task the refused `external.write` is FAILED and the later action is
  PLANNED (never dispatched).

Evidence: `tests/unit/test_fixture_api_failure_causes.py` (real UNSAFE_ACTION and PROVIDER_AUTH_ERROR
Tasks, a successful Task, a queued Task, and a crashed unresolved Task that reports nothing).

## Runtime

`GET /runtime` projects state (`NOT_STARTED`, `STARTING`, `RUNNING`, `STOPPING`,
`RECOVERY_REQUIRED`, `STOPPED`, `FAILED`), generation, last generation, process observation status,
owner lock status, recovery-only flag and the outcome of an active START or STOP command, never the
owner token or process identity. START and STOP build the command server-side: unique
`command.<uuid>` ID, actor `operator.local`, target generation from the control head (START: last
generation; STOP: owner generation), `requested_at` now, deadline now plus 600 seconds. The
controller waits at most 5 seconds; a still-pending command is returned as 202 and the UI polls the
status. START repeats the retained-history assessment, which grows with retained history and costs
roughly one second per retained original at several guards, so the long deadline is intentional.

Owner condition. The control head keeps its last recorded state (for example `RUNNING`) after an
owner process was killed, so the projection adds two derived fields and leaves `state` as reported
data: `owner_condition` and `recovery_available`
(`project_owner_condition` in `control_plane/fixture_status.py`).

| `owner_condition` | When |
| --- | --- |
| `NONE` | no owner was ever recorded (`NOT_STARTED`) |
| `ENDED` | the head state is not STARTING, RUNNING or STOPPING |
| `PRESENT` | active head state and the recorded process observed as `MATCH` |
| `LOST` | active head state, process `ABSENT` or `DIFFERENT_IDENTITY`, and owner lock `AVAILABLE` |
| `UNKNOWN` | anything else active: process `UNKNOWN` or unread, a lock that is contended, unknown, `NOT_PROBED` or `MISSING` |

`recovery_available` is true only for `LOST`. This mirrors the restart rule: START refuses a `MATCH`
or `UNKNOWN` previous process and proceeds for `ABSENT` or `DIFFERENT_IDENTITY`, where the new
generation records `RecoverAbandoned`. A held or unreadable lock may be a candidate that is still
launching, so it is never reported as lost. The fields are derived per read and never stored.
`POST /runtime/start` already recovers a lost owner to the next generation; only the projection
used to hide that.

A status probe takes the owner lock briefly; if it held it at the instant a START candidate tries to
acquire it, the candidate would exit. For 15 seconds after a START this service issued, status
therefore reads only the control head and reports lock `NOT_PROBED`.

## Limits

- Fixture-only, loopback-only, single user; no authentication beyond the loopback/Host/header
  checks.
- Cancellation records a request only; it does not write Task, Run, invocation, intent or observation
  records. A cancellation request for an original that was parked at a restart reports the
  cancellation outcome `UNRESOLVED` and changes no execution fact.
- Restart over retained history uses the R gate: a START that finds a conflicting retained history
  is rejected as a 409 with the journal reason; unresolved originals no longer refuse it.
- A START that registers but fails to spawn (unsupported Python, missing installed package) stays
  PENDING until its 600-second deadline and a new START may be rejected meanwhile.
- A Task without a Task database or with a zero-length one reads through the restart gate's own
  read-only check (`classify_uninitialized_task_stores` in `runtime/fixture_restart.py`, no lease
  or lock, no file written): a shape the gate parks as UNRESOLVED (a crash during first store
  initialization) reads UNRESOLVED once its owner generation is no longer active; any other shape
  (garbage or symlinked predecessor, a second zero-length store, a zero-length Task database behind
  another one) reads UNKNOWN, unverified. A zero-length Task database is never opened.
- Cancellation race. F1 lets a request that commits after an owner's pre-mint check still see an
  intent minted by that owner (the pre-visit poll then handles it). Facts are therefore read in
  the order cancellation, Runtime, intent (the Runtime is re-read after a request is seen), and a
  request with no intent is reported `NOT_DISPATCHED` and verified only when no owner is active:
  every later owner reads the request before it can mint. With an active or unread owner the
  status is `QUEUED` with cancellation `REQUESTED`, unverified.
- Committed writes. Every service operation validates its pinned resources before and after
  running. A failure before the commit is a fixed 503 and records nothing. After the commit, a
  failed closing validation never turns the durable effect into a 503: project create and revise,
  Task submit and Runtime START/STOP return their committed result, a snapshot that could not be
  saved for a new revision is saved lazily at the next submission, and cancel returns the
  `task_read` `UNAVAILABLE` shape below. Limitation: this covers only the closing validation.
  A Runtime START/STOP can still answer 503 `runtime_control_busy` after the controller has
  registered the command. The caller must then read `/runtime` to learn the durable outcome
  rather than assume the command was not recorded.
- Committed cancel with a failed follow-up read. The cancel response is `{created, task,
  task_read}`. When the request committed but the status read after it failed, the response is
  still 202 (or 200) with `task` null and `task_read` `UNAVAILABLE`; the UI shows that the request
  was recorded. A 503 from this route means the request was not recorded, including a validation failure after the commit (any post-commit validation or read failure takes the null-task shape). Retrying is always safe:
  the first request wins and a repeat returns 200 with `created` false.
- Status is derived per read from retained facts; a parked original is never reported as QUEUED,
  DISPATCHED or terminal after a restart. In the list, an original of an earlier generation beyond
  the 16-row verification budget reads UNKNOWN (not verified) until its detail is read.
- Listing scans the whole catalog (at most 1024 rows) to filter by project.
- No sort, filter or search beyond project, newest first and `before_sequence`.

## Evidence

`tests/unit/test_fixture_status.py` (pure projection for every category and failed-read shape),
`tests/unit/test_fixture_api.py` (real stores on temporary roots: provisioning, validation and
refusal of unsafe or partial roots, project create/revise/conflict/limit/validation, preview and
preflight, submit, replay, conflict, stale revision and preflight refusal, QUEUED list and detail,
a real installed owner START dispatching a Task to a verified COMPLETED closure with artifact text,
hash and evaluation, then STOP, BUSY under a held lease, UNRESOLVED after a real SIGKILL crash window,
PENDING and refused Runtime commands, durable first-wins cancellation and restart reads, Project
isolation, GET purity by tree comparison, and the write-protection matrix),
`tests/unit/test_fixture_api_post_commit.py` (validation failure before and after the commit for
cancel, submit and project create/revise, and a lazy snapshot after a committed revision),
`tests/unit/test_fixture_api_cancel_race.py` (read order cancellation, Runtime, intent for detail
and list, an owner active after the request keeping the status unverified, a committed cancel with a
failed follow-up read and a safe retry), `tests/unit/test_fixture_api_restart.py` (a real owner SIGKILL read as `LOST` with recovery available, then START to generation 2; a real child owner crash in every R parking window, a real
API restart to generation 2, UNRESOLVED list and detail, a cancellation of the parked original
reporting UNRESOLVED with unchanged execution facts, and zero-length-store shapes the gate accepts
(UNRESOLVED, no file touched) or refuses (UNKNOWN)) and
`tests/unit/test_launcher.py` (argument handling, a real launcher run with a fixture root that
advertises the supported F2 scenarios, refusal of an unsafe root).
