# M2-03d product runner design

Status: lead design draft (2026-11-04), pending independent decision review. Refines decision D1 of
the accepted [M2 integration design](M2_INTEGRATION_DESIGN.md) after mapping develop `a134c5a`.
Nothing here is implemented.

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

### R2. Workspace reference

The Project's `workspace_ref` is the fixed value `task-workspace` meaning "the current Task's
workspace"; every request carries it, so `validate_request_lineage` holds unchanged. The runner gives
the adapter a resolver bound to the current Task (`WorkspaceManager.resolve` for that Task id). No
contract change.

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
- Closure binding 2 is generalized for product Runs: every Step and Attempt terminal, the Run state
  equal to the last Step's state; the fixture binding stays for fixture Runs (distinguished by the
  snapshot's test-only marker).

### R4. Result and evaluation

- Result artifact: the change report (Task text, branch name, base and head commit ids, diff stat,
  final agent message) published through the generic `publish_result_artifact` after the last
  checkpoint commit.
- A successful Developer Step does not complete the Task by itself: the Task enters
  WAITING_FOR_APPROVAL. Until M2-09, the evaluation is the user's review: approve records a PASSED
  product evaluation report and closes COMPLETED; reject records FAILED and closes FAILED. With M2-09
  the Reviewer/Tester Step produces that report and the user's review becomes optional.
- The evaluation contract gets an additive product variant (evaluator kind `USER_REVIEW`, later
  `REVIEWER_ROLE`), omitted-when-default serialization and a pinned digest test; the fixture
  evaluator and its plan are unchanged. A product closure coordinator applies these rules; the
  fixture `close_task` stays fixture-gated.

### R5. Runner

- LangGraph graph with a SQLite checkpointer, single writer = a product runner lock per Task under
  the product state root; stores are authoritative, the checkpoint is rebuilt from them (M1-04c
  approach). Nodes: create workspace -> select Agent (quota gate, D8) -> run Attempt -> project ->
  decide (retry same Step, switch Step, wait for quota, finish Step) -> publish result -> wait for
  review -> close.
- Run Attempt: register plan with `live_actions = PROVIDER_REQUESTED`, mark dispatched, call the
  adapter with the invocation's `InvocationActionJournal` and the Task-bound resolver, record the
  response, checkpoint-commit the workspace, project.
- Restart: stop leftover units of the profile (via the adapter/launcher), copy journal rows missing
  from the bundle with outcome UNKNOWN in the same write that closes the interrupted Attempt, then
  decide as above; never re-dispatch an invocation that reached DISPATCHED.
- Eligibility (D7): a code-level table of live-verified CLI versions with the evidence document
  (`codex 0.166.0 -> docs/research/CODEX_LIVE_VERIFICATION.md`); any other version is refused.
- Unscoped launch or unscoped quota observation is refused (tested), per M2-03b review.
- Effects are tracked from streamed item notifications, not from `turn/completed.items` (live
  finding F3).

## Slices

| Slice | Outcome | Depends on | Review |
|---|---|---|---|
| M2-03d1 | Product catalog store and snapshot builder (R1, R2) | - | Opus (persistent format) |
| M2-03d2 | Product projection, product evaluation variant and closure coordinator (R3, R4) | - | Opus (contracts, closure) |
| M2-03d3 | Product runner with the fake adapter: graph, quota gate, retries, switch Step, restart (R5) | d1, d2, M2-03a2 | Opus |
| M2-03d4 | Codex behind the eligibility gate; first real Task in a disposable repository | d3, approved Developer Role, user authorization of live turns | lead + critic |

d1 and d2 have disjoint files and run in parallel.

## Gate

Real Tasks need the user-approved Developer Role (draft `docs/roles/developer.md` on branch
`docs/role-developer`), per AGENTS.md "Product Roles". Implementation of d1-d3 uses test-only Role
fixtures.
