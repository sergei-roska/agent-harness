# M2-03d product runner design

Status: accepted lead design, revision 3 (2026-11-04; independent Opus decision review APPROVED revision 3 after rejecting revision 1 (no runner-kind marker, UNKNOWN Attempts at closure, WAITING_FOR_APPROVAL transitions, no retry limits) and revision 2 (crash-reconciled final Attempt, unsandboxed approved commands at reconciliation)). Refines decision D1 of
the accepted [M2 integration design](M2_INTEGRATION_DESIGN.md) after mapping develop `a134c5a`.
Implementation status: the product catalog (d1), product projection/closure (d2) and the
fake-backed runner core (d3a) are independently accepted. Restart recovery/quota waits (d3b) and Codex composition (d3c)
are independently accepted after combined offline verification. Real Tasks remain separately
gated. See [product runner](PRODUCT_RUNNER.md)
and [MASTER_PLAN](MASTER_PLAN.md) sections 101-103 for current evidence. The findings below
describe the design baseline, before these slices.

## Findings that force decisions

- Single Attempt, single Step and first-receipt terminal Run are hard rules of the fixture driver,
  terminal projection and closure binding 2 (`core/offline_run.py:730-743`,
  `core/run_projection.py:299-306` and `475-536`, `state/sqlite_tasks.py:504-507`). The contracts
  allow many Steps and Attempts (`contracts/execution.py:499-517`).
- Task COMPLETED requires a PASSED evaluation report, and the only evaluator is the fixture
  evaluator (`core/evaluation.py:44`, `contracts/evaluation.py:18`, `:35-38`); `close_task` is
  fixture-gated (`core/task_closure.py:128`).
- Configuration persistence holds only Project revisions and whole snapshots; Roles, Agents and
  Profiles exist only in the fixture catalog (`state/sqlite_configuration.py:33-50`,
  `core/fixture_catalog.py:163`).
- `validate_request_lineage` pins `request.workspace_ref` to the Project's one ref
  (`contracts/providers.py:151`), while workspaces are per Task (M2-03c).
- The fixture driver never passes `action_journal` (`core/offline_run.py:645-652`).

## Decisions

### R1. Product catalog and snapshot builder

A new product catalog store (own SQLite file, own format version) holds account profiles, Role
definitions (only user-approved revisions can be enabled), Agents (one per Role and profile, with
priority) and per-Project repository settings (M2-03c `ProjectRepositorySettings`). A builder
produces a `ConfigurationSnapshot` from it plus a new Project revision when the enabled set changes,
saved through the accepted configuration store. The accepted configuration store format is not
changed.

- Role approval is a catalog fact: Role id, revision, approving actor, time. Only an approved
  revision can be enabled for a real Task.
- Product Tasks take their acceptance criteria from the user's submission (required, at least one).
- Role and Agent definitions carry a status `TEST_ONLY` or `PRODUCT`. The status lives in the
  product catalog records, not in the contract definitions (`ConfigurationSnapshot` is not changed):
  the builder writes an immutable product-catalog provenance record keyed by (project_id,
  snapshot_id) listing each Role and Agent with its status and approval. The product catalog refuses
  a `TEST_ONLY` definition unless opened with an explicit test opt-in, and the runner refuses any
  non-fake adapter when the provenance record of the Run's snapshot lists a TEST_ONLY Role or Agent
  (the checkable guard).
- Live restrictions (credit switch, profile disabled, Role approval revoked) are re-read from the
  catalog before every Attempt; a profile added during a Task cannot join that Run's pinned snapshot.

### R2. Workspace reference

The Project's `workspace_ref` is the fixed value `task-workspace` meaning "the current Task's
workspace"; every request carries it, so `validate_request_lineage` holds unchanged. The runner gives
the adapter a resolver bound to the current Task: one adapter instance per Attempt, whose
`workspace_resolver` maps `task-workspace` to `WorkspaceManager.resolve(workspace_ref(task_id))`.
No contract change.

### R2a. Runner kind

Each Task records its runner kind, `FIXTURE` or `PRODUCT`, when it is created (additive field,
omitted from serialization when FIXTURE, pinned digest test). Projection and closure select their
rules from it, never from ids. The field and its store support are part of d2; d1 only writes
PRODUCT Tasks through d3.

### R3. Product projection (multi-Step, multi-Attempt)

A new product projection module, separate from `run_projection.py` (which stays fixture-only),
applies these rules in single CAS bundle writes:

- An Attempt becomes terminal from its own settled receipt (same settlement rules as today:
  process terminated, effects not UNKNOWN, actions settled, live actions checked against the
  journal). An unsettled receipt leaves the Attempt UNKNOWN and the Task RECOVERING.
- The Step stays RUNNING after a failed, cancelled or quota-ended Attempt while the runner may
  retry; it becomes terminal only by an explicit runner decision recorded in the same write.
- A switch to another profile ends the current Step (FAILED with a quota reason) and opens a new Step
  for the other Agent of the same Role (design D2).
- The Run becomes terminal when its last Step is terminal and the runner records the Run decision.
- UNKNOWN is not terminal for closure. An Attempt left UNKNOWN by a crash is resolved only by a
  recorded reconciliation decision (actor runner, time, reason, the workspace checkpoint commit taken
  after the crash) that sets it FAILED with effects UNKNOWN; without that record the Task stays
  RECOVERING and cannot close.
- The runner records that decision automatically only when the Attempt's journal holds no ALLOW
  whose outcome is unknown, or every such ALLOW was granted by an M2-02 rule that confines the action
  to the workspace (approved commands run outside the Codex sandbox, live verification section 7).
  Otherwise the Task stays RECOVERING until the user records the decision (same record, actor user).
- Closure for PRODUCT Runs: every Step and Attempt is terminal; every Attempt is settled by its own
  receipt or carries the reconciliation record; the Run state equals the last Step's state; binding 4
  (every Run artifact declared) applies. For a COMPLETED Run the final Attempt must also be settled by
  its own receipt (binding 3); for a FAILED or CANCELLED Run a reconciliation record is accepted in
  its place. FIXTURE Runs keep binding 2 unchanged. The rule set is chosen by
  the Task's runner kind (R2a).

### R4. Result and evaluation

- Result artifact: the change report (Task text, branch name, base and head commit ids, diff stat,
  final agent message) published through the generic `publish_result_artifact` after the last
  checkpoint commit.
- A successful Developer Step does not complete the Task by itself: the Task enters
  WAITING_FOR_APPROVAL (accepted transition RUNNING -> WAITING_FOR_APPROVAL). The user's review
  decision is stored first as a fact on the Task (dispatch forbidden), then moves it back to RUNNING
  (an accepted transition), records the evaluation report, and closes it; a restart that finds the
  stored decision closes the Task and never dispatches: approve -> PASSED report -> COMPLETED; reject ->
  FAILED report -> FAILED. The transition table is not changed.
- The USER_REVIEW report pins the actor, decision time, the result artifact sha256 and the head
  commit id it approves; a later commit on the branch invalidates a pending review.
- User decision 2026-11-09, recorded in the accepted Reviewer/Tester v1 definition: the user's
  review remains mandatory after M2-09. A Reviewer/Tester verdict is internal only and cannot
  replace the USER_REVIEW plan, Task review fact, or closure decision.
- The evaluation contract gets an additive product variant (evaluator kind `USER_REVIEW`, later
  `REVIEWER_ROLE`), omitted-when-default serialization and a pinned digest test; the fixture
  evaluator and its plan are unchanged. A product closure coordinator applies these rules; the
  fixture `close_task` stays fixture-gated.

### R5. Runner

- Amended 2026-11-04 after M2-03d3a: the single-Step runner uses no LangGraph graph. Each explicit
  call takes a per-Task runner lock (single writer) and re-derives the next transition from the
  authoritative stores; a checkpoint would be a projection that is never read. Sequence: create
  workspace -> select Agent (quota gate, D8) -> run Attempt -> project -> decide (retry same Step,
  switch Step, wait for quota, finish Step) -> publish result -> wait for review -> close.
  LangGraph enters as the workflow coordinator with M2-09 (the Developer -> Reviewer/Tester
  sequence), wrapping these calls as nodes; that slice brings its own store/checkpoint
  reconciliation contract and crash matrix (AGENTS.md: LangGraph coordinates workflow, Harness code
  owns business rules), not an addition on top of the stores-only recovery.
- Run Attempt: register plan with `live_actions = PROVIDER_REQUESTED`, mark dispatched, call the
  adapter with the invocation's `InvocationActionJournal` and the Task-bound resolver, record the
  response, checkpoint-commit the workspace, project.
- Limits (configured per Project, conservative defaults): at most 3 Attempts per Step, 4 Steps per
  Run and 8 model turns per Task; reaching a limit ends the Step FAILED. Each Attempt is one model turn and counts against them.
  The Run then ends FAILED with reason LIMIT_REACHED and the Task closes FAILED; the workspace branch is kept,
  and the user continues by submitting a follow-up Task on that branch (needs a later M2-03c
  extension: create a workspace from an existing branch; a new Task, so limits and
  approvals start fresh).
- Quota-aware failure handling: a provider failure is treated as a quota wait, never as a retry, when
  the adapter reported quota, or when an observation taken right after the failure (read-only,
  under the profile lock) shows the profile not AVAILABLE or a window at or above the margin.
  Usage-limit and auth error signals are not live-verified yet (live check 8), so until they are, a
  provider failure on Codex is retried at most once and only after such an observation shows the
  profile AVAILABLE below the margin.
- Restart: acquire the profile lock first, then stop leftover units of the profile (M2-03b order), copy journal rows missing
  from the bundle with outcome UNKNOWN in the same write that closes the interrupted Attempt, then
  decide as above; never re-dispatch an invocation that reached DISPATCHED.
- Eligibility (D7): a code-level table of live-verified CLI versions with the evidence document
  (`earlier codex release -> docs/research/CODEX_LIVE_VERIFICATION.md`) and its open items (usage-limit and
  auth signals untested); any other version is refused, and the open items activate the
  conservative retry rule above.
- Unscoped launch or unscoped quota observation is refused (tested), per M2-03b review.
- Effects are tracked from streamed item notifications, not from `turn/completed.items` (live
  finding F3).

## Slices

| Slice | Outcome | Depends on | Review |
|---|---|---|---|
| M2-03d1 | Product catalog store and snapshot builder (R1, R2): new `state/product_catalog.py`, `state/sqlite_product_catalog.py`, `core/product_snapshot.py` and tests | - | Opus (persistent format) |
| M2-03d2 | Runner kind (R2a), product projection, product evaluation variant and closure coordinator (R3, R4): `contracts/execution.py` and `contracts/evaluation.py` (additive only), `state/tasks.py`, `state/sqlite_tasks.py`, new `core/product_projection.py`, new `core/product_closure.py` and tests | - | Opus (contracts, closure) |
| M2-03d3 | Product runner with the fake adapter: graph, quota gate, retries, switch Step, restart (R5) | d1, d2, M2-03a2 | Opus |
| M2-03d4 | Codex behind the eligibility gate; first real Task in a disposable repository | d3, approved Developer Role, user authorization of live turns | lead + critic |

d1 and d2 have disjoint files and run in parallel. The stored review decision ("dispatch forbidden") belongs to d2 and is covered by its digest test.

## Gate

Real Tasks need the approved Developer Role implementation, M2-02 authorization enforcement
and separately scoped live-turn authorization. The [Developer definition v1](roles/developer.md)
is user-approved and has a reviewed passive source factory; it is not registered or activated.
Implementation tests for d1-d3 use disposable Role fixtures, never real user Tasks.
