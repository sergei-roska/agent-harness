# Fixture Task graph runner

Status: M1-04l passed independent acceptance; source commit `d880e19`. The accepted design is
[FIXTURE_TASK_RUNNER_DESIGN.md](FIXTURE_TASK_RUNNER_DESIGN.md); this document records what the code
does. It composes the accepted offline steps into one re-entrant LangGraph task graph for a
complete fake Task path: configure, create, prepare the Run, attach, execute through the offline
bridge ([OFFLINE_RUN_GRAPH.md](OFFLINE_RUN_GRAPH.md)), publish results and the evaluation report
([ARTIFACT_PUBLICATION.md](ARTIFACT_PUBLICATION.md), [TASK_EVALUATION.md](TASK_EVALUATION.md)),
project the terminal Run ([RUN_TERMINAL_PROJECTION.md](RUN_TERMINAL_PROJECTION.md)) and close the
Task ([TASK_CLOSURE_COORDINATOR.md](TASK_CLOSURE_COORDINATOR.md)). It is not the product Runtime,
Control Plane command path, scheduler or process owner. It uses no live provider, no accepted
product Role and no model turn; it uses the fixture evaluator and so requires an explicit
test-only opt-in.

## API

Module `agent_harness.core.fixture_task`, exported from `agent_harness.core`:

```python
async run_fixture_task(spec, state_directory, adapter, *, authorizer=None,
    cancellation=None, fixture_test_only=False) -> FixtureTaskObservation
```

`fixture_test_only` must be the boolean `True` (else `EvaluationValidationError`); the gate, the
type checks, the spec validation and the "timestamps are in the past" check run before any store
or file access. `cancellation` is an `asyncio.Event` relayed through an internal cooperative
event to the bridge; the caller's event is not mutated. The returned
`FixtureTaskObservation` is frozen: `spec_digest`, `status` (`CLOSED`, `WAITING_RECONCILIATION`,
`CANCELLED_BEFORE_DISPATCH` or `BUSY`), the terminal `task_state` when closed, and the Task and
Run storage revisions read from the stores (none for `BUSY`). It is an observation, not an
acceptance decision. Errors: `FixtureTaskError` base, `FixtureTaskConflict` (the preflight found
stored facts that differ from the spec; nothing was written) and `FixtureTaskInconsistent` (graph
state or retained facts contradict the pinned spec). Typed errors of the composed steps
(ineligible, inconsistent evidence, conflict, storage errors) propagate unchanged and stop the
graph; re-invocation is the recovery path.

## Spec

`FixtureTaskSpec` is a frozen schema-v1 model with the literal boolean `test_only`. It holds every
durable input, because recovery needs the exact inputs: the Project revision and snapshot, the
PENDING `TaskRecord` and its `FixtureEvaluationPlan` (pinned at creation), the initial Run bundle
(one Step, one Attempt, planned actions), the `ProviderInvocationPlan`, the attach time, ordered
`FixtureTaskOutput` pairs (an `ArtifactRecord` and its bytes) that stand in for provider-produced
files (the fake adapter produces none; the spec says so), and the report artifact ID,
`evaluated_at` and `created_at`. Validation before any I/O: the snapshot embeds the Project
revision and both the Task and the bundle carry the same inputs; the Task is a clean PENDING
creation and the bundle an initial PENDING bundle; the plan lineage and actions match the bundle;
every output record matches its bytes and the Run; artifact IDs are unique; the plan pins the Task
inputs with the declared result references in spec order and checks each output once per
acceptance criterion; and the timestamps are ordered (attach, outputs, evaluation, report). Output
chronology is not bound to the wall-clock times that the fake stamps on its receipt. The spec
digest (canonical JSON of the JSON dump) derives every write ID and the task-graph thread ID
`fixture-task-v1-<digest>`.

## State directory

The runner uses `OfflineRunDriver(state_directory, fixture_test_only=True)` for the configuration,
execution, invocation and bridge graph databases, and three more fixed files in the same explicit
directory: `tasks.sqlite` (`SQLiteTaskStore` with the invocation history and content ports),
`artifacts.sqlite` (`SQLiteArtifactContentStore`) and `task_graph.sqlite`, the outer graph
checkpointer database. `task_graph.sqlite` is a separate owned format (application ID
`1096111178`, format ID `agent-harness-fixture-task-graph`, version 1) that is initialized and
checked exactly like the bridge graph file, using the graph-format helpers that
`core/offline_run.py` now parameterizes by format identity (the bridge identity and behavior are
unchanged). Before any is opened, the runner rejects a symbolic link or a non-regular entry for
the three added files; a foreign database in the task-graph slot is refused without mutation, and
a task-graph file in the bridge graph slot is refused by the bridge. Nothing is created outside
the directory.

## Ownership and graph hygiene

A LangGraph checkpointer assumes one writer per thread, so the runner owns a stable kernel lock
file `.agent-harness-fixture-task.lock` in the state directory. It is acquired nonblocking before
anything else, held for the whole invocation including cleanup, never replaced or unlinked, and its
descriptor is not inherited. Contention yields `BUSY` before any state exists. The lock order is
always the runner lock, then the bridge lock (the driver constructor, then `run` inside the
`execute` node); a busy bridge lock in either place yields `BUSY` (inside `execute` the node ends
the graph with that status). With the runner lock held, the preflight is authoritative against
other compliant runners; against other writers it is advisory, and their writes are still fenced
by the stores' compare-and-swap.

The outer graph runs under the same scoped LangSmith suppression as the bridge
(`tracing_context(enabled=False, parent=False)`) without mutating the process environment, and
every invocation uses `durability="sync"`. The `execute` node calls the bridge in a fresh
`contextvars.Context`, so the outer node's runnable configuration and checkpoint identity do not
reach the bridge's own graph. Graph state is small typed data (spec digest, last step, stop status,
route) and never carries a storage revision; the final observation reads revisions from the
stores. The task graph uses a scoped `AsyncSqliteSaver` subclass: its setup, checkpoint reads,
checkpoint writes and write batches map SQLite failures to a sanitized task-graph storage error.
Its connection open/close and task-graph file validation boundaries are mapped separately. Busy,
locked, full, I/O, permission and open failures map to `StorageUnavailable` (a non-database file
to `UnsupportedStorageFormat`, anything else to `StorageCorruptionError`), with the original
SQLite error chained. Errors raised by a node or provider, including raw SQLite errors, keep their
original type and message; bridge errors retain the bridge's own behavior.

## Preflight

Before the graph runs and with no business-record write by this invocation: a stored Project
revision or snapshot must equal the spec's; when the requested Project revision is absent and is
greater than 1, its immediately preceding revision must already exist. This state-dependent
prerequisite is checked after owned-format initialization, so a virgin store may contain format
metadata but no Project, Task, Run, invocation or artifact records. A matching existing requested
revision is replayed exactly. A Task revision 1 or 2 must equal the spec's creation or attach request
(write ID, Task, plan pin, reason); a Run revision 1 must equal the spec's initial bundle; a stored
invocation plan must equal the spec's. Any mismatch raises `FixtureTaskConflict`, so a changed spec
never stores its new snapshot first. Format initialization of virgin files is the only write
before the preflight, and an existing directory is left byte for byte unchanged.

## Nodes and edges

1. `configure`: save the Project revision and snapshot (exact replay).
2. `create_task`: PENDING Task with the plan pin (spec-derived write ID).
3. `prepare_run`: initial Run bundle (spec-derived write ID).
4. `attach`: PENDING to RUNNING with the selected Run (spec-derived write ID). Exact replays return
   the original receipts after later revisions.
5. `execute`: `OfflineRunDriver.run(plan, adapter, authorizer=..., cancellation=...)`. A reconciling
   bridge, a pre-dispatch cancellation or a busy lock ends the graph with that status; the Task
   stays RUNNING. A received receipt is routed from the retained journal record, never from graph
   state alone.
6. Edge after `execute`: only a settled known outcome continues, using the public pure predicate
   `is_settled_known_outcome` of `core/run_projection.py`, which is exactly `_require_settled` plus
   `_require_consistent_effects` of the M1-04i projection. SUCCEEDED goes to `publish_results`,
   settled FAILED or CANCELLED to `project`, anything else (UNKNOWN, an unterminated process, an
   unsettled action) ends with `WAITING_RECONCILIATION` before any publication. A receipt whose
   effects contradict its action records raises `RunProjectionInconsistentEvidence`.
7. `publish_results`: `publish_result_artifact` per output, in spec order.
8. `evaluate_and_report`: if the spec's report reference is not yet declared by the Task, evaluate
   the current journal Task with the spec plan at the spec `evaluated_at` and publish the report; if
   it is declared, skip both (re-evaluation after the report write would violate the evaluator
   chronology, and closure recomputes anyway).
9. `project`: `project_terminal_run`; a reconciling receipt ends with `WAITING_RECONCILIATION`.
10. `close`: `close_task`; `CLOSED` and `ALREADY_CLOSED` both end with `CLOSED`.

Re-invocation: if the task-graph thread has pending next nodes, the runner validates the pending
state (an input checkpoint holds only the raw start input) and resumes with `None`; otherwise it
starts a fresh walk with the spec input. Every node is idempotent against the stores, so a fresh
walk over a closed spec ends with the same `CLOSED` observation and no write to a business store
(task-graph checkpoints may append).

## Commit boundaries

Every durable commit has an expected result after re-invocation, and the crash matrix checks all
of them with the child process exiting hard just before and just after each data-bearing commit
of every owned database:

- configuration, Task creation, Run preparation and attach converge to the uninterrupted final
  state;
- inside `execute`, before the dispatch marker (registration, input checkpoint) the runs converge
  because no adapter call was issued; from the dispatch marker commit up to the response commit,
  including a crash right after the adapter call, the result is `WAITING_RECONCILIATION`,
  permanently, with the Task RUNNING and no second adapter call; after the response commit, the
  final bridge checkpoint and the checkpoint projection, the runs converge with no further adapter
  call;
- every publication, report, projection and closure commit and every task-graph checkpoint
  converge.

Comparison across directories uses named fields only, because the fake stamps wall-clock times:
final status and terminal Task state; closure run state, evaluation outcome, plan digest, report
reference and report digest; the Task result and validation reference lists; the Run bundle state
and artifact IDs; journal and Run revision counts; and the adapter call ledger. The closure
`invocation_fingerprint` must equal the fingerprint of the directory's own retained receipt. The
per-Run Task copy embedded in the execution bundle stays a nonterminal historical projection after
closure, as documented for the execution store.

## Checks

`tests/unit/test_fixture_task_runner.py` (helpers: `tests/unit/fixture_task_specs.py`; crash
helper: `tests/fixture_task_crash_worker.py`) uses real SQLite stores, the fake adapter and a
test-only call ledger that the runner never reads. It covers: COMPLETED with two ordered outputs
read back through a reopened store; FAILED through mismatching bytes; settled FAILED and CANCELLED
Runs without publication; UNKNOWN and unsettled known outcomes stopping before publication with
the Task RUNNING and one adapter call; a contradictory receipt as a typed error; the settled
predicate; cancellation before dispatch and a later resume; the closed re-invocation as a
business-store no-op; a real LangGraph `StateGraph` with a real SQLite checkpointer, its threads
and namespaces kept apart from the bridge's; resume from a pending outer node without replaying
earlier nodes; the real bridge inside `execute` through its pending-write, receipt-checkpoint and
projection resume paths; the dispatch window (`dispatch_after`, adapter before and after, response
before) as permanent waiting and its two converging edges; the full crash matrix for the COMPLETED
and the FAILED Run paths with phase and database coverage assertions; full before/after commit
matrices for settled CANCELLED and successful-provider/evaluation-FAILED paths, distinguishing
Run failure from evaluation failure; two runner processes (one
held in the adapter, the rival gets `BUSY`, the owner and a later run converge); runner-lock and
bridge-lock contention in the constructor and in `run`; saver error mapping; tracing suppression
with tracing environment variables and an ambient tracing context; the gate and spec validation
before any file access; negative spec cases; preflight conflicts (Task inputs, snapshot ID,
snapshot content, Project revision, Run bundle, invocation plan) with every database digest
unchanged, also in a partly built directory; symlink, dangling and non-regular added files; and a
foreign database in the task-graph slot. `tests/unit/test_sqlite_format_identity.py` registers the
actual task-graph header among seven unique application IDs and checks cross-opening refusals in
both directions without mutation.

Commands: `uv sync --locked`, `uv run --locked pytest -q`, `uv run --locked ruff check .`,
`uv run --locked ruff format --check .`, `uv run --locked mypy src tests` and
`uv build --wheel --sdist --out-dir <dir outside the repository>`. Crash-matrix child processes
run with a maximum concurrency of twelve.

## Cancellation drain

Status: F05 independently accepted on 2026-10-26. The runner holds its fixed
`.agent-harness-fixture-task.lock` while an owned task completes the entire `_run_locked`
operation, including preflight, graph nodes, saver cleanup and final observation. Cancelling the
caller signals a separate cooperative event, drains the owned task and cancellation relay, then
propagates `CancelledError`. Repeated caller cancellation does not release the lock during drain.
A supplied cancellation event is relayed without being mutated; an event already set at entry is
preserved before worker dispatch. Cancellation is cooperative: a callback that does not respond
can delay return, and this runner does not claim a bounded hard stop. It does not infer a provider
receipt or Task terminal state from caller cancellation.

`tests/unit/test_fixture_task_cancellation.py` uses real offloaded Task writes, explicit thread
entry/release/completion events, and real competing runner calls. It checks pending cancellation
and `BUSY` while an early or late write is blocked, repeated cancellation, preflight/final
observation ownership, caller-event relay and immutability, pre-dispatch cancellation, adapter
drain, cleanup-window cancellation, a queued-start source-event race and lock reuse after drain.
Final verification passed 10 new cancellation cases, 134 focused runner/bridge/cancellation tests
and 1292 frozen full-suite tests (385.22 s), locked sync, Ruff lint/format, both mypy modes
(106 files), wheel/sdist, external installed-wheel cancellation/lock/re-entry smoke with all 47
exact runtime pins, schema/export/format preservation, structural checks and independent review.

## Limits

A task-graph saver write failure can surface only after later nodes have run, so a failed call may already have closed the Task. The exception still reports the saver failure; re-invocation is safe because nodes are idempotent and return the same Task observation without replaying the provider call.

Cross-store atomicity is not claimed; the fixed order of ordered idempotent nodes over
authoritative stores is the recovery mechanism, and SQLite transaction tests do not establish
power-loss durability. Not implemented: product Runtime commands, process ownership and leases,
scheduling, planning, authorization and Agent selection nodes (the plan is fixed by the spec and
per-action authorization stays inside the bridge's authorizer), UNKNOWN or reconciliation
resolution (the dispatch-window outcome is permanent), user cancellation of attached Tasks,
multi-Attempt or multi-Run Tasks, live providers, product Roles and HTTP/UI. This is a fixture
driver, not the M0-06 single-owner Runtime.
