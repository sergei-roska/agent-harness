# M1-04 offline milestone acceptance

Status: independently accepted on 2026-10-25. Verdict: APPROVE. Reviewed source and tests are unchanged from `53098a6`; this batch changes documentation only.

The acceptance covers the M1-04 work item in the [master plan](MASTER_PLAN.md#5-m1---fake-provider-end-to-end-slice): an offline LangGraph task path and TaskStore/checkpointer reconciliation, composed from the accepted M1-04a-l slices. It does not close M1, product Task acceptance, Runtime or UI requirements.

## Criteria and evidence

| Criterion | Result | Evidence |
| --- | --- | --- |
| Complete fixture path | PASS | The [fixture Task graph](FIXTURE_TASK_RUNNER.md) validates pinned inputs and sequences configuration, Task creation, Run preparation/attachment, fake execution, retained receipts, verified artifacts, evaluation/report publication, terminal projection and journal-verified closure. The completed-path test reopens the stores and checks two outputs, report and closure bindings. |
| Truthful failure and uncertainty | PASS | Full-suite tests cover mismatching bytes producing Task FAILED with Run COMPLETED, settled FAILED/CANCELLED Runs without publication, and UNKNOWN/unsettled or dispatched-without-receipt outcomes waiting without a second adapter call. A successful provider result alone cannot close a Task. |
| Cross-store recovery | PASS | The 106-point before/after data-bearing commit matrix crosses all seven databases. Separate tests cover bridge pending writes, receipt/checkpoint/projection gaps, the dispatch window and closed re-entry. Retained responses resume without another invocation; absent receipts do not permit replay. |
| Scoped defensive boundaries | PASS | Actual runner, bridge, journal and fake-policy code was inspected. Tests cover pinned identities, default-deny and changed fake policy, runner contention, foreign/corrupt files, symlinks, poisoned tracing contexts and changed-spec conflicts without business writes. These prove local cooperative fixture behavior only. |
| Bounded claims and verification | PASS | Documentation distinguishes the fixture work item from the M1 Runtime/UI exit and live-provider/product acceptance. Required locked checks passed. A new installed-wheel import passed; prior unchanged M1-04l exact-lock full-flow evidence remains applicable within its stated limits. |

## Verification

Independently run with uv 0.11.3 and Python 3.13.12:

- `uv sync --locked`: passed.
- `uv run --locked ruff check .`: passed.
- `uv run --locked ruff format --check .`: passed, 91 files.
- `uv run --locked mypy src tests`: passed, 61 source files.
- `uv run --locked pytest -q`: 735 passed in 211.84 s, including 67 fixture-runner tests and the crash matrix.
- `uv build --wheel --sdist --out-dir <scratch>/dist`: both distributions built.
- Outside the checkout, the built wheel and runtime dependencies were installed in a fresh Python 3.13.12 environment; `agent_harness` and its fixture runner imported from site-packages. This new import smoke used resolver-current dependencies, not exact locked dependencies. The unchanged M1-04l source-external full COMPLETED/re-entry smoke with exact locked dependencies and one adapter call is recorded in [delivery section 31](MASTER_PLAN.md#31-m1-04l-offline-fixture-task-graph).

No live provider, model request or real external action belongs to these checks. Documentation changes also passed ASCII, local-link and diff checks.

## Limits and remaining work

The fixture's output bytes come from its explicit spec because the fake adapter creates no files. Fake authorization is cooperative and in-process. There is no product Runtime owner, scheduler, UI submission/cancellation flow, live-provider containment or resolution of ambiguous external effects. SQLite tests establish process-exit recovery, not power-loss durability, cross-store atomicity or exactly-once effects.

M1-04l review notes N1-N5 were nonblocking at this milestone acceptance: saver errors can surface after later idempotent nodes closed the Task (already documented); task-graph error provenance and initializer mapping need refinement; missing prior configuration revisions should fail as spec input errors; and the whole-path crash matrix should also cover settled CANCELLED and evaluation-FAILED paths. They were subsequently resolved by independently reviewed F03 (`ede1416`), with 749 full-suite tests and an exact-lock source-external installed-wheel flow. See the [F03 delivery record](MASTER_PLAN.md#33-f03-fixture-task-graph-recovery-and-error-boundaries). M1-05/06 and product acceptance remain open.
