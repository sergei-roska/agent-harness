# M0-05 test-only recovery prototype

Status: independently accepted M0-05 research fixture. The prototype exercises a candidate protocol using a fake effect in disposable SQLite files. It is not a production TaskStore, Runtime, migration format, live authorization mechanism, or proof of restart safety for real external systems.

## Reproduce

From the repository root with the locked Python 3.13.12 environment:

```sh
uv run --locked pytest -q tests/test_recovery_prototype.py
```

The fixture uses the existing public `ActionIntent`, computed fingerprint, and `RunScope` contract. It launches bounded child Python processes with a 15 second timeout. At each crash point the child calls `os._exit`, and the parent inspects raw stores before starting a new process for recovery.

## Stores and authority

Each pytest case owns a temporary directory with three independent databases:

- `journal.sqlite`: immutable serialized intent, serialized scope, computed fingerprint, fake authorization-context reference, dispatch/success state, receipt, and task projection. Each connection selects WAL and `synchronous=FULL`.
- `graph.sqlite`: the actual LangGraph `AsyncSqliteSaver` checkpoint store. Its setup selects WAL; the observed connection reports `synchronous=FULL`. The graph's one `perform_action` node executes or recovers the action and emits a receipt identity. Graph execution explicitly uses `durability="sync"`.
- `effects.sqlite`: fake external-effect ledger and a separately committed invocation counter. Each connection selects WAL and `synchronous=FULL`. The invocation counter exposes retries even if an effect ledger were to deduplicate them.

The journal owns business intent, action status, receipt and projection. The graph checkpoint owns workflow progress. The effect ledger is the fake external system's evidence. Their writes are deliberately separate; no cross-database atomicity is assumed.

The action identity is the complete contract intent identity, including `action_id`, `RunScope`, Step, Attempt, Agent, snapshot, operation, target, canonical arguments and idempotency key, bound by `ActionIntent.fingerprint`. Recovery validates the stored `ActionIntent`, separately stored scope, fingerprint, receipt action ID/fingerprint, and graph receipt identity before continuing. The actual graph checkpoint ID from the durable saver tuple's `config["configurable"]["checkpoint_id"]` is recorded as the projection reference.

## Proposed ordering and recovery

The tested candidate sequence is:

1. Persist the full action intent, fingerprint, scope and fake authorization-context reference.
2. Check the current fake permission and persist `DISPATCHED` before calling the fake effect.
3. Commit a fake invocation record, then commit the fake effect receipt to its separate ledger.
4. Persist the journal success receipt before the graph node returns success.
5. Commit the real receipt-bearing LangGraph checkpoint.
6. Persist the business projection with the actual graph checkpoint ID.

A cached validated receipt may be returned from the graph node without another effect call. A `DISPATCHED` action is reconciled only when the fake ledger supports lookup and contains a matching action/fingerprint receipt. Missing evidence and unsupported lookup both return `NEEDS_RECONCILIATION`; absence is never treated as proof that dispatch did not happen. A current permission denial blocks a resumed planned dispatch but does not block receipt-only replay or projection repair.

Before graph invocation, the driver reads the raw durable saver tuple and validates pinned checkpoint intent and any receipt against journal identity. A checkpoint that claims a receipt without a matching journal receipt is inconsistent and blocks before dispatch. For an unfinished graph checkpoint, the driver observes LangGraph's pending `next` task and resumes with `ainvoke(None)`. A completed receipt checkpoint is reused by its actual checkpoint ID, without creating another completed run. Projection repair happens only when a consistent receipt/checkpoint pair exists and the projection is absent or behind.

## Crash matrix

Each "before" child exits immediately before the named transaction's commit; each "after" child exits immediately after it. The invocation counter itself is a separate durable commit before the fake effect transaction, so it measures attempted calls and is excluded from fault injection. The second column is the durable state observed after process exit.

| Commit boundary | Durable facts after abrupt exit | Recovery decision | Calls after recovery |
| --- | --- | --- | ---: |
| Intent before | No journal action; graph input checkpoint already schedules `perform_action` | Resume that pending task with `ainvoke(None)` and persist intent | 1 |
| Intent after | `PLANNED` intent/auth context; graph task pending | Resume pending graph task | 1 |
| Dispatch before | `PLANNED`; no invocation | Resume and dispatch only after current permission check | 1 |
| Dispatch after | `DISPATCHED`; no invocation or ledger row | `NEEDS_RECONCILIATION`; do not assume no in-flight call | 0 |
| Fake effect before | `DISPATCHED`; invocation count 1; no ledger receipt | `NEEDS_RECONCILIATION`; repeat stays waiting | 1 |
| Fake effect after | `DISPATCHED`; invocation count 1; matching ledger receipt | Reconcile ledger receipt into journal | 1 |
| Receipt before | `DISPATCHED`; invocation count 1; effect receipt committed | Reconcile receipt from ledger | 1 |
| Receipt after | Journal `SUCCEEDED` receipt; graph node pending | Resume and reuse receipt | 1 |
| Graph checkpoint before | Journal receipt; durable graph input checkpoint schedules node | Resume with `ainvoke(None)` and reuse receipt | 1 |
| Graph checkpoint after | Journal receipt and durable receipt-bearing graph checkpoint | Reuse completed checkpoint | 1 |
| Projection before | Consistent receipt/checkpoint; no projection | Repair projection from validated checkpoint | 1 |
| Projection after | Consistent receipt/checkpoint/projection | No-op recovery; retain checkpoint ID | 1 |

The matrix also checks repeated recovery, raw journal/ledger/projection states, and stable completed checkpoint references. Additional negative cases cover changed arguments, Attempt, or scope under a pinned action; a changed request against a pending graph input; missing/conflicting journal receipt under a completed graph checkpoint; revoked permission before dispatch; revoked permission when a receipt already exists; unsupported reconciliation despite a committed fake effect; and repeated waiting when reconciliation evidence is absent.

The 12-row matrix does not model LangGraph's separate node-output write commit. A supplemental real `aput_writes` hook exits immediately after the successful node output has committed as a pending write, before the final checkpoint commit. In that state the raw checkpoint has only the input channels, `pending_writes=True`, `has_next=False`, and pending success values. Recovery validates those values against the exact durable journal success receipt before calling `ainvoke(None)`, then validates the effective result, newly durable receipt checkpoint, and journal again before projection. The supplemental case proves valid receipt reuse without another effect invocation; missing or conflicting receipts both return `INCONSISTENT` without a projection.

## Observed environment and limits

The assigned environment reported Python 3.13.12, LangGraph 1.2.16, `langgraph-checkpoint-sqlite` 3.1.2, SQLite 3.50.4, and `/tmp` on `tmpfs`. All three database connections reported WAL and `synchronous=FULL`; the `/tmp` filesystem is volatile, so this experiment makes no power-loss durability claim. The saver was inspected and confirms `AsyncSqliteSaver.aput` awaits its connection commit before returning. LangGraph writes node outputs as separate pending writes; the original checkpoint-before case stops before final `aput`, while the supplemental case exits after a real receipt-bearing `aput_writes` commit and checks the pending success payload. Fault coverage includes the six owned protocol commits (intent, dispatch, effect ledger, receipt, final graph checkpoint, and projection) plus this pending node-output commit. The separate invocation counter commit and other internal LangGraph writes are excluded.

The fake permission hook and fake effect ledger do not validate real authorization enforcement, provider idempotency, side-effect reconciliation, secrets handling, scheduler/lease ownership, concurrency, migrations, hardware failures, or exactly-once execution. A real provider that cannot reliably reconcile an ambiguous result must remain waiting for an explicit decision.

## Verification results

All requested checks passed in the assigned worktree:

- `uv sync --locked`
- `uv run --locked ruff check .`
- `uv run --locked ruff format --check .`
- `uv run --locked mypy src tests`
- `uv run --locked pytest -q tests/test_recovery_prototype.py` - 7 passed, including 12 protocol crash points and the supplemental pending-write crash
- `uv run --locked pytest -q` - 122 passed
- `uv build --wheel --sdist --out-dir dist`
- `git diff --check`
