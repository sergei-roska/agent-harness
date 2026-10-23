# Provider invocation journal

M1-04g separately adds the optional `agent_harness.state.invocations.ProviderInvocationHistory` port and `SQLiteProviderInvocationStore.get_invocation_for_attempt(scope, attempt_id)`. It reads the retained request ID from the exact scoped Attempt row and validates the complete record/digest/lineage. DISPATCHED, UNKNOWN and incomplete evidence stay unchanged; no request ID is guessed. See [Scoped Durable History](HISTORY_LOOKUPS.md) for independent acceptance and read-only limits.

`ProviderInvocationStore` is a standalone synchronous persistence boundary for a
single provider request. `SQLiteProviderInvocationStore` owns a separate,
explicitly selected schema-v1 SQLite database and receives an `ExecutionStore`
for lineage checks. It does not extend or migrate configuration or execution
databases.

## Records and ordering

An immutable `ProviderInvocationPlan` contains the full
`ProviderExecutionRequest` and its planned `ActionIntent` values. Its key is the
request scope, Attempt ID, and request ID. The database enforces one plan per
Project/Task/Run/Attempt. An exact registration returns the original plan and
timestamps, including the current monotonic phase; any changed plan for the
Attempt conflicts, even if it uses another request ID. A later Attempt has a
separate identity.

The phases are `PLANNED`, `DISPATCHED`, and `RECEIVED`. A dispatch marker is
written before a caller invokes an adapter. It records ordering only; it does
not prove a provider process or model started or that an action occurred.
`mark_dispatched` is idempotent and never moves a record backward. A response
cannot be stored until this marker exists.

The receipt retains the complete normalized `ProviderAdapterResult`, including
the full request/event exchange, an optional result, action records, and policy
denials. The exchange request must equal the plan request. Returned actions
must be a subset of planned actions and preserve each complete intent. Missing
results, progress-only batches, `UNKNOWN`, partial/uncertain effects, diagnostic
and quota/billing evidence remain intact. A receipt means the response was
retained; it does not establish Attempt or Task success, acceptance, authority,
or permission to retry, and `RECEIVED` does not mean the exchange is terminal.
The journal retains the first submitted response envelope. It does not aggregate
later streaming or reconciliation observations; a future protocol must define
their identities and monotonic retention. An exact response retry returns the
original receipt; a changed response conflicts.

The receipt fingerprint is SHA-256 over the complete plan and response in the
Pydantic schema-v1 JSON representation, serialized with sorted keys, compact
separators, ASCII escaping, and non-finite values forbidden. `received_at` is
excluded. The SQLite row stores and verifies this computed digest. It detects
payload inconsistency; it is not authentication or a cross-language canonical
JSON guarantee.

Before registration and every persisted read or transition/replay, the store
resolves the exact Run bundle and Attempt, calls `validate_request_lineage`
against the pinned snapshot, and checks that each planned ActionIntent is
already journaled in the Run bundle. Missing references or mismatches conflict
on registration and indicate stored corruption afterward. This verifies
identity and lineage, not provider executable identity, capabilities, current
permissions, or Attempt lifecycle. Bundle action outcomes can lag the full
response until a future projection.

The caller owns commit sequencing across stores: persist the initial Run bundle,
register the invocation, persist the dispatch marker, call the adapter, persist
the complete response, then validate graph/checkpoint facts before any execution-state projection. The separate [offline Run graph bridge](OFFLINE_RUN_GRAPH.md) implements checkpoint-reference projection only; Task lifecycle/evaluation remains open.
These separate stores are not atomic together. A `DISPATCHED` record without a
receipt is ambiguous and this storage API provides no retry or execution method.
It performs no credential or native configuration discovery and adds no raw
native logs or environment data. Callers supply normalized sanitized values
and remain responsible for excluding credentials and secret values.

Storage failures remain distinct from data corruption. SQLite FULL uses the
base error code or the exact full-disk message fallback and raises a sanitized
`StorageUnavailable`. A backward clock observation also rejects a transition
without changing the previous record; it does not fabricate a later timestamp.
