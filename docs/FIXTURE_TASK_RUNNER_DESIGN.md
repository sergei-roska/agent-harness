# M1-04l offline fixture Task graph design

Status: lead design, revised after rounds 1 and 2 of independent decision review
(round-1 F1-F8 and round-2 single-writer and tracing findings resolved below).
Implemented and accepted as M1-04l (`d880e19`); see [Fixture Task Runner](FIXTURE_TASK_RUNNER.md).
This slice composes the accepted offline steps into one re-entrant,
fixture-gated LangGraph task graph for a complete fake Task path, so the
M1-04 exit evidence (create, validate, execute, persist, evaluate, finish,
with restart and crash gaps) exists as one checkable flow. It is not the
product Runtime, Control Plane command path, scheduler or process owner; it
uses no live provider and no accepted product Role.

## Decision: a LangGraph task graph (F5)

The specification assigns LangGraph the graph nodes and transitions for
validation, execution, result evaluation, checkpointing, waiting, recovery
and completion/failure (`Agent-Harness.md:58,101`), while business rules stay
in Harness code (A01). The M1-04 row asks for a "LangGraph task path". So
the runner is an outer LangGraph `StateGraph`, not a plain step walker. Each
node calls one accepted Harness operation; LangGraph sequences, checkpoints
and resumes. Planning, authorization and Agent selection nodes are not part
of this fixture path: the plan is fixed by the spec, and per-action
authorization stays inside the bridge's default-deny fake policy. Those nodes
belong to the product Runtime work.

"Validate" in M1-04 means: the spec validation and fixture gate, the
read-only state preflight (F3), and the bridge's own request lineage and
fixture capability eligibility before dispatch.

Graph state is small typed data: spec digest, the last completed step and a
stop status. It never authorizes anything. Every node re-derives its
eligibility from the durable stores through the accepted operation it
calls, so a stale or replayed node output cannot cause a wrong durable
write. The stores remain the source of truth; the checkpoint is progress.

## API

`run_fixture_task(spec, state_directory, adapter, *, authorizer=None,
cancellation=None, fixture_test_only=False) -> FixtureTaskObservation`
(async). The exact boolean opt-in and spec validation precede any store or
file access. `cancellation` is an `asyncio.Event` passed to the bridge (F6).

`FixtureTaskObservation` is frozen: spec digest, final status (`CLOSED`,
`WAITING_RECONCILIATION`, `CANCELLED_BEFORE_DISPATCH`, `BUSY`), terminal Task
state when closed, and the Task and Run storage revisions.

No change to the accepted step modules beyond additive exports or additive
pure predicates (for example a settled-outcome predicate in
`run_projection.py`).

## Specification

`FixtureTaskSpec`, a frozen schema-v1 model with literal `test_only=true`,
holds every durable input, because recovery requires exact inputs (M1-04h
N5): the Project revision and snapshot; the PENDING `TaskRecord` and its
`FixtureEvaluationPlan` (digest pinned at creation); the initial Run bundle
(one Step, one Attempt, planned actions) and the `ProviderInvocationPlan`;
the attach time; fixture result outputs as ordered (`ArtifactRecord`, bytes)
pairs that stand in for provider-produced files (the fake produces none; the
spec says so); and the report artifact ID, `evaluated_at` and `created_at`.
Validation before any I/O: the plan pins exactly the Task inputs including
the declared result references; output records match their bytes, the Run
scope and the declared references; timestamps are ordered; IDs are unique.
The spec digest (canonical JSON, as in M1-04h) derives every write ID and the
task-graph thread ID.

## State directory and stores

The runner uses `OfflineRunDriver(state_directory, fixture_test_only=True)`
for the configuration, execution, invocation and bridge graph databases, and
three more fixed files in the same explicit directory: `tasks.sqlite`
(`SQLiteTaskStore` with invocation history and content ports),
`artifacts.sqlite` (`SQLiteArtifactContentStore`) and `task_graph.sqlite`
(the task-graph LangGraph checkpointer). Before opening them, the runner
applies the bridge's file preflight (no symlink, regular file when present)
to all three (F8). `task_graph.sqlite` is a new owned format with its own
application ID, format ID and version, initialized and checked like the
bridge graph file and added to the actual-header uniqueness registry; the
bridge's format helpers may be parameterized additively without changing the
bridge's own identity or behavior. A busy bridge lock in the driver
constructor or in `run` yields `BUSY` (F7). Nothing is created outside the
directory; the bootstrap creates none of it.

## Read-only preflight (F3)

Before any write: if the Task key has a journal record, its revision-1
receipt must equal the spec's creation request; if the Run scope has a
bundle, its revision 1 must equal the spec's initial bundle; if the
snapshot ID is stored, it must equal the spec snapshot. Any mismatch is a
typed conflict with no write to any store. Only then does the graph run.

## Nodes and edges

1. `configure`: save the Project revision and snapshot (exact replay).
2. `create_task`: PENDING Task with the plan pin (spec-derived write ID).
3. `prepare_run`: initial Run bundle (spec-derived write ID).
4. `attach`: PENDING to RUNNING with the selected Run (spec-derived write
   ID). Exact replays return original receipts after later revisions.
5. `execute`: `OfflineRunDriver.run(plan, adapter, authorizer=...,
   cancellation=...)`. RECEIVED continues; NEEDS_RECONCILIATION,
   CANCELLED_BEFORE_DISPATCH and BUSY end the graph with that status; the
   Task stays RUNNING.
6. Edge after `execute` (F4): only a settled known outcome continues to
   publication, as defined by the M1-04i rules (result present, outcome
   known, process terminated, effects known and consistent). SUCCEEDED goes
   to `publish_results`; settled FAILED or CANCELLED goes to `project`;
   anything else ends with `WAITING_RECONCILIATION` before publication.
7. `publish_results`: `publish_result_artifact` per fixture output.
8. `evaluate_and_report`: if the spec's report reference is not declared
   by the Task, evaluate the current journal Task with the spec plan at the
   spec `evaluated_at`, then `publish_evaluation_report`; if declared, skip
   both (re-evaluation after the report write would violate evaluator
   chronology; closure recomputes anyway).
9. `project`: `project_terminal_run`; NEEDS_RECONCILIATION ends with
   `WAITING_RECONCILIATION`.
10. `close`: `close_task`; CLOSED or ALREADY_CLOSED ends with `CLOSED`.

Typed ineligible, inconsistent or conflict errors propagate unchanged and
stop the graph; re-invocation is the recovery path.

Re-invocation: if the task-graph thread has pending next nodes, resume with
`None`; otherwise start a fresh walk with the spec input. Because every node
is idempotent against the stores, a fresh walk over a closed spec ends with
the same `CLOSED` observation and no writes to business stores (task-graph
checkpoints may append).

## Commit boundaries and expected outcomes (F1)

The crash matrix lists every durable commit with its expected result after
re-invocation:

- configuration, Task creation, Run preparation, attach: converge to the
  uninterrupted final state;
- inside `execute`: before and after invocation registration and before the
  dispatch marker: converge (no adapter call was issued); after the
  dispatch marker and before the response commit (including a crash after
  the adapter call): `WAITING_RECONCILIATION`, permanently, with the Task
  RUNNING and no second adapter call; after the response commit, after the
  final bridge checkpoint and after the checkpoint projection: converge
  without another adapter call;
- every publication, report, projection and closure commit, and every
  task-graph checkpoint: converge.

## Comparison rules (F2)

Separate runs differ in wall-clock fields stamped by the fake adapter, so
"same final state" compares named fields only: final status and terminal
Task state; closure `run_state`, evaluation outcome, plan digest, report
reference and report digest; the Task's result and validation reference
lists; the Run bundle's artifact IDs and states; journal and Run revision
counts; and the adapter call ledger. The closure `invocation_fingerprint`
must equal the fingerprint of the directory's own retained receipt.

## Ownership, concurrency and graph hygiene (round 2)

A LangGraph checkpointer assumes one writer per thread, so the runner owns a
separate stable kernel lock file in the state directory (for example
`.agent-harness-fixture-task.lock`), acquired nonblocking before the F3
preflight and held for the whole graph invocation, including cleanup. Its
inode is never replaced or unlinked and its descriptor is not inherited.
Contention yields `BUSY`. Lock order is always runner lock, then the
bridge's lock inside `execute`; the bridge lock stays the bridge's own
fence. With the runner lock held, the F3 preflight is authoritative against
other compliant runners on the same directory; it remains advisory against
non-runner writers, whose writes are still fenced by store CAS.

The outer graph runs inside the same scoped LangSmith suppression as the
bridge (`tracing_context(enabled=False, parent=False)`), without mutating
process environment, and every invocation uses `durability="sync"`. The
bridge is called from the `execute` node in a fresh `contextvars.Context`
so the outer node's runnable configuration and checkpoint identity are not
inherited by the bridge's own graph. Graph state never carries a storage
revision used as a CAS base; the final observation reads revisions from the
stores. Checkpointer `sqlite3.OperationalError` busy, locked, FULL and I/O
failures are mapped to sanitized `StorageUnavailable`.

The settled-outcome edge (F4) uses exactly the M1-04i settled rules
(`_require_settled` plus `_require_consistent_effects` in
`core/run_projection.py`), exposed as an additive pure predicate rather than
reimplemented.

All business steps remain fenced by their stores' CAS and are idempotent.
Two runners on one directory: one runs, the other stops with `BUSY` and
completes on re-invocation. This is a fixture
driver, not the M0-06 single-owner Runtime. The per-Run Task copy embedded
in the execution bundle stays a nonterminal historical projection after
closure, as documented for the execution store.

## Acceptance

Real disposable stores in a pytest temp directory, the fake adapter and a
test-only call ledger (measurement only, never read by the runner):

- end to end: matching outputs give COMPLETED; mismatching bytes give
  FAILED via evaluation; fake FAILED and CANCELLED give FAILED and
  CANCELLED; an UNKNOWN fake outcome and an unsettled known outcome give
  `WAITING_RECONCILIATION` before any publication with the Task RUNNING;
  cancellation before dispatch gives `CANCELLED_BEFORE_DISPATCH`;
- the graph is a real LangGraph `StateGraph` with a real SQLite
  checkpointer; resume from a pending node after a crash between node
  commit and checkpoint; the real bridge runs inside the `execute` node
  through its own resume paths (pending node output, completed receipt,
  projected checkpoint);
- tracing stays suppressed with LangSmith tracing environment variables set
  and an ambient tracing context active; runner-lock contention and saver
  busy errors map to `BUSY` and `StorageUnavailable`;
- spec validation and the fixture gate before any I/O; the F3 preflight
  conflicts write nothing to any store;
- the full crash matrix above, with the comparison rules above;
- re-invocation of a closed spec is a business-store no-op returning the
  same observation;
- two runner processes on one directory converge or stop safely;
- busy lock in constructor and in `run` gives `BUSY`; symlinked or
  non-regular added files are rejected; the new task-graph format is in the
  actual-header registry and cross-opening is refused;
- the closed Task reads back through a reopened store with full journal
  validation.

Required: locked sync, focused and full pytest, Ruff lint/format, strict
mypy, wheel/sdist, diff/ASCII/local-link checks, a source-external
installed-wheel smoke running one spec to COMPLETED and re-invoking it, and
independent review. After acceptance, a separate milestone acceptance
assesses M1-04 as a whole.

## Exclusions

Product Runtime commands, process ownership and leases, scheduling,
planning, authorization and Agent selection nodes, UNKNOWN reconciliation,
user cancellation of attached Tasks, live providers, product Roles, HTTP/UI,
multi-Attempt or multi-Run Tasks, and any change to the accepted step
semantics. Cross-store atomicity is not claimed; resume correctness comes
from ordered idempotent nodes over authoritative stores.
