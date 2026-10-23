# Scoped durable history lookups

M1-04g passed independent acceptance; source commit `78cd6b0`. It adds two optional, read-only lookup ports for retained records. They
provide exact scoped facts for later reconciliation and evidence work. They do
not implement Task closure or acceptance.

## APIs

`agent_harness.state.execution.ExecutionRunHistory` exposes
`get_run_revision(scope, storage_revision)`. It returns the immutable
`ExecutionWriteReceipt` stored for that exact positive integer revision, or
`None` when the scope or revision is absent. The SQLite implementation reads
the complete scoped receipt chain and returns the original decoded receipt;
it does not synthesize a receipt from the current head. Scope and revision
inputs are revalidated before database access. Existing chain, head, snapshot,
and artifact-reference validation still applies.

`agent_harness.state.invocations.ProviderInvocationHistory` exposes
`get_invocation_for_attempt(scope, attempt_id)`. It resolves the single row
retained for that exact Project/Task/Run/Attempt identity and returns the full
decoded `ProviderInvocationRecord`, or `None` when that row is absent. The
stored request ID is read from the row and validated with the full plan,
record, digest, and Run/Attempt/action references. Scope and Attempt ID inputs
are validated before database access.

Both ports are optional additions in their own modules. Existing store
protocols and durable schemas are unchanged. Reads perform no writes, request
ID guessing, fallback to another scope or Run, provider calls, adoption,
migration, or retries.

## Limits

These APIs report persisted historical facts. A receipt or provider response
does not establish current multi-store consistency, live permission, Task
success, acceptance, or permission to retry. `DISPATCHED` without a receipt
remains ambiguous. `UNKNOWN`, incomplete responses, and partial evidence stay
as stored; lookups do not reinterpret them.

## Evidence

Focused tests use disposable SQLite stores for exact revision retention after
a later head and reopen, colliding scoped labels, strict inputs, corruption
failure, all invocation phases, `UNKNOWN`, absent Attempt and scope behavior,
and unchanged database bytes and row counts across reads. The focused command
`uv run --locked pytest -q tests/unit/test_scoped_history_lookups.py` passed 10
tests; the locked full suite passed 318 tests. See the linked
[M1-04g work item](MASTER_PLAN.md#26-m1-04g-scoped-durable-history-lookups)
for delivery checks and review evidence.
